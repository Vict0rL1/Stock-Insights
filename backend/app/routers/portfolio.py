"""Watchlist, portafolio y alertas (Fase 5). Todo local, todo tuyo."""

from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import datos, desdoblamientos, vigilancia
from app import punto_en_el_tiempo as pit
from app.analysis import alertas, fx, historial as hist, portfolio_risk
from app.analysis.decision import (
    CIERRES_VOL,
    _stop_pct,
    clase_del_simbolo,
    stop_en_rejilla,
    stop_perforado,
    vol_diaria_pct,
)
from app.analysis.decision import stop_guardado as stop_guardado_del_lote
from app.analysis.risk_budget import presupuesto_de_riesgo
from app.analysis.sizing import con_caida_esperada, peor_ventana
from app.analysis.portfolio import (
    allocation_weights,
    concentration_warning,
    portfolio_summary,
    position_metrics,
    tecleado_sin_ajustar,
)
from app.cache.cache import MarketDataService
from app.config import CACHE_TTL_SECONDS, settings
from app.db.engine import get_session
from app.db.models import (
    Alert,
    ApiCache,
    Instrument,
    Position,
    Thesis,
    Watchlist,
    WatchlistItem,
)
from app.deps import get_service
from app.etiquetas import lista_en_texto, nombre_de_pais
from app.formato import decimales_precio, fmt_dinero, fmt_fecha, fmt_frente, fmt_num, fmt_precio, plural
from app.instrumentos import buscar_instrumento
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.simbolos import Simbolo, con_punto, validar_simbolo

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])
watchlist_router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])




def get_or_create_instrument(session: Session, symbol: str, service=None) -> Instrument:
    """Busca el instrumento; si no existe lo crea, enriqueciéndolo con el
    perfil si está en caché o disponible (sin romper si la API falla).

    Una clase de acción se da de alta como la escribe la lista del día («BRK.B»): con
    «BRK-B» en cartera, la lista no la reconocía y podía decir «Comprar» de algo que ya
    tienes (24 dic). La que ya esté anotada de la otra forma se usa tal cual."""
    symbol = validar_simbolo(symbol)
    instrument = buscar_instrumento(session, symbol)
    if instrument is not None:
        return instrument

    symbol = con_punto(symbol)
    instrument = Instrument(symbol=symbol)
    if service is not None:
        _rellenar_perfil(instrument, service)
    session.add(instrument)
    try:
        session.commit()
    except IntegrityError:
        # Otra petición lo creó mientras se pedía el perfil: con un doble clic en
        # «Anotar compra» de una empresa nueva, la segunda acababa en un 500 aunque
        # la compra quedara guardada (24 dic). Está hecho, que es lo que se pedía.
        session.rollback()
        return session.execute(select(Instrument).where(Instrument.symbol == symbol)).scalar_one()
    return instrument


def _rellenar_perfil(instrument: Instrument, service) -> bool:
    """Nombre, sector y moneda del perfil, sin pisar lo que ya se sabía. False si
    las fuentes fallaron: entonces hay que volver a intentarlo."""
    try:
        profile = service.get("profile", symbol=instrument.symbol)
    except DataNotFoundError:
        return True  # ninguna fuente lo tiene: es una respuesta
    except AllProvidersFailedError:
        return False
    instrument.name = instrument.name or profile.get("name")
    instrument.sector = instrument.sector or profile.get("sector")
    # La moneda venía en el perfil y se tiraba, mientras la cotización
    # de Finnhub —el primer proveedor— no la trae nunca.
    instrument.currency = instrument.currency or _moneda_legible(profile.get("currency"))
    return True


# Cuándo se intentó por última vez el perfil de cada símbolo que sigue sin él.
_perfil_intentado: dict[str, float] = {}
REINTENTAR_PERFIL_SEGUNDOS = 3600


def _completar_perfiles(session: Session, service, instrumentos: list[Instrument]) -> None:
    """Pide el perfil que no llegó al anotar la compra.

    Solo se pedía al crear el instrumento: con la fuente caída justo entonces
    (Yahoo dando 401), Apple se quedaba «Sin clasificar» para siempre, y el riesgo
    por sector la metía en el mismo grupo que un bitcoin (datos reales, 24 dic).
    Uno por visita como mucho y no más de uno por hora y símbolo: la cartera no
    puede tardar por un dato que no decide nada."""
    ahora = time.monotonic()
    for i in instrumentos:
        if i.name is None and i.sector is None and (
            i.symbol not in _perfil_intentado or ahora - _perfil_intentado[i.symbol] > REINTENTAR_PERFIL_SEGUNDOS
        ):
            _perfil_intentado[i.symbol] = ahora
            if _rellenar_perfil(i, service) and i.name is not None:
                session.commit()
            return



# Una copia caducada de más de un día ya no es «unas horas»: el margen de
# rescate de la caché llega a 7 días, y tras cinco sesiones de caída el stop de
# la cartera (medido con la copia vieja) daba perforado y el de la ficha no
# (revisión 9).
VENCIDO_MAX_SEGUNDOS = 24 * 3600
SESIONES_HISTORICO = 252


def _edad_segundos(cache, payload: dict) -> float:
    """Cuánto hace que se descargó una entrada de la caché (0 si no lo dice)."""
    if payload.get("antiguedad_segundos") is not None:
        return float(payload["antiguedad_segundos"])
    instante = pit.marca(payload.get("fetched_at"))
    if not instante or not instante[1]:
        return 0.0
    ahora = getattr(cache, "_now", None)
    return ((ahora() if callable(ahora) else datetime.now(timezone.utc)) - instante[0]).total_seconds()


def _copias_cacheadas(service: MarketDataService, symbol: str) -> dict[str, list[dict]]:
    """Las copias guardadas de un símbolo que valen ahora, sin descargar nada:
    «año», el histórico de un año vigente o el mismo caducado hace menos de un
    día, y «largo», el que baja la propia Cartera para el riesgo, si se descargó
    hace menos de un día. El largo vive 7 días en la caché, y antes de la copia
    de un año de hace 7 h se servía uno de hace 6 días: la Cartera daba el stop
    perforado y la ficha no (revisión 10). El largo solo se lee si no hay copia
    de un año."""
    cache = getattr(service, "cache", None)
    if cache is None:
        return {}
    copias: dict[str, list[dict]] = {}
    params = {"symbol": symbol, "interval": "1day", "outputsize": SESIONES_HISTORICO}
    vigente = cache.get("price_history", params)
    if vigente and vigente.get("bars"):
        copias["año"] = vigente["bars"]
    else:
        vencido = getattr(cache, "get_vencido", None)
        copia = vencido("price_history", params) if vencido is not None else None
        if copia and copia.get("bars") and _edad_segundos(cache, copia) <= VENCIDO_MAX_SEGUNDOS:
            copias["año"] = copia["bars"]
    if not copias:
        largo = cache.get("price_history_long", {"symbol": symbol})
        if largo and largo.get("bars") and _edad_segundos(cache, largo) <= VENCIDO_MAX_SEGUNDOS:
            copias["largo"] = largo["bars"]
    return copias


def _historico_cacheado(service: MarketDataService, symbol: str) -> list[dict]:
    """Las barras diarias guardadas de un símbolo, del último año y sin
    descargar nada, de la copia más reciente que tenga como mucho un día
    (`_copias_cacheadas`): la de un año antes que el largo. Las mismas copias
    para el stop, el estrés y el minigráfico: con lectores distintos, la misma
    fila tenía el stop medido y salía «sin histórico» en el estrés (revisión 9).
    El estrés no se queda en el año (`_series_cacheadas`)."""
    copias = _copias_cacheadas(service, symbol)
    return (copias.get("año") or copias.get("largo") or [])[-SESIONES_HISTORICO:]


def _barras_hasta(history: dict | None, abierta: datetime) -> list[dict]:
    """Las barras que se conocían en `abierta` (`pit.barra_disponible`)."""
    return [b for b in (history or {}).get("bars") or []
            if pit.barra_disponible(b.get("ts"), abierta, (history or {}).get("as_of"))]


def _volatilidad_de(
    service: MarketDataService, symbol: str, *, descargar: bool = False, abierta: datetime | None = None
) -> float | None:
    """Volatilidad diaria del stop, del mismo histórico que la ficha.

    Al listar no descarga nada (sería una llamada por posición cada vez que se
    abre la cartera): lo que haya guardado (`_historico_cacheado`). Con solo la
    caché vigente, pasadas las 6 h del histórico el stop caía al punto medio de
    la clase: 83,5 en la cartera y 75,0 en la ficha con la misma posición
    (revisión 8). Al ABRIR una posición sí descarga, una vez: ese stop se congela
    y después no se puede bajar. Un rescate de las fuentes caídas (`viejo`) vale
    solo con la misma antigüedad que acepta el listado: rechazar uno de hace
    7 h congelaba el punto medio de la clase en vez de una medida (revisión 10).

    `abierta`: con una apertura atrasada, solo los cierres que se conocían
    entonces; con los de hoy, un lote abierto hace 100 días en calma recibía el
    stop de la agitación de después (75,0 en vez de 92,0; revisión 9). Si el
    año de histórico no deja antes de esa fecha la ventana entera del stop
    (`CIERRES_VOL`), del histórico largo: más allá del año siempre salía el
    punto medio (revisión 10), y con la apertura de hace 9 a 11 meses se
    congelaba un stop medido con 20 retornos, 92,0 en vez del 80,5 de los 63
    cierres de entonces (revisión 11).

    None si no hay histórico: el stop cae entonces al punto medio de su clase, y
    quien llama lo dice (`stop_por_clase`).
    """
    if not descargar:
        return vol_diaria_pct([b["close"] for b in _historico_cacheado(service, symbol) if b.get("close")])
    try:
        history = service.get("price_history", symbol=symbol, interval="1day", outputsize=SESIONES_HISTORICO)
    except (DataNotFoundError, AllProvidersFailedError):
        history = None
    if (history or {}).get("estado") == "viejo" and (history.get("antiguedad_segundos") or 0) > VENCIDO_MAX_SEGUNDOS:
        history = None
    bars = (history or {}).get("bars") or []
    if abierta is not None:
        bars = _barras_hasta(history, abierta)
    cierres = [b["close"] for b in bars if b.get("close")]
    if abierta is not None and len(cierres) < CIERRES_VOL:
        try:
            largo = service.get("price_history_long", symbol=symbol)
        except (DataNotFoundError, AllProvidersFailedError):
            largo = None
        del_largo = [b["close"] for b in _barras_hasta(largo, abierta) if b.get("close")]
        if len(del_largo) > len(cierres):
            cierres = del_largo
    return vol_diaria_pct(cierres)


def stop_del_lote(service: MarketDataService, symbol: str, stop_guardado, coste,
                  provisional: bool | None = None) -> dict:
    """El stop de UN lote abierto: el del Portafolio y el del repaso de Hoy.

    El stop FIJADO al abrir manda, leído en la rejilla hacia arriba
    (`decision.stop_guardado`). Solo los lotes sin stop guardado (los anteriores
    a ese cambio) y los de stop provisional lo recalculan desde SU coste, con la
    MISMA regla que la vista Hoy (`_stop_pct` y la volatilidad del histórico
    guardado), y se marca. Sin coste (0: un regalo, un spin-off) no hay stop
    anclado a él, como al abrirla; se servía 0,0 «punto medio de su clase»
    (revisión 9).

    `provisional`: la columna del lote (`positions.stop_provisional`). Un lote
    abierto sin histórico tenía congelado el punto medio de su clase; ahora ese
    stop es provisional y se recalcula aquí, con el histórico cuando lo haya
    (decisión de Victor, 30 nov). `stop_provisional` lo dice.

    Antes esto vivía dentro de `get_portfolio` y Hoy hacía otra cuenta con el
    stop agregado de los lotes (el más alto de los fijados, ignorando los que no
    tenían): un lote viejo sin stop y coste 130 estaba perforado a 104 en el
    Portafolio y Hoy decía «por encima» con el stop 70 del otro lote (revisión 13).
    """
    clase = clase_del_simbolo(symbol)
    leido = stop_guardado_del_lote(stop_guardado, coste, clase, provisional)
    stop_fijado = leido["stop"]
    vol = None
    if stop_fijado is not None:
        stop = stop_fijado
    elif coste and coste > 0:
        vol = _volatilidad_de(service, symbol)
        stop = datos.redondear_precio(coste * (1 - _stop_pct(vol, clase) / 100))
    else:
        stop = None
    return {
        "stop": stop,
        "stop_fijado_al_abrir": stop_fijado is not None,
        # Recalculado sin histórico: el punto medio de su clase, no un stop
        # medido. Fijarlo así sería congelar un supuesto (revisión 8).
        "stop_por_clase": stop_fijado is None and stop is not None and vol is None,
        # Abierto sin histórico: su stop no se fijó, se recalcula (decisión de
        # Victor, 30 nov). Mientras siga sin histórico, `stop_por_clase` también.
        "stop_provisional": leido["provisional"],
    }


def _series_cacheadas(
    service: MarketDataService, symbols: list[str]
) -> tuple[dict[str, list[tuple[date, float]]], list[str], dict[str, str]]:
    """Cierres diarios de la caché, para estresar la cartera. Nunca descarga.

    El tramo final, de las mismas copias que el stop (`_historico_cacheado`):
    si no hay ninguna que valga ahora, esa posición no entra en el estrés en vez
    de gastar una llamada por posición cada vez que se abre el portafolio, y se
    nombra. `peor_ventana` solo cruza fechas comunes, así que una posición
    ausente encoge el histórico compartido pero no lo falsea.

    Lo anterior, del largo mientras siga en la caché (`_cierres_empalmados`):
    con 252 sesiones como mucho, la ventana de 12 meses (que pide más de 252)
    no cabía nunca (revisión 12, visual); y con el largo solo si se descargó
    hace menos de un día, al día siguiente de «Descargar histórico completo»
    desaparecía «Peor 12 meses» y la nota decía «solo hay guardado el último
    año» con 700 sesiones guardadas, que Cartera seguía usando (revisión 13).

    Devuelve también las posiciones medidas sin ningún largo guardado (son las
    que acortan el histórico común, y la nota lo dice) y el motivo de las que
    tienen el largo pero ninguna copia reciente con que acabar la serie.
    """
    salida: dict[str, list[tuple[date, float]]] = {}
    sin_largo: list[str] = []
    motivos: dict[str, str] = {}
    for symbol in symbols:
        todos, recientes, con_largo = _cierres_empalmados(service, symbol)
        if not recientes:
            if todos:
                # Una serie que acaba hace días cortaría a todas las demás en esa
                # fecha (`peor_ventana` cruza fechas comunes): fuera, y con su
                # porqué, no «sin histórico guardado» con años guardados.
                motivos[symbol] = (
                    f"su histórico largo guardado acaba el {fmt_fecha(todos[-1][0])} y no hay copia de su "
                    "último año de hace menos de un día: se refresca al abrir su ficha"
                )
            continue
        if len(todos) >= 60:
            salida[symbol] = todos
            if not con_largo:
                sin_largo.append(symbol)
    return salida, sin_largo, motivos


def _puntos(barras: list[dict] | None, campo: str = "close") -> list[tuple[date, float]]:
    """(fecha, cierre) en orden, sin las barras sin cierre o sin fecha legible."""
    puntos = []
    for bar in barras or []:
        cierre, ts = bar.get(campo), bar.get("ts")
        if not cierre or not ts:
            continue
        try:
            puntos.append((date.fromisoformat(str(ts)[:10]), float(cierre)))
        except ValueError:
            continue
    return sorted(puntos)


def _cierres_empalmados(
    service: MarketDataService, symbol: str
) -> tuple[list[tuple[date, float]], list[tuple[date, float]], bool]:
    """(todos los cierres, los recientes, si hay largo guardado), sin descargar.

    Los recientes salen del mismo lector que el stop (`_historico_cacheado`):
    nunca una copia de días. El largo vive 7 días en la caché y solo aporta lo
    anterior a los recientes; sin recientes, «todos» es el largo entero y quien
    llama decide si le vale (Opciones lo usa para los resultados de hace dos
    años; el estrés no, porque acabaría hace días).

    En la costura, lo anterior se lleva a la escala de los recientes con el
    cierre de una sesión que está en las dos copias: el largo (Yahoo) viene
    ajustado por dividendos y el año puede venir de Twelve Data, que no; y un
    split entre una descarga y otra parte la serie por la mitad. Empalmado sin
    más, la costura era un salto de precio que no ocurrió, y el estrés lo leía
    como una caída. Multiplicar un tramo entero por una constante no cambia
    ninguno de sus rendimientos, que es lo único que miden el estrés y Opciones.
    """
    cache = getattr(service, "cache", None)
    recientes = _puntos(_historico_cacheado(service, symbol))
    largo = _puntos((cache.get("price_history_long", {"symbol": symbol}) or {}).get("bars")) if cache else []
    if not recientes:
        return largo, [], bool(largo)
    desde = recientes[0][0]
    anteriores = [p for p in largo if p[0] < desde]
    del_largo = dict(largo)
    comun = next(((d, v) for d, v in recientes if del_largo.get(d)), None)
    # Sin ninguna sesión en común (no pasa con un largo de menos de 7 días y
    # un año de recientes) no hay con qué medir la escala: se empalma tal cual.
    factor = comun[1] / del_largo[comun[0]] if comun else 1.0
    return [(d, v * factor) for d, v in anteriores] + recientes, recientes, bool(largo)


def _cobertura_estres(pesos: dict[str, float], series: dict[str, list], motivos: dict[str, str] | None = None) -> dict:
    """Qué parte del dinero entra en el estrés y qué posiciones se quedan fuera,
    cada una con su motivo (`motivos`; por defecto, sin histórico guardado).

    `peor_ventana` repondera sobre las que tienen serie: con XYZ (el 91 % del
    dinero) sin histórico en caché, la «peor caída» era la de AAA sola y la
    respuesta no nombraba a XYZ (revisión 8). El estrés de crisis ya decía qué
    fracción cubre y qué falta; este también. Sin ninguna medida no hay «resto»
    que reponderar (revisión 9).
    """
    motivos = motivos or {}
    total = sum(pesos.values())
    fuera = sorted(s for s in pesos if s not in series)
    if not total:
        return {"cobertura_peso": None, "sin_historico": fuera, "aviso_sin_historico": None}
    cubierto = sum(v for s, v in pesos.items() if s in series) / total
    aviso = None
    if fuera:
        cuales = "; ".join(
            f"{s}, {motivos.get(s, 'sin histórico guardado (o con menos de 60 sesiones)')}" for s in fuera[:5]
        )
        if not cubierto:
            aviso = f"No mide ninguna posición: {cuales}."
        else:
            aviso = (
                f"Mide solo el {fmt_frente(cubierto, 1, pct=True)} del dinero: "
                f"{plural(len(fuera), 'queda fuera', 'quedan fuera')} {cuales}. El resto se repondera como si "
                "fuera toda la cartera: la caída es la de esa parte, no la tuya."
            )
    return {"cobertura_peso": round(cubierto, 4), "sin_historico": fuera, "aviso_sin_historico": aviso}


PUNTOS_SPARK = 32


def _spark_cacheado(
    service: MarketDataService, symbol: str, sesiones: int = 252
) -> list[float] | None:
    """Un año de precio en 32 puntos, SOLO de lo que ya está en caché.

    La forma del año dice de un vistazo si una posición viene de subida o de
    caída, que es lo que una columna de «P&L %» no cuenta: un +4 % que viene de
    un +30 % y otro que viene de un −20 % se leen igual en la tabla y no son lo
    mismo.

    Nunca descarga. El histórico ya lo bajan Cartera y el estrés, así que esto
    es gratis; si no está, la fila sale sin gráfico en vez de costar una llamada
    por posición cada vez que abres el portafolio.
    """
    # El mismo lector que el stop y el estrés (revisión 10).
    cierres = [float(b["close"]) for b in _historico_cacheado(service, symbol) if b.get("close")][-sesiones:]
    if len(cierres) < PUNTOS_SPARK:
        return None
    paso = (len(cierres) - 1) / (PUNTOS_SPARK - 1)
    # `redondear_precio`, como el minigráfico de Yahoo: con `round(x, 2)`, una
    # posición de céntimos que caía de 0,004 a 0,003 eran 32 ceros, una línea
    # plana y en verde (revisión de A1).
    return [datos.redondear_precio(cierres[round(i * paso)]) for i in range(PUNTOS_SPARK)]


def _precio_y_divisa(service: MarketDataService, symbol: str) -> tuple[float | None, str | None]:
    """El precio Y la moneda en que está.

    La cotización siempre trajo `currency` y este módulo se quedaba solo con el
    precio, así que la cartera sumaba dólares canadienses con estadounidenses
    como si fueran lo mismo. El dato estaba; faltaba leerlo.
    """
    precio, moneda, _ = _cotizacion(service, symbol)
    return precio, moneda


def _cotizacion(service: MarketDataService, symbol: str) -> tuple[float | None, str | None, dict]:
    """Precio, moneda y ESTADO del dato. El estado se tiraba: la cartera sumaba
    precios rescatados de caché hace once minutos sin decirlo en ninguna parte.
    También de qué fuente: el repaso de Hoy escribe de dónde sale cada precio
    (revisión 13)."""
    try:
        q = service.get("quote", symbol=symbol)
    except (DataNotFoundError, AllProvidersFailedError):
        return None, None, {"estado": "desconocido", "antiguedad_segundos": None}
    return q.get("price"), q.get("currency"), {
        "estado": q.get("estado", "valido"),
        "antiguedad_segundos": q.get("antiguedad_segundos"),
        "publicado": q.get("as_of"),
        # Cuándo se pidió, que no es cuándo fue: de noche, la hora del precio es la
        # del último cruce (`contexto_cartera.precios_del_lote`).
        "obtenido": q.get("fetched_at"),
        "fuente": q.get("source"),
        # Con el aviso de la caché: «no ha vuelto a cotizar», no «las fuentes fallaron».
        **({"ya_no_cotiza": True, "aviso": q.get("aviso")} if q.get("ya_no_cotiza") else {}),
    }


def _realizado_en_base(cerradas: list[dict], series: dict) -> tuple[float | None, list[str]]:
    """P&L realizado en la base: lo cobrado al tipo del día de VENTA menos lo
    pagado al tipo del día de COMPRA.

    Convertir el beneficio local a un solo tipo tampoco valdría: se perdería lo
    que movió el cambio entre la compra y la venta, que es dinero ganado o
    perdido igual que el de la acción.
    """
    total, fuera, alguna = 0.0, [], False
    for p in cerradas:
        pnl, moneda = datos.numero(p.get("realized_pnl")), p.get("currency")
        if pnl is None:
            continue
        if moneda is None:
            fuera.append(p["symbol"])
            continue
        if moneda == fx.BASE:
            p["realized_pnl_base"] = pnl
        else:
            serie = fx.puntos_en_banda(moneda, series.get(moneda))
            fechas, valores = [f for f, _ in serie], [v for _, v in serie]
            try:
                t_compra = hist._vigente(fechas, valores, date.fromisoformat(p["opened_at"][:10]))
                t_venta = hist._vigente(fechas, valores, date.fromisoformat(p["closed_at"][:10]))
            except ValueError:
                t_compra = t_venta = None
            if not t_compra or not t_venta:
                fuera.append(p["symbol"])
                continue
            coste = p["quantity"] * p["cost_basis"]
            p["realized_pnl_base"] = (coste + pnl) / t_venta - coste / t_compra
        total += p["realized_pnl_base"]
        alguna = True
    return (round(total, 2) if alguna else None), fuera


def _coste_al_tipo_de_compra(posiciones: list[dict], series: dict) -> None:
    """Convierte lo invertido al tipo VIGENTE EL DÍA DE COMPRA, no al de hoy.

    Con el tipo de hoy, la ganancia o pérdida cambiaria desde la compra se
    borraba del P&L: si compraste con el dólar a 1,25 CAD y hoy está a 1,37, el
    dólar canadiense se ha depreciado y ese dinero se ha perdido — pero el P&L
    en dólares no lo enseñaba. Ahora el coste sale del tipo de aquel día y el
    efecto divisa se da aparte en `efecto_divisa_base`.

    Si la serie no llega a la fecha de compra, se queda el tipo de hoy y se
    marca `coste_al_tipo_de_hoy`: mejor un P&L que se sabe aproximado que uno
    que parece exacto.
    """
    for p in posiciones:
        moneda = p.get("currency")
        if moneda == fx.BASE or p.get("invested") is None or p.get("invested_base") is None:
            continue
        serie = fx.puntos_en_banda(moneda, series.get(moneda))
        tipo = None
        try:
            abierto = date.fromisoformat(str(p.get("opened_at"))[:10])
            tipo = hist._vigente([f for f, _ in serie], [v for _, v in serie], abierto)
        except ValueError:
            abierto = None
        if not tipo:
            p["efecto_divisa_base"] = None
            p["coste_al_tipo_de_hoy"] = True
            continue
        al_tipo_de_hoy = p["invested_base"]
        p["invested_base"] = p["invested"] / tipo
        p["efecto_divisa_base"] = al_tipo_de_hoy - p["invested_base"]
        p["coste_al_tipo_de_hoy"] = False
        p["tipo_de_compra"] = {"por_usd": tipo, "fecha": abierto.isoformat()}


def _utc_iso(cuando) -> str | None:
    """ISO con zona SIEMPRE. SQLite la pierde al guardar, y sin marcarla el
    navegador lee el instante como hora local: una compra a medianoche UTC
    cambiaba de DÍA en husos negativos. Mismo fallo que en las alertas."""
    utc = alertas.como_utc(cuando)
    return utc.isoformat() if utc else None


def _tecleado(valor: float) -> str:
    """Un precio que escribió la persona, para repetírselo en un mensaje: hasta
    cuatro decimales, como siempre, y los que haga falta por debajo de 1. Con
    `fmt_num(…, 4)`, un stop de 0,00004 se repetía como «0» («No se puede bajar
    el stop de 0 a 0»; revisión de A1)."""
    return fmt_num(valor, max(4, decimales_precio(valor)), ceros=False)


def _moneda_segura(valor) -> str | None:
    try:
        return fx.normalizar(valor)
    except fx.SinTipo:
        return None


def _divisa_de_cerrada(divisa: str | None) -> dict:
    """La divisa de una posición cerrada y, si no se puede convertir, por qué.

    Una cerrada en peniques salía «moneda desconocida», cuando se sabe cuál es:
    lo que no se puede es convertirla (revisión de A3). Queda fuera del realizado
    en la base (`_realizado_en_base`: no hay tipo para «GBX») con su motivo."""
    try:
        return {"currency": fx.normalizar(divisa), "sin_convertir": None}
    except fx.SinTipo as exc:
        return {"currency": fx.codigo(divisa), "sin_convertir": str(exc)}


def _moneda_legible(valor) -> str | None:
    return fx.codigo(valor)


def _resolver_divisa(
    session: Session, service: MarketDataService, instrument: Instrument, cotizada: str | None
) -> str | None:
    """La moneda de una posición, con lo que ya se sabe antes que suponiendo.

    Orden: la cotización → la guardada en el instrumento → el perfil. Lo que se
    aprende se guarda en `Instrument.currency`, que existía y nunca se rellenaba.

    Si nada la dice, devuelve None, y la posición queda FUERA de los totales.
    Antes se suponía dólar, y Finnhub —el primer proveedor de cotizaciones— no
    devuelve la moneda nunca: una acción canadiense se sumaba en dólares
    canadienses como si fueran estadounidenses, sin un aviso.
    """
    moneda = _moneda_legible(cotizada) or _moneda_legible(instrument.currency)
    if moneda is None:
        try:
            moneda = _moneda_legible(service.get("profile", symbol=instrument.symbol).get("currency"))
        except (DataNotFoundError, AllProvidersFailedError):
            moneda = None
    if moneda and instrument.currency != moneda:
        instrument.currency = moneda
        session.commit()
    return moneda


def _price_of(service: MarketDataService, symbol: str) -> float | None:
    return _precio_y_divisa(service, symbol)[0]


def _directorio_de_datos() -> Path:
    """Donde vive lo local y tuyo: junto a la base de datos, fuera del repo."""
    return Path(settings.database_path).parent


def tipos_de_cambio(service: MarketDataService, monedas: set[str], ahora: datetime) -> dict[str, dict]:
    """Tipos de FRED para las monedas que hay en la cartera, y solo esas, en `ahora`.

    FRED es gratis y sin límite práctico, y el TTL de `macro` es de 24 h: una
    llamada por divisa y día. El dólar no necesita tipo — es la pata común— y
    las monedas sin serie configurada no se piden.
    """
    salida: dict[str, dict] = {}
    desde = fx.inicio_de_ventana(ahora)
    for moneda in sorted(monedas):
        if moneda == fx.BASE or moneda not in fx.SERIES:
            continue
        try:
            payload = service.get("macro", series_id=fx.SERIES[moneda]["serie"], start=desde)
            salida[moneda] = fx.tipo_desde_observaciones(moneda, payload.get("points") or [], ahora,
                                                         payload.get("as_of"), payload.get("source"))
        except (DataNotFoundError, AllProvidersFailedError, fx.SinTipo) as exc:
            # Sin tipo no se convierte y la posición queda fuera del total, con
            # su motivo. Inventar una paridad sería el error que esto evita.
            salida[moneda] = {"por_usd": None, "error": str(exc)[:200]}
    return salida


# ---------------------------------------------------------------------------
# Watchlist
# ---------------------------------------------------------------------------


class TesisEnLinea(BaseModel):
    """La tesis que se escribe EN EL MOMENTO de añadir algo al libro.

    Va aquí y no en un formulario aparte porque el único momento en que uno tiene
    clara la razón es justo cuando decide. Una semana después, «me pareció
    barata» es todo lo que queda.
    """

    title: str = Field(min_length=1, max_length=256)
    body_md: str = Field(min_length=1, description="Por qué")
    invalidation_criteria: str | None = Field(
        None, description="Qué tendría que pasar para cambiar de opinión"
    )


class WatchlistAdd(BaseModel):
    symbol: Simbolo
    notes: str | None = None
    tesis: TesisEnLinea | None = None


def _guardar_tesis(
    session: Session, instrument_id: int, tesis: "TesisEnLinea | None"
) -> int | None:
    """Guarda la tesis escrita al añadir algo al libro.

    No se obliga: alguien puede estar anotando una posición que ya tenía, y
    bloquearla por no escribir un párrafo solo conseguiría que dejara de anotar.
    Lo que sí se hace es CONTAR las que no la tienen y decirlo en voz alta
    (`/api/theses/sin-tesis`), que informa sin estorbar.
    """
    if tesis is None:
        return None
    record = Thesis(
        instrument_id=instrument_id,
        title=tesis.title,
        body_md=tesis.body_md,
        invalidation_criteria=tesis.invalidation_criteria,
    )
    session.add(record)
    session.flush()
    return record.id


def _default_watchlist(session: Session) -> Watchlist:
    watchlist = session.execute(
        select(Watchlist).where(Watchlist.name == "Principal")
    ).scalar_one_or_none()
    if watchlist is None:
        watchlist = Watchlist(name="Principal")
        session.add(watchlist)
        session.commit()
    return watchlist


@watchlist_router.get("")
def get_watchlist(
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    watchlist = _default_watchlist(session)
    items = session.execute(
        select(WatchlistItem, Instrument)
        .join(Instrument, WatchlistItem.instrument_id == Instrument.id)
        .where(WatchlistItem.watchlist_id == watchlist.id)
    ).all()
    rows = []
    for item, instrument in items:
        quote = None
        try:
            quote = service.get("quote", symbol=instrument.symbol)
        except (DataNotFoundError, AllProvidersFailedError):
            pass
        rows.append(
            {
                "id": item.id,
                "symbol": instrument.symbol,
                "name": instrument.name,
                "sector": instrument.sector,
                "notes": item.notes,
                "added_at": _utc_iso(item.added_at),
                "quote": quote,
                "spark": _spark_cacheado(service, instrument.symbol),
            }
        )
    return {"name": watchlist.name, "items": rows}


@watchlist_router.post("")
def add_to_watchlist(
    body: WatchlistAdd,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    watchlist = _default_watchlist(session)
    instrument = get_or_create_instrument(session, body.symbol, service)
    existing = session.execute(
        select(WatchlistItem).where(
            WatchlistItem.watchlist_id == watchlist.id,
            WatchlistItem.instrument_id == instrument.id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"{instrument.symbol} ya está en la watchlist")
    item = WatchlistItem(
        watchlist_id=watchlist.id, instrument_id=instrument.id, notes=body.notes
    )
    session.add(item)
    thesis_id = _guardar_tesis(session, instrument.id, body.tesis)
    session.commit()
    return {"id": item.id, "symbol": instrument.symbol, "thesis_id": thesis_id}


@watchlist_router.delete("/{item_id}")
def remove_from_watchlist(item_id: int, session: Session = Depends(get_session)):
    item = session.get(WatchlistItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Elemento no encontrado")
    session.delete(item)
    session.commit()
    return {"deleted": item_id}


# ---------------------------------------------------------------------------
# Posiciones
# ---------------------------------------------------------------------------


# `allow_inf_nan=False` en todo importe que entra. `gt=0` ya paraba NaN (porque
# `NaN > 0` es False), pero dejaba pasar `Infinity`, que el `json` de Python lee
# sin quejarse: una posición de infinitas acciones hacía infinito el valor, el
# peso y el riesgo de toda la cartera.
VENTANA_DUPLICADO = timedelta(minutes=10)


# Por qué no se acepta una fecha futura.
_AUN_NO = {
    "apertura": "Una compra que aún no ha ocurrido descoloca la curva histórica y el tipo de cambio de compra.",
    "venta": "Una venta que aún no ha ocurrido dejaría de vigilar el stop de lo que todavía tienes.",
}


def _fecha_de_apertura(valor: str | None, que: str = "apertura") -> datetime | None:
    """ISO (fecha o fecha y hora). Sin zona = UTC. Futura = error. También la de
    una venta (`que`), con la misma lectura."""
    if valor is None:
        return None
    try:
        fecha = datetime.fromisoformat(valor)
    except ValueError:
        raise ValueError(
            f"Fecha de {que} ilegible: {valor!r}. Usa el formato AAAA-MM-DD."
        ) from None
    if fecha.tzinfo is None:
        fecha = fecha.replace(tzinfo=timezone.utc)
    if fecha.year < 1970:
        # «26» en el campo de fecha llega como 0026: se guardaba, el stop quedaba
        # provisional por falta de histórico «de entonces» y el recorrido de la
        # cartera empezaba el primer día que hubiera (24 dic).
        raise ValueError(f"El {fmt_fecha(fecha.date())} es de antes de 1970: escribe el año con sus cuatro cifras.")
    ahora = datetime.now(timezone.utc)
    if len(valor) == 10 and fecha.date() == ahora.date() + timedelta(days=1):
        # El día suelto de mañana en UTC solo puede ser el hoy de alguien al este:
        # en Madrid, de 00:00 a 01:00, su fecha de hoy daba 422 aquí y 200 en el
        # efectivo. Cuenta como hoy, como allí (revisión 4).
        return ahora
    if fecha > ahora + timedelta(minutes=5):
        raise ValueError(
            f"La fecha de {que} está en el futuro (hoy, en UTC, es el {fmt_fecha(ahora.date())}). {_AUN_NO[que]}"
        )
    # El margen es por el reloj de quien llama: guardada unos minutos en el
    # futuro, la posición no existía para el análisis ni para el riesgo durante
    # esos minutos (revisión 3, hermano del efectivo). En UTC antes de guardar:
    # SQLite pierde la zona y una hora con +02:00 se releía dos horas en el
    # futuro, fuera del análisis y del antiduplicado (revisión 5).
    return min(fecha.astimezone(timezone.utc), ahora)


class PositionCreate(BaseModel):
    symbol: Simbolo
    quantity: float = Field(gt=0, allow_inf_nan=False)
    cost_basis: float = Field(ge=0, allow_inf_nan=False, description="Coste por acción")
    opened_at: str | None = None
    tesis: TesisEnLinea | None = None
    # Comprar otra vez lo mismo, a la misma cantidad y precio, existe. Pero es
    # mucho más probable que sea un doble clic: se pide confirmarlo.
    confirmar_duplicado: bool = False
    # Opcional: si no se da, se calcula con la volatilidad del día de apertura y
    # se CONGELA. Tiene que estar por debajo del coste: un stop por encima no
    # protege de una caída, y uno de cero no es un stop.
    stop: float | None = Field(None, gt=0, allow_inf_nan=False)

    @field_validator("opened_at")
    @classmethod
    def _fecha_valida(cls, v: str | None) -> str | None:
        _fecha_de_apertura(v)
        return v

    @field_validator("stop")
    @classmethod
    def _stop_bajo_el_coste(cls, v: float | None, info) -> float | None:
        coste = info.data.get("cost_basis")
        if v is not None and coste is not None and v >= coste:
            raise ValueError(
                f"El stop ({_tecleado(v)}) tiene que estar por debajo del coste ({_tecleado(coste)}): "
                "un stop por encima no protege de ninguna caída."
            )
        return v


def _fecha_de_venta(valor: str | None) -> datetime | None:
    fecha = _fecha_de_apertura(valor, "venta")
    if fecha is not None and len(valor) == 10:
        # Un día suelto es su final, como en el efectivo: a medianoche, una compra
        # con hora vendida ese mismo día quedaba cerrada antes de abrirla.
        return min(pit.fin_del_dia(fecha.date()), datetime.now(timezone.utc))
    return fecha


class PositionClose(BaseModel):
    exit_price: float = Field(ge=0, allow_inf_nan=False, description="Precio de venta por acción")
    # Sin cantidad, el lote entero. Solo se podía cerrar entero: vender la mitad
    # realizaba el doble y la otra mitad desaparecía del repaso de stops.
    quantity: float | None = Field(None, gt=0, allow_inf_nan=False, description="Acciones vendidas; sin ella, todas")
    # Sin fecha, ahora. Una venta anotada días después salía fechada hoy: su cambio
    # y el escalón de la curva eran de otro día.
    closed_at: str | None = None

    @field_validator("closed_at")
    @classmethod
    def _fecha_valida(cls, v: str | None) -> str | None:
        _fecha_de_venta(v)
        return v


def _cuantas_acciones(n: float) -> str:
    return f"{fmt_num(n, 6, ceros=False)} {plural(n, 'acción', 'acciones')}"


def _cierre_de_entonces(service: MarketDataService, symbol: str, dia: date) -> float | None:
    """El cierre de `dia` en la escala de hoy y SIN ajustar por dividendos: el que
    salía en el extracto, salvo por los desdoblamientos. None si no se tiene."""
    from app.contexto_cartera import renovar

    payload = _payloads_largos(service, [symbol], descargar=True)[0].get(symbol)
    serie = _serie_de_hoy(service, symbol, payload, "close_sin_dividendos")
    if payload and not serie:
        # Guardado antes de que trajera los dos cierres, y vive siete días: sin él, 5
        # NVDA a 900 de mayo de 2024 no casaban con nada y se guardaban sin ajustar,
        # «perforado» y −84 % (24 dic). Si no llega uno nuevo, el cierre ajustado por
        # dividendos sirve casi siempre: aquí solo se distingue 900 de 90.
        try:
            payload = renovar(service, "price_history_long", symbol) or payload
        except (DataNotFoundError, AllProvidersFailedError):
            pass
        serie = (_serie_de_hoy(service, symbol, payload, "close_sin_dividendos")
                 or _serie_de_hoy(service, symbol, payload, "close"))
    fechas, cierres = [d for d, _ in serie], [v for _, v in serie]
    return hist._vigente(fechas, cierres, dia)


def _escala_de_lo_tecleado(
    service: MarketDataService, symbol: str, momento: datetime | date, precio: float, cantidad: float | None
) -> tuple[float, float, str | None, bool]:
    """(factor, factor de las acciones, aviso, comprobado) para llevar a la escala de hoy una operación de un día
    pasado. `momento`: el día, o el instante si se escribió con hora. `cantidad`, solo
    para el aviso; None, el lote entero. `comprobado` a False si pudo haber otro
    desdoblamiento que aún no se conoce: lo dice quien guarda.

    Lo que dice el extracto de mayo de 2024 son 5 NVDA a 900; con el 10×1 de junio son
    50 a 90. Pero hay brokers que ya enseñan la compra ajustada, así que no se supone:
    se compara con el precio de aquel día (`portfolio.tecleado_sin_ajustar`). Lo que
    no casa con ninguna de las dos escalas se guarda como se escribió, y se dice."""
    from app.contexto_cartera import desdoblamientos_desde

    consulta = desdoblamientos_desde(service, symbol, momento, insistir=True)
    dia = pit.dia_utc(momento)
    factor, aviso = desdoblamientos.factor_desde(consulta.splits, momento), None
    # Una escisión baja el precio y deja las mismas acciones.
    de_acciones = desdoblamientos.factor_de_acciones_desde(consulta.splits, momento)
    if factor != 1.0:
        que = f"{symbol} {desdoblamientos.describir(consulta.splits, momento)}"
        sin_ajustar = tecleado_sin_ajustar(precio, _cierre_de_entonces(service, symbol, dia), factor)
        if sin_ajustar and cantidad is None:
            aviso = f"{que}: {fmt_precio(precio)} por acción son hoy {fmt_precio(desdoblamientos.por_accion(precio, factor))}."
        elif sin_ajustar:
            aviso = (f"{que}: {_cuantas_acciones(cantidad)} a {fmt_precio(precio)} son hoy "
                     f"{fmt_num(desdoblamientos.acciones(cantidad, de_acciones), 6, ceros=False)} a "
                     f"{fmt_precio(desdoblamientos.por_accion(precio, factor))}.")
        else:
            factor = de_acciones = 1.0
        if sin_ajustar is None:
            aviso = (f"{que}, y {fmt_precio(precio)} no se puede casar con el precio de aquel día: se guarda tal "
                     "cual, como acciones y precio de hoy. Si son de antes, bórrala y anótala con las de hoy.")
    return factor, de_acciones, aviso, consulta.al_dia


def _momento_tecleado(valor: str | None, momento: datetime) -> datetime | date:
    """El día suelto que se escribió, como día y no como su medianoche: el de un
    desdoblamiento ya se negocia en la escala nueva."""
    return pit.dia_utc(momento) if valor is not None and len(valor) == 10 else momento


def _cuando_se_compro(abierta: datetime) -> str:
    """El día o, si se anotó con hora, también la hora (UTC)."""
    con_hora = abierta.time() != datetime.min.time()
    return fmt_fecha(abierta, hora=True, zona="UTC") if con_hora else fmt_fecha(abierta.date())


# Buscar la gemela y guardar, una petición cada vez. Con la búsqueda antes de bajar el
# histórico del stop, un doble clic anotaba 200 KO: la segunda miraba cuando la primera
# aún no había guardado (24 dic).
_ANOTANDO = threading.Lock()


@router.post("/positions")
def create_position(
    body: PositionCreate,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    from app.contexto_cartera import leer_lote

    instrument = get_or_create_instrument(session, body.symbol, service)
    opened_at = _fecha_de_apertura(body.opened_at) or datetime.now(timezone.utc)
    # Se guarda en la escala de hoy, la de `registrado_en`: es la que se supone al leer.
    comprada = _momento_tecleado(body.opened_at, opened_at)
    factor, de_acciones, aviso_desdoblamiento, comprobado = _escala_de_lo_tecleado(
        service, instrument.symbol, comprada, body.cost_basis, body.quantity)
    if not comprobado:
        # Aquí se da por escrita en la escala de hoy: si hubo otro, ya no se ajustará.
        aviso_desdoblamiento = " ".join(filter(None, [aviso_desdoblamiento, (
            f"No se pudo comprobar si {instrument.symbol} se ha desdoblado{' otra vez' if factor != 1.0 else ''} desde el "
            f"{fmt_fecha(pit.dia_utc(comprada))}: se guarda {'así' if factor != 1.0 else 'como lo has escrito'}. Si lo "
            "ha hecho, tiene que ir con las acciones y el precio de hoy.")]))
    cantidad = desdoblamientos.acciones(body.quantity, de_acciones)
    coste = desdoblamientos.por_accion(body.cost_basis, factor)

    # El stop se fija AHORA, con la volatilidad de hoy, y no se vuelve a
    # recalcular: recalcularlo cada día lo alejaba justo en las caídas.
    # Un stop tecleado, en la rejilla de precios y hacia arriba (nunca más lejos
    # de lo que se tecleó; `decision.stop_en_rejilla`, la misma regla con que se
    # lee lo guardado): fuera de ella, 51.000,109 se servía 51.000,10 y un
    # cierre de 51.000,105 «perforaba» un stop escrito por debajo (revisión 6).
    # Si al subirlo llegara al coste, se queda como se tecleó.
    stop = stop_en_rejilla(desdoblamientos.por_accion(body.stop, factor), coste) if body.stop is not None else None
    stop_provisional = False
    if stop is None and coste > 0:
        clase = clase_del_simbolo(instrument.symbol)
        # Abierta antes de hoy, con lo que se sabía entonces (revisión 9).
        atrasada = opened_at.date() < datetime.now(timezone.utc).date()
        vol = _volatilidad_de(service, instrument.symbol, descargar=True, abierta=opened_at if atrasada else None)
        # Sin histórico ni descargándolo, el punto medio de su clase: se guarda
        # (es lo que tuvo al abrirla) pero PROVISIONAL, no fijado; se recalcula
        # cuando haya histórico (decisión de Victor, 30 nov). Congelado, ya no se
        # podía bajar al medido (revisión 9).
        stop_provisional = vol is None
        # Con `round(…, 4)`, el stop de una posición a 0,00005 se guardaba como
        # 0,0: «sin stop», y se volvía a calcular cada día (auditoría del 19 oct).
        stop = datos.redondear_precio(coste * (1 - _stop_pct(vol, clase) / 100))

    # Desde aquí, sin descargas y de una en una (`_ANOTANDO`).
    with _ANOTANDO:
        # Un doble clic creaba dos posiciones idénticas: la cartera salía con el
        # doble de exposición sin que nadie lo decidiera. Misma empresa, misma
        # cantidad, mismo coste y abierta casi a la vez → se pide confirmación.
        # Las dos en la escala de hoy: la misma compra, anotada antes y después de
        # un desdoblamiento, sigue siendo la misma.
        for guardada in [] if body.confirmar_duplicado else session.execute(
            select(Position).where(Position.instrument_id == instrument.id, Position.closed_at.is_(None))
        ).scalars():
            abierta = alertas.como_utc(guardada.opened_at)
            if abs(abierta - opened_at) > VENTANA_DUPLICADO:
                continue
            gemela = leer_lote(service, guardada, instrument.symbol)
            if math.isclose(gemela.quantity, cantidad) and math.isclose(gemela.cost_basis, coste):
                # `codigo` aparte de `detail`: la pantalla ofrece «Anotarla igualmente»
                # con este 409 y no con otro. El texto, sin el nombre del parámetro:
                # mandaba repetir con `confirmar_duplicado: true` a quien solo tiene
                # un formulario (24 dic).
                return JSONResponse(status_code=409, content={
                    "codigo": "posicion_duplicada",
                    "detail": (f"Ya tienes anotada esta compra de {instrument.symbol}: {_cuantas_acciones(cantidad)} a "
                               f"{_tecleado(coste)}, del {_cuando_se_compro(abierta)}. Si es otra compra igual, "
                               "anótala igualmente."),
                })
        position = Position(
            instrument_id=instrument.id,
            quantity=cantidad,
            cost_basis=coste,
            opened_at=opened_at,
            stop=stop,
            stop_provisional=stop_provisional,
        )
        session.add(position)
        thesis_id = _guardar_tesis(session, instrument.id, body.tesis)
        session.commit()
    return {"id": position.id, "symbol": instrument.symbol, "thesis_id": thesis_id,
            # Qué se hizo con lo escrito si hubo un desdoblamiento desde la compra.
            "aviso_desdoblamiento": aviso_desdoblamiento,
            # Sin histórico ni descargándolo: el stop es el punto medio de su
            # clase, no uno medido (revisión 8), y provisional: no queda fijado.
            "stop_por_clase": stop_provisional,
            "stop_provisional": stop_provisional}


class StopUpdate(BaseModel):
    stop: float = Field(gt=0, allow_inf_nan=False)


@router.post("/positions/{position_id}/stop")
def fijar_stop(
    position_id: int,
    body: StopUpdate,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Fija el stop de una posición abierta. Subirlo sí; bajarlo, nunca.

    Existe para las posiciones abiertas antes del RC1, que no guardan stop y
    para las que se sigue recalculando con la volatilidad de hoy, y para las de
    stop provisional (abiertas sin histórico: el punto medio de su clase no está
    fijado y se puede fijar por debajo, en el medido; decisión de Victor, 30
    nov). Pero bajar un stop fijado es exactamente la evasión que se cerró en
    `089a9d6` —alejarlo cuando el precio se acerca—, así que no se permite.
    Subirlo (asegurar beneficio, o apretar el riesgo) sí, pero no hasta la
    cotización o por encima. El fijado se compara como se lee, en la rejilla
    (`decision.stop_guardado`) y en la escala de hoy (`contexto_cartera.Lote`).
    """
    from app.contexto_cartera import leer_lote

    position = session.get(Position, position_id)
    if position is None:
        raise HTTPException(status_code=404, detail="Posición no encontrada")
    if position.closed_at is not None:
        raise HTTPException(status_code=409, detail="La posición está cerrada: ya no tiene stop.")
    symbol = session.get(Instrument, position.instrument_id).symbol
    lote = leer_lote(service, position, symbol, insistir=True)
    if lote.desdoblamientos_sin_comprobar:
        # Un stop de hoy en un lote que podría ir en otra escala se guarda en la que no
        # es: el de 85 puesto el día después de un 10×1 que aún no se conocía se leía
        # luego como 8,50, y a 60 salía «por encima» (24 dic). El que ya tiene sigue
        # avisando mientras tanto.
        raise HTTPException(status_code=503, detail=(
            f"No se pudo comprobar si {symbol} se ha desdoblado desde que la anotaste, y el stop podría guardarse en "
            "una escala que no es la del precio. El que ya tenía no cambia. Prueba dentro de un rato."))
    actual = stop_guardado_del_lote(lote.stop, lote.cost_basis, clase_del_simbolo(symbol),
                                    lote.stop_provisional)["stop"]
    if actual is not None and body.stop < actual:
        raise HTTPException(
            status_code=409,
            detail=(
                f"No se puede bajar el stop de {_tecleado(actual)} a {_tecleado(body.stop)}. Bajar un stop "
                "es alejarlo justo cuando el precio se acerca: el control que protege "
                "la posición deja de hacerlo. Si la tesis cambió, cierra la posición."
            ),
        )
    # 736 en vez de 73,6 con la acción a 93,59 se aceptaba, la fila pasaba a
    # «Perforado» y ya no se podía bajar (24 dic). Con una cotización que valga: una
    # vieja no basta para negarle a nadie un stop. Y el que ya le toca (el recalculado
    # de su coste) sí se fija aunque el precio lo haya cruzado: rechazarlo lo dejaría
    # recalculándose, y podría volver a quedar por debajo del precio sin avisar.
    precio, moneda, dato = _cotizacion(service, symbol)
    vigente = stop_del_lote(service, symbol, lote.stop, lote.cost_basis, lote.stop_provisional)["stop"]
    if (precio is not None and dato["estado"] == datos.Estado.VALIDO.value and stop_perforado(precio, body.stop)
            and (vigente is None or body.stop > vigente)):
        raise HTTPException(status_code=409, detail=(
            f"Un stop de {_tecleado(body.stop)} queda en o por encima de la cotización ({fmt_precio(precio, moneda)}): "
            "nacería perforado y la app te diría que vendas. Revisa la cifra; si lo que quieres es salir, anota la venta."
        ))
    # En la rejilla y hacia arriba, como al abrir (revisión 6). Fijado: ya no es
    # provisional, aunque caiga justo en el punto medio de su clase.
    nuevo = datos.redondear_precio(body.stop, hacia="arriba")
    # En la escala de la fila, que no se reescribe: al leerla se vuelve a ajustar.
    position.stop = nuevo * lote.factor
    position.stop_provisional = False
    session.commit()
    return {"id": position.id, "stop": nuevo, "anterior": actual}


@router.post("/positions/{position_id}/close")
def close_position(
    position_id: int,
    body: PositionClose,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Anota la venta de un lote, entero o en parte (`quantity`), hoy o el día que fue
    (`closed_at`). Las acciones, el coste y el precio, en la escala de hoy. Si no se pudo
    comprobar, se guarda igual y se dice: lo vendido, vendido está, y sin anotarlo su
    stop seguiría mandando vender.

    Una venta parcial parte el lote: una fila nueva cerrada con lo vendido y la de
    siempre, abierta con el resto, con el mismo coste, stop y fechas (también la de
    anotación: el resto no se anotó hoy)."""
    from app.contexto_cartera import leer_lote

    # De una en una, como al anotar: el segundo clic se encuentra el lote ya cerrado.
    with _ANOTANDO:
        position = session.get(Position, position_id)
        if position is None:
            raise HTTPException(status_code=404, detail="Posición no encontrada")
        if position.closed_at is not None:
            raise HTTPException(status_code=409, detail="La posición ya está cerrada")
        symbol = session.get(Instrument, position.instrument_id).symbol
        lote = leer_lote(service, position, symbol, insistir=True)
        cerrada_en = _fecha_de_venta(body.closed_at) or datetime.now(timezone.utc)
        abierta = alertas.como_utc(position.opened_at)
        if cerrada_en < abierta:
            raise HTTPException(status_code=422, detail=(
                f"La venta ({fmt_fecha(cerrada_en.date())}) no puede ser anterior a la compra ({fmt_fecha(abierta.date())})."))
        # Una venta de antes de un desdoblamiento, con el precio de aquel día.
        factor, de_acciones, aviso_desdoblamiento, comprobado = _escala_de_lo_tecleado(
            service, symbol, cerrada_en, body.exit_price, body.quantity)
        precio = desdoblamientos.por_accion(body.exit_price, factor)
        vendidas = lote.quantity if body.quantity is None else desdoblamientos.acciones(body.quantity, de_acciones)
        sin_saber = (f"No se pudo comprobar si {symbol} se ha desdoblado desde que la anotaste"
                     if lote.desdoblamientos_sin_comprobar or not comprobado else
                     f"{symbol} {lote.escala_dudosa}" if lote.escala_dudosa else None)
        if vendidas > lote.quantity and not math.isclose(vendidas, lote.quantity):
            raise HTTPException(status_code=422, detail=(
                f"En este lote de {symbol} hay {_cuantas_acciones(lote.quantity)}: no se pueden vender "
                f"{fmt_num(vendidas, 6, ceros=False)}."
                + (f" {sin_saber}, y las acciones del lote podrían ser otras." if sin_saber else "")))
        if sin_saber:
            aviso_desdoblamiento = " ".join(filter(None, [aviso_desdoblamiento, (
                f"{sin_saber}: la venta se guarda con las acciones y el precio de compra que ves en el lote. Si van en "
                "otra escala que el precio, ni el resultado ni las acciones que quedan son esos.")]))
        entera = math.isclose(vendidas, lote.quantity)
        realizado = (precio - lote.cost_basis) * vendidas
        if entera:
            cerrada = position
        else:
            # Las cantidades, en la escala de la fila: las dos comparten `registrado_en`.
            cerrada = Position(
                instrument_id=position.instrument_id, quantity=vendidas / lote.factor_acciones, cost_basis=position.cost_basis,
                opened_at=position.opened_at, stop=position.stop, stop_provisional=position.stop_provisional,
            )
            session.add(cerrada)
            session.flush()
            # Aparte: con None en el constructor, la columna se rellenaría con la hora de ahora.
            cerrada.registrado_en = position.registrado_en
            position.quantity = position.quantity - cerrada.quantity
        cerrada.closed_at, cerrada.realized_pnl = cerrada_en, realizado
        session.commit()
        return {"id": position.id, "realized_pnl": realizado, "aviso_desdoblamiento": aviso_desdoblamiento,
                "restante": 0.0 if entera else round(lote.quantity - vendidas, 9)}


@router.delete("/positions/{position_id}")
def delete_position(position_id: int, session: Session = Depends(get_session)):
    position = session.get(Position, position_id)
    if position is None:
        raise HTTPException(status_code=404, detail="Posición no encontrada")
    session.delete(position)
    session.commit()
    return {"deleted": position_id}


def _con_estado_del_stop(posiciones: list[dict], repaso: dict) -> None:
    """Cada fila dice si su stop está perforado, con la regla del motor
    (`decision.stop_perforado`, en o por debajo; en su moneda, sin convertir).

    La tabla no enseñaba el stop: STOP, a 104 con el stop en 110, salía en verde
    por su +15,6 % sobre el coste y nada decía que había que venderla (revisión
    12, visual). None si falta el precio o el stop: no se sabe, que no es «intacto».

    Con los MISMOS precios que el repaso del símbolo (`repaso.posiciones[].precios`:
    la cotización y, de reserva, el último cierre de la lista), fail-safe como él:
    perforado si lo perfora cualquiera. Solo con la cotización, KO con el stop en
    118, la lista cerrada a 117 y la cotización a 120 era «Vender» en Explorar y
    una fila «en orden» aquí (revisión 14). `stop_perforado_por`: el precio que lo
    perfora cuando no es el de la fila, para escribirlo junto a ella.

    Y con la MISMA regla (`contexto_cartera.estado_del_stop`, aplicada a este lote):
    `stop_estado`, `stop_motivo` y `stop_precio` (el precio que decide ese estado).
    La línea de Mi cartera contaba con el repaso y la fila con su propia cuenta:
    con la cotización vieja y el cierre de la lista por encima, la línea decía
    «ninguna necesita atención» y la fila del mismo lote, «sin comprobar»
    (revisión 15, cartera H1). Solo cuentan los precios de cuando el lote ya
    existía (`precios_del_lote`): un cierre de antes de comprar perforaba el stop
    de un lote abierto hace una hora (revisión 15, cartera H4).
    """
    from app.contexto_cartera import estado_del_stop

    ahora = datetime.now(timezone.utc)
    precios = {p["symbol"]: p.get("precios") or [] for p in repaso.get("posiciones") or []}
    for p in posiciones:
        e = estado_del_stop(precios.get(p["symbol"], []), [{
            "stop": p.get("stop"), "stop_fijado_al_abrir": bool(p.get("stop_fijado_al_abrir")),
            "abierto_en": p.get("opened_at"),
            "desdoblamientos_sin_comprobar": bool(p.get("desdoblamientos_sin_comprobar"))}], ahora, p.get("currency"))
        p["stop_estado"], p["stop_motivo"], p["stop_precio"] = e["estado"], e["motivo"], e["elegido"]
        # El primero que lo perfora; la cotización (la de la fila) va delante.
        por = e["elegido"] if e["estado"] == "perforado" else None
        propio = stop_perforado(p.get("price"), p.get("stop"))
        p["stop_perforado"] = True if por is not None else None if propio is None else False
        p["stop_perforado_por"] = por if por is not None and por["fuente"] != "cotizacion" else None


@router.get("")
def get_portfolio(
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Portafolio con P&L no realizado, pesos y exposición sectorial."""
    from app.contexto_cartera import leer_lote_guardado, leer_lotes

    rows = leer_lotes(session, service, lambda p: p.closed_at is None)
    _completar_perfiles(session, service, [i for _, i in rows])

    open_positions = []
    for position, instrument in rows:
        price, divisa, estado_precio = _cotizacion(service, instrument.symbol)
        divisa = _resolver_divisa(session, service, instrument, divisa)
        metrics = position_metrics(
            {"quantity": position.quantity, "cost_basis": position.cost_basis}, price
        )
        # El stop de cada lote (`stop_del_lote`, el mismo que repasa Hoy). Sin él
        # no se puede sumar el riesgo abierto, que es el número que decide si una
        # mala semana es un contratiempo o un agujero.
        clase = clase_del_simbolo(instrument.symbol)
        open_positions.append(
            {
                "id": position.id,
                "symbol": instrument.symbol,
                "name": instrument.name,
                "sector": instrument.sector or "Sin clasificar",
                "asset_class": clase,
                "opened_at": _utc_iso(position.opened_at),
                **stop_del_lote(service, instrument.symbol, position.stop, position.cost_basis,
                                position.stop_provisional),
                "price": price,
                "precio_estado": estado_precio["estado"] if price is not None else "desconocido",
                "precio_antiguedad_segundos": estado_precio["antiguedad_segundos"],
                **({"precio_ya_no_cotiza": estado_precio["aviso"]} if estado_precio.get("ya_no_cotiza") else {}),
                "currency": divisa,
                "spark": _spark_cacheado(service, instrument.symbol),
                **metrics,
                # Por qué las acciones, el coste y el stop no son los que se escribieron.
                "desdoblamiento": position.desdoblamiento,
                **({"desdoblamientos_sin_comprobar": True} if position.desdoblamientos_sin_comprobar else {}),
                **({"escala_dudosa": position.escala_dudosa} if position.escala_dudosa else {}),
            }
        )

    # Las cerradas, en la escala de hoy con lo que ya se sabe (al vender se acaba de
    # consultar): se anotaba la venta de 40 y aquí decía «4 acciones». Sin preguntar por
    # más, que sería una llamada al día por cada símbolo vendido alguna vez; su resultado
    # ya está en `realized_pnl`. Después de las abiertas: la cotización de estas enseña la
    # moneda del instrumento.
    closed = [
        {
            "id": position.id,
            "symbol": instrument.symbol,
            "quantity": (lote := leer_lote_guardado(service, position, instrument.symbol)).quantity,
            "cost_basis": lote.cost_basis,
            **({"desdoblamiento": lote.desdoblamiento} if lote.desdoblamiento else {}),
            "realized_pnl": position.realized_pnl,
            "opened_at": _utc_iso(position.opened_at),
            "closed_at": _utc_iso(position.closed_at),
            **_divisa_de_cerrada(_resolver_divisa(session, service, instrument, None)),
        }
        for position, instrument in session.execute(
            select(Position, Instrument)
            .join(Instrument, Position.instrument_id == Instrument.id)
            .where(Position.closed_at.is_not(None))
        ).all()
    ]

    # El repaso por símbolo, el de Explorar, antes de marcar las filas: cada lote
    # se mira con los mismos precios que su símbolo. El mismo que revisa la
    # vigilancia con la app cerrada (`scripts/revisar_alertas.py`).
    from app.contexto_cartera import repaso_con_la_lista_guardada

    repaso = repaso_con_la_lista_guardada(session, service)
    _con_estado_del_stop(open_positions, repaso)

    muertas = sorted({p["symbol"] for p in open_positions if p.get("precio_ya_no_cotiza")})

    # CONVERTIR ANTES DE SUMAR. Hasta aquí `market_value` está cada uno en su
    # moneda; sumarlos directamente daba un total creíble y equivocado, y de ese
    # total cuelgan los pesos, la concentración y el presupuesto de riesgo.
    # `_moneda_segura`, no `fx.normalizar`: una posición en peniques (GBX, ZAC,
    # ILA) hacía saltar `SinTipo` aquí y la cartera entera daba un 500
    # (auditoría del 19 oct). `convertir_cartera` la deja visible, fuera del
    # total y con su motivo.
    monedas = {m for p in open_positions if (m := _moneda_segura(p.get("currency")))}
    monedas |= {p["currency"] for p in closed if p.get("currency") and not p.get("sin_convertir")}
    tipos, series_fx, _ = _fx_completo(service, monedas, ahora=datetime.now(timezone.utc))
    realizado_base, realizado_fuera = _realizado_en_base(closed, series_fx)
    divisas = fx.convertir_cartera(open_positions, tipos)
    abiertas_por_id = {o["id"]: o for o in open_positions}
    _coste_al_tipo_de_compra(divisas["posiciones"], series_fx)
    efectos = [p["efecto_divisa_base"] for p in divisas["posiciones"]
               if p.get("efecto_divisa_base") is not None]
    aproximadas = [p["symbol"] for p in divisas["posiciones"] if p.get("coste_al_tipo_de_hoy")]
    divisas["efecto_divisa_base"] = round(sum(efectos), 2) if efectos else None
    divisas["coste_al_tipo_de_hoy"] = aproximadas
    if aproximadas:
        divisas["nota"] += (
            f" El coste de {', '.join(aproximadas[:4])} se convierte al tipo de HOY "
            "porque la serie no llega a su fecha de compra: su P&L en dólares no "
            "incluye el efecto divisa desde que compraste."
        )

    # A partir de aquí se trabaja con los importes YA convertidos, y lo que no
    # se pudo convertir sencillamente no está en la lista.
    convertidas = [
        {**p, "market_value": p.get("market_value_base"), "invested": p.get("invested_base")}
        for p in divisas["posiciones"]
    ]
    summary = portfolio_summary(convertidas)
    by_position = allocation_weights(convertidas, "symbol")
    by_sector = allocation_weights(convertidas, "sector")

    # Qué le habría pasado a ESTA composición en el peor tramo del histórico
    # disponible. No son escenarios inventados: son los pesos que tienes hoy
    # aplicados al pasado que hay guardado, con sus fechas y con el aviso de qué
    # crisis quedan fuera de la cobertura.
    # Por símbolo y sumando sus lotes: con el diccionario por comprensión, el
    # último lote pisaba a los anteriores.
    pesos_estres: dict[str, float] = {}
    for p in convertidas:
        if p.get("market_value"):
            pesos_estres[p["symbol"]] = pesos_estres.get(p["symbol"], 0.0) + p["market_value"]
    # En dólares, como los pesos (y como el estrés de crisis de `/riesgo` desde la
    # revisión 10): con los cierres en su moneda, una acción canadiense plana
    # mientras el CAD caía de 1,30 a 1,70 «no perdía nada», y en dólares había
    # caído un 23,5 % (revisión 9).
    from app.contexto_cartera import convertir_serie

    monedas_estres = {p["symbol"]: p.get("currency") for p in convertidas}
    series_estres: dict[str, list[tuple[date, float]]] = {}
    cacheadas, sin_largo, motivos_estres = _series_cacheadas(service, list(pesos_estres))
    for symbol, serie in cacheadas.items():
        en_usd = convertir_serie(serie, monedas_estres.get(symbol), series_fx)
        if en_usd and len(en_usd) >= 60:
            series_estres[symbol] = en_usd
        else:
            motivos_estres[symbol] = f"sin tipo de cambio de {monedas_estres.get(symbol) or 'su moneda'} para pasarlo a dólares"
    estres = {**peor_ventana(pesos_estres, series_estres),
              **_cobertura_estres(pesos_estres, series_estres, motivos_estres)}
    cortas = [s for s in sin_largo if s in series_estres]
    if estres.get("suficiente") and estres.get("peor_ventana_pct") is None and cortas:
        # Por qué no llega y cómo se alarga: sin decirlo, el Portafolio daba
        # «no llega a 12 meses» y la Cartera medía dos años de las mismas
        # posiciones (revisión 12, visual). Solo las que no tienen ningún largo
        # guardado: decía «solo hay guardado el último año» de un largo de hace
        # dos días que el estrés no usaba (revisión 13).
        dias_largo = CACHE_TTL_SECONDS["price_history_long"] // 86400
        estres["peor_ventana_nota"] += (
            f" De {', '.join(cortas[:5])}{'…' if len(cortas) > 5 else ''} solo hay guardado el último año "
            f"(hasta {SESIONES_HISTORICO} sesiones): este estrés no descarga nada y usa el histórico largo "
            "que baja Cartera («Descargar histórico completo») mientras siga guardado "
            f"({fmt_num(dias_largo, 0)} {plural(dias_largo, 'día', 'días')})."
        )
    sin_splits = sorted({p["symbol"] for p in open_positions if p.get("desdoblamientos_sin_comprobar")})
    return {
        "positions": [
            {**p, "market_value_base": p.get("market_value_base"),
             "invested_base": p.get("invested_base")}
            for p in divisas["posiciones"]
        ]
        + [
            # Las que no se pudieron convertir siguen visibles en la tabla —con
            # su importe en su moneda— pero fuera de todos los totales.
            # Por id, no por símbolo: dos lotes en peniques del mismo símbolo
            # salían como el primero dos veces, y el segundo no se podía cerrar.
            {**abiertas_por_id[s_["id"]],
             "market_value_base": None, "invested_base": None,
             "sin_convertir": s_["motivo"]}
            for s_ in divisas["sin_convertir"]
            if s_.get("id") in abiertas_por_id
        ],
        "closed_positions": closed,
        # El estado de cada posición POR SÍMBOLO (perforado, sin comprobar o por
        # encima, y la decisión de la lista), el mismo que Explorar: lo leen la
        # línea de Mi cartera e Inicio (`contexto_cartera.repaso_con_la_lista_guardada`).
        "repaso": repaso,
        "divisas": {k: v for k, v in divisas.items() if k != "posiciones"},
        # El retorno nunca viaja solo: `con_caida_esperada` le engancha la caída
        # que esta misma cartera habría sufrido. Un «+12 %» y un «+12 % con un
        # −45 % por el camino» son propuestas distintas, y quien solo ve la
        # primera abandona en el peor momento.
        "summary": con_caida_esperada(
            {
                **summary,
                # Convertido a la base, cada cerrada con los tipos de SUS fechas.
                # Antes se sumaba cada una en su moneda: 370 CAD contaban como
                # 370 USD. Lo que no se puede convertir queda fuera y se nombra.
                "realized_pnl": realizado_base,
                "realizado_sin_convertir": realizado_fuera,
                # Las posiciones valoradas con un precio rescatado de caché: el
                # total las incluye —un precio de hace minutos sigue siendo el
                # mejor dato que hay—, pero la pantalla tiene que decirlo.
                "precios_viejos": sorted(
                    p["symbol"] for p in open_positions if p.get("precio_estado") == "viejo"
                    and not p.get("precio_ya_no_cotiza")
                ),
                # Y las que ya no cotizan (compradas, excluidas), con su último precio.
                # Aparte: ahí no ha fallado ninguna fuente ni vendrá uno más nuevo.
                **({"ya_no_cotizan": muertas} if muertas else {}),
            },
            estres
        ),
        "estres": estres,
        "allocation_by_position": by_position,
        "allocation_by_sector": by_sector,
        "concentration_warnings": concentration_warning(by_position),
        # Cada idea se dimensiona para arriesgar un 1 %; lo que no hacía nadie
        # era sumar. Ocho posiciones al 1 % son un 8 % en riesgo simultáneo.
        "risk_budget": presupuesto_de_riesgo(
            convertidas, summary.get("total_market_value")
        ),
        "note": (
            "Las posiciones sin precio disponible se excluyen de los totales y "
            "de los pesos; el resumen indica sobre cuántas se calculó. "
            + divisas["nota"]
            + (f" No se pudo comprobar si {lista_en_texto(sin_splits)} "
               f"{plural(len(sin_splits), 'se ha desdoblado', 'se han desdoblado')} desde que se "
               f"{plural(len(sin_splits), 'anotó', 'anotaron')}: las acciones, el coste y el stop podrían no ir en la "
               "escala del precio." if sin_splits else "")
            + "".join(f" {symbol} {dudosa}: se enseña con la lectura que deja el stop más alto. Comprueba las "
                      "acciones y el precio de compra."
                      for symbol, dudosa in sorted({p["symbol"]: p["escala_dudosa"] for p in open_positions
                                                    if p.get("escala_dudosa")}.items()))
        ),
    }


# ---------------------------------------------------------------------------
# Alertas
# ---------------------------------------------------------------------------


class AlertCreate(BaseModel):
    symbol: Simbolo
    op: str = Field(pattern="^(lt|gt)$")
    price: float = Field(gt=0, allow_inf_nan=False)


def _payloads_largos(
    service: MarketDataService, symbols: list[str], descargar: bool
) -> tuple[dict[str, dict], dict[str, str]]:
    """El histórico largo de cada símbolo, como lo dio la fuente.

    Con `descargar=False` solo se lee la caché: la vista se abre al instante y
    no gasta una llamada por posición. Con True se rellena lo que falte, que es
    lo que hace falta la primera vez — sin histórico de 2008 el estrés de 2008
    no existe, y decir «no hay datos» cuando nunca se pidieron sería mentir por
    omisión.
    """
    cache = getattr(service, "cache", None)
    payloads: dict[str, dict] = {}
    fallos: dict[str, str] = {}
    for symbol in symbols:
        payload = cache.get("price_history_long", {"symbol": symbol}) if cache else None
        if payload is None and descargar:
            try:
                payload = service.get("price_history_long", symbol=symbol)
            except (DataNotFoundError, AllProvidersFailedError) as exc:
                fallos[symbol] = str(exc)[:200]
                continue
        if payload is None:
            fallos[symbol] = "sin histórico largo en caché (pide una descarga)"
        elif _puntos(payload.get("bars")):
            payloads[symbol] = payload
        else:
            fallos[symbol] = "el histórico llegó vacío"
    return payloads, fallos


def _historico_largo(
    service: MarketDataService, symbols: list[str], descargar: bool
) -> tuple[dict[str, list[tuple[date, float]]], dict[str, str]]:
    """Décadas de cierres por posición, para estresar contra crisis reales."""
    payloads, fallos = _payloads_largos(service, symbols, descargar)
    return {s: _puntos(p["bars"]) for s, p in payloads.items()}, fallos


def _serie_de_hoy(service, symbol: str, payload: dict | None, campo: str) -> list[tuple[date, float]]:
    """Los cierres de un histórico guardado, en la escala de hoy, que es la de las
    acciones de un lote. Vive siete días en la caché: con un desdoblamiento entre medias,
    sigue en la de antes."""
    from app.contexto_cartera import desdoblamientos_desde

    payload = payload or {}
    bajado = payload.get("fetched_at") or payload.get("as_of")
    factor = desdoblamientos.factor_desde(desdoblamientos_desde(service, symbol, bajado).splits, bajado)
    return [(d, v / factor) for d, v in _puntos(payload.get("bars"), campo)]


def _composicion_de_etfs(
    service: MarketDataService, symbols: list[str], descargar: bool
) -> tuple[dict[str, list[dict]], list[str]]:
    """Los ~10 mayores holdings de cada posición que resulte ser un ETF (con los
    fondos que lleve dentro abiertos; vacía si no publica su composición, como el oro
    de GLD), y los símbolos de los que no se sabe si lo son.

    No hace falta saber de antemano cuáles lo son: el proveedor responde
    `DataNotFoundError` para lo que no es un fondo, y eso ya es la respuesta. Una
    fuente caída o una composición que no se ha pedido no lo son: con SPY en
    cartera se leía «No hay ETFs en la cartera, o no se pudo leer su composición»,
    sin decir cuál de las dos ni cómo salir de dudas (datos reales, 24 dic).
    """
    from app.routers.etfs import composicion_abierta

    cache = getattr(service, "cache", None)
    salida: dict[str, list[dict]] = {}
    sin_mirar: list[str] = []
    for symbol in symbols:
        payload = cache.get("etf_data", {"symbol": symbol}) if cache else None
        if payload is None and descargar:
            try:
                payload = service.get("etf_data", symbol=symbol)
            except DataNotFoundError:
                continue  # no es un ETF
            except AllProvidersFailedError:
                pass
        if payload is None:
            sin_mirar.append(symbol)
        else:
            salida[symbol] = composicion_abierta(service, {**payload, "symbol": symbol}, descargar=descargar)
    return salida, sin_mirar


def _paises(
    service: MarketDataService, symbols: list[str], descargar: bool
) -> dict[str, str | None]:
    """País de DOMICILIO de cada posición, que no es lo mismo que su geografía.

    Es el dato que dan las fuentes gratuitas y hay que tomarlo por lo que es:
    Apple está domiciliada en Estados Unidos y vende medio mundo. Sirve para ver
    riesgo regulatorio y de divisa, no exposición económica.
    """
    cache = getattr(service, "cache", None)
    salida: dict[str, str | None] = {}
    for symbol in symbols:
        payload = cache.get("profile", {"symbol": symbol}) if cache else None
        if payload is None and descargar:
            try:
                payload = service.get("profile", symbol=symbol)
            except (DataNotFoundError, AllProvidersFailedError):
                payload = None
        # Con un solo nombre: Finnhub dice «US» y Yahoo «United States», y la misma
        # geografía salía en dos barras, una de ellas en inglés.
        salida[symbol] = nombre_de_pais((payload or {}).get("country"))
    return salida


def _caracteristicas(service: MarketDataService, symbols: list[str]) -> dict[str, dict]:
    """Fundamentales YA cacheados. Nunca descarga: si no están, no están.

    Estas medias son lo accesorio de esta pantalla —lo importante son la
    correlación y el estrés— y no justifican una llamada por posición.
    """
    cache = getattr(service, "cache", None)
    if cache is None:
        return {}
    salida = {}
    for symbol in symbols:
        payload = cache.get("fundamentals", {"symbol": symbol})
        if payload and payload.get("metrics"):
            salida[symbol] = payload["metrics"]
    return salida


MIN_UNIVERSO_REFERENCIA = 20


def _referencia_del_universo(session: Session) -> tuple[dict | None, int]:
    """Media de las empresas cuyos fundamentales están descargados y vigentes.

    Es la única referencia honesta que hay a coste cero: las empresas que el
    barrido de mercado ha mirado de verdad. No es «el mercado» —está sesgada
    hacia lo que hayas escaneado— y por eso se devuelve también cuántas son:
    compararse contra tres empresas no es compararse contra nada.

    Se leen las filas de caché directamente porque `CacheStore.get` exige saber
    los parámetros exactos, y aquí la pregunta es justo la contraria: qué hay.
    """
    filas = (
        session.execute(
            select(ApiCache.payload).where(
                ApiCache.endpoint == "fundamentals",
                ApiCache.expires_at > datetime.now(timezone.utc),
            )
        )
        .scalars()
        .all()
    )

    acumulado: dict[str, list[float]] = {}
    empresas = 0
    for payload in filas:
        metricas = (payload or {}).get("metrics") or {}
        if not metricas:
            continue
        empresas += 1
        for campo in ("pe_ttm", "roe", "revenue_growth_5y", "market_cap"):
            valor = metricas.get(campo)
            if isinstance(valor, (int, float)) and not isinstance(valor, bool):
                acumulado.setdefault(campo, []).append(float(valor))
    if empresas < MIN_UNIVERSO_REFERENCIA:
        return None, empresas
    # Mediana y no media: un P/E de 900 de una empresa que casi no gana dinero
    # arrastra la media del universo entero y deja la comparación sin sentido.
    referencia = {}
    for campo, valores in acumulado.items():
        if len(valores) < MIN_UNIVERSO_REFERENCIA:
            continue
        ordenados = sorted(valores)
        medio = len(ordenados) // 2
        referencia[campo] = (
            ordenados[medio]
            if len(ordenados) % 2
            else (ordenados[medio - 1] + ordenados[medio]) / 2
        )
    return (referencia or None), empresas


# Una sola ventana de cambio para todos, con el inicio FIJO un mes antes de la
# crisis más antigua del estrés (2008): la serie tiene que llegar hasta allí o
# la posición extranjera se queda sin ese episodio (revisión 10). Contada desde
# hoy (365 × 20 días), a partir del 5-10-2027 dejaba de cubrir 2008 y el
# episodio entero de la cartera, también el de las posiciones en dólares, se
# medía desde donde empezara el cambio y sin decirlo; y cada ventana era otra
# entrada de la caché: /riesgo bajaba otros veinte años por divisa y día además
# de los once de la Cartera (revisión 11). Fija, la entrada es una y solo la
# renueva su TTL.
INICIO_FX_HISTORICO = (min(c["desde"] for c in portfolio_risk.CRISIS) - timedelta(days=31)).isoformat()


def _fx_completo(service: MarketDataService, monedas: set[str], *, ahora: datetime) -> tuple[dict, dict, dict]:
    """UNA descarga larga por divisa, de la que salen el tipo de `ahora` Y la serie.

    Devuelve (tipos en `ahora`, series hasta `ahora`, fallos). Pedir la ventana
    corta para el tipo actual y la larga para el histórico eran dos llamadas por
    divisa para el mismo dato.

    Con `ahora`, el momento del análisis, y solo con lo que ya se conocía
    entonces (`fx.conocidos_en`): la serie descargada hoy trae los tipos
    posteriores, y un análisis a una fecha pasada (`contexto_cartera`, el
    efectivo de Hoy) los tenía delante (decisión de Victor, 30 nov). En vivo,
    con la serie recién descargada, no quita nada.
    """
    tipos, series, fallos = {}, {}, {}
    desde = INICIO_FX_HISTORICO
    for moneda in sorted(monedas):
        if moneda == fx.BASE or moneda not in fx.SERIES:
            continue
        try:
            payload = service.get("macro", series_id=fx.SERIES[moneda]["serie"], start=desde)
            puntos = fx.conocidos_en(payload.get("points") or [], ahora, payload.get("as_of"))
            series[moneda] = fx.serie_por_usd(moneda, puntos)
            tipos[moneda] = fx.tipo_desde_observaciones(moneda, puntos, ahora, payload.get("as_of"), payload.get("source"))
        except (DataNotFoundError, AllProvidersFailedError, fx.SinTipo) as exc:
            fallos[moneda] = str(exc)[:200]
            tipos[moneda] = {"por_usd": None, "error": str(exc)[:200]}
    return tipos, series, fallos


def _series_fx(service: MarketDataService, monedas: set[str]) -> tuple[dict, dict]:
    """Series completas de tipos, hasta hoy, para convertir CADA fecha con SU tipo.

    Con el tipo de hoy aplicado a todo el histórico, una depreciación de la
    divisa desaparece del gráfico y lo que movió el cambio parece que lo movió
    la acción.
    """
    _, series, fallos = _fx_completo(service, monedas, ahora=datetime.now(timezone.utc))
    return series, fallos


@router.get("/historial")
def historial_de_cartera(
    descargar: bool = True,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """La curva de valor de la cartera, no solo el P&L de hoy.

    Un +17 % que subió en línea recta y otro que llegó ahí tras estar un −30 %
    son la misma cifra y no la misma experiencia. Incluye las posiciones
    CERRADAS hasta su fecha de cierre: sin ellas la curva contaría una historia
    en la que nunca vendiste nada.
    """
    from app.contexto_cartera import leer_lotes

    # También las cerradas en la escala de hoy: es la de todos los cierres.
    filas = leer_lotes(session, service)
    if not filas:
        return {"disponible": False, "nota": "No hay posiciones que recorrer."}

    posiciones, symbols, monedas, sin_moneda = [], [], set(), []
    for position, instrument in filas:
        _, divisa = _precio_y_divisa(service, instrument.symbol)
        moneda = _resolver_divisa(session, service, instrument, divisa)
        if moneda is None:
            # Sin moneda no entra en la curva: suponer dólar dibujaría una
            # posición canadiense un 37 % más grande de lo que es. Pasa igual
            # a `historial`, que la excluye y la nombra en el aviso de pantalla.
            sin_moneda.append(instrument.symbol)
        elif convertible := _moneda_segura(moneda):
            # Una en céntimos (GBX) va tal cual: `historial` la excluye con ese
            # motivo, no con «moneda desconocida» (revisión de A3).
            monedas.add(convertible)
        symbols.append(instrument.symbol)
        posiciones.append(
            {
                "symbol": instrument.symbol,
                "quantity": position.quantity,
                "cost_basis": position.cost_basis,
                "currency": moneda,
                "opened_at": position.opened_at.date(),
                "closed_at": position.closed_at.date() if position.closed_at else None,
            }
        )

    # El valor, con el cierre de cada día; el rendimiento, con el ajustado por
    # dividendos. Solo con el ajustado, 1.000 KO compradas a 57,61 «valían» 52.972 el
    # mismo día: un −8 % antes de empezar (24 dic). Un histórico guardado antes de que
    # trajera los dos se dibuja con el ajustado y se dice, hasta que se renueve.
    series, con_dividendos, solo_ajustadas = {}, {}, []
    for symbol, payload in _payloads_largos(service, sorted(set(symbols)), descargar)[0].items():
        con_dividendos[symbol] = _serie_de_hoy(service, symbol, payload, "close")
        series[symbol] = _serie_de_hoy(service, symbol, payload, "close_sin_dividendos")
        if not series[symbol]:
            series[symbol] = con_dividendos[symbol]
            solo_ajustadas.append(symbol)
    fx_series, fallos_fx = _series_fx(service, monedas)

    resultado = hist.historial(posiciones, series, fx_series, base=fx.BASE, con_dividendos=con_dividendos,
                               solo_ajustadas=solo_ajustadas)
    return {**resultado, "fallos_de_cambio": fallos_fx, "sin_moneda": sin_moneda}


@router.get("/riesgo")
def riesgo_de_cartera(
    descargar: bool = True,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """La cartera como UNA cosa, no como ocho análisis de ocho empresas.

    Cuatro preguntas que no se contestan mirando posición por posición: cuánto
    se mueven juntas, dónde está concentrado el dinero de verdad, cuántas
    apuestas independientes hay detrás de N tickers, y qué le habría pasado a
    esta mezcla en 2008, 2020 y 2022.
    """
    from app.contexto_cartera import leer_lotes

    rows = leer_lotes(session, service, lambda p: p.closed_at is None)
    if not rows:
        # `sin_posiciones`: no hay nada que descargar, y la pantalla no ofrece la
        # descarga (revisión 12, visual). Sin precio, en cambio, reintentar sí vale.
        return {
            "disponible": False,
            "sin_posiciones": True,
            "nota": "No hay posiciones abiertas que analizar como cartera.",
        }

    # Varios lotes del mismo símbolo son UNA posición. Antes salían como filas
    # separadas, cada una con su parte del peso: dos compras de AAPL al 20 %
    # se leían como dos posiciones del 20 % y no como una del 40 %, y la
    # concentración parecía menor de lo que era.
    por_simbolo: dict[str, dict] = {}
    for position, instrument in rows:
        fila = por_simbolo.get(instrument.symbol)
        if fila is None:
            price, divisa = _precio_y_divisa(service, instrument.symbol)
            fila = por_simbolo[instrument.symbol] = {
                "symbol": instrument.symbol,
                "name": instrument.name,
                "sector": instrument.sector,
                "currency": _resolver_divisa(session, service, instrument, divisa),
                "market_value": 0.0 if price else None,
                "invested": 0.0,
                "_precio": price,
            }
        if fila["_precio"]:
            fila["market_value"] += fila["_precio"] * position.quantity
        fila["invested"] += position.cost_basis * position.quantity
    crudas = [{k: v for k, v in f.items() if k != "_precio"} for f in por_simbolo.values()]

    sin_precio = [p["symbol"] for p in crudas if not p["market_value"]]
    # CONVERTIR ANTES DE PESAR. Este endpoint es anterior a la conversión de
    # divisas y sumaba cada `market_value` en su moneda: con una posición
    # canadiense, todos los pesos —concentración, exposición, estrés— salían
    # mal. Lo que no se puede convertir queda fuera y se nombra.
    monedas = {m for p in crudas if p["market_value"] and (m := _moneda_segura(p["currency"]))}
    divisas = fx.convertir_cartera(
        [p for p in crudas if p["market_value"]], tipos_de_cambio(service, monedas, datetime.now(timezone.utc))
    )
    con_precio = [
        {**p, "market_value": p["market_value_base"]}
        for p in divisas["posiciones"]
        if p.get("market_value_base")
    ]
    total = sum(p["market_value"] for p in con_precio)
    if not con_precio or not total:
        # Si hay precio pero nada se pudo convertir (toda la cartera en peniques,
        # o sin tipo de cambio), decirlo con su motivo: «Ninguna posición tiene
        # precio» era falso (revisión 3).
        fuera = divisas["sin_convertir"]
        return {
            "disponible": False,
            "nota": (
                "Ninguna posición se puede pesar en dólares: "
                + "; ".join(f"{s['symbol']}, {s['motivo']}" for s in fuera[:4])
                if fuera else
                "Ninguna posición tiene precio ahora mismo, así que no hay pesos "
                "con los que ponderar nada."
            ),
            "sin_precio": sin_precio,
            "sin_convertir": fuera,
        }

    symbols = [p["symbol"] for p in con_precio]
    paises = _paises(service, symbols, descargar)
    fundamentales = _caracteristicas(service, symbols)
    holdings, sin_mirar = _composicion_de_etfs(service, symbols, descargar)

    posiciones = []
    for p in con_precio:
        m = fundamentales.get(p["symbol"], {})
        posiciones.append(
            {
                "symbol": p["symbol"],
                "name": p["name"],
                "peso_pct": p["market_value"] / total * 100,
                "sector": p["sector"],
                "pais": paises.get(p["symbol"]),
                "es_etf": p["symbol"] in holdings,
                "pe_ttm": m.get("pe_ttm"),
                "roe": m.get("roe"),
                "revenue_growth_5y": m.get("revenue_growth_5y"),
                "market_cap": m.get("market_cap"),
                "vol_anual_pct": None,  # se rellena abajo con el histórico largo
            }
        )

    referencia, n_universo = _referencia_del_universo(session)
    series, fallos = _historico_largo(service, symbols, descargar)
    # En dólares, como los pesos: con los cierres en su moneda, una acción
    # canadiense plana en CAD «se habría quedado plana» en 2008 mientras en
    # dólares caía un 26,9 %, y su volatilidad y sus correlaciones salían en
    # moneda local (revisión 10). Lo que no se puede convertir sale del estrés y
    # se nombra con su motivo.
    from app.contexto_cartera import convertir_serie

    moneda_de = {p["symbol"]: _moneda_segura(p.get("currency")) for p in con_precio}
    _, series_fx, _ = _fx_completo(service, {m for m in moneda_de.values() if m and m != fx.BASE},
                                   ahora=datetime.now(timezone.utc))
    en_usd: dict[str, list[tuple[date, float]]] = {}
    for symbol, serie in series.items():
        convertida = convertir_serie(serie, moneda_de.get(symbol), series_fx)
        if convertida:
            en_usd[symbol] = convertida
        else:
            fallos[symbol] = f"sin tipo de cambio de {moneda_de.get(symbol) or 'su moneda'} para pasar su histórico a dólares"
    series = en_usd

    # La volatilidad sale del histórico que ya está descargado para el estrés.
    # Sin esto la fila de low_volatility salía siempre vacía, teniendo el dato.
    for p in posiciones:
        puntos = series.get(p["symbol"])
        if puntos:
            p["vol_anual_pct"] = portfolio_risk.volatilidad_anualizada(puntos)

    correlacion = portfolio_risk.matriz_correlacion(
        portfolio_risk.ventana_reciente(series)
    )
    concentracion = (
        portfolio_risk.numero_efectivo_de_apuestas(correlacion["matriz"])
        if correlacion.get("disponible")
        else {
            "disponible": False,
            "nota": "Sin matriz de correlación no se puede contar apuestas independientes.",
        }
    )

    return {
        "disponible": True,
        "posiciones": posiciones,
        "sin_precio": sin_precio,
        "sin_convertir": divisas["sin_convertir"],
        "sin_historico": fallos,
        "correlacion": correlacion,
        "concentracion": concentracion,
        "look_through": portfolio_risk.look_through_etf(posiciones, holdings, sin_mirar),
        "exposicion": {
            "sector": portfolio_risk.exposicion(posiciones, "sector", "Sin sector"),
            "geografia": portfolio_risk.exposicion(posiciones, "pais", "Sin país"),
        },
        "caracteristicas": {
            **portfolio_risk.caracteristicas_ponderadas(posiciones, referencia),
            "universo_empresas": n_universo,
        },
        "estres": portfolio_risk.estres_en_crisis(posiciones, series),
        "nota_geografia": (
            "La geografía es el país de DOMICILIO, que es el dato que dan las "
            "fuentes gratuitas. Apple está domiciliada en Estados Unidos y vende "
            "medio mundo: esto mide riesgo regulatorio y de divisa, no exposición "
            "económica real."
        ),
    }


class EfectivoAnotar(BaseModel):
    moneda: str = Field("USD", min_length=3, max_length=8)
    importe: float = Field(ge=0, allow_inf_nan=False)
    as_of: str | None = Field(
        None, description=("Fecha del saldo (ISO): con hora, o un día UTC (hoy o mañana en UTC = ahora; uno pasado, "
                           "su final); por defecto, ahora")
    )
    nota: str | None = None


@router.post("/efectivo")
def anotar_efectivo(body: EfectivoAnotar, session: Session = Depends(get_session)):
    """Anota el efectivo disponible en una moneda. Se guarda la historia; manda
    el saldo más reciente (`oportunidad._ultimas_anotaciones`). Sin anotación, el
    efectivo es desconocido, no cero."""
    from app.db.models import CashBalance

    from app.oportunidad import _ultimas_anotaciones

    moneda = _moneda_legible(body.moneda)
    ahora = datetime.now(timezone.utc)
    leida = pit.marca(body.as_of) if body.as_of else (ahora, True)
    if leida is None:
        raise HTTPException(status_code=422, detail=f"Fecha inválida: {body.as_of!r}")
    momento, con_hora = leida
    if con_hora:
        # SQLite guarda la hora de pared sin zona y se relee como UTC: un saldo de
        # hace un minuto en +02:00 quedaba fechado dos horas en el futuro y el punto
        # en el tiempo lo descartaba (revisión de M3).
        cuando = momento.astimezone(timezone.utc)
    else:
        # Un día suelto es el saldo de ESE día, no su medianoche: como medianoche
        # perdía siempre contra un saldo con hora anotado antes ese mismo día, y
        # `POST {importe: 1000, as_of: hoy}` respondía 200 mientras mandaban los
        # 10.000 de la mañana (revisión de A4). Hoy, la hora del registro; un día
        # pasado, su último instante (lo que `punto_en_el_tiempo` da por sabido).
        # El día es el UTC, como todo el backend; el de mañana en UTC solo puede
        # ser el hoy de alguien al este (en Madrid, de 00:00 a 01:00 daba 422):
        # cuenta como hoy (revisión 3).
        cuando = ahora if momento in (ahora.date(), ahora.date() + timedelta(days=1)) else pit.fin_del_dia(momento)
    if cuando > ahora + timedelta(minutes=5):
        raise HTTPException(status_code=422, detail=(
            f"Un saldo no puede estar fechado en el futuro (hoy, en UTC, es el {fmt_fecha(ahora.date())})."))
    # El margen es por el desfase del reloj de quien llama, no para fechar en el
    # futuro: guardado tal cual, la pantalla decía «Sin efectivo anotado» durante
    # esos minutos (revisión de A4).
    cuando = min(cuando, ahora)
    fila = CashBalance(moneda=moneda, importe=body.importe, as_of=cuando, nota=body.nota)
    session.add(fila)
    session.commit()
    # Anotar un saldo antiguo (para la historia) no tapa uno más reciente, y la
    # respuesta lo dice: antes era un 200 mudo con el saldo de antes al mando.
    vigente = next(c for c in _ultimas_anotaciones(session, datetime.now(timezone.utc)) if c.moneda == moneda)
    nota = None
    if vigente.id != fila.id:
        # Sin suponer que era «para la historia»: al oeste de UTC, de noche, el
        # día de hoy de quien lo anota es el de ayer en UTC (revisión 3).
        nota = (
            f"Anotado con fecha del {fmt_fecha(_utc_iso(fila.as_of))} (el día se lee en UTC), pero no es el "
            f"saldo vigente: manda el de {fmt_fecha(_utc_iso(vigente.as_of), hora=True)} "
            f"({fmt_dinero(vigente.importe, moneda)}), más reciente. Si es tu saldo de hoy, anótalo sin fecha."
        )
    return {
        "id": fila.id,
        "moneda": moneda,
        "importe": fila.importe,
        "as_of": _utc_iso(fila.as_of),
        "vigente": vigente.id == fila.id,
        "nota": nota,
    }


@router.get("/efectivo")
def ver_efectivo(session: Session = Depends(get_session)):
    # La misma vigencia que usan Hoy y el coste de oportunidad: con la última
    # fila (`max(id)`), un saldo antiguo anotado después salía aquí como el de
    # hoy mientras los cálculos usaban el otro (auditoría del 19 oct).
    from app.oportunidad import _ultimas_anotaciones

    filas = sorted(_ultimas_anotaciones(session, datetime.now(timezone.utc)), key=lambda c: c.moneda)
    return {
        "saldos": [{"moneda": c.moneda, "importe": c.importe, "as_of": _utc_iso(c.as_of), "nota": c.nota} for c in filas],
        "nota": None if filas else "Sin efectivo anotado: el motor de coste de oportunidad lo trata como DESCONOCIDO.",
    }


@router.get("/contribucion")
def contribucion_al_riesgo(
    descargar: bool = False,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Cuánto riesgo aporta cada posición —no cuánto pesa— y qué se mueve junto.

    Pesos y series en dólares (cada fecha con su tipo). Lo que no se puede
    medir queda DESCONOCIDO y fuera, y el total dice qué parte describe.
    """
    from app import contexto_cartera

    ctx = contexto_cartera.construir(session, service, descargar=descargar)
    if not ctx["posiciones"]:
        # Con la cartera vacía decía «Ninguna posición abierta tiene precio y
        # moneda conocidos», como si hubiera posiciones sin datos, y ofrecía
        # descargar el histórico de nada (revisión 12, visual).
        return {"disponible": False, "sin_posiciones": True, "posiciones": [], "desconocidas": [],
                "nota": "No hay posiciones abiertas cuyo riesgo descomponer."}
    if not any(p.get("peso") for p in ctx["posiciones"]):
        return {"disponible": False, "posiciones": [], "desconocidas": ctx["sin_peso"],
                "nota": "Ninguna posición abierta tiene precio y moneda conocidos: no hay pesos que descomponer."}
    return {
        **portfolio_risk.contribucion_al_riesgo(ctx["posiciones"], ctx["series"], mercado=ctx["mercado"]),
        "total_usd": ctx["total_usd"],
        "indice_beta": contexto_cartera.INDICE_MERCADO if ctx["mercado"] else None,
    }


@router.get("/alerts")
def list_alerts(
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Alertas configuradas, evaluadas contra el precio actual (cacheado).

    La evaluación no vive aquí: está en `app.analysis.alertas`, que es el mismo
    módulo que usa `scripts/revisar_alertas.py`. Eso importa más de lo que
    parece — si el comando programado y la pestaña comparasen los precios cada
    uno a su manera, la app podría decir «cumplida» de algo que el cron nunca
    avisó, y no habría forma de saber cuál de los dos tiene razón.
    """
    from app.contexto_cartera import desdoblamientos_desde

    rows = session.execute(
        select(Alert, Instrument).join(Instrument, Alert.instrument_id == Instrument.id)
    ).all()
    ahora = datetime.now(timezone.utc)
    out, nuevas = [], {}
    cotizaciones: dict[str, dict] = {}

    def buscar(symbol):  # la respuesta entera: trae su estado, su fuente y su hora
        cotizaciones[symbol] = service.get("quote", symbol=symbol)
        return cotizaciones[symbol]

    for alert, instrument in rows:
        # La MISMA evaluación que el cron (`app.vigilancia`), sin reintentos:
        # una petición del navegador no debe quedarse dormida esperando.
        if alert.active:
            price, fallo, detalle = vigilancia.obtener_precio(buscar, instrument.symbol, reintentos=0)
        else:
            price, fallo, detalle = None, None, None
        consulta = desdoblamientos_desde(service, instrument.symbol, alert.created_at)
        # Ni cuenta como revisión seguida: abrir la app no es una pasada.
        r = vigilancia.evaluar_y_registrar(
            alert, instrument.symbol, price, fallo, detalle, ahora, consulta=consulta, sumar_errores=False)
        veredicto = r["veredicto"]
        if r["nueva"]:
            nuevas[alert.id] = r
        out.append(
            {
                "id": alert.id,
                "symbol": instrument.symbol,
                "kind": alert.kind,
                "condition": vigilancia.condicion_de_hoy(alert, consulta.splits),
                "active": alert.active,
                "current_price": price,
                # `triggered` sigue siendo tri-estado: None significa «no se ha
                # podido comprobar», que no es lo mismo que False. `estado` y
                # `motivo` dicen por qué, para que la pestaña pueda distinguir
                # una alerta tranquila de una que nadie ha mirado.
                "triggered": veredicto["cumple"] if veredicto["evaluable"] else None,
                "estado": veredicto["estado"],
                "motivo": veredicto["motivo"],
                # Con zona siempre: SQLite la pierde al guardar, y sin marcarla
                # el navegador leería el mismo instante como hora local.
                "triggered_at": (
                    utc.isoformat() if (utc := alertas.como_utc(alert.triggered_at)) else None
                ),
                "last_evaluated_at": (
                    utc.isoformat() if (utc := alertas.como_utc(alert.last_evaluated_at)) else None
                ),
                "last_error": alert.last_error,
                "consecutive_errors": alert.consecutive_errors or 0,
            }
        )
    # Salta aquí, pero el correo lo manda la vigilancia, en su próxima pasada.
    vigilancia.dejar_avisos_pendientes(session, nuevas, cotizaciones)
    session.commit()

    return {
        "alerts": out,
        # Si el comando programado existe y ha corrido, esto lo dice. Si no,
        # también: la pestaña no puede prometer avisos que nadie va a mandar.
        "vigilancia": alertas.ultima_pasada(_directorio_de_datos(), ahora),
    }


@router.post("/alerts")
def create_alert(
    body: AlertCreate,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    from app.contexto_cartera import desdoblamientos_desde

    instrument = get_or_create_instrument(session, body.symbol, service)
    condicion = {"op": body.op, "price": body.price}
    # Dos alertas idénticas mandarían dos avisos idénticos. Crear la misma otra
    # vez devuelve la que ya existe, diciéndolo. Si esa ya saltó, se rearma: pedirla
    # otra vez es pedir que avise otra vez, y devolver la gastada la dejaba en la
    # lista sin avisar nunca.
    for existente in session.execute(
        select(Alert).where(
            Alert.instrument_id == instrument.id,
            Alert.kind == "price",
            Alert.active.is_(True),
        )
    ).scalars():
        splits = desdoblamientos_desde(service, instrument.symbol, existente.created_at).splits
        if vigilancia.condicion_de_hoy(existente, splits) == condicion:
            rearmada = existente.triggered_at is not None
            if rearmada:
                vigilancia.rearmar(existente, condicion, datetime.now(timezone.utc))
                session.commit()
            return {"id": existente.id, "symbol": instrument.symbol, "duplicada": True, "rearmada": rearmada}
    alert = Alert(
        instrument_id=instrument.id,
        kind="price",
        condition=condicion,
    )
    session.add(alert)
    session.commit()
    return {"id": alert.id, "symbol": instrument.symbol, "duplicada": False, "rearmada": False}


@router.delete("/alerts/{alert_id}")
def delete_alert(alert_id: int, session: Session = Depends(get_session)):
    alert = session.get(Alert, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alerta no encontrada")
    session.delete(alert)
    session.commit()
    return {"deleted": alert_id}
