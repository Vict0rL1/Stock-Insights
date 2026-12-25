"""Endpoints del motor de señales cuantitativas.

Coste de API: la señal reutiliza fundamentales y precios ya cacheados (24 h y
15 min). El backtest descarga estados financieros de EDGAR — gratis — y el
histórico de precios que el gráfico ya trajo. El LLM solo entra bajo petición
explícita.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import calendario, datos_de_backtest, descarga_masiva, desdoblamientos
from app import punto_en_el_tiempo as pit
from app import snapshots
from app.analisis_empresa import DIAS_RESULTADOS
from app.analysis.decision import (
    BANDA_TENDENCIA_ENTRAR_PCT,
    BANDA_TENDENCIA_SALIR_PCT,
    CALENDARIO_CAIDO,
    decide,
)
from app.analysis.backtest import (
    VERSION_CALIBRACION,
    dias_del_horizonte,
    metrics_from_period,
    monthly_rebalance_dates,
    run_walk_forward,
)
from app.analysis import experiments
from app.analysis.rule_backtest import (
    estado_de_las_reglas,
    leer_guardado,
    rebalance_dates_mensuales,
    run_rule_backtest,
)
from app.analysis.shortlist import construir_lista_corta
from app.analysis.sizing import RECORTE_SIN_HUECO_DE_RIESGO, aviso_cartera_parcial, dimensionar
from app.analysis.factors import (
    DEFAULT_WEIGHTS,
    build_raw_factors,
    composite_score,
    family_scores,
    puntuar_sector,
    zscores,
)
from app.analysis.signal import (
    FAVORABLE_MIN,
    LABEL_THRESHOLDS,
    UNFAVORABLE_MAX,
    build_signal,
    calibrate,
    calibrate_walk_forward,
    rank_universe,
)
from app.analysis.markets import (
    DEFAULT_MARKET,
    MIN_SECTOR_SIZE,
    list_markets,
    load_market,
    parametros_lista_diaria,
    sectores_de,
    universes_meta,
)
from app.analysis.universes import get_universe, list_universes
from app.cache.cache import MarketDataService
from app.cuentas_edgar import FALLOS_SEGUIDOS, CuentasDeEdgar
from app.cuota import ConTurno
from app.db.engine import get_session
from app.datos import Estado
from app.db.models import Instrument, LlmOutput, WatchlistItem
from app.deps import get_llm, get_service
from app.etiquetas import lista_en_texto
from app.formato import fmt_dinero, fmt_fecha, fmt_num, fmt_pct, plural
from app.registro import log
from app.llm.base import LLMProvider, LLMUnavailableError
from app.llm.signal_llm import explain_signal, extract_events, sentiment_from_events
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError, trabajo_de_fondo
from app.providers.router import fallo_de_las_fuentes as _fallo_de_las_fuentes
from app.simbolos import Simbolo, SimboloRuta

router = APIRouter(prefix="/api/signals", tags=["signals"])
logger = logging.getLogger(__name__)

MAX_UNIVERSE = 15  # tope de coste: cada símbolo cuesta llamadas de fundamentales

# Fundamentales nuevos por petición de /today: cada empresa que necesita
# descargar algo (el companyfacts de EDGAR o, si EDGAR no la tiene, los de
# Finnhub) cuenta UNA vez; lo cacheado es gratis. Con Finnhub a 60/min, 120 deja
# margen para que el resto de la app siga funcionando mientras se completa el
# S&P 500 a lo largo de varias pasadas; y 120 companyfacts de varios MB (de 0,3
# a 1 s cada uno) son una pasada de uno o dos minutos, por debajo de los 300/min
# que la app se permite contra la SEC. La primera pasada de todas la pide más
# corta el frontend (`useListaDiaria`, `PRIMERA_PASADA`).
DEFAULT_FETCH_BUDGET = 120

# Campos que la UI necesita sí o sí en la respuesta de /today. Sirven para
# descartar respuestas cacheadas por versiones anteriores con otra forma.
_PAYLOAD_KEYS = frozenset(
    {
        "signals",
        "shortlist",
        "counts",
        "thresholds",
        "sectors",
        "scored",
        "requested",
        "complete",
    }
)


class SignalRequest(BaseModel):
    symbols: list[Simbolo] = Field(min_length=3, max_length=MAX_UNIVERSE)
    use_news: bool = Field(
        False, description="Incluir el factor de sentimiento (gasta API de Claude)"
    )


class ScanRequest(BaseModel):
    universe: str = Field(
        "megacaps", description="Clave de universo curado, o 'watchlist'"
    )
    top_n: int = Field(10, ge=3, le=25, description="Cuántas finalistas devolver")


class BacktestRequest(BaseModel):
    symbols: list[Simbolo] = Field(min_length=3, max_length=MAX_UNIVERSE)
    horizon_months: int = Field(12, ge=6, le=12)
    years: int = Field(6, ge=2, le=12)


class RuleBacktestRequest(BaseModel):
    symbols: list[Simbolo] = Field(min_length=3, max_length=MAX_UNIVERSE)
    years: int = Field(6, ge=2, le=12)
    # Quien invierte desde Canadá paga conversión de divisa en cada operación,
    # y suele pesar más que cualquier ventaja del modelo. Por defecto se cobra.
    con_divisa: bool = True
    # El mercado cuyos sectores puntúan, como en su lista del día (M10).
    mercado: str = DEFAULT_MARKET


def _validate(symbols: list[str]) -> list[str]:
    out: list[str] = []
    for symbol in symbols:  # ya validados y en mayúsculas (tipo `Simbolo`)
        if symbol not in out:
            out.append(symbol)
    if len(out) < 3:
        raise HTTPException(
            status_code=422,
            detail=(
                "Se necesitan al menos 3 empresas distintas: los factores se "
                "puntúan contra el universo, no contra umbrales absolutos."
            ),
        )
    return out


# Una empresa que NINGUNA fuente tiene (EDGAR contestó que no la tiene, o que sus
# estados no dan ningún múltiplo, y Finnhub que no la tiene) se recuerda en la
# caché lo mismo que vive lo que sí se descarga (`CACHE_TTL_SECONDS`, 24 h), como
# `cache.RECORDAR_FALLO` con las cotizaciones. Sin recordarlo, como no se guarda
# nada suyo, gastaba una unidad del presupuesto —y una llamada a Finnhub, y a
# veces un companyfacts entero— en CADA pasada: con cinco así en el S&P 500, las
# pasadas automáticas (40 + 4 × 120) se quedaban a 2 de cubrirlo (revisión 14).
# Un fallo de las fuentes (caídas, sin cuota, sin clave) no es una respuesta y
# no se recuerda: se reintenta en la pasada siguiente.
SIN_FUNDAMENTALES = "sin_fundamentales"
SIN_EN_NINGUNA_FUENTE = "sin fundamentales en ninguna fuente"
# Puntuadas cuyo sector se descarta entero. Se leen detrás de un recuento.
SECTOR_SIN_COMPARABLES = (
    f"en un sector con menos de {MIN_SECTOR_SIZE} empresas puntuadas en este mercado: "
    "no hay con quién comparar"
)
SECTOR_A_MEDIAS = (
    f"en un sector con menos de {MIN_SECTOR_SIZE} empresas puntuadas porque falló una fuente: se vuelve a "
    "intentar en la pasada siguiente"
)


def _safe_get(service: MarketDataService, data_type: str, **kwargs):
    try:
        return service.get(data_type, **kwargs)
    except (DataNotFoundError, AllProvidersFailedError):
        return None


def _por_que_sin_fundamentales(exc: Exception) -> str:
    """Lo que dijo el router, sin adivinar. Antes todo era «sin fundamentales o
    cuota agotada», y el 502 lo presentaba como el motivo real (revisión F1).
    Se lee detrás de un recuento: «12 sin cuota en las fuentes de fundamentales»."""
    if isinstance(exc, DataNotFoundError):
        return SIN_EN_NINGUNA_FUENTE
    motivos = [m for m in getattr(exc, "reasons", {}).values() if not m.startswith(("no configurado", "no soporta"))]
    if not motivos:
        return "sin ninguna fuente de fundamentales configurada"
    if all(m.startswith("límite de llamadas") for m in motivos):
        return "sin cuota en las fuentes de fundamentales"
    return "con las fuentes de fundamentales fallando"


def _sin_datos_por_un_fallo(n: int) -> str:
    """«22 sin datos por un fallo de las fuentes»: lo dicen la nota y `sin_congelar`."""
    return f"{fmt_num(n, 0)} sin datos por un fallo de las fuentes"


def _lista_corta_dimensionada(
    ranked: list[dict], posiciones: dict[str, dict] | None = None,
    efectivo_usd: float | None = None,
    efectivo_detalle: list[dict] | None = None,
    efectivo_motivo: str | None = None,
) -> dict:
    """La lista corta, con el tamaño decidido sobre el conjunto.

    `efectivo_usd`: el efectivo anotado, ya en dólares, o None si no se conoce;
    `efectivo_detalle`: de qué anotaciones sale (moneda, importe, fecha). Con él,
    los pesos de lo que ya tienes son sobre el capital total, como en el coste
    de oportunidad; sin él, sobre lo invertido. La respuesta dice qué base se
    usó y con qué efectivo, y la instantánea lo congela.

    El peso que trae cada decisión es BRUTO: lo que su stop permitiría mirando
    esa empresa sola. Aquí se aplica lo que solo se puede saber viendo la
    cartera entera — topes por posición, por sector y por correlación, más el
    objetivo de volatilidad. Sin este paso, cinco ideas «del 12 %» suman 60 %
    en cinco apuestas que probablemente caen juntas.

    Y «la cartera entera» incluye lo que ya tienes abierto, no solo las ideas
    nuevas. Se le pasan las dos cosas al dimensionador: las series de retornos
    (sin las cuales el límite por correlación no se ejecutaba) y las posiciones
    en libro (sin las cuales los topes por sector solo contaban la mitad).
    """
    corta = construir_lista_corta(ranked)
    candidatas = [
        {
            "symbol": s["symbol"],
            "sector": (s.get("context") or {}).get("sector_name"),
            "peso_bruto_pct": ((s.get("decision") or {}).get("levels") or {}).get(
                "peso_bruto_pct"
            ),
            "vol_anual_pct": _vol_anual(s),
        }
        for s in corta["ideas"]
    ]
    candidatas = [c for c in candidatas if c["peso_bruto_pct"]]
    cartera, aviso_cartera, base = _cartera_actual(ranked, posiciones or {}, efectivo_usd, con_tamano=bool(candidatas))
    from app.oportunidad import SIN_ANOTAR

    sin_cambio = None
    if base == "invertido" and efectivo_usd is None and efectivo_motivo and efectivo_motivo != SIN_ANOTAR:
        # Anotado pero sin tipo de cambio: la nota decía «no hay efectivo anotado…
        # Puedes anotarlo en Cartera» y se perdía el motivo (revisión 3).
        # Sin su punto final: va entre paréntesis dentro de una frase (revisión 11).
        base, sin_cambio = "invertido_sin_cambio", f"({efectivo_motivo.rstrip('.')})"
    interesan = {c["symbol"] for c in candidatas} | {p["symbol"] for p in cartera}

    corta["sizing"] = dimensionar(
        candidatas,
        retornos=_retornos_desde_spark(ranked, interesan),
        cartera=cartera,
        base_cartera=base,
        detalle_base=_detalle_efectivo(efectivo_detalle) if base == "capital" else sin_cambio,
        parcial=aviso_cartera is not None,
        # Sin ninguna posición la nota no habla de «tus posiciones abiertas»
        # (revisión 12, visual).
        sin_posiciones=not posiciones,
    )
    corta["sizing"]["base_cartera"] = base
    corta["sizing"]["efectivo"] = (
        {"usd": efectivo_usd, "detalle": efectivo_detalle or []} if efectivo_usd is not None else None
    )
    if aviso_cartera:
        corta["sizing"]["aviso_cartera"] = aviso_cartera
    for idea in corta["ideas"]:
        idea["peso_final_pct"] = corta["sizing"]["pesos"].get(idea["symbol"])
    # Ninguna idea nueva cabe, esté o no en la lista corta: la cartera que ya
    # tienes supera SOLA el objetivo de volatilidad, y eso no depende de qué
    # candidatas se dimensionen (el dimensionador lo dice con este recorte). Las
    # que califican fuera de la lista corta no pasan por el dimensionador, y la
    # tabla las pintaba «Comprar» en verde —118 filas— bajo una cabecera que
    # decía «ninguna cabe hoy en tu cartera» (revisión 14, H12). Va fuera de
    # `sizing` a propósito: es una lectura de su resultado, no un límite más.
    # Solo se afirma con la cartera medida sobre el capital: sin efectivo anotado
    # (`invertido`) o sin sumarlo (`invertido_parcial`, una posición sin valorar)
    # el libro es el 100 %, y «Sin sitio… tendrías que vender algo antes» de TODAS
    # salía de ese supuesto (con 99.000 USD anotados, el mismo libro dejaba un
    # 9 % a cada una), mientras el coste de oportunidad lo llama INDETERMINADO
    # (revisión 15, costuras H5). Entonces None: no se sabe.
    sin_hueco = any(r.startswith(RECORTE_SIN_HUECO_DE_RIESGO) for r in corta["sizing"].get("recortes") or [])
    corta["sin_hueco_de_riesgo"] = sin_hueco if base == "capital" or not sin_hueco else None
    return corta


def _vol_anual(signal: dict) -> float | None:
    """Volatilidad anualizada desde la diaria que ya trae el precio."""
    diaria = (signal.get("price") or {}).get("daily_vol_pct")
    return round(diaria * (252 ** 0.5), 2) if diaria else None


# `correlacion()` exige 20 retornos, o sea 21 puntos de precio.
SPARK_MIN_PUNTOS = 21
# Dos series solo se cruzan si sus historiales tienen longitudes parecidas.
TOLERANCIA_HISTORIAL = 0.05


def _retornos_desde_spark(
    signals: list[dict], simbolos: set[str]
) -> dict[str, list[float]]:
    """Retornos aproximados desde la miniatura de precio que ya viaja en la señal.

    El límite por correlación estaba escrito y nunca se ejecutaba: `dimensionar`
    aceptaba `retornos` y se llamaba sin ellos, así que la matriz salía vacía,
    `clusters` salía siempre `[]` y dos posiciones con correlación 0,9 pasaban el
    filtro como si fueran apuestas independientes. Esto lo alimenta con datos que
    ya están en la respuesta, sin una sola llamada más a ninguna API.

    La contrapartida hay que decirla: `spark` son 32 puntos muestreados
    uniformemente sobre el año de historial, o sea retornos de ~11 sesiones, no
    diarios. La correlación que sale de ahí es GRUESA — 31 observaciones, justo
    por encima del mínimo de la función — y sirve para detectar «esto se mueve
    claramente junto», no para dar un número fino. Se prefiere una estimación
    tosca a ninguna: sin ella el límite sencillamente no existe.

    Solo se cruzan símbolos con historiales de longitud parecida. Los puntos se
    muestrean sobre la serie de cada uno, así que si una empresa tiene 250
    sesiones y otra 100, sus 32 puntos cubren periodos distintos y correlacionar
    los dos no mide nada — daría un número con la misma pinta que uno bueno.
    """
    crudos: dict[str, tuple[int, list[float]]] = {}
    for signal in signals:
        if signal["symbol"] not in simbolos:
            continue
        precio = signal.get("price") or {}
        spark = precio.get("spark") or []
        if len(spark) < SPARK_MIN_PUNTOS:
            continue
        crudos[signal["symbol"]] = (precio.get("points") or len(spark), spark)

    if len(crudos) < 2:
        return {}

    longitudes = sorted(p for p, _ in crudos.values())
    mediana = longitudes[len(longitudes) // 2]

    salida: dict[str, list[float]] = {}
    for symbol, (puntos, spark) in crudos.items():
        if mediana and abs(puntos - mediana) / mediana > TOLERANCIA_HISTORIAL:
            continue
        retornos = [
            spark[i] / spark[i - 1] - 1
            for i in range(1, len(spark))
            if spark[i - 1]
        ]
        if len(retornos) >= 20:
            salida[symbol] = retornos
    return salida


def _detalle_efectivo(detalle: list[dict] | None) -> str | None:
    """«(efectivo anotado: 10.000 USD, del 3 oct 2026)» para la nota del tamaño.

    El efectivo afloja los topes; uno anotado hace un año los afloja igual. Sin
    decidir aquí si eso es demasiado viejo (sería un umbral nuevo), al menos se
    ve la cifra y su fecha (revisión de M3).
    """
    if not detalle:
        return None
    # Un tipo de cambio viejo se dice con su fecha (auditoría del 19 oct): la
    # cifra en dólares depende de él tanto como del importe.
    partes = [
        f"{fmt_dinero(d.get('importe'), d.get('moneda'))}, del {fmt_fecha(d.get('as_of'))}"
        + (f", al tipo de cambio del {fmt_fecha(d.get('tipo_fecha'))}" if d.get("tipo_fresco") is False else "")
        for d in detalle
    ]
    return f"(efectivo anotado: {'; '.join(partes)})"


def _cartera_actual(
    ranked: list[dict], posiciones: dict[str, dict], efectivo_usd: float | None = None, *, con_tamano: bool = True
) -> tuple[list[dict], str | None, str]:
    """Las posiciones abiertas, con peso y sector, para que los topes las cuenten.

    Con efectivo anotado (`efectivo_usd`, en dólares), el peso es sobre el
    capital total: posiciones valoradas más efectivo, la misma convención que el
    coste de oportunidad. Sin él, sobre el valor de las posiciones abiertas: el
    error va hacia el lado prudente (sobreestima la concentración, los topes
    aprietan antes), y la nota del tamaño lo dice. Antes se decía «la app no
    registra efectivo» incluso después de la migración 0008, y Hoy y el coste de
    oportunidad daban dos tamaños a la misma idea.

    Las posiciones que este barrido no puede valorar —de otro mercado, o sin
    precio— quedan fuera y se avisa: un tope calculado sobre media cartera es
    peor que ninguno si no sabes que le falta la otra mitad.
    """
    if not posiciones:
        return [], None, "capital" if efectivo_usd is not None else "invertido"

    por_simbolo = {s["symbol"]: s for s in ranked}
    valoradas: list[dict] = []
    sin_valorar: list[str] = []
    for symbol, datos in posiciones.items():
        signal = por_simbolo.get(symbol)
        precio = ((signal or {}).get("price") or {}).get("last")
        cantidad = datos.get("quantity")
        if not signal or not precio or not cantidad:
            sin_valorar.append(symbol)
            continue
        valoradas.append(
            {
                "symbol": symbol,
                "sector": (signal.get("context") or {}).get("sector_name"),
                "valor": precio * cantidad,
                "vol_anual_pct": _vol_anual(signal),
            }
        )

    total = sum(p["valor"] for p in valoradas)
    # El efectivo solo se suma si toda la cartera está valorada. Con posiciones
    # fuera del barrido (otro mercado, sin precio), sumar TODO el efectivo a
    # MEDIA cartera inventa una liquidez que no existe y afloja los topes: el
    # lado no prudente (revisión de M3). Entonces se mide sobre lo valorado, que
    # sobreestima la concentración, y la nota lo dice.
    if efectivo_usd is None:
        base = "invertido"
    elif sin_valorar:
        base = "invertido_parcial"
    else:
        base = "capital"
    capital = total + efectivo_usd if base == "capital" and efectivo_usd is not None else total
    aviso = None
    if sin_valorar:
        # La misma frase que la ficha: aquí decía «Tu concentración real es mayor»
        # al lado de la nota «el tamaño puede quedarse corto o pasarse», y sin
        # ninguna valorada no hay nada que pese de más (revisión 8).
        muestra = ", ".join(sorted(sin_valorar)[:5])
        aviso = aviso_cartera_parcial(
            len(sin_valorar), f"{muestra}: fuera de este barrido o sin precio", hay_valoradas=bool(total),
            con_tamano=con_tamano,
        )
    if not total:
        return [], aviso, base

    return [
        {
            "symbol": p["symbol"],
            "sector": p["sector"],
            "peso_pct": round(p["valor"] / capital * 100, 2),
            "vol_anual_pct": p["vol_anual_pct"],
        }
        for p in valoradas
    ], aviso, base


def _efectivo_para_hoy(session: Session, service: MarketDataService) -> dict:
    """El efectivo anotado, en dólares y con su detalle, o `usd: None`.

    Se lee siempre, también sin posiciones: si no, la nota decía «no hay efectivo
    anotado» a quien lo tiene todo en efectivo (revisión de M3). Una moneda sin
    tipo de cambio deja el total desconocido (no se supone 1:1). Y nada de esto
    puede costar la lista: un fallo inesperado al leerlo se registra y Hoy mide
    sobre lo invertido, diciéndolo.
    """
    from app.oportunidad import efectivo_con_cambio

    try:
        return efectivo_con_cambio(session, service, datetime.now(timezone.utc))
    except Exception:  # noqa: BLE001 — sin efectivo, Hoy sigue y lo dice
        log("riesgo").exception("Hoy: no se pudo leer el efectivo anotado")
        return {"usd": None, "estado": "desconocido", "motivo": "no se pudo leer el efectivo anotado"}


def _frase_validacion(reglas: dict | None) -> str:
    """Lo que el pie de Hoy dice de las reglas, con el mismo veredicto que cada
    fila (`decision._confianza`). Antes decía siempre «aún no están validadas…
    ejecuta el backtest» aunque las filas dijeran «calibrada» o «refutada»
    (revisión de M2). La redacción vive en `rule_backtest.estado_de_las_reglas`,
    la misma del panel de Señales y de la ficha: también dice por qué un
    backtest guardado con la regla anterior ya no calibra (decisión de Victor,
    30 nov)."""
    return estado_de_las_reglas(reglas)["frase"]


def _stored_rule_backtest(
    session: Session, hasta: datetime | None = None, clase: str = "accion"
) -> dict | None:
    """Último backtest de reglas VÁLIDO de esa clase de activo. Convierte
    «razonable» en «probada» (o en «refutada»).

    Solo cuentan los que declaran su partición desarrollo/holdout. Los guardados
    antes del RC1 se calcularon sobre todas las fechas —holdout incluido— sin
    registrarlo, así que no pueden seguir validando decisiones: hasta que se
    ejecute un backtest nuevo, las reglas vuelven a figurar como no validadas.

    Dos cosas más (revisión de M2): solo vale uno de la misma clase —un backtest
    de cripto, solo momentum y stops de cripto, decidía si las reglas de
    acciones estaban «calibradas»—, y entre ellos manda el último FIABLE: uno
    corto lanzado después desde la interfaz (8 operaciones, «no sirve para
    concluir nada») tapaba una refutación con 120 y quitaba el aviso rojo. Sin
    ninguno fiable, el último (que deja las reglas sin calibrar).

    Y solo calibra uno que midió las reglas de ahora (`rule_backtest.vigencia`):
    los medidos con el z-score global (M10), con «precio > media» o con la
    volatilidad anterior seguían dando «calibrada» (decisión de Victor, 30 nov).
    Se juzgan al leerlos, sin tocar las filas: uno medido con otro método no
    cuenta ni como fiable ni como corto, y solo si no queda ninguno vigente se
    devuelve el último de ellos, sin sus cifras y con su motivo
    (`rule_backtest.leer_guardado`), para que la pantalla diga por qué está «sin
    calibrar» y cómo volver a ejecutarlo.
    """
    import json

    consulta = (
        select(LlmOutput)
        .where(LlmOutput.kind == "rule_backtest")
        .order_by(LlmOutput.created_at.desc())
    )
    ultimo_no_fiable = None
    ultimo_de_otro_metodo = None
    for record in session.execute(consulta).scalars():
        # Un análisis a una fecha pasada no puede apoyarse en un backtest
        # ejecutado después: su «calibrada» o «refutada» aún no se sabía.
        if hasta is not None and pit.disponible_en(record.created_at, hasta) is False:
            continue
        try:
            contenido = json.loads(record.content_md)
        except json.JSONDecodeError:
            continue
        if not isinstance(contenido, dict) or not contenido.get("particion"):
            continue
        if contenido.get("clase", "accion") != clase:
            continue
        leido = leer_guardado(contenido, record.created_at)
        if not leido["vigente"]:
            ultimo_de_otro_metodo = ultimo_de_otro_metodo or leido
            continue
        if leido.get("fiable"):
            return leido
        ultimo_no_fiable = ultimo_no_fiable or leido
    return ultimo_no_fiable or ultimo_de_otro_metodo


@router.get("/rule-backtest/estado")
def estado_del_backtest_de_reglas(
    clase: Literal["accion", "cripto"] = Query("accion", description="Clase de activo de las reglas"),
    session: Session = Depends(get_session),
):
    """¿Están calibradas las reglas, refutadas o sin calibrar, y por qué?

    Lo que lee el panel de Señales: el último backtest guardado que vale
    (`_stored_rule_backtest`), con el motivo cuando no calibra —también el de
    uno medido con la regla anterior— y cómo volver a ejecutarlo."""
    return estado_de_las_reglas(_stored_rule_backtest(session, clase=clase), clase)


def _proximos_resultados(service: MarketDataService) -> calendario.Calendario:
    """Quién presenta resultados en los próximos días y, si no se sabe, por qué."""
    return calendario.consultar(service, date.today(), DIAS_RESULTADOS)


def _decision_segura(
    signal: dict,
    position: dict | None,
    reglas: dict | None = None,
    clase: str = "accion",
    resultados: calendario.Calendario = calendario.Calendario(falta=calendario.NO_CONSULTADO),
) -> dict:
    """`decide()` acotado a su propia fila.

    `resultados`: los de `_proximos_resultados`.

    Una empresa con datos raros —un precio imposible, una posición con coste
    cero— no puede tumbar la lista entera de 500. Si su decisión falla, esa
    fila queda como "sin datos" diciendo por qué, y las demás siguen.
    """
    try:
        return decide(
            signal,
            signal.get("price"),
            position,
            favorable_min=FAVORABLE_MIN,
            desfavorable_max=UNFAVORABLE_MAX,
            reglas=reglas,
            clase=clase,
            resultados_en=resultados.fecha(signal.get("symbol")),
            sin_calendario=resultados.falta,
        )
    except Exception as exc:  # noqa: BLE001 — se reporta, no se traga
        logger.exception("decide() falló para %s", signal.get("symbol"))
        return {
            "action": "sin_datos",
            "label": "Sin datos",
            "reasons": [
                "No se pudo decidir con los datos de esta empresa: "
                f"{type(exc).__name__}."
            ],
            "levels": None,
            "triggers": [],
            "confidence": "ninguna",
            "owned": position is not None,
        }


class FetchBudget:
    """Tope de descargas NUEVAS de fundamentales en una sola petición.

    Existe porque el limitador de cuota descarta, no espera: lanzar 500
    llamadas contra un tier de 60/min puntuaría las primeras 60 y perdería el
    resto. Con presupuesto, cada petición avanza un trozo, lo cachea 24 h y la
    siguiente sigue por donde iba — la cobertura se acumula en vez de fallar.
    Lo ya cacheado no consume presupuesto: es gratis.
    """

    def __init__(self, limit: int):
        self.remaining = limit
        self.spent = 0

    def spend(self) -> bool:
        if self.remaining <= 0:
            return False
        self.remaining -= 1
        self.spent += 1
        return True


def _metrics_desde_edgar(
    edgar: CuentasDeEdgar, symbol: str, precio: float | None, splits: list[dict] | None = None
) -> tuple[dict | None, str | None, bool, AllProvidersFailedError | None]:
    """Métricas de valoración desde EDGAR en vez de Finnhub.

    Es la palanca de coste más grande de toda la app. `fundamentals` iba a
    Finnhub, que da **60 llamadas por minuto**: puntuar 502 empresas gastaba la
    cuota entera en los primeros 60 símbolos, dejaba el resto sin puntuar y
    encima secaba la cuota que necesitan noticias, calendario y cotizaciones.

    EDGAR da los mismos números —los que la propia empresa presentó a la SEC—
    gratis y con un límite cinco veces mayor. Necesita un precio para los
    múltiplos, y ese precio ya lo trajo la descarga masiva de momentum sin coste
    adicional.

    Se usa el último ejercicio **publicado**, así que es anual y no TTM: más
    rugoso que un dato de proveedor, y a cambio gratis, auditable y trazable
    hasta el filing. Para un z-score transversal —donde todas las empresas se
    miden con la misma vara— esa rugosidad no cambia el orden.

    `splits`: sus desdoblamientos del último año, de la misma descarga que el
    precio. El precio viene ajustado por ellos y las cuentas van como se
    presentaron: Booking (25×1 en abril de 2026, tras su 10-K) salía con un PER de
    0,9 y un FCF del 188 % de su capitalización, pasaba del puesto 34 al 4 de su
    sector y, al mover los z-scores, quitaba el «Comprar» a otras dos (24 dic).

    El tercer valor dice si EDGAR CONTESTÓ que no hay nada utilizable (no la
    tiene, o sus estados no dan ningún múltiplo): solo entonces, si Finnhub
    tampoco la tiene, se recuerda que ninguna fuente la tiene
    (`SIN_FUNDAMENTALES`). EDGAR caído, o sin precio con que calcular, no es una
    respuesta.

    El cuarto, el fallo de EDGAR si lo hubo (`_fallo_de_las_fuentes`): con él,
    que Finnhub no la tenga no dice que no exista —quizá EDGAR sí—, y la empresa
    cuenta como fallida, no como «sin fundamentales en ninguna fuente»
    (revisión 15, H1).
    """
    if not precio:
        return None, None, False, None
    try:
        financials = edgar.pedir(symbol)
    except DataNotFoundError:
        return None, None, True, None
    except AllProvidersFailedError as exc:
        return None, None, False, exc if _fallo_de_las_fuentes(exc) else None
    if not financials or not financials.get("periods"):
        return None, None, True, None
    periodo = desdoblamientos.para_comparar(desdoblamientos.ajustar_cuentas(financials, splits))[-1]
    metrics = metrics_from_period(periodo, precio, periodo.get("shares_outstanding"))
    if not any(v is not None for v in metrics.values()):
        return None, None, True, None
    return metrics, financials.get("source", "edgar"), False, None


def _motivos_sin_puntuar(no_disponibles: list[dict], pendientes: list[str]) -> str:
    """Por qué no se puntuó, contado: «3 sin histórico suficiente, 2 pendientes
    de descargar». Antes el mensaje adivinaba («Revisa que FINNHUB_API_KEY esté
    en .env») aunque la puntuación sale de EDGAR y la clave solo es el respaldo."""
    cuenta = Counter(d.get("reason") or "motivo desconocido" for d in no_disponibles)
    partes = [f"{n} {motivo}" for motivo, n in cuenta.most_common()]
    if pendientes:
        partes.append(f"{len(pendientes)} {plural(len(pendientes), 'pendiente', 'pendientes')} de descargar "
                      "(repite con «Actualizar» y sigue por donde iba)")
    return "; ".join(partes) or "ninguna dio datos utilizables"


def _score_symbols(
    service: MarketDataService,
    session: Session,
    symbols: list[str],
    budget: FetchBudget | None = None,
    solo_momentum: bool = False,
    edgar: CuentasDeEdgar | None = None,
) -> dict:
    """Puntúa un conjunto de símbolos unos contra otros.

    Los z-scores son **relativos al conjunto que se le pasa**: puntuar los
    mismos símbolos dentro de su sector o dentro de una mezcla de sectores da
    resultados distintos, y el sectorial es el limpio (comparar el P/E de un
    banco con el de una tecnológica castiga a la segunda sin motivo).

    Nunca lanza por falta de datos: devuelve lo que pudo puntuar y la lista de
    los que quedaron fuera, para que quien llama decida si es suficiente.

    `edgar`: el mismo para todos los sectores de una pasada, que así dejan de
    preguntarle si está caída.
    """
    edgar = edgar or CuentasDeEdgar(service)
    # 1) Momentum de todo el conjunto en una sola descarga (gratis). La misma trae
    # un año de cierres: de ahí salen precio, variación, minigráfico y los
    # desdoblamientos sin ninguna llamada extra.
    bloque = descarga_masiva.leer(service, symbols)
    momentum_map, momentum_source, price_map = bloque["momentum"], bloque["source"], bloque["precios"]

    # 2) Fundamentales por empresa (caché 24 h).
    raw_by_symbol: dict[str, dict] = {}
    context: dict[str, dict] = {}
    unavailable = []
    pending: list[str] = []
    # Las que quedaron sin puntuar por un FALLO de las fuentes (también están en
    # `unavailable`, con su motivo): no se recuerdan y se reintentan, y mientras
    # quede alguna la lista no cubre el mercado (`_today`, revisión 15, H1).
    fallidas: list[str] = []
    for symbol in symbols:
        # Sin precio por un fallo de la descarga no se pregunta a nadie más: a EDGAR
        # no se le puede pedir un múltiplo sin precio y con las cuentas de Finnhub
        # salía puntuada y «Sin datos». Se reintenta, como las que EDGAR no pudo dar.
        if symbol in bloque["fallidas"]:
            unavailable.append({"symbol": symbol, "reason": descarga_masiva.SIN_PRECIO_POR_UN_FALLO})
            fallidas.append(symbol)
            continue
        # Comprada o excluida: su último cierre no es un precio de hoy, y puntuarla
        # movería la nota de las que sí cotizan.
        if symbol in bloque["sin_cotizar"]:
            unavailable.append({"symbol": symbol,
                                "reason": descarga_masiva.motivo_sin_cotizar(bloque["sin_cotizar"][symbol])})
            continue
        # Cripto no tiene estados financieros que descargar: ni valor ni
        # calidad existen ahí. Se puntúa con lo único medible —momentum— y la
        # app lo declara, en vez de fingir un compuesto de cuatro factores del
        # que tres estarían vacíos.
        if solo_momentum:
            if momentum_map.get(symbol) is None:
                unavailable.append({"symbol": symbol, "reason": "sin histórico suficiente"})
                continue
            raw_by_symbol[symbol] = build_raw_factors(
                {}, momentum_map.get(symbol), None
            )
            context[symbol] = {"source": momentum_source or "yfinance"}
            continue

        # EDGAR primero: gratis y con cinco veces más cuota que Finnhub. Solo
        # si la empresa no está en la SEC se recurre al proveedor de pago, y
        # entonces sí consume presupuesto.
        precio = (price_map.get(symbol) or {}).get("last")
        if service.cache.get(SIN_FUNDAMENTALES, {"symbol": symbol}) is not None:
            unavailable.append({"symbol": symbol, "reason": SIN_EN_NINGUNA_FUENTE})
            continue
        # El presupuesto cuenta también el companyfacts de EDGAR: antes solo
        # acotaba el respaldo de Finnhub, y la primera pasada descargaba los ~500
        # de EDGAR de una vez, sin tope; un presupuesto menor no la acortaba en
        # nada. Una empresa cuesta UNA unidad aunque EDGAR no la tenga y se pida
        # a Finnhub, y nada si ya hay algo suyo en la caché.
        #
        # Cada caché por su lado: con solo los fundamentales de Finnhub guardados,
        # la empresa salía gratis pero se volvía a pedir su companyfacts («EDGAR
        # no la tiene» era la suposición, y basta un 503 de EDGAR para que Finnhub
        # la tenga guardada): una descarga que nadie contaba, y con 40 de
        # presupuesto se bajaban 80 (revisión 14). Ahora, con lo de Finnhub
        # guardado y sin lo de EDGAR, se puntúa con lo de Finnhub sin volver a
        # EDGAR hasta que caduque (24 h, lo mismo que vive lo de EDGAR).
        # Con EDGAR caída, la copia de ayer también cuenta como guardada
        # (`CuentasDeEdgar`): si no, cada pasada gastaba el presupuesto en las
        # mismas y la lista no avanzaba.
        edgar_guardado = edgar.gratis(symbol)
        fundamentals = service.cache.get("fundamentals", {"symbol": symbol})
        pagada = False
        if budget is not None and precio and not edgar_guardado and fundamentals is None:
            if not budget.spend():
                pending.append(symbol)
                continue
            pagada = True
        edgar_sin_nada, edgar_fallo = False, None
        if edgar_guardado or fundamentals is None:
            metrics_edgar, fuente_edgar, edgar_sin_nada, edgar_fallo = _metrics_desde_edgar(
                edgar, symbol, precio, bloque["splits"].get(symbol))
            if metrics_edgar is not None:
                raw_by_symbol[symbol] = build_raw_factors(
                    metrics_edgar, momentum_map.get(symbol), None
                )
                context[symbol] = {"source": fuente_edgar or "edgar",
                                   # Queda también en la instantánea del día.
                                   **({"cuentas_viejas": True} if symbol in edgar.viejas else {})}
                continue

        if fundamentals is None:
            # Lo cacheado es gratis; solo lo nuevo consume presupuesto.
            if budget is not None and not pagada and not budget.spend():
                pending.append(symbol)
                continue
            try:
                fundamentals = service.get("fundamentals", symbol=symbol)
            except (DataNotFoundError, AllProvidersFailedError) as exc:
                if isinstance(exc, DataNotFoundError) and edgar_sin_nada:
                    service.cache.set(SIN_FUNDAMENTALES, {"symbol": symbol}, {
                        "symbol": symbol, "motivo": SIN_EN_NINGUNA_FUENTE, "finnhub": str(exc)[:200],
                    })
                # El fallo de esta fuente o, si esta contestó que no la tiene, el
                # de EDGAR: con EDGAR dando 503, «Finnhub no la tiene» se leía
                # «sin fundamentales en ninguna fuente» y la lista se daba por
                # completa sin ella (revisión 15, H1).
                fallo = exc if _fallo_de_las_fuentes(exc) else edgar_fallo
                unavailable.append({"symbol": symbol, "reason": _por_que_sin_fundamentales(fallo or exc)})
                if fallo is not None:
                    fallidas.append(symbol)
                continue
        raw_by_symbol[symbol] = build_raw_factors(
            dict(fundamentals["metrics"]), momentum_map.get(symbol), None
        )
        context[symbol] = {"source": fundamentals["source"],
                           # Las de Finnhub o Yahoo, que son las de las canadienses, igual.
                           **({"cuentas_viejas": True} if fundamentals.get("estado") == Estado.VIEJO.value else {})}

    # Bitcoin salía con «un 60 % superaron a la mediana… sobre 120 observaciones» de
    # acciones puntuadas en valor, calidad y momentum; aquí solo hay momentum. Para
    # las reglas ya se separaba por clase (M2); para la probabilidad, no.
    calibration = None if solo_momentum else _stored_calibration(session)
    if not raw_by_symbol:
        return {
            "ranked": [],
            "raw": {},
            "unavailable": unavailable,
            "momentum": momentum_map,
            "momentum_source": momentum_source,
            "calibration": calibration,
            "scored": 0,
            "utilizable": False,
            "pending": pending,
            "fallidas": fallidas,
        }

    # 3) z-scores sobre el conjunto puntuado, y ranking. La misma función que
    # puntúa cada sector en cada fecha del backtest de reglas (M10).
    puntuacion = puntuar_sector(raw_by_symbol, DEFAULT_WEIGHTS)

    signals = []
    for symbol in raw_by_symbol:
        composite = puntuacion["compuestos"][symbol]
        signal = build_signal(symbol, composite, calibration, horizon="6-12 meses")
        signal["context"] = context.get(symbol, {})
        signal["events"] = []
        # Precio y serie con su procedencia: la app nunca enseña una cifra sin
        # decir de dónde sale y de cuándo es.
        signal["price"] = price_map.get(symbol)
        signals.append(signal)

    return {
        "ranked": rank_universe(signals),
        "raw": raw_by_symbol,
        "unavailable": unavailable,
        "momentum": momentum_map,
        "momentum_source": momentum_source,
        "calibration": calibration,
        "scored": len(raw_by_symbol),
        # Si el conjunto, como sector, llega al mínimo para puntuarse (`_today`).
        "utilizable": puntuacion["utilizable"],
        "pending": pending,
        "fallidas": fallidas,
    }


def _momentum_from_history(bars: list[dict]) -> float | None:
    """Momentum 12-1 sobre el histórico ya cacheado (barras diarias)."""
    if len(bars) < 200:
        return None
    closes = [b["close"] for b in bars]
    # ~252 sesiones al año, ~21 al mes: t−12m a t−1m.
    start_idx = max(len(closes) - 252, 0)
    end_idx = len(closes) - 21
    if end_idx <= start_idx or not closes[start_idx]:
        return None
    return closes[end_idx] / closes[start_idx] - 1


def _enrich_from_edgar(
    service: MarketDataService, symbol: str, metrics: dict
) -> dict:
    """Añade FCF yield y cobertura de intereses desde EDGAR.

    EDGAR es gratis y ya está cacheado 24 h, así que estos dos factores no
    cuestan cuota. Si la empresa no está en la SEC, simplemente no estarán y
    el compuesto se renormaliza sobre lo disponible.
    """
    financials = _safe_get(service, "financials", symbol=symbol)
    if not financials or not financials.get("periods"):
        return metrics

    from app.analysis.fundamentals import free_cash_flow

    latest = financials["periods"][-1]
    fcf = free_cash_flow(latest)
    market_cap = metrics.get("market_cap")
    if fcf is not None and market_cap:
        metrics["fcf_yield"] = fcf / market_cap

    ebit = latest.get("operating_income")
    interest = latest.get("interest_expense")
    if ebit is not None and interest:
        metrics["interest_coverage"] = ebit / interest
    return metrics


def _stored_calibration(session: Session) -> dict | None:
    """Última tabla de calibración guardada por un backtest, si mide el modelo de
    ahora. Es de ACCIONES: `/backtest` puntúa valor, calidad y momentum.

    Como con las reglas (`rule_backtest.vigencia`, decisión de Victor, 30 nov), una
    medida con otro método no calibra: las guardadas sin versión puntuaron el valor
    con cuentas de antes de los desdoblamientos y precios de después. No se borran;
    las señales dicen «sin calibrar» hasta que se vuelve a ejecutar."""
    import json

    consulta = (
        select(LlmOutput)
        .where(LlmOutput.kind == "backtest_calibration")
        .order_by(LlmOutput.created_at.desc())
    )
    for record in session.execute(consulta).scalars():
        try:
            guardada = json.loads(record.content_md)
        except json.JSONDecodeError:
            continue
        if isinstance(guardada, dict) and guardada.get("version_metodo") == VERSION_CALIBRACION:
            return guardada.get("tabla")
    return None


@router.post("/score")
def score_universe(
    request: SignalRequest = Body(...),
    service: MarketDataService = Depends(get_service),
    session: Session = Depends(get_session),
    llm: LLMProvider | None = Depends(get_llm),
):
    """Puntúa un universo y devuelve las señales ordenadas.

    Sin calibración previa (endpoint /backtest) las señales muestran solo la
    puntuación relativa: no se publica ninguna probabilidad.
    """
    symbols = _validate(request.symbols)

    raw_by_symbol: dict[str, dict] = {}
    context: dict[str, dict] = {}
    unavailable = []
    events_by_symbol: dict[str, list] = {}

    for symbol in symbols:
        fundamentals = _safe_get(service, "fundamentals", symbol=symbol)
        if fundamentals is None:
            unavailable.append({"symbol": symbol, "reason": "sin fundamentales"})
            continue
        metrics = _enrich_from_edgar(service, symbol, dict(fundamentals["metrics"]))

        history = _safe_get(
            service, "price_history", symbol=symbol, interval="1day", outputsize=252
        )
        momentum = _momentum_from_history(history["bars"]) if history else None

        sentiment = None
        if request.use_news and llm is not None:
            news = _safe_get(service, "news", symbol=symbol, days=30)
            if news and news.get("items"):
                events = extract_events(llm, news["items"][:10])
                events_by_symbol[symbol] = events
                sentiment = sentiment_from_events(events)

        raw_by_symbol[symbol] = build_raw_factors(metrics, momentum, sentiment)
        profile = _safe_get(service, "profile", symbol=symbol) or {}
        context[symbol] = {
            "name": profile.get("name"),
            "sector": profile.get("sector"),
            "source": fundamentals["source"],
        }

    if len(raw_by_symbol) < 3:
        raise HTTPException(
            status_code=422,
            detail="Menos de 3 empresas con datos: no hay corte transversal que puntuar.",
        )

    factor_names = {f for raw in raw_by_symbol.values() for f in raw}
    factor_z = {
        factor: zscores({s: raw.get(factor) for s, raw in raw_by_symbol.items()})
        for factor in factor_names
    }
    families = family_scores(factor_z)
    calibration = _stored_calibration(session)

    signals = []
    for symbol in raw_by_symbol:
        composite = composite_score(
            {f: families[f].get(symbol) for f in families}, DEFAULT_WEIGHTS
        )
        signal = build_signal(symbol, composite, calibration, horizon="6-12 meses")
        signal["context"] = context.get(symbol, {})
        signal["events"] = events_by_symbol.get(symbol, [])
        signals.append(signal)

    return {
        "signals": rank_universe(signals),
        # Las fronteras de la etiqueta («favorable», «neutral»…): con ellas se
        # escribe la puntuación sin dejarla en una (0,3496 salía «+0,35 neutral» y
        # 0,3504 «+0,35 favorable»; revisión 9).
        "label_thresholds": [t for t, _ in LABEL_THRESHOLDS],
        "unavailable": unavailable,
        "calibrated": calibration is not None,
        "weights": DEFAULT_WEIGHTS,
        "universe_size": len(raw_by_symbol),
        "note": (
            "Las puntuaciones son relativas a este universo: cambiar las empresas "
            "cambia todas las puntuaciones. No son medidas absolutas."
        ),
        "disclaimer": (
            "Modelo de investigación, no asesoría. Una puntuación favorable "
            "describe cómo ordena el modelo a esta empresa frente a las demás, "
            "no una recomendación de compra."
        ),
    }


@router.get("/universes")
def get_universes():
    """Universos curados disponibles para el escaneo automático."""
    return {
        "universes": list_universes(),
        "note": (
            "Los universos sectoriales dan comparaciones más limpias: el modelo "
            "puntúa unas empresas contra otras, y comparar un banco con una "
            "tecnológica distorsiona los factores de valor."
        ),
    }


@router.post("/scan")
def scan_universe(
    request: ScanRequest = Body(...),
    service: MarketDataService = Depends(get_service),
    session: Session = Depends(get_session),
):
    """Escanea un universo entero y devuelve las mejor puntuadas.

    Estrategia de coste: el momentum de TODO el universo se descarga de una
    sola vez con yfinance (gratis). Los fundamentales van por Finnhub, con
    caché de 24 h — la primera pasada tarda, las siguientes son instantáneas.
    Si la cuota se agota a mitad, se devuelve lo puntuado hasta ahí y se dice
    cuántas quedaron fuera, en vez de fallar entero.
    """
    if request.universe == "watchlist":
        rows = session.execute(
            select(Instrument)
            .join(WatchlistItem, WatchlistItem.instrument_id == Instrument.id)
        ).scalars().all()
        symbols = [r.symbol for r in rows]
        universe_name = "Mi watchlist"
        description = "Las empresas que sigues, puntuadas unas contra otras."
        if len(symbols) < 3:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Tu watchlist tiene menos de 3 empresas. El modelo puntúa "
                    "por comparación, así que necesita al menos 3."
                ),
            )
    else:
        try:
            universe = get_universe(request.universe)
        except KeyError:
            raise HTTPException(
                status_code=404, detail=f"Universo desconocido: {request.universe}"
            ) from None
        symbols = universe["symbols"]
        universe_name = universe["name"]
        description = universe["description"]

    scoring = _score_symbols(service, session, symbols)
    if scoring["scored"] < 3:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Solo se pudieron puntuar {scoring['scored']} de {len(symbols)} empresas "
                f"({_motivos_sin_puntuar(scoring['unavailable'], scoring['pending'])})."
            ),
        )

    ranked = scoring["ranked"]
    unavailable = scoring["unavailable"]
    momentum_source = scoring["momentum_source"]
    momentum_map = scoring["momentum"]
    calibration = scoring["calibration"]
    raw_by_symbol = scoring["raw"]
    top = ranked[: request.top_n]

    # Nombres solo para las finalistas: pedir el perfil de las 30 costaría
    # 30 llamadas para información puramente cosmética.
    for signal in top:
        profile = _safe_get(service, "profile", symbol=signal["symbol"])
        if profile:
            signal["context"]["name"] = profile.get("name")
            signal["context"]["sector"] = profile.get("sector")

    return {
        "universe_key": request.universe,
        "universe_name": universe_name,
        "universe_description": description,
        "top": top,
        "all_ranked": [
            {"symbol": s["symbol"], "score": s["score"], "label": s["label"], "rank": s.get("rank")}
            for s in ranked
        ],
        "label_thresholds": [t for t, _ in LABEL_THRESHOLDS],
        "scored": len(raw_by_symbol),
        "requested": len(symbols),
        "unavailable": unavailable,
        "calibrated": calibration is not None,
        "momentum_source": momentum_source,
        "momentum_coverage": sum(1 for v in momentum_map.values() if v is not None),
        "weights": DEFAULT_WEIGHTS,
        "note": (
            f"Puntuadas {len(raw_by_symbol)} de {len(symbols)} empresas. Las "
            "puntuaciones son relativas a este universo: la misma empresa puede "
            "salir favorable aquí y neutral en otro conjunto."
        ),
        "disclaimer": (
            "Este ranking ordena empresas según los factores del modelo. NO es "
            "una lista de compra: que una empresa encabece el ranking significa "
            "que puntúa mejor que sus comparables en valor, calidad y momentum, "
            "no que vaya a subir."
        ),
    }


@router.get("/markets")
def markets():
    """Mercados disponibles para la lista diaria, con su procedencia."""
    return {"markets": list_markets(), "meta": universes_meta()}


@router.get("/today")
def today(
    market: str = Query(DEFAULT_MARKET, description="Clave de mercado"),
    refresh: bool = Query(False, description="Ignora la caché y sigue puntuando"),
    budget: int = Query(
        DEFAULT_FETCH_BUDGET,
        ge=10,
        le=600,
        description="Máximo de fundamentales NUEVOS a descargar en esta petición",
    ),
    vencida: Literal["aceptar"] | None = Query(
        None,
        description=(
            "«aceptar»: si no hay lista vigente, sirve al momento la última guardada aunque "
            "haya caducado (`estado: viejo` y su `antiguedad_segundos`), sin volver a puntuar ni "
            "congelar instantáneas (lo que depende de tu cartera sí se recalcula); 404 si no hay ninguna"
        ),
    ),
    service: MarketDataService = Depends(get_service),
    session: Session = Depends(get_session),
):
    """Lista del día, con el motivo real de cualquier fallo.

    Un fallo inesperado aquí salía como 500 sin cuerpo, y la pantalla solo
    podía decir «Error HTTP 500» — inservible para saber qué arreglar. Este
    envoltorio traduce cualquier excepción a un `detail` legible y deja la
    traza completa en el log del backend.
    """
    if vencida is not None and refresh:
        # Una pide la copia guardada al momento y la otra recalcular: servir una
        # de las dos en silencio dejaría esperando minutos a quien pidió rapidez,
        # o con una lista vieja a quien pidió la de ahora.
        raise HTTPException(
            status_code=422,
            detail="«vencida=aceptar» pide la lista guardada y «refresh» pide recalcularla: no se pueden pedir las dos.",
        )
    try:
        payload = (
            _lista_guardada(market, service)
            if vencida is not None
            else _puntuar_de_fondo(market, refresh, budget, service, session)
        )
        # Lo que depende de tu cartera, con la de ahora: también en la lista
        # cacheada y en la caducada (decisión de Victor, 30 nov: M3).
        payload = con_la_cartera_de_ahora(payload, session, service)
    except HTTPException:
        raise  # 404/502 ya llevan su explicación
    except Exception as exc:  # noqa: BLE001 — se reporta, no se traga
        logger.exception("Fallo inesperado en /today (market=%s)", market)
        raise HTTPException(
            status_code=500,
            detail=(
                f"Fallo inesperado al construir la lista: {type(exc).__name__}: "
                f"{exc}. La traza completa está en el log del backend "
                "(/tmp/bolsa-backend.log)."
            ),
        ) from exc
    # Fuera de `_today` y de su caché: el stop de tus posiciones se repasa en
    # cada petición, también el de las que no están en este mercado, y también
    # cuando se sirve la copia caducada (`vencida`): la lista es de entonces, el
    # repaso es de ahora.
    # Una lista guardada antes del 30 nov lleva la huella de la cartera con que
    # se calculó (`huella_cartera`, del viejo `lista_desfasada`): ya no se sirve.
    # Una copia, no un `pop`: con una caché que guarda la referencia, quitarla
    # aquí cambiaría la lista guardada.
    # Con la copia caducada, el cierre de cada señal viaja VIEJO
    # (`senales_para_el_stop`): decía «valido», el de cuando se calculó, y con
    # yfinance caído un cierre de hace 6 días por encima del stop daba «por
    # encima» y «nada urgente», STALE → PASS (revisión 14).
    # Las del mercado que una lista parcial aún no ha puntuado van `pendiente`:
    # Explorar las pintaba «Fuera de EE. UU. — S&P 500» (revisión 15, costuras H2).
    from app.contexto_cartera import pendientes_de_la_lista, senales_para_el_stop

    respuesta = {k: v for k, v in payload.items() if k != "huella_cartera"}
    respuesta["cartera"] = _repaso_de_stops(
        session, service, senales_para_el_stop(payload, payload.get("estado")), pendientes_de_la_lista(payload)
    )
    # Las que son de este mercado y no se pudieron puntuar, con su motivo: con
    # Brookfield (BN) en cartera, Explorar la ponía «Fuera de Canadá».
    motivos = {u.get("symbol"): u.get("reason") for u in payload.get("unavailable") or []}
    for posicion in respuesta["cartera"]["posiciones"]:
        if not posicion["en_lista"] and posicion["symbol"] in motivos:
            posicion["sin_puntuar"] = motivos[posicion["symbol"]]
    return respuesta


def _puntuar_de_fondo(market, refresh, budget, service, session) -> dict:
    """`_today` sin gastar la cuota que se guarda para quien usa la app mientras
    tanto (`router.trabajo_de_fondo`)."""
    with trabajo_de_fondo():
        return _today(market, refresh, budget, service, session)


def _mercado(market: str) -> dict:
    try:
        return load_market(market)
    except KeyError:
        raise HTTPException(
            status_code=404, detail=f"Mercado desconocido: {market}"
        ) from None


def _lista_vigente(service: MarketDataService, cache_params: dict) -> dict | None:
    """La lista guardada y vigente, o None.

    Una respuesta guardada por una versión anterior de la app puede no tener
    los campos que la UI espera, y servirla dejaba la pantalla en blanco. Se
    valida la forma en vez de confiar solo en subir "v": así olvidarse de
    subirla no vuelve a romper nada."""
    cached = service.cache.get("daily_picks", cache_params)
    if cached is not None and _PAYLOAD_KEYS <= cached.keys():
        return cached
    return None


def _lista_guardada(market: str, service: MarketDataService) -> dict:
    """La lista vigente o, si caducó, la última guardada, sin calcular nada
    (`vencida=aceptar`).

    Sin lista vigente (6 h), Hoy se quedaba en «Puntuando el universo…» los
    minutos que tarda una pasada (docs/PLAN_NAVEGACION.md, «La primera carga, sin
    bloquear»). La copia caducada —hasta el margen de rescate de la caché, una
    semana— se sirve al momento MARCADA, `estado: viejo` con su
    `antiguedad_segundos`, y la pantalla pide la normal detrás.

    No congela instantáneas ni toca la caché: una lista servida es la decisión de
    cuando se calculó, que ya se congeló entonces, y congelarla ahora la fecharía
    como de hoy (igual que una servida vigente). Una copia con la forma de otra
    versión no se sirve: la normal la recalcula. Lo que depende de tu cartera lo
    recalcula quien la sirve (`con_la_cartera_de_ahora`, M3).
    """
    datos_mercado = _mercado(market)
    cache_params = parametros_lista_diaria(market)
    vigente = _lista_vigente(service, cache_params)
    if vigente is not None:
        return vigente
    leer_vencida = getattr(service.cache, "get_vencido", None)
    copia = leer_vencida("daily_picks", cache_params) if leer_vencida is not None else None
    if copia is None or not _PAYLOAD_KEYS <= copia.keys():
        raise HTTPException(
            status_code=404,
            detail=(
                f"No hay ninguna lista de {datos_mercado['name']} guardada, ni vigente ni de "
                "la última semana: hay que calcularla (la misma petición sin «vencida»)."
            ),
        )
    # Un dict nuevo, no la copia marcada en su sitio: con una caché que guarda la
    # referencia, la lista guardada se quedaría «vieja». Sin antigüedad conocida
    # viaja None, no 0: no saberla no es «de ahora».
    return {**copia, "estado": Estado.VIEJO.value, "antiguedad_segundos": copia.get("antiguedad_segundos")}


def decisiones_con_la_cartera_de_ahora(
    senales: list[dict], posiciones: dict[str, dict], session: Session, service: MarketDataService,
    clase: str = "accion", resultados: calendario.Calendario | None = None,
) -> list[dict]:
    """Las señales de una lista guardada, con la decisión de cada posición
    recalculada con tu cartera de ahora: las que tienes ahora y las que la
    lista daba por tuyas. Las demás, tal cual.

    La decisión sobre una posición depende de ella (su coste y su stop: el
    fijado, el provisional o el recalculado) y la lista se cachea 6 h: una
    posición abierta después salía con la decisión de compra, una cerrada seguía
    diciendo «Vender» y un stop subido después no contaba (revisión 13, M3).
    `_decision_segura` es la misma función pura de `_today`, con el precio y la
    puntuación que ya están en la señal: nada se descarga ni se vuelve a puntuar
    (decisión de Victor, 30 nov). El calendario de resultados (cacheado 12 h)
    solo se pide si alguna dejó de ser tuya (lo usa la decisión de compra) y no lo
    trae ya quien llama (`resultados`).

    El precio de las tuyas, en la escala de hoy, como tus lotes
    (`contexto_cartera.senal_de_hoy`).

    Diccionarios nuevos: la lista guardada no se toca."""
    from app.contexto_cartera import senal_de_hoy

    senales = [senal_de_hoy(service, s) if s.get("symbol") in posiciones else s for s in senales]
    tocadas = {s.get("symbol") for s in senales
               if s.get("symbol") in posiciones or (s.get("decision") or {}).get("owned")}
    if not tocadas:
        return senales
    reglas = _stored_rule_backtest(session, clase=clase)
    if resultados is None:
        resultados = (calendario.volver_a_consultar(service, date.today(), DIAS_RESULTADOS)
                      if tocadas - set(posiciones) else calendario.Calendario())
    return [
        {**s, "decision": _decision_segura(s, posiciones.get(s["symbol"]), reglas, clase=clase,
                                           resultados=resultados)}
        if s.get("symbol") in tocadas else s
        for s in senales
    ]


def _decididas_sin_calendario(senales: list[dict]) -> list[dict]:
    return [d for s in senales if (d := s.get("decision") or {}).get("sin_calendario") and not d.get("owned")]


def _calendario_al_servir(
    payload: dict, senales: list[dict], posiciones: dict[str, dict], service: MarketDataService
) -> calendario.Calendario | None:
    """El calendario de ahora, si algo de la lista guardada depende de él; si no, None.

    Depende lo que se decidió sin él y lo que has vendido desde entonces. Un fallo de
    Finnhub de un minuto, justo al puntuar, dejaba todas las compras aplazadas las 6 h de
    la caché —una semana, la caducada— mientras la ficha ya decía «Comprar».

    Si nadie puede preguntar («Pregúntale a la IA» solo lee lo guardado) ni se sabe nada,
    lo que sabía la lista: con otra cosa, a la IA le llegaba «Comprar» lo que Explorar
    tenía aplazado."""
    sin_el = _decididas_sin_calendario(senales)
    vendidas = any((s.get("decision") or {}).get("owned") and s.get("symbol") not in posiciones for s in senales)
    if not sin_el and not vendidas:
        return None
    motivo = payload.get("calendario_sin_consultar")
    cal = calendario.volver_a_consultar(service, date.today(), DIAS_RESULTADOS, motivo)
    if cal.falta == calendario.NO_CONSULTADO and sin_el:
        aplazo = any(d.get("aplazada_por_calendario") for d in sin_el)
        return calendario.Calendario(cal.fechas, CALENDARIO_CAIDO if aplazo else calendario.SIN_CLAVE, motivo)
    return cal


def _con_el_calendario_de_ahora(
    senales: list[dict], cal: calendario.Calendario, reglas: dict | None, clase: str
) -> list[dict]:
    """Las filas que se decidieron sin calendario, decididas con lo que se sabe ahora.

    Todas, no solo las compras: una de «Evitar» conservaba en «¿Qué la cambiaría?» «poder
    consultar el calendario» horas después de haberlo consultado. Las tuyas no dependen de
    él. Es la misma función pura, con el precio y la puntuación de la lista.

    Solo si algo puede cambiar. Sin clave de Finnhub, que es como se instala la app, son
    las 500 filas en cada visita para volver a decir lo mismo."""
    sin_el = _decididas_sin_calendario(senales)
    if cal.falta == CALENDARIO_CAIDO:
        cambia = bool(cal.fechas) or any(d.get("action") == "comprar" for d in sin_el)
    else:
        cambia = cal.falta is None or any(d.get("aplazada_por_calendario") for d in sin_el)
    if not cambia:
        return senales
    return [
        {**s, "decision": _decision_segura(s, None, reglas, clase=clase, resultados=cal)}
        if (d := s.get("decision") or {}).get("sin_calendario") and not d.get("owned") else s
        for s in senales
    ]


def _aviso_de_la_lista(frase_validacion: str) -> str:
    return (
        "Cada acción sale de reglas mecánicas escritas, no de una "
        "predicción: 'Comprar' significa que la empresa puntúa mejor que "
        "sus comparables de sector y que el precio acompaña, no que vaya a "
        "subir. " + frase_validacion + " El tamaño sugerido asume "
        "arriesgar un 1\u00a0% de tu cartera por operación; ajústalo a tu situación."
    )


def _con_las_reglas_de_ahora(senales: list[dict], reglas: dict | None) -> list[dict]:
    """Cada decisión con la confianza y los escenarios del backtest de reglas que
    vale AHORA. Dependen solo de él (`decision._confianza`, `_escenarios`), no de
    la empresa, y la lista se cachea 6 h —la caducada, una semana— con el de
    cuando se puntuó: tras volver a ejecutar el backtest las filas seguían «sin
    calibrar», y uno medido con la regla anterior seguía dando «calibrada» hasta
    volver a puntuar el mercado (decisión de Victor, 30 nov). Una decisión
    «sin datos» (`ninguna`) no tiene reglas que calibrar y se queda como está.
    Diccionarios nuevos: la lista guardada no se toca."""
    from app.analysis.decision import _confianza, _escenarios

    confianza, escenarios = _confianza(reglas), _escenarios(reglas)
    salida = []
    for s in senales:
        decision = s.get("decision")
        if isinstance(decision, dict) and decision.get("confidence") not in (None, "ninguna"):
            s = {**s, "decision": {**decision, "confidence": confianza, "escenarios": escenarios}}
        salida.append(s)
    return salida


def con_la_cartera_de_ahora(payload: dict, session: Session, service: MarketDataService) -> dict:
    """La lista del día con lo que depende de tu cartera recalculado al servirla.

    La lista se cachea 6 h con la cartera y el efectivo de cuando se puntuó, y
    Hoy decía qué había cambiado desde entonces (`lista_desfasada`, revisión 13)
    remitiendo a «Actualizar», que vuelve a puntuar el universo. Victor decidió
    el 30 nov (M3) que lo que depende de la cartera se recalcule en cada visita:
    las decisiones sobre tus posiciones (`decisiones_con_la_cartera_de_ahora`) y
    la lista corta con su tamaño (`_lista_corta_dimensionada`, con tus posiciones
    y tu efectivo de ahora), también en la lista vigente servida de la caché y en
    la caducada (`vencida=aceptar`). La puntuación, los precios y las demás
    decisiones siguen en caché. Coste: una lectura de la cartera, una del
    efectivo, una decisión por posición y el tamaño de la lista corta; nada del
    universo. La excepción: si la lista se puntuó sin calendario de resultados, se
    vuelve a preguntar y se deciden otra vez las filas que esperaban por él
    (`_calendario_al_servir`).

    Lo congelado no cambia: las instantáneas del día se toman al calcular la
    lista (`_today`), con la cartera de entonces, y una lista servida no congela.
    El repaso del stop (`cartera`) ya era de cada petición.

    Lo mismo con el backtest de reglas: la confianza de cada fila, el pie y
    `validacion_reglas` (qué se puede decir de las reglas, por qué y cómo volver
    a ejecutar el backtest) se leen en cada visita (`_con_las_reglas_de_ahora`,
    decisión de Victor, 30 nov). Una lectura más."""
    from app.contexto_cartera import posiciones_para_decidir

    clase = payload.get("asset_class", "accion")
    posiciones = posiciones_para_decidir(session, service=service)
    efectivo = _efectivo_para_hoy(session, service)
    reglas = _stored_rule_backtest(session, clase=clase)
    validacion = estado_de_las_reglas(reglas, clase)
    senales = _con_las_reglas_de_ahora(payload.get("signals") or [], reglas)
    cal = _calendario_al_servir(payload, senales, posiciones, service)
    if cal is not None:
        senales = _con_el_calendario_de_ahora(senales, cal, reglas, clase)
    senales = decisiones_con_la_cartera_de_ahora(senales, posiciones, session, service, clase, resultados=cal)
    servida = {
        **{k: v for k, v in payload.items() if k != "calendario_sin_consultar"},
        **({"calendario_sin_consultar": cal.motivo} if cal is not None and cal.falta not in (
            None, calendario.NO_CONSULTADO) else {}),
        "signals": [{**s} for s in senales],
        "shortlist": _lista_corta_dimensionada(
            senales, posiciones, efectivo["usd"], efectivo.get("detalle"), efectivo_motivo=efectivo.get("motivo"),
        ),
        "validacion_reglas": validacion,
        "disclaimer": _aviso_de_la_lista(validacion["frase"]),
    }
    # Lo que se acaba de decidir trae la traza entera: solo viaja donde se actúa.
    _aligerar_trazas(servida)
    return servida


def _repaso_de_stops(
    session: Session, service: MarketDataService, senales: list[dict], pendientes: set[str] | None = None
) -> dict:
    """El stop de cada posición abierta (`contexto_cartera.stops_de_la_cartera`).

    Un fallo aquí no cuesta la lista, pero tampoco se calla: sin repaso, la
    pantalla no puede decir «nada urgente» (revisión 12, visual)."""
    from app.contexto_cartera import stops_de_la_cartera

    try:
        return stops_de_la_cartera(session, service, senales, pendientes=pendientes)
    except Exception:  # noqa: BLE001 — la lista sigue y lo dice
        log("riesgo").exception("Hoy: no se pudo repasar el stop de la cartera")
        return {
            "abiertas": None, "en_lista": None, "posiciones": [],
            "error": "No se pudo repasar el stop de tus posiciones: ninguna se ha comprobado "
                     "(el motivo está en el log del backend).",
        }


def _today(
    market: str,
    refresh: bool,
    budget: int,
    service: MarketDataService,
    session: Session,
):
    """Lista del día de un mercado: todo lo puntuable, ordenado, sin elegir nada.

    Puntúa **dentro de cada sector** y luego mezcla los resultados en una sola
    lista, porque comparar un banco con una tecnológica premiaría a sectores
    enteros por tener múltiplos estructuralmente bajos.

    Cobertura incremental: el S&P 500 son ~500 empresas y los tiers gratuitos
    dan 60 llamadas/min, así que cada petición descarga como mucho `budget`
    fundamentales nuevos (los ya cacheados salen gratis) y deja el resto en
    `pending`. Repetir con `refresh=true` sigue por donde iba hasta completar.
    Lo que las fuentes no pudieron dar (`fallidas`: caídas, sin cuota) tampoco
    cuenta como cubierto: se reintenta en la pasada siguiente.
    """
    market_data = _mercado(market)

    cache_params = parametros_lista_diaria(market)
    if not refresh:
        cached = _lista_vigente(service, cache_params)
        if cached is not None:
            return cached

    # Lo que ya tienes cambia la pregunta: sobre una posición abierta no se
    # decide si comprar, sino si sostenerla o soltarla.
    # Los LOTES se agregan por símbolo: antes un dict se quedaba con el último
    # y el coste y el stop de los demás desaparecían. El stop que viaja es el
    # más protector de sus lotes: el fijado al abrir o, en un lote sin stop
    # guardado junto a otros, el recalculado desde su coste, el mismo que mira el
    # repaso (revisión 15, costuras H1).
    # Esto es lo que se congela; al servirla, `today()` lo recalcula con la
    # cartera de ese momento (`con_la_cartera_de_ahora`, M3).
    from app.contexto_cartera import posiciones_para_decidir, senal_de_hoy

    posiciones = posiciones_para_decidir(session, service=service)
    # El efectivo anotado (migración 0008) entra en los pesos de lo que ya
    # tienes, igual que en el coste de oportunidad (M3).
    efectivo = _efectivo_para_hoy(session, service)

    # Si hay un backtest de reglas guardado, cada decisión puede decir si su
    # sistema está probado, refutado o solo es razonable.
    reglas = _stored_rule_backtest(session, clase=market_data.get("asset_class", "accion"))
    # Una sola llamada cacheada 12 h cubre el mercado entero.
    resultados = _proximos_resultados(service)

    fetch_budget = FetchBudget(budget)
    con_turno = ConTurno(service)
    edgar = CuentasDeEdgar(con_turno)
    ranked: list[dict] = []
    unavailable: list[dict] = []
    pending: list[str] = []
    fallidas: list[str] = []
    sectors_meta: list[dict] = []
    momentum_source = None
    calibrated = False
    requested = 0

    for sector_name, companies in market_data["sectors"].items():
        symbols = [c["symbol"] for c in companies]
        names = {c["symbol"]: c["name"] for c in companies}
        requested += len(symbols)
        scoring = _score_symbols(
            con_turno, session, symbols, budget=fetch_budget,
            solo_momentum=market_data.get("solo_momentum", False),
            edgar=edgar,
        )

        # Un sector con menos de MIN_SECTOR_SIZE puntuadas no produce z-scores
        # con sentido: se descarta entero en vez de contaminar la lista. La regla
        # vive con la puntuación (`factors.puntuar_sector`): el backtest de
        # reglas descarta igual cada sector en cada fecha (M10).
        usable = scoring["utilizable"]
        if usable:
            for signal in scoring["ranked"]:
                # Las no puntuables (score None) quedan fuera: no se pueden
                # ordenar ni etiquetar, y colarlas sería fingir cobertura.
                if signal.get("score") is None:
                    unavailable.append(
                        {"symbol": signal["symbol"], "reason": "sin factores suficientes"}
                    )
                    continue
                signal["context"]["sector_key"] = sector_name
                signal["context"]["sector_name"] = sector_name
                # El nombre sale del archivo del universo: pedirlo al API
                # costaría ~500 llamadas por información puramente cosmética.
                signal["context"]["name"] = names.get(signal["symbol"])
                signal["sector_rank"] = signal.pop("rank", None)
                if signal["symbol"] in posiciones:
                    # La descarga masiva vive seis horas: puede ser de antes de que
                    # abriera la sesión de un desdoblamiento, y esto se congela.
                    signal = senal_de_hoy(service, signal)
                signal["decision"] = _decision_segura(
                    signal,
                    posiciones.get(signal["symbol"]),
                    reglas,
                    clase=market_data.get("asset_class", "accion"),
                    resultados=resultados,
                )
                ranked.append(signal)
        elif not scoring["pending"]:
            # Descartar el sector está decidido; callarlo, no. Emera, la única
            # eléctrica de Canadá, no salía en la lista, ni entre las que no se
            # pudieron puntuar, ni pendiente: «42 de 44», completa y sin motivo
            # (24 dic). Con alguna pendiente aún puede llegar al mínimo, y ya se
            # cuentan como sin puntuar (`contexto_cartera.pendientes_de_la_lista`).
            # Con alguna fallida, también: con EDGAR en 503 solo para NEE, de DUK y SO
            # se decía que no hay con quién compararlas, y al volver EDGAR lo hay.
            motivo = SECTOR_A_MEDIAS if scoring["fallidas"] else SECTOR_SIN_COMPARABLES
            unavailable.extend({"symbol": s["symbol"], "reason": motivo} for s in scoring["ranked"])

        unavailable.extend(scoring["unavailable"])
        pending.extend(scoring["pending"])
        fallidas.extend(scoring["fallidas"])
        momentum_source = momentum_source or scoring["momentum_source"]
        calibrated = calibrated or scoring["calibration"] is not None
        sectors_meta.append(
            {
                "key": sector_name,
                "name": sector_name,
                "requested": len(symbols),
                "scored": scoring["scored"],
                "pending": len(scoring["pending"]),
                "fallidas": len(scoring["fallidas"]),
                "usable": usable,
            }
        )

    if not ranked:
        raise HTTPException(
            status_code=502,
            detail=f"No se pudo puntuar ningún sector ({_motivos_sin_puntuar(unavailable, pending)}).",
        )

    ranked.sort(key=lambda s: s["score"], reverse=True)
    for i, signal in enumerate(ranked, start=1):
        signal["rank"] = i

    n_favorables = sum(1 for s in ranked if s["score"] >= FAVORABLE_MIN)
    n_desfavorables = sum(1 for s in ranked if s["score"] <= UNFAVORABLE_MAX)
    # Cubre el mercado si no queda nada por descargar NI nada que las fuentes no
    # pudieron dar: lo que ninguna fuente tiene no lo impide, un fallo sí
    # (`_fallo_de_las_fuentes`). Antes solo contaba `pending`, y una lista con un
    # sector entero caído (EDGAR con 503, Finnhub sin cuota) salía completa y se
    # congelaba como la decisión del día: inmutable, y «evitar» salía de 442
    # empresas en vez de 502 (revisión 15, H1). Con la fuente aún caída, la
    # pantalla encadena como mucho `MAX_PASADAS_AUTO` pasadas y luego lo dice.
    complete = not pending and not fallidas
    con_cuentas_viejas = sum(1 for s in ranked if s["context"].get("cuentas_viejas"))
    nombres = {c["symbol"]: c["name"] for c in market_data["companies"]}

    payload = {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "market_key": market,
        "market_name": market_data["name"],
        "market_description": market_data["description"],
        # La UI necesita saberlo para avisar: una puntuación de un solo factor
        # no puede presentarse con la misma cara que una de cuatro.
        "asset_class": market_data.get("asset_class", "accion"),
        "solo_momentum": market_data.get("solo_momentum", False),
        # TODAS las puntuadas, de mejor a peor. Antes solo viajaban los dos
        # extremos y la franja neutral —casi la mitad del índice— era
        # imposible de ver en la UI: si buscabas una empresa concreta y salía
        # neutral, parecía que el modelo no la cubría.
        "signals": ranked,
        # 98 candidatas no son 98 oportunidades. La lista corta ordena por
        # convicción y recorta a unas pocas: es la diferencia entre un filtro
        # y una recomendación.
        "shortlist": _lista_corta_dimensionada(
            ranked, posiciones, efectivo["usd"], efectivo.get("detalle"),
            efectivo_motivo=efectivo.get("motivo"),
        ),
        "counts": {
            "favorables": n_favorables,
            "neutrales": len(ranked) - n_favorables - n_desfavorables,
            "desfavorables": n_desfavorables,
        },
        # Con la banda de tendencia del motor: el estado vacío de Explorar decía
        # «con el margen de su banda» sin la cifra, que solo estaba en el código
        # (decisión de Victor, 30 nov). Ausente en una lista guardada antes: la
        # pantalla no la supone.
        "thresholds": {
            "favorable": FAVORABLE_MIN,
            "desfavorable": UNFAVORABLE_MAX,
            "banda_tendencia_entrar_pct": BANDA_TENDENCIA_ENTRAR_PCT,
            "banda_tendencia_salir_pct": BANDA_TENDENCIA_SALIR_PCT,
        },
        "sectors": sectors_meta,
        "scored": len(ranked),
        "requested": requested,
        "pending": len(pending),
        # Las que las fuentes no pudieron dar en esta pasada (caídas, sin cuota):
        # se reintentan, y con alguna la lista no está completa.
        "fallidas": len(fallidas),
        "complete": complete,
        # Puntuadas con la última copia de sus cuentas porque su fuente no contesta: el
        # Multifactor lo decía y la lista, con los mismos datos, no (24 dic).
        **({"cuentas_viejas": con_cuentas_viejas} if con_cuentas_viejas else {}),
        # Solo si no se sabe quién presenta resultados, y por qué. Si es un fallo, las
        # compras van aplazadas (`aplazada_por_calendario`), y la pantalla lo dice una vez.
        **({"calendario_sin_consultar": resultados.motivo} if resultados.falta and market_data.get("asset_class") != "cripto" else {}),
        "fetched_now": fetch_budget.spent,
        # Con su nombre: Explorar también busca por él, y de «Marsh» decía que no
        # está en el S&P 500 con MMC sin puntuar (revisión del 24 dic).
        "unavailable": [{**u, "name": nombres.get(u["symbol"])} for u in unavailable],
        "calibrated": calibrated,
        "momentum_source": momentum_source,
        "data_meta": universes_meta(),
        "note": (
            f"Puntuadas {len(ranked)} empresas de {requested} en "
            f"{sum(1 for s in sectors_meta if s['usable'])} sectores. Cada empresa "
            "se compara con las de su propio sector, no con el mercado entero."
        )
        + (
            f" Faltan {len(pending)} por puntuar: los tiers gratuitos limitan "
            "cuántos fundamentales se pueden descargar de una vez. Pulsa "
            "«Seguir completando» para continuar."
            if pending else ""
        )
        + (
            f" {_sin_datos_por_un_fallo(len(fallidas))}: se reintentan en la pasada siguiente "
            "(«Seguir completando»)."
            if fallidas else ""
        )
        + (
            f" {fmt_num(con_cuentas_viejas, 0)} van con las últimas cuentas guardadas: no se han podido actualizar."
            if con_cuentas_viejas else ""
        ),
        "disclaimer": _aviso_de_la_lista(_frase_validacion(reglas)),
    }

    # Se congela lo accionable ANTES de cachear, y solo aquí, al calcular: una
    # respuesta servida desde caché es una decisión tomada cuando se calculó, y
    # congelarla al servirla la fecharía como de hoy. `congelar_lista_diaria` no
    # lanza; si falla, la lista se sirve igual y el fallo viaja en la respuesta.
    #
    # Y solo una lista que CUBRE el mercado (`complete`: nada pendiente ni nada
    # que una fuente caída no pudo dar; las que ninguna fuente tiene no
    # bloquean, revisión 15, H1). La primera pasada del día es parcial
    # (40 o 120 de 502, `useListaDiaria`): el segundo sector se puntuaba contra
    # una parte de sí mismo, las «ideas» y lo que dice «evitar» eran lo mejor y
    # lo peor de 40, no de 502, y como la primera instantánea del día gana y es
    # inmutable, ninguna pasada posterior podía corregirlo: el forward testing
    # medía cada día lo que dijo una lista a medias (revisión 14). Un día sin
    # lista completa se queda sin instantánea, y la respuesta dice por qué: un
    # hueco en el registro es mejor que una decisión tomada sobre una parte.
    origen, ahora = f"hoy:{market}", datetime.now(timezone.utc)
    if complete:
        payload["instantaneas"] = _registrar_el_dia(
            session, payload, origen, ahora,
            calendario_caido=resultados.falta == CALENDARIO_CAIDO and market_data.get("asset_class") != "cripto")
    elif snapshots.dia_registrado(session, origen, ahora):
        # Lo de esta mañana ya cuenta: «aún no se registra» sería falso.
        payload["instantaneas"] = {"guardadas": 0, "ya_existian": 0, "error": None, "sin_congelar": None}
    else:
        # Lo que falta, contado por su causa: con solo las fallidas, «0 pendientes»
        # no decía por qué no se congelaba (revisión 15, H1).
        faltan = [
            f"{fmt_num(len(pending), 0)} {plural(len(pending), 'pendiente', 'pendientes')}" if pending else None,
            f"{_sin_datos_por_un_fallo(len(fallidas))}, que se reintentan" if fallidas else None,
        ]
        payload["instantaneas"] = {
            "guardadas": 0, "ya_existian": 0, "error": None,
            "sin_congelar": (
                f"Lista parcial ({fmt_num(len(ranked), 0)} de {fmt_num(requested, 0)} empresas, "
                f"{'; '.join(f for f in faltan if f)}): "
                "la decisión del día se congela con la primera lista que cubra el mercado entero sin datos viejos."
            ),
        }
    # Después de congelar —las instantáneas guardan la traza entera—, la
    # respuesta se aligera: la traza viaja donde se actúa, no en la cola.
    _aligerar_trazas(payload)

    service.cache.set("daily_picks", cache_params, payload)
    payload["cached"] = False
    return payload


def _venta_por_precio(senal: dict) -> bool:
    """Una posición tuya que se vende o se reduce por su precio, y no por su puntuación."""
    d = senal.get("decision") or {}
    regla = {"vender": "stop_perforado", "reducir": "tendencia_perdida"}.get(d.get("action"))
    return bool(d.get("owned")) and any(
        r.get("id") == regla and r.get("resultado") == "cumple" for r in d.get("reglas") or [])


def _registrar_el_dia(
    session: Session, payload: dict, origen: str, ahora: datetime, *, calendario_caido: bool = False
) -> dict:
    """Congela la decisión del día de una lista que cubre el mercado, o dice por qué no.

    El registro sirve para medir si la app acierta, y es mejor un hueco que un día decidido
    con datos viejos. No se registra si se puntuó con la última copia de las cuentas porque
    su fuente no contesta (decisión de Victor, 25 dic, con EDGAR caído); ni con los precios
    rescatados de la caché o las compras aplazadas por el calendario de resultados: ninguna
    de esas compras pasa de «Vigilar», y el día constaba registrado sin ellas.

    Una o dos empresas sueltas no son una fuente caída (`FALLOS_SEGUIDOS`, la misma cuenta
    con que se da EDGAR por caída): el día se registra sin esas filas. Con una bastaba para
    dejar sin registro el mercado entero los días que durase su copia, hasta seis.

    Con el día ya registrado, la primera decisión de cada empresa gana. Sin calendario se
    congela como siempre: no hay compras nuevas y lo demás no depende de él. Con cuentas o
    precios viejos entra solo una venta tuya que no salga de ellos."""
    def precio_viejo(s: dict) -> bool:
        return (s.get("price") or {}).get("estado") == Estado.VIEJO.value

    def cuentas_viejas(s: dict) -> bool:
        return bool((s.get("context") or {}).get("cuentas_viejas"))

    senales = payload["signals"]
    faltan_cuentas = sum(map(cuentas_viejas, senales)) >= FALLOS_SEGUIDOS
    faltan_precios = sum(map(precio_viejo, senales)) >= FALLOS_SEGUIDOS
    aplazadas = any((s.get("decision") or {}).get("aplazada_por_calendario") for s in senales)
    faltan = [que for que, falta in (
        # Con el precio viejo manda el precio y nada va aplazado, pero también falta.
        ("el calendario de resultados", aplazadas or (calendario_caido and faltan_precios)),
        ("las cuentas al día", faltan_cuentas),
        ("precios actuales", faltan_precios),
    ) if falta]
    if faltan and not snapshots.dia_registrado(session, origen, ahora):
        return {
            "guardadas": 0, "ya_existian": 0, "error": None,
            "sin_congelar": "La decisión de hoy aún no se registra en el historial: se registra con la primera "
                            f"lista que se calcule con {lista_en_texto(faltan)} («Actualizar»).",
        }

    def vale(s: dict) -> bool:
        if precio_viejo(s):
            return False
        return _venta_por_precio(s) if faltan_cuentas or faltan_precios or cuentas_viejas(s) else True

    corta = payload.get("shortlist") or {}
    a_congelar = {
        **payload,
        "signals": [s for s in senales if vale(s)],
        "shortlist": {**corta, **{k: [s for s in corta.get(k) or [] if vale(s)] for k in ("ideas", "evitar")}},
    }
    return {**snapshots.congelar_lista_diaria(session, a_congelar, origen, ahora), "sin_congelar": None}


def _aligerar_trazas(payload: dict) -> None:
    """La traza de reglas y «qué la cambiaría», solo donde se actúa.

    Son ~1,6 KB por empresa: con 500, casi un megabyte más en cada lista y en
    su caché, para una cola de señales neutras que casi nadie despliega. Se
    conservan en las ideas de la lista corta, en lo que dice evitar y en tus
    posiciones; el resto lleva `traza_en_ficha` y la ficha de la empresa la
    calcula completa. Se REEMPLAZA el dict de la decisión, no se modifica: la
    lista corta comparte la referencia original y debe conservarla.
    """
    corta = payload.get("shortlist") or {}
    conservar = {s["symbol"] for s in (corta.get("ideas") or []) + (corta.get("evitar") or [])}
    for senal in payload.get("signals") or []:
        decision = senal.get("decision") or {}
        if senal.get("symbol") in conservar or decision.get("owned") or "reglas" not in decision:
            continue
        senal["decision"] = {
            **{k: v for k, v in decision.items() if k not in ("reglas", "cambiaria")},
            "traza_en_ficha": True,
        }


def _universo_de_backtest(service: MarketDataService, symbols: list[str]) -> tuple[dict[str, dict], list[str]]:
    """Lo que un backtest necesita de cada empresa (`datos_de_backtest.leer`), y las
    que se quedan fuera."""
    universe: dict[str, dict] = {}
    fuera: dict[str, datos_de_backtest.NoEntra] = {}
    for symbol in symbols:
        try:
            universe[symbol] = datos_de_backtest.leer(service, symbol)
        except datos_de_backtest.NoEntra as exc:
            fuera[symbol] = exc

    if len(universe) < 3:
        otros = Counter(e.motivo for e in fuera.values() if e.motivo != datos_de_backtest.SIN_DATOS)
        raise HTTPException(
            status_code=422,
            detail=(
                f"Solo {len(universe)} empresas con histórico suficiente "
                "(se necesitan 3+). EDGAR solo cubre empresas registradas en la SEC."
                + "".join(f" {n} {plural(n, 'queda', 'quedan')} fuera porque {motivo}, y sin eso sus cuentas no se "
                          "pueden comparar con el precio de entonces: vuelve a intentarlo dentro de un rato."
                          for motivo, n in otros.items())
            ),
        )
    return universe, list(fuera)


def _ventana_de_las_reglas(years: int) -> list[date]:
    """Las fechas de entrada que recorre el backtest de reglas, antes de partirlas.

    Se deja un año al final para que las operaciones abiertas al borde del periodo
    puedan cerrarse. Sin ese margen se contarían solo las rápidas.

    También el del modelo saca de aquí el corte del holdout: se fija una vez y para
    siempre, y con sus fechas trimestrales caería en otro día, o en ninguno."""
    fin = date.today() - timedelta(days=365)
    return rebalance_dates_mensuales(fin - timedelta(days=365 * years), fin)


def _sin_fechas_de_desarrollo(years: int, particion: dict) -> HTTPException:
    corte = fmt_fecha(particion["corte"]) if particion["corte"] else "sin fijar"
    return HTTPException(
        status_code=422,
        detail=(f"Con {years} años no quedan fechas de desarrollo suficientes antes del holdout ({corte}). "
                "Pide más años."),
    )


@router.post("/backtest")
def run_backtest(
    request: BacktestRequest = Body(...),
    service: MarketDataService = Depends(get_service),
    session: Session = Depends(get_session),
):
    """Valida el modelo con walk-forward y guarda la calibración resultante.

    Usa EDGAR (gratis) para fundamentales point-in-time y el histórico de
    precios cacheado. Es la única vía por la que la app llega a publicar una
    probabilidad.
    """
    symbols = _validate(request.symbols)

    universe, missing = _universo_de_backtest(service, symbols)

    # Solo desarrollo, como el de reglas: sus fechas llegaban hasta hace un año, siete
    # de ellas dentro del tramo reservado, y no se registraba, mientras la nota del otro
    # decía «ninguna ejecución de desarrollo mira después de esa fecha» (24 dic).
    horizonte = dias_del_horizonte(request.horizon_months)
    end = date.today() - timedelta(days=horizonte)
    start = end - timedelta(days=365 * request.years)
    particion = experiments.partir_con_corte(
        monthly_rebalance_dates(start, end, step_months=3),
        experiments.corte_fijo(session, _ventana_de_las_reglas(request.years)),
        seguimiento=horizonte,
    )
    # Aquí basta con una: son trimestrales y de cada una salen tantas observaciones
    # como empresas. Si son pocas, lo dice el veredicto.
    dates = particion["desarrollo"]
    if not dates:
        raise _sin_fechas_de_desarrollo(request.years, particion)

    result = run_walk_forward(universe, dates, request.horizon_months)
    calibration = calibrate(result["observations"])
    # La tabla de arriba se ajusta con la muestra entera y luego publica
    # esas mismas tasas como predicción, que es circular. Esta se ajusta
    # solo con el pasado de cada observación: es la estimación honesta.
    fuera_de_muestra = calibrate_walk_forward(result["observations"])

    if result["n_observations"] > 0:
        import json

        session.add(
            LlmOutput(
                kind="backtest_calibration",
                content_md=json.dumps(
                    {"version_metodo": VERSION_CALIBRACION, "clase": "accion", "tabla": calibration}
                ),
                model=f"walk-forward/{request.horizon_months}m",
            )
        )
        session.commit()

    reliable = [b for b in calibration.values() if b.get("reliable")]
    hits = sum(1 for o in result["observations"] if o["outperformed"])
    n = result["n_observations"]
    # Se registra SIEMPRE: es otra vez que se ha mirado el histórico.
    experiments.registrar(
        session,
        hipotesis="Backtest del modelo de factores lanzado desde la interfaz",
        estrategia="modelo/interfaz",
        parametros={"anos": request.years, "horizonte_meses": request.horizon_months,
                    "n_universo": len(universe), "version_metodo": VERSION_CALIBRACION},
        desde=dates[0].isoformat(),
        hasta=dates[-1].isoformat(),
        universo=list(universe),
        resultado={"n_observaciones": n, "tasa_acierto": (hits / n) if n else None},
        sharpe=None,
        uso_holdout=False,
    )
    return {
        "calibration": calibration,
        "calibracion_fuera_de_muestra": fuera_de_muestra,
        "n_observations": n,
        "n_rebalances": result["n_rebalances"],
        "overall_hit_rate": (hits / n) if n else None,
        "horizon_months": request.horizon_months,
        "universe": list(universe),
        "missing": missing,
        "excluded_factors": result["excluded_factors"],
        "methodology": f"{result['methodology']} {particion['nota']}",
        "reliable_buckets": len(reliable),
        "verdict": _backtest_verdict(n, len(reliable), hits / n if n else None),
    }


@router.post("/rule-backtest")
def run_rules_backtest(
    request: RuleBacktestRequest = Body(...),
    service: MarketDataService = Depends(get_service),
    session: Session = Depends(get_session),
):
    """¿Ganan dinero las reglas de compra y venta? Simulación operación a operación.

    `/backtest` valida el **modelo de factores**: si la puntuación ordena mejor
    que la mediana. Este endpoint valida el **sistema que se ejecuta**: entrar
    solo en o por encima de la media de 200 sesiones + 2 % (la banda del motor),
    con stop por volatilidad,
    objetivo al doble y salida por lo que llegue antes — neto de costes. Y con la
    puntuación de la lista del día: dentro de cada sector de `mercado` (M10).

    Son preguntas distintas y una puede salir bien con la otra mal.
    """
    symbols = _validate(request.symbols)
    datos_mercado = _mercado(request.mercado)
    # Cada empresa se puntúa dentro de su sector, el de la lista del día de ese
    # mercado (M10, decisión de Victor, 30 nov). Una que no está en él no tiene
    # sector y no se puntúa: se dice en `sin_sector`.
    sector_de = sectores_de(request.mercado)

    universe, missing = _universo_de_backtest(service, symbols)
    for symbol, data in universe.items():
        data["sector"] = sector_de.get(symbol)

    todas = _ventana_de_las_reglas(request.years)

    # SOLO desarrollo. Antes este endpoint corría sobre todas las fechas —el
    # holdout incluido—, sin registrar el experimento ni contar la apertura:
    # cada pulsación del botón quemaba el holdout en silencio, y su resultado
    # alimentaba la «confianza» de las decisiones de la lista diaria. Desde la
    # interfaz no hay forma de abrir el holdout; eso solo se hace con
    # `scripts/run_rule_backtest.py --abrir-holdout`, y queda registrado.
    particion = experiments.partir_con_corte(todas, experiments.corte_fijo(session, todas))
    if not particion["suficiente"]:
        raise _sin_fechas_de_desarrollo(request.years, particion)
    fechas = particion["desarrollo"]

    resultado = run_rule_backtest(universe, fechas, con_divisa=request.con_divisa)
    # La misma prueba sin el filtro de tendencia. Es la única forma de saber si
    # esa regla aporta o solo suena bien.
    sin_filtro = run_rule_backtest(
        universe, fechas, con_divisa=request.con_divisa, exigir_tendencia=False
    )

    if resultado["n_operaciones"] > 0:
        import json

        session.add(
            LlmOutput(
                kind="rule_backtest",
                content_md=json.dumps(
                    {
                        **{k: v for k, v in resultado.items() if k != "operaciones"},
                        "particion": {"corte": particion["corte"], "holdout_mirado": False},
                        "mercado": request.mercado,
                    }
                ),
                model=f"reglas/{request.years}a",
            )
        )
        session.commit()

    # Se registra SIEMPRE, salga bien o mal: si las pruebas de la interfaz no se
    # anotan, el recuento del Sharpe deflactado sale corto y el resultado parece
    # mejor de lo que es.
    experiments.registrar(
        session,
        hipotesis="Backtest de reglas lanzado desde la interfaz",
        estrategia="reglas/interfaz",
        parametros={"anos": request.years, "con_divisa": request.con_divisa,
                    "n_universo": len(universe)},
        desde=fechas[0].isoformat(),
        hasta=fechas[-1].isoformat(),
        universo=list(universe),
        resultado={k: v for k, v in resultado.items() if k != "operaciones"},
        sharpe=None,
        uso_holdout=False,
    )

    return {
        **resultado,
        "operaciones": resultado["operaciones"][-200:],  # las últimas: es lo que cabe enseñar
        "universo": list(universe),
        "sin_datos": missing,
        "mercado": {"key": request.mercado, "name": datos_mercado["name"]},
        "periodo": {"desde": fechas[0].isoformat(), "hasta": fechas[-1].isoformat()},
        "particion": {
            "corte": particion["corte"],
            "fechas_desarrollo": len(fechas),
            "fechas_reservadas": len(particion["holdout"]),
            "fechas_purgadas": particion["purgadas"],
            "holdout_mirado": False,
            "nota": particion["nota"],
        },
        "comparativa_sin_filtro_tendencia": {
            "n_operaciones": sin_filtro["n_operaciones"],
            "esperanza_pct": sin_filtro.get("esperanza_pct"),
            "tasa_acierto": sin_filtro.get("tasa_acierto"),
        },
        "veredicto": _rule_verdict(resultado, sin_filtro),
    }


def _rule_verdict(resultado: dict, sin_filtro: dict) -> str:
    """Lectura honesta. Un resultado malo se dice, no se maquilla."""
    n = resultado["n_operaciones"]
    if n == 0:
        return (
            "Ninguna operación cumplió las condiciones. Sin operaciones no hay "
            "nada que validar: las reglas siguen sin respaldo."
        )
    if not resultado["fiable"]:
        return (
            f"Solo {n} operaciones: por debajo de 30 cualquier tasa de acierto "
            "es ruido. No sirve para concluir nada todavía."
        )

    esperanza = resultado["esperanza_pct"]
    ventaja = resultado.get("ventaja_pct")
    partes = [
        f"{n} operaciones, {fmt_pct(resultado['tasa_acierto'], 0)} de aciertos, "
        f"esperanza de {fmt_pct(esperanza, 2, signo=True, en_puntos=True)} por operación neta de costes."
    ]

    if esperanza <= 0:
        partes.append(
            "La esperanza es negativa: aplicar estas reglas habría perdido "
            "dinero. No las uses tal cual."
        )
    elif ventaja is not None and ventaja <= 0:
        partes.append(
            f"Pero comprar el universo entero a ciegas daba {fmt_pct(resultado['referencia_pct'], 2, signo=True, en_puntos=True)}: "
            "las reglas ganan menos que no hacer nada. El trabajo extra no se paga."
        )
    elif ventaja is None:
        # Sin referencia el texto caía en «Supera en — puntos… una ventaja real»:
        # un desconocido contado como victoria.
        partes.append(
            "No hay referencia de comprar a ciegas con la que compararlas, así que "
            "no se puede decir que ganen a no hacer nada: siguen sin validar."
        )
    else:
        partes.append(
            f"Supera en {fmt_num(ventaja, signo=True)} puntos a comprar a ciegas. Es una ventaja "
            "real en el periodo probado, no una garantía futura."
        )

    propia = resultado["esperanza_pct"]
    otra = sin_filtro.get("esperanza_pct")
    if otra is not None and sin_filtro["n_operaciones"] >= 30:
        if propia > otra:
            partes.append(
                f"El filtro de la media de 200 sesiones aporta: sin él la "
                f"esperanza baja a {fmt_pct(otra, 2, signo=True, en_puntos=True)}."
            )
        else:
            partes.append(
                f"El filtro de la media de 200 sesiones NO aporta: sin él la "
                f"esperanza sube a {fmt_pct(otra, 2, signo=True, en_puntos=True)}. Conviene revisarlo."
            )

    partes.append(
        f"Racha perdedora más larga: {resultado['racha_perdedora']} "
        f"{plural(resultado['racha_perdedora'], 'operación seguida', 'operaciones seguidas')}. "
        "Si no aguantarías eso, el sistema no es para ti aunque gane."
    )
    return " ".join(partes)


def _backtest_verdict(n: int, reliable_buckets: int, hit_rate: float | None) -> str:
    """Lectura honesta del backtest. No maquilla un resultado pobre."""
    if n == 0:
        return (
            "Sin observaciones. El universo no tiene histórico suficiente para "
            "validar nada; el modelo no puede publicar probabilidades."
        )
    if reliable_buckets == 0:
        return (
            f"{n} observaciones, ninguna categoría con muestra suficiente. El "
            "modelo sigue SIN calibrar: cualquier probabilidad sería ruido. "
            "Amplía el universo o el periodo."
        )
    if hit_rate is not None and 0.45 <= hit_rate <= 0.55:
        return (
            f"Tasa de acierto global {fmt_pct(hit_rate, 0)} sobre {n} observaciones: "
            "indistinguible de lanzar una moneda. El modelo NO demuestra tener "
            "capacidad de ordenar el universo."
        )
    return (
        f"Tasa de acierto global {fmt_pct(hit_rate, 0)} sobre {n} observaciones "
        f"({reliable_buckets} categorías con muestra suficiente). Ojo: con "
        "universos pequeños y pocos rebalanceos, este resultado tiene mucha "
        "varianza — repítelo con otro universo antes de darlo por bueno."
    )


@router.post("/{symbol}/explain")
def explain(
    symbol: SimboloRuta,
    payload: dict = Body(...),
    llm: LLMProvider | None = Depends(get_llm),
    session: Session = Depends(get_session),
):
    """Explicación por IA de una señal ya calculada (bajo demanda)."""
    if llm is None:
        raise HTTPException(
            status_code=503,
            detail="Capa de IA no configurada: añade ANTHROPIC_API_KEY en .env",
        )
    signal = payload.get("signal")
    if not signal or signal.get("score") is None:
        raise HTTPException(status_code=422, detail="Señal sin puntuación que explicar")
    try:
        result = explain_signal(llm, signal, payload.get("context") or {})
    except LLMUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    session.add(
        LlmOutput(
            kind="signal_explanation",
            content_md=result["content_md"],
            model=result["model"],
        )
    )
    session.commit()
    return result
