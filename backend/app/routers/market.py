"""Dashboard de mercado: índices, sectores, curva de rendimientos, macro y
calendario de resultados.

Estrategia de créditos: los índices y sectores usan ETFs proxy cotizados en
EE. UU. (los cubre el tier gratuito de Finnhub y se cachean 1 min); lo macro
sale de FRED (gratis, TTL 24 h). El VIX solo existe en yfinance (^VIX), por
eso fuerza `_order`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends

from sqlalchemy.orm import Session

from app.cache.cache import MarketDataService, Pasada
from app.contexto_cartera import lotes_abiertos
from app.datos import Estado
from app.db.engine import get_session
from app.deps import get_service
from app.etiquetas import lista_en_texto, nombre_de_sector
from app.formato import fmt_antiguedad
from app.providers.base import DataNotFoundError, ProviderError
from app.providers.router import AllProvidersFailedError
from app.simbolos import con_guion

router = APIRouter(prefix="/api/market", tags=["market"])

# Índices vía ETF proxy: cotizables con el tier gratuito de Finnhub.
INDEX_PROXIES = [
    ("SPY", "S&P 500 (SPY)"),
    ("QQQ", "Nasdaq 100 (QQQ)"),
    ("DIA", "Dow Jones (DIA)"),
    ("IWM", "Russell 2000 (IWM)"),
    ("XIU.TO", "TSX 60 (XIU)"),
    ("^VIX", "VIX"),
]

# Cada ETF SPDR sigue un sector GICS; el rótulo sale de la tabla de sectores de
# `app/etiquetas.py`, la misma que traduce el de cada acción. Aquí había otra
# traducción a mano, con «Utilities» en inglés y «Industriales» o
# «Comunicaciones» donde el resto de la app dice otra cosa (decisión de Victor,
# 30 nov: una sola tabla).
SECTOR_ETFS = [
    ("XLK", "Information Technology"),
    ("XLF", "Financials"),
    ("XLV", "Health Care"),
    ("XLE", "Energy"),
    ("XLI", "Industrials"),
    ("XLY", "Consumer Discretionary"),
    ("XLP", "Consumer Staples"),
    ("XLU", "Utilities"),
    ("XLB", "Materials"),
    ("XLRE", "Real Estate"),
    ("XLC", "Communication Services"),
]

YIELD_TENORS = [
    ("DGS1MO", "1M"),
    ("DGS3MO", "3M"),
    ("DGS6MO", "6M"),
    ("DGS1", "1A"),
    ("DGS2", "2A"),
    ("DGS5", "5A"),
    ("DGS10", "10A"),
    ("DGS30", "30A"),
]

MACRO_SERIES = [
    ("UNRATE", "Desempleo EE.\u00a0UU.", "pct"),  # sin partir la abreviatura (ítem 2.12)
    ("FEDFUNDS", "Tasa Fed (efectiva)", "pct"),
    ("CPIAUCSL", "Inflación (CPI, interanual)", "yoy"),
]


def _quote_or_none(service: MarketDataService, symbol: str) -> dict | None:
    kwargs: dict = {"symbol": symbol}
    if symbol.startswith("^"):
        kwargs["_order"] = ["yfinance"]  # índices puros: solo yfinance los sirve
    try:
        return service.get("quote", **kwargs)
    except (DataNotFoundError, AllProvidersFailedError, ProviderError):
        return None


@router.get("/overview")
def market_overview(service: MarketDataService = Depends(get_service)):
    return {
        "indices": [
            {"symbol": symbol, "label": label, "quote": _quote_or_none(service, symbol)}
            for symbol, label in INDEX_PROXIES
        ]
    }


@router.get("/sectors")
def sector_performance(service: MarketDataService = Depends(get_service)):
    """Rendimiento del día por sector (ETFs SPDR como proxy)."""
    sectors = []
    for symbol, gics in SECTOR_ETFS:
        quote = _quote_or_none(service, symbol)
        sectors.append(
            {
                "symbol": symbol,
                "label": nombre_de_sector(gics),
                "change_pct": quote.get("change_pct") if quote else None,
                "quote": quote,
            }
        )
    sectors.sort(key=lambda s: s["change_pct"] if s["change_pct"] is not None else -999, reverse=True)
    return {"sectors": sectors, "note": "Proxy: ETFs SPDR sectoriales; variación del día."}


# Tantos fallos seguidos de FRED y se deja de preguntar por las demás series: con
# FRED caído, la curva y los datos macro tardaban 36 s en no enseñar nada.
FALLOS_DE_FRED = 2


def _desde(dias: int) -> str:
    """El primero del mes en que cae «hoy menos `dias`».

    Con el día exacto, la clave de la caché cambiaba cada día y la copia guardada no
    se encontraba nunca al siguiente: con FRED caído, la pantalla se quedaba vacía
    teniendo los datos de ayer (revisión del 24 dic). Así solo cambia una vez al mes."""
    return (datetime.now(timezone.utc) - timedelta(days=dias)).date().replace(day=1).isoformat()


class _Series:
    """Las series de FRED de un bloque, y qué decir de las que no llegaron.

    Un fallo se pintaba como un dato que no existe: ocho «—», «Spread 10A−2A: —» y
    «sin fecha», sin decir que FRED no respondía ni dejar reintentar (revisión del
    24 dic). `error`, solo si no se leyó ninguna; con alguna leída, `aviso`."""

    def __init__(self, service: MarketDataService):
        self.pasada = Pasada(service, FALLOS_DE_FRED)
        self.leidas = 0
        self.sin_leer: dict[str, str] = {}
        self.antiguedad: int | None = None  # la de la copia más vieja que se sirvió

    def puntos(self, series_id: str, nombre: str, desde: str) -> list[dict]:
        """Los puntos con valor, del más antiguo al más reciente; vacía si no se leyó."""
        try:
            payload = self.pasada.get("macro", series_id=series_id, start=desde)
        except (DataNotFoundError, AllProvidersFailedError) as exc:
            self.sin_leer[nombre] = str(exc)
            return []
        self.leidas += 1
        if payload.get("estado") == Estado.VIEJO.value:
            self.antiguedad = max(self.antiguedad or 0, payload.get("antiguedad_segundos") or 0)
        return [p for p in payload["points"] if p["value"] is not None]

    def estado(self) -> dict:
        motivo = next(iter(self.sin_leer.values()), None)
        if self.leidas == 0:
            return {"error": motivo or "FRED no devolvió ninguna serie", "aviso": None}
        partes = []
        if self.antiguedad is not None:
            ahora = datetime.now(timezone.utc)
            edad = fmt_antiguedad(ahora - timedelta(seconds=self.antiguedad), ahora)
            partes.append(f"FRED no responde ahora: es la última copia guardada, de {edad}.")
        if self.sin_leer:
            partes.append(f"Sin leer: {lista_en_texto(list(self.sin_leer))}. {motivo}")
        return {"error": None, "aviso": " ".join(partes) or None}


@router.get("/yield-curve")
def yield_curve(service: MarketDataService = Depends(get_service)):
    """Curva de rendimientos del Tesoro EE. UU. (FRED, TTL 24 h) y spread 10A-2A.

    `error` dice por qué no hay ninguna cifra; `aviso`, qué plazos faltan o que la
    copia es vieja (`_Series`)."""
    series = _Series(service)
    desde = _desde(14)
    curve = []
    for series_id, tenor in YIELD_TENORS:
        puntos = series.puntos(series_id, tenor, desde)
        ultimo = puntos[-1] if puntos else {"value": None, "ts": None}
        curve.append({"tenor": tenor, "series_id": series_id, "value": ultimo["value"], "ts": ultimo["ts"]})
    spread_series = series.puntos("T10Y2Y", "el spread 10A−2A", _desde(365))
    return {
        "curve": curve,
        "spread_10y_2y": spread_series[-1]["value"] if spread_series else None,
        "spread_series": spread_series,
        "source": "fred",
        "note": "Un spread 10A-2A negativo = curva invertida (históricamente precede recesiones, no las garantiza).",
        **series.estado(),
    }


@router.get("/macro")
def macro_indicators(service: MarketDataService = Depends(get_service)):
    """Indicadores macro básicos desde FRED (TTL 24 h). `error` y `aviso`, como la curva."""
    series = _Series(service)
    desde = _desde(750)
    out = []
    for series_id, label, kind in MACRO_SERIES:
        valid = series.puntos(series_id, label, desde)
        if not valid:
            out.append({"series_id": series_id, "label": label, "value": None, "ts": None})
            continue
        latest = valid[-1]
        if kind == "yoy":
            # CPI llega como índice: la cifra útil es la variación interanual.
            base = next((p for p in reversed(valid) if p["ts"] <= _year_before(latest["ts"])), None)
            value = (
                (latest["value"] / base["value"] - 1) * 100 if base and base["value"] else None
            )
        else:
            value = latest["value"]
        out.append({"series_id": series_id, "label": label, "value": value, "ts": latest["ts"]})
    return {"indicators": out, "source": "fred", **series.estado()}


def _year_before(iso_date: str) -> str:
    dt = datetime.fromisoformat(iso_date)
    return dt.replace(year=dt.year - 1).date().isoformat()


# Cuántos eventos se sirven, los más próximos; `total` dice cuántos hay.
MAX_EVENTOS_CALENDARIO = 120


@router.get("/calendar")
def earnings_calendar(service: MarketDataService = Depends(get_service), session: Session = Depends(get_session)):
    """Próximos resultados (14 días), cacheado 12 h.

    Si el calendario falla, `events` es None y `error` dice por qué: con
    `events: []` la pantalla pintaba «Ninguna empresa anuncia resultados en los
    próximos 14 días», un fallo leído como «nada» (revisión 13). Y se recortaba
    a 120 (y la pantalla a 40) sin decirlo: `total` es cuántos hay antes del
    recorte, para escribir «40 de N, los más próximos».

    `tuyos`: los de tu cartera, buscados aquí y en TODO el calendario. Inicio los
    buscaba en los servidos y por el texto exacto: con BRK-B anotada y BRK.B en el
    calendario decía «ninguna empresa de tu cartera presenta cuentas» (revisión del
    24 dic). `sin_cubrir`: las tuyas de otra bolsa (SHOP.TO) sin evento propio; no
    se emparejan con SHOP, que es otra cotización, y tampoco se afirma que no
    presenten."""
    today = datetime.now(timezone.utc).date()
    try:
        payload = service.get(
            "earnings_calendar",
            start=today.isoformat(),
            end=(today + timedelta(days=14)).isoformat(),
        )
    except (AllProvidersFailedError, DataNotFoundError) as exc:
        return {"events": None, "total": None, "tuyos": None, "sin_cubrir": None, "error": str(exc)}
    events = sorted(payload["events"], key=lambda e: (e["date"] or "", e["symbol"] or ""))
    tuyas = {con_guion(s): s for s in lotes_abiertos(session)}
    # Con el símbolo como lo tienes anotado: es el de su ficha y el de tu tesis.
    tuyos = [{"symbol": tuyas[con_guion(e["symbol"])], "date": e["date"]}
             for e in events if con_guion(e["symbol"] or "") in tuyas]
    con_evento = {e["symbol"] for e in tuyos}
    return {
        "events": events[:MAX_EVENTOS_CALENDARIO],
        "total": len(events),
        "tuyos": tuyos,
        # Tras `con_guion`, un punto solo puede ser el sufijo de una bolsa.
        "sin_cubrir": sorted(s for clave, s in tuyas.items() if "." in clave and s not in con_evento),
        "error": None,
        "source": payload["source"],
        "as_of": payload["as_of"],
        "cached": payload.get("cached", False),
    }
