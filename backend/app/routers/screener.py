"""Screener con filtros combinables y presets documentados (Fase 4).

Restricción de coste: un screener que barre miles de tickers es imposible
con tiers gratuitos. Este screener evalúa un universo que TÚ defines (tu
watchlist, los pares de una empresa, una lista pegada), usando fundamentales
cacheados 24 h. Es honesto sobre esa limitación en vez de fingir cobertura
total.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import desdoblamientos, descarga_masiva
from app import punto_en_el_tiempo as pit
from app.analysis.backtest import metrics_from_period
from app.analysis.fundamentals import derive_ratio_series, growth_summary, salto_de_acciones
from app.analysis.markets import DEFAULT_MARKET, list_markets, load_market
from app.analysis.multifactor import (
    FAMILIAS,
    PESOS_POR_DEFECTO,
    historia_de_la_empresa,
    rankear,
    resumen_historico,
)
from app.analysis.screener import (
    DEFAULT_PRESETS,
    NO_PASA,
    PASA,
    SIN_COMPROBAR,
    evaluate_filters,
)
from app.cache.cache import MarketDataService
from app.cuentas_edgar import CuentasDeEdgar
from app.datos import Estado
from app.db.engine import get_session
from app.db.models import ScreenerPreset
from app.deps import get_service
from app.formato import ZONA_MERCADO, fmt_fecha, fmt_num, plural
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError, fallo_de_las_fuentes
from app.simbolos import Simbolo

router = APIRouter(prefix="/api/screener", tags=["screener"])

MAX_UNIVERSE = 25  # tope de seguridad: 25 símbolos = máx. 25 llamadas nuevas
SESIONES_ANO = 252


class FilterSpec(BaseModel):
    op: str = Field(pattern="^(gte|lte)$")
    value: float


class ScreenRequest(BaseModel):
    symbols: list[Simbolo] = Field(min_length=1, max_length=MAX_UNIVERSE)
    filters: dict[str, FilterSpec] = Field(default_factory=dict)


class PresetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    logic_md: str | None = None
    filters: dict[str, FilterSpec]


@router.get("/presets")
def list_presets(session: Session = Depends(get_session)):
    """Presets integrados + los que hayas guardado. Cada uno con su lógica."""
    saved = session.execute(select(ScreenerPreset)).scalars().all()
    return {
        "builtin": DEFAULT_PRESETS,
        "saved": [
            {
                "id": p.id,
                "name": p.name,
                "logic_md": p.logic_md,
                "filters": p.filters,
                "created_at": p.created_at.isoformat(),
            }
            for p in saved
        ],
    }


@router.post("/presets")
def create_preset(preset: PresetCreate, session: Session = Depends(get_session)):
    existing = session.execute(
        select(ScreenerPreset).where(ScreenerPreset.name == preset.name)
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"Ya existe un preset «{preset.name}»")
    record = ScreenerPreset(
        name=preset.name,
        logic_md=preset.logic_md,
        filters={k: v.model_dump() for k, v in preset.filters.items()},
    )
    session.add(record)
    session.commit()
    return {"id": record.id, "name": record.name}


@router.delete("/presets/{preset_id}")
def delete_preset(preset_id: int, session: Session = Depends(get_session)):
    record = session.get(ScreenerPreset, preset_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Preset no encontrado")
    session.delete(record)
    session.commit()
    return {"deleted": preset_id}


@router.post("/run")
def run_screen(
    request: ScreenRequest = Body(...),
    service: MarketDataService = Depends(get_service),
):
    """Evalúa el universo indicado. Cada resultado explica qué filtro falló."""
    symbols = []
    for symbol in request.symbols:  # ya validados y en mayúsculas (tipo `Simbolo`)
        if symbol not in symbols:
            symbols.append(symbol)

    filters = {k: v.model_dump() for k, v in request.filters.items()}
    rows, unavailable = [], []
    for symbol in symbols:
        try:
            fundamentals = service.get("fundamentals", symbol=symbol)
        except (DataNotFoundError, AllProvidersFailedError) as exc:
            unavailable.append({"symbol": symbol, "reason": str(exc)})
            continue
        result = evaluate_filters(fundamentals["metrics"], filters)
        rows.append(
            {
                "symbol": symbol,
                "passes": result["passes"],
                "estado": result["estado"],
                "checks": result["checks"],
                "metrics": fundamentals["metrics"],
                "source": fundamentals["source"],
                "cached": fundamentals.get("cached", False),
            }
        )

    # Las que no se pudieron comprobar, entre las que pasan y las que suspenden:
    # les falta un dato (o un múltiplo sale negativo), no les sobra un defecto.
    orden = {PASA: 0, SIN_COMPROBAR: 1, NO_PASA: 2}
    rows.sort(key=lambda r: (orden[r["estado"]], r["symbol"]))
    return {
        "results": rows,
        "unavailable": unavailable,
        "passed": sum(1 for r in rows if r["estado"] == PASA),
        # Aparte: «0 de 8 pasan» no decía cuántas suspenden y cuántas no se
        # pudieron comprobar (revisión 12, visual).
        "no_pasan": sum(1 for r in rows if r["estado"] == NO_PASA),
        "sin_comprobar": sum(1 for r in rows if r["estado"] == SIN_COMPROBAR),
        "evaluated": len(rows),
        "note": (
            "El screener evalúa el universo que le das, no todo el mercado: los "
            "tiers gratuitos no permiten barridos masivos. Un dato ausente nunca "
            "aprueba su filtro, ni lo suspende, y un múltiplo negativo frente a un "
            "máximo tampoco: la empresa queda sin comprobar."
        ),
    }


# ---------------------------------------------------------------------------
# Screener multifactor
# ---------------------------------------------------------------------------
#
# Coste de API: CERO llamadas adicionales sobre lo que la lista diaria ya
# descarga. El momentum, el precio y la volatilidad vienen de la descarga masiva
# (una por sector, cacheada 6 h) y los fundamentales de EDGAR, que es gratis y
# está cacheado 24 h. Un screener de seis factores sobre 500 empresas suele ser
# imposible con tiers gratuitos; aquí sale gratis porque reaprovecha lo que ya
# está en la caché.


class MultifactorRequest(BaseModel):
    market: str = Field(DEFAULT_MARKET, max_length=32)
    # Pesos en cualquier escala: lo que importa es la proporción entre ellos.
    weights: dict[str, float] = Field(default_factory=dict)
    # Cuántas empresas del ranking traen su historia frente a sí mismas.
    con_historia: int = Field(15, ge=0, le=50)
    budget: int = Field(60, ge=1, le=500)


def _vol_anual_pct(precio: dict | None) -> float | None:
    """Volatilidad anualizada desde la diaria que ya trae la descarga masiva."""
    diaria = (precio or {}).get("daily_vol_pct")
    return round(diaria * (SESIONES_ANO**0.5), 2) if diaria else None


def _splits(service: MarketDataService, symbol: str, bloque: dict) -> list[dict] | None:
    """Los desdoblamientos sin gastar una llamada por empresa: los del año que trae la
    descarga masiva y, si se abrió su ficha hace poco, los de antes.

    Los recientes salen SIEMPRE de la descarga que trajo el precio: es la escala en que
    está. Con la copia de la ficha por delante, una empresa abierta ayer y desdoblada
    10×1 hoy salía con un PER de 2,5 donde la lista del día decía 25 (revisión de las
    costuras, 24 dic). Con el año basta para el precio (el último 10-K es de hace menos);
    para el BPA de hace cinco ejercicios, no: `salto_de_acciones`."""
    recientes = bloque["splits"].get(symbol)
    if recientes is None:  # no se sabe, que no es «no hubo ninguno» (`descarga_masiva`)
        return None
    dia = pit.dia_utc((bloque["precios"].get(symbol) or {}).get("as_of"))
    if dia is None:
        return recientes
    # La descarga cubre un año de cierres; 360 días, por si el primero cae en un puente.
    limite = (dia - timedelta(days=360)).isoformat()
    guardados = (service.cache.get("splits", {"symbol": symbol}) or {}).get("splits") or []
    return [g for g in guardados if str(g.get("fecha")) < limite] + recientes


# Por qué una empresa se queda sin puntuar por un FALLO, no porque no tenga datos.
SIN_CUENTAS_POR_UN_FALLO = "sin cuentas porque EDGAR falló"


def _reunir(service: MarketDataService, market_data: dict, budget: int) -> dict:
    """Todo lo que necesitan los seis factores, sin gastar una llamada de más.

    Devuelve {empresas, sin_datos, pendientes, fallidas, viejas, precios_viejos,
    sin_ellas, sin_configurar, series}.
    `series` guarda los ratios ejercicio a ejercicio de cada empresa: es lo que
    alimenta el percentil histórico, y sale del mismo `financials` que ya se
    descargó para los factores.

    `fallidas`: a las que una fuente no pudo dar el precio o las cuentas. Quedan
    fuera del ranking, como en la lista del día: con EDGAR caída entraban solo con
    momentum y volatilidad, el compuesto se repartía sobre ese 35 % y las cinco
    primeras del S&P 500 eran financieras sin una sola cuenta leída, bajo un
    «Universo completo: 502 empresas evaluadas» (24 dic). `sin_configurar`: cuántas
    van sin cuentas porque falta EDGAR_USER_AGENT; no se reintentan, pero se dice.
    `viejas`: las que van con la última copia guardada porque EDGAR no contesta, y
    `sin_ellas`: las que EDGAR contestó que no tiene. Canadá salía ordenada solo por el
    precio, con «—» y «Cob. 35 %», sin una palabra de por qué (24 dic).
    `precios_viejos`: {símbolo: desde cuándo} de las que van con el precio de una copia
    rescatada porque Yahoo no contesta.
    """
    empresas: list[dict] = []
    sin_datos: list[dict] = []
    pendientes: list[str] = []
    fallidas: list[dict] = []
    precios_viejos: dict[str, str | None] = {}
    sin_ellas: list[str] = []
    sin_configurar = 0
    series: dict[str, list[dict]] = {}
    restante = budget
    edgar = CuentasDeEdgar(service)

    for sector, companies in market_data["sectors"].items():
        symbols = [c["symbol"] for c in companies]
        nombres = {c["symbol"]: c["name"] for c in companies}
        bloque = descarga_masiva.leer(service, symbols)
        momentum, precios = bloque["momentum"], bloque["precios"]

        for symbol in symbols:
            if symbol in bloque["fallidas"]:
                fallidas.append({"symbol": symbol, "motivo": descarga_masiva.SIN_PRECIO_POR_UN_FALLO})
                continue
            if symbol in bloque["sin_cotizar"]:
                sin_datos.append({"symbol": symbol, "motivo":
                                  descarga_masiva.motivo_sin_cotizar(bloque["sin_cotizar"][symbol])})
                continue
            precio = precios.get(symbol) or {}
            ultimo = precio.get("last")

            # EDGAR es gratis, pero una primera pasada sobre 500 empresas son
            # 500 descargas: lo cacheado no cuesta y lo nuevo va con
            # presupuesto, igual que en la lista diaria. Lo que no entra queda
            # en `pendientes` y la siguiente petición sigue por donde iba.
            if not edgar.gratis(symbol) and not edgar.caida:
                if restante <= 0:
                    pendientes.append(symbol)
                    continue
                restante -= 1
            try:
                # Con el BPA y las acciones en la escala del precio, que viene ya
                # dividido por los desdoblamientos (`desdoblamientos.py`).
                financials = desdoblamientos.ajustar_cuentas(
                    edgar.pedir(symbol), _splits(service, symbol, bloque))
            except DataNotFoundError:
                financials = None  # EDGAR contestó que no la tiene: no es un fallo
                sin_ellas.append(symbol)
            except AllProvidersFailedError as exc:
                if fallo_de_las_fuentes(exc):
                    fallidas.append({"symbol": symbol, "motivo": SIN_CUENTAS_POR_UN_FALLO})
                    continue
                financials = None
                sin_configurar += 1
                restante += 1  # sin clave no se descargó nada: no gasta
            if precio.get("estado") == Estado.VIEJO.value:
                precios_viejos[symbol] = precio.get("as_of")

            metrics: dict = {}
            crecimiento: dict = {}
            market_cap = None
            periodos = desdoblamientos.para_comparar(financials or {})
            if periodos and ultimo:
                periodo = periodos[-1]
                acciones = periodo.get("shares_outstanding")
                metrics = metrics_from_period(periodo, ultimo, acciones)
                ratios = derive_ratio_series(periodos)
                series[symbol] = ratios
                # ROIC no sale de `metrics_from_period` y es de los mejores
                # indicadores de calidad que hay: se toma de la serie anual,
                # que ya está calculada.
                if ratios:
                    metrics["roic"] = ratios[-1].get("roic")
                crecimiento = growth_summary(periodos)
                if salto_de_acciones(periodos):
                    crecimiento["eps_cagr"] = None
                # Tras una escisión no se sabe cuántas acciones hay (`es_desdoblamiento`):
                # sin tamaño, antes que uno multiplicado por el factor.
                if acciones and not periodo.get("acciones_solo_de_escala"):
                    market_cap = ultimo * acciones

            tiene_algo = (
                any(v is not None for v in metrics.values())
                or momentum.get(symbol) is not None
                or precio.get("daily_vol_pct") is not None
            )
            if not tiene_algo:
                sin_datos.append({"symbol": symbol, "motivo": "sin fundamentales ni precio"})
                continue

            empresas.append(
                {
                    "symbol": symbol,
                    "name": nombres.get(symbol),
                    "sector": sector,
                    "metrics": metrics,
                    "momentum": momentum.get(symbol),
                    "vol_anual_pct": _vol_anual_pct(precio),
                    "market_cap": market_cap,
                    "crecimiento": crecimiento,
                    "price": ultimo,
                }
            )

    return {"empresas": empresas, "sin_datos": sin_datos, "pendientes": pendientes,
            "fallidas": fallidas, "viejas": edgar.viejas, "precios_viejos": precios_viejos, "sin_ellas": sin_ellas,
            "sin_configurar": sin_configurar, "series": series}


def _nota_de_cobertura(reunido: dict) -> str:
    """Qué falta y por qué, y solo «seguirá por donde iba» si es verdad."""
    pendientes, fallidas = len(reunido["pendientes"]), reunido["fallidas"]
    partes = []
    if pendientes:
        partes.append(
            f"Faltan {fmt_num(pendientes, 0)} empresas por descargar. Los estados "
            "financieros se traen de EDGAR (gratis) y se cachean 24 h: vuelve a "
            "lanzarlo y seguirá por donde iba hasta completar el mercado."
        )
    if fallidas:
        motivos = Counter(f["motivo"] for f in fallidas)
        partes.append(
            f"Fuera del ranking por un fallo de las fuentes: "
            f"{'; '.join(f'{fmt_num(n, 0)} {m}' for m, n in motivos.most_common())}. "
            "No es que no tengan datos: vuelve a lanzarlo dentro de un rato."
        )
    if reunido["viejas"]:
        n = len(reunido["viejas"])
        partes.append(f"{fmt_num(n, 0)} {plural(n, 'empresa va', 'empresas van')} con las últimas cuentas guardadas, "
                      "de hace más de un día: EDGAR no responde ahora.")
    if reunido["precios_viejos"]:
        n, dias = len(reunido["precios_viejos"]), sorted(filter(None, reunido["precios_viejos"].values()))
        partes.append(f"{fmt_num(n, 0)} {plural(n, 'empresa va', 'empresas van')} con el precio "
                      f"{f'del {fmt_fecha(dias[0], zona=ZONA_MERCADO)}' if dias else 'de una copia guardada'}: "
                      "Yahoo no responde ahora.")
    if reunido["sin_configurar"]:
        partes.append(
            f"{fmt_num(reunido['sin_configurar'], 0)} empresas van sin cuentas porque falta EDGAR_USER_AGENT en "
            "el archivo .env: se ordenan solo por momentum, volatilidad y lo que no sale de ellas."
        )
    if not partes:
        n = len(reunido["empresas"])
        partes.append(f"Universo completo: {fmt_num(n, 0)} {plural(n, 'empresa evaluada', 'empresas evaluadas')}.")
    if reunido["sin_ellas"]:
        n = len(reunido["sin_ellas"])
        partes.append(f"{fmt_num(n, 0)} no {plural(n, 'la', 'las')} tiene EDGAR: "
                      f"{plural(n, 'va', 'van')} sin valor, calidad ni crecimiento.")
    return " ".join(partes)


@router.get("/multifactor/meta")
def multifactor_meta():
    """Las familias, sus pesos de partida y los mercados disponibles."""
    return {
        "familias": {f: FAMILIAS[f] for f in FAMILIAS},
        "pesos_por_defecto": PESOS_POR_DEFECTO,
        "markets": list_markets(),
    }


@router.post("/multifactor")
def run_multifactor(
    request: MultifactorRequest = Body(...),
    service: MarketDataService = Depends(get_service),
):
    """Ranking multifactor sobre un mercado, con los pesos que tú decidas.

    Dos cosas que lo separan de un screener normal:

    1. **Todo se normaliza dentro del sector.** Un P/E de 9 es caro en banca y
       barato en software, y un corte absoluto llenaría cualquier lista de
       bancos y utilities todos los años.
    2. **Cada métrica trae su percentil frente a la propia historia de la
       empresa.** El corte transversal dice quién va mejor hoy; solo la serie
       temporal dice si eso es normal en ellos o un extremo del que se vuelve.
    """
    try:
        market_data = load_market(request.market)
    except KeyError:
        raise HTTPException(
            status_code=404, detail=f"Mercado desconocido: {request.market}"
        ) from None

    reunido = _reunir(service, market_data, request.budget)
    empresas, series = reunido["empresas"], reunido["series"]
    if not empresas:
        raise HTTPException(
            status_code=502,
            detail=(
                f"No se pudo reunir datos de ninguna empresa. {_nota_de_cobertura(reunido)}"
                if reunido["fallidas"] or reunido["pendientes"] else
                "No se pudo reunir datos de ninguna empresa: ninguna fuente tiene sus precios ni sus cuentas."
            ),
        )

    try:
        resultado = rankear(empresas, request.weights or None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    nombres = {e["symbol"]: e.get("name") for e in empresas}
    precios = {e["symbol"]: e.get("price") for e in empresas}
    for fila in resultado["ranking"]:
        fila["name"] = nombres.get(fila["symbol"])
        fila["price"] = precios.get(fila["symbol"])

    # La historia solo para las primeras: no por coste —ya está descargada— sino
    # porque una tabla de percentiles de 500 empresas no la lee nadie.
    for fila in resultado["ranking"][: request.con_historia]:
        anual = series.get(fila["symbol"]) or []
        if not anual:
            fila["historia"] = {"medidas": 0, "metricas": {}}
            continue
        historia = historia_de_la_empresa(anual, anual[-1])
        fila["historia"] = {
            "metricas": historia,
            "ejercicios": len(anual),
            "desde": anual[0].get("fiscal_year"),
            "hasta": anual[-1].get("fiscal_year"),
            **resumen_historico(historia),
        }

    return {
        **resultado,
        "market_key": request.market,
        "market_name": market_data["name"],
        "evaluadas": len(empresas),
        "sin_datos": reunido["sin_datos"],
        "pendientes": reunido["pendientes"],
        # Lo que un fallo dejó fuera tampoco está cubierto (como en la lista del día).
        "fallidas": reunido["fallidas"],
        # Con las cuentas de ayer porque EDGAR no contesta: están, pero no son las de hoy.
        "cuentas_viejas": reunido["viejas"],
        "precios_viejos": sorted(reunido["precios_viejos"]),
        "completo": not any(reunido[k] for k in ("pendientes", "fallidas", "viejas", "precios_viejos", "sin_configurar")),
        "nota_cobertura": _nota_de_cobertura(reunido),
        "nota_coste": (
            "Este screener no gasta ni una llamada más que la lista diaria: "
            "momentum, precio y volatilidad salen de la descarga masiva por "
            "sector, y los fundamentales de EDGAR, que es gratis."
        ),
    }
