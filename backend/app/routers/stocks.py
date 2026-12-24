from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse

from app import desdoblamientos
from app.analysis.fundamentals import derive_ratio_series, growth_summary, nota_deuda_parcial
from app.analysis.health import es_financiera, health_snapshot
from app.analysis import logos
from app.analysis.indicators import macd, primera_barra, rsi, sma
from app.analysis.risk import annualized_volatility, beta, daily_returns, max_drawdown, ventana
from app.analysis.screener import multiplo_sin_lectura
from app.analysis.valuation import cimientos, scenario_set, sensitivity_grid
from app.cache.cache import MarketDataService
from app.config import settings
from app.deps import get_service
from app.formato import ZONA_MERCADO, decimales_precio
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.schemas.market import (
    DcfRequest,
    FundamentalsResponse,
    HistoryResponse,
    ProfileResponse,
    QuoteResponse,
)
from app.simbolos import SimboloRuta, validar_simbolo

router = APIRouter(prefix="/api/stocks", tags=["stocks"])


# range -> (intervalo, meses hacia atrás; None = lo que va de año). 5A/10A usan
# barras semanales para mantener el payload razonable; los indicadores se
# calculan sobre el intervalo mostrado (convención de las plataformas de charting).
_RANGES: dict[str, tuple[str, int | None]] = {
    "1M": ("1day", 1),
    "3M": ("1day", 3),
    "6M": ("1day", 6),
    "YTD": ("1day", None),
    "1Y": ("1day", 12),
    "5Y": ("1week", 60),
    "10Y": ("1week", 120),
}

# Cuántas barras se piden: el rango más largo de cada intervalo más las 199 que la
# media de 200 necesita antes de la primera, que se recortan DESPUÉS de calcular.
# Con las del rango a secas, el RSI 14 de BTC-USD era 44,3 en 1Y y 21,4 en 1M, y la
# SMA 200 no existía por debajo del año (revisión del 24 dic). Un año de cripto son
# 365 barras, no 252. El mismo número para todos los rangos: una sola descarga.
_BARRAS = {"1day": 600, "1week": 730}


def _fetch(service: MarketDataService, data_type: str, **kwargs) -> dict:
    try:
        return service.get(data_type, **kwargs)
    except DataNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _nan_to_none(series: pd.Series) -> list[float | None]:
    return [None if pd.isna(v) else round(float(v), 4) for v in series]


def _medias(series: pd.Series) -> list[float | None]:
    """Una media móvil es un precio: con 4 decimales fijos, a 0,00004 salía 0,0
    y a 0,00005 el doble del precio, pintadas junto a las velas (revisión de
    A1). Al menos 4 decimales, como antes, y más si el precio los necesita."""
    return [None if pd.isna(v) else round(float(v), max(4, decimales_precio(float(v)))) for v in series]


@router.get("/{symbol}/quote", response_model=QuoteResponse)
def get_quote(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    return _fetch(service, "quote", symbol=validar_simbolo(symbol))


@router.get("/{symbol}/profile", response_model=ProfileResponse)
def get_profile(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    return _fetch(service, "profile", symbol=validar_simbolo(symbol))


@router.get("/{symbol}/fundamentals", response_model=FundamentalsResponse)
def get_fundamentals(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    return _fetch(service, "fundamentals", symbol=validar_simbolo(symbol))


def _directorio_de_logos() -> Path:
    """Junto a la base de datos, que es donde ya vive lo que es tuyo y local.

    `backend/data/` está en .gitignore, así que los logos descargados no acaban
    en el repositorio por accidente.
    """
    return Path(settings.database_path).parent / "logos"


@router.get("/{symbol}/logo")
def get_logo(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    """El logo de la empresa, servido desde TU disco.

    El backend lo descarga una vez y lo guarda; el navegador nunca habla con un
    tercero. Un 404 aquí es la respuesta normal para la mayoría de las empresas
    pequeñas —no tienen logo en ninguna fuente gratuita— y la UI pinta un
    monograma con las iniciales en vez de dejar un hueco que parece un error.
    """
    symbol = validar_simbolo(symbol)
    directorio = _directorio_de_logos()

    # 1. ¿Ya está en disco? Un logo no cambia; esto no caduca a propósito.
    encontrado = logos.buscar_en_disco(directorio, symbol)
    if encontrado:
        ruta, mime = encontrado
        return FileResponse(
            ruta,
            media_type=mime,
            headers={"Cache-Control": "public, max-age=604800"},
        )

    # 2. La URL sale del perfil, que ya está cacheado 24 h: sin llamada extra.
    try:
        perfil = service.get("profile", symbol=symbol)
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        raise HTTPException(status_code=404, detail=f"Sin perfil para {symbol}: {exc}") from exc

    url = perfil.get("logo_url")
    if not url:
        raise HTTPException(
            status_code=404,
            detail=(
                f"{symbol} no tiene logo en la fuente. Es lo normal fuera de las "
                "grandes: la UI pinta las iniciales."
            ),
        )

    try:
        datos, mime, ext = logos.descargar(url)
    except logos.LogoRechazado as exc:
        # El motivo viaja al cliente a propósito: «no se ve el logo» sin más es
        # imposible de diagnosticar, y aquí las causas son muy distintas entre sí.
        raise HTTPException(status_code=404, detail=f"Logo no utilizable: {exc}") from exc

    ruta = logos.guardar(directorio, symbol, datos, ext)
    return FileResponse(
        ruta, media_type=mime, headers={"Cache-Control": "public, max-age=604800"}
    )


@router.get("/{symbol}/history", response_model=HistoryResponse)
def get_history(
    symbol: SimboloRuta,
    range: str = Query("1Y", pattern="^(1M|3M|6M|YTD|1Y|5Y|10Y)$"),
    service: MarketDataService = Depends(get_service),
):
    symbol = validar_simbolo(symbol)
    interval, meses = _RANGES[range]
    payload = _fetch(
        service, "price_history", symbol=symbol, interval=interval, outputsize=_BARRAS[interval]
    )

    barras = payload["bars"]
    closes = pd.Series([bar["close"] for bar in barras], dtype="float64")
    macd_df = macd(closes)
    # El año, el de la bolsa: a las 02:00 UTC del 1 de enero en Nueva York aún es el anterior.
    desde = primera_barra(
        [date.fromisoformat(str(bar["ts"])[:10]) for bar in barras], meses,
        datetime.now(ZoneInfo(ZONA_MERCADO)).year,
    )
    return {
        **payload,
        "range": range,
        "bars": barras[desde:],
        "indicators": {
            "sma20": _medias(sma(closes, 20)[desde:]),
            "sma50": _medias(sma(closes, 50)[desde:]),
            "sma200": _medias(sma(closes, 200)[desde:]),
            "rsi14": _nan_to_none(rsi(closes, 14)[desde:]),
            "macd": {
                "macd": _nan_to_none(macd_df["macd"][desde:]),
                "signal": _nan_to_none(macd_df["signal"][desde:]),
                "histogram": _nan_to_none(macd_df["histogram"][desde:]),
            },
        },
    }


# ---------------------------------------------------------------------------
# Fase 2: estados financieros, salud, valoración, pares, riesgo, filings
# ---------------------------------------------------------------------------


def _cuentas(service: MarketDataService, symbol: str) -> dict:
    """Los estados financieros con el BPA y las acciones en la escala del precio, y la
    misma en todos los ejercicios (`app/desdoblamientos.py`)."""
    financials = _fetch(service, "financials", symbol=symbol)
    return desdoblamientos.ajustar_cuentas(financials, desdoblamientos.de_servicio(service, symbol))


@router.get("/{symbol}/financials")
def get_financials(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    """Estados financieros anuales (EDGAR) + ratios derivados + crecimiento.

    Una sola descarga cacheada 24 h alimenta todo el análisis fundamental:
    es la vía barata en créditos de API.
    """
    payload = _cuentas(service, validar_simbolo(symbol))
    payload["ratios"] = derive_ratio_series(payload["periods"])
    payload["growth"] = growth_summary(desdoblamientos.para_comparar(payload))
    # El BPA de la tabla no es el del filing si la acción se desdobló después; sin
    # poder consultarlo, va como se presentó y su crecimiento queda sin medir.
    nota = desdoblamientos.nota(payload["periods"], payload.get("desdoblamientos_sin_comprobar"))
    if nota:
        payload["nota_escala"] = nota
    return payload


@router.get("/{symbol}/health")
def get_health(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    """Altman Z, Piotroski F y cobertura de intereses, con desglose completo."""
    symbol = validar_simbolo(symbol)
    financials = _cuentas(service, symbol)
    market_cap = None
    perfil: dict = {}
    try:
        perfil = service.get("profile", symbol=symbol) or {}
        market_cap = perfil.get("market_cap")
    except (DataNotFoundError, AllProvidersFailedError):
        pass  # sin market cap, el Z-score reporta el componente faltante
    # Con el sector del perfil: en una financiera la Z no se aplica (M16;
    # decisión de Victor, 30 nov). Sin perfil no se sabe, y se calcula como siempre.
    financiera = es_financiera(perfil.get("sector"), perfil.get("industry"))
    # «Sin nuevas acciones» de Piotroski compara dos ejercicios: un 10×1 entre los dos
    # no es una dilución, y sin saber si lo hubo la señal queda sin datos.
    snapshot = health_snapshot(desdoblamientos.para_comparar(financials), market_cap, financiera)
    snapshot.update(
        {
            "symbol": symbol,
            "source": financials["source"],
            "as_of": financials["as_of"],
            "cached": financials.get("cached", False),
            "market_cap_used": market_cap,
        }
    )
    return snapshot


# --- Alias obsoletos del DCF de la ficha (ítem 3.3) -----------------------------------
#
# La pestaña Valoración de la ficha usaba estos dos endpoints con supuestos propios
# (WACC 11/10/9 %, crecimiento ±3 puntos escrito en el frontend, el sugerido
# acotado a [0 %, 15 %], que subía a 0 % un crecimiento negativo medido) y un valor
# puntual por escenario: tres precios objetivo. Ahora enseña un resumen de
# `POST /api/valuation/{s}`, el único DCF de la app. Se quedan UNA versión con la
# respuesta de siempre (el golden `dcf_ficha` la congela) para no romper a quien los
# llame, y se retiran en la siguiente. La aritmética es la de
# `app/analysis/valuation.py`; aquí solo queda el tope legado del crecimiento
# sugerido y la negativa a calcular sin deuda neta. La comparación de supuestos de
# las dos implementaciones está en docs/VALORACION.md, «Un solo DCF».
SUCESOR_DCF = "/api/valuation/{symbol}"


def _marcar_obsoleto(response: Response, symbol: str) -> None:
    """Que se vea en la respuesta, no solo en la documentación: `Deprecation` y un
    `Link` al sucesor. En OpenAPI van con `deprecated=True`."""
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = f'<{SUCESOR_DCF.format(symbol=symbol)}>; rel="successor-version"'


@router.get("/{symbol}/valuation/defaults", deprecated=True)
def get_valuation_defaults(
    symbol: SimboloRuta, response: Response, service: MarketDataService = Depends(get_service)
):
    """OBSOLETO (ítem 3.3): usa `POST /api/valuation/{symbol}`, que propone los
    escenarios desde el histórico y devuelve rangos. Se retira en la próxima versión.

    Valores de partida del DCF de la ficha, derivados de datos reales (EDGAR +
    cotización cacheada)."""
    symbol = validar_simbolo(symbol)
    _marcar_obsoleto(response, symbol)
    financials = _cuentas(service, symbol)
    c = cimientos(desdoblamientos.para_comparar(financials))
    growth = c["crecimiento"]

    price = None
    try:
        price = service.get("quote", symbol=symbol).get("price")
    except (DataNotFoundError, AllProvidersFailedError):
        pass

    # `is None`, no `or`: un crecimiento medido de 0,0 es un dato (la empresa
    # estancada) y con `or` se cambiaba por el de ingresos.
    suggested_growth = growth.get("fcf_cagr")
    if suggested_growth is None:
        suggested_growth = growth.get("revenue_cagr")
    if suggested_growth is not None:
        # El tope legado de este alias, [0 %, 15 %]. El módulo respeta un
        # crecimiento negativo medido; este lo subía a 0 % (M5). Se conserva solo
        # para no cambiar la respuesta durante la versión que le queda.
        suggested_growth = max(0.0, min(suggested_growth, 0.15))
    return {
        "symbol": symbol,
        "source": financials["source"],
        "as_of": financials["as_of"],
        "cached": financials.get("cached", False),
        "base_fcf": c["base_fcf"],
        "net_debt": c["net_debt"],
        # La moneda del FCF y de la deuda, la que declaran los estados
        # financieros: sin ella los rótulos iban sin moneda. Ausente (una copia
        # en caché de antes), None: no se supone (decisión de Victor, 30 nov).
        "moneda": financials.get("moneda"),
        "deuda_parcial": c["deuda_parcial"],
        "nota_deuda": nota_deuda_parcial(c["deuda_parcial"]) if c["deuda_parcial"] else None,
        "shares_outstanding": c["shares_outstanding"],
        "historical_growth": growth,
        "suggested_growth_capped": suggested_growth,
        "current_price": price,
        "fiscal_year": c["fiscal_year"],
        "note": (
            "Punto de partida calculado desde estados financieros reales; "
            "edita cada supuesto según tu propia tesis."
        ),
    }


@router.post("/{symbol}/valuation/dcf", deprecated=True)
def post_dcf(
    symbol: SimboloRuta,
    response: Response,
    request: DcfRequest = Body(...),
    service: MarketDataService = Depends(get_service),
):
    """OBSOLETO (ítem 3.3): usa `POST /api/valuation/{symbol}` con tus `escenarios`
    (y, si quieres, `base_fcf`, `net_debt`, `shares_outstanding`, `years`): devuelve
    un rango por escenario en vez de un valor. Se retira en la próxima versión.

    DCF con TUS supuestos, un valor por escenario y la matriz WACC × crecimiento.
    Cálculo 100 % local: no gasta APIs.
    """
    symbol = validar_simbolo(symbol)
    _marcar_obsoleto(response, symbol)
    if request.net_debt is None or request.net_debt != request.net_debt:
        raise HTTPException(
            status_code=422,
            detail=(
                "Falta la deuda neta. Sin ella no hay valor por acción: suponerla "
                "cero valoraría la empresa como si no debiera nada. Escríbela "
                "(puede ser negativa si tiene más caja que deuda)."
            ),
        )
    try:
        scenarios = scenario_set(
            {
                name: sc.model_dump()
                for name, sc in request.scenarios.items()
            },
            base_fcf=request.base_fcf,
            years=request.years,
            net_debt=request.net_debt,
            shares_outstanding=request.shares_outstanding,
        )
        base = request.scenarios.get("base")
        sensitivity = (
            sensitivity_grid(
                base_fcf=request.base_fcf,
                growth_rate=base.growth_rate,
                discount_rate=base.discount_rate,
                terminal_growth=base.terminal_growth,
                years=request.years,
                net_debt=request.net_debt,
                shares_outstanding=request.shares_outstanding,
            )
            if base
            else None
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    price = None
    try:
        price = service.get("quote", symbol=symbol).get("price")
    except (DataNotFoundError, AllProvidersFailedError):
        pass
    return {
        "symbol": symbol,
        "scenarios": scenarios,
        "sensitivity": sensitivity,
        "current_price": price,
        "computed_by": "app",  # calculado con datos, no generado por LLM
    }


@router.get("/{symbol}/peers")
def get_peers(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    """Comparativa contra pares del sector con percentiles.

    Coste acotado: máx. 6 pares, fundamentales cacheados 24 h y lista de
    pares cacheada 7 días.
    """
    symbol = validar_simbolo(symbol)
    peers_payload = _fetch(service, "peers", symbol=symbol)
    peer_symbols = peers_payload["peers"][:6]

    rows = []
    target_metrics = None
    for sym in [symbol, *peer_symbols]:
        try:
            fund = service.get("fundamentals", symbol=sym)
        except (DataNotFoundError, AllProvidersFailedError):
            continue
        row = {"symbol": sym, "metrics": fund["metrics"], "source": fund["source"]}
        rows.append(row)
        if sym == symbol:
            target_metrics = fund["metrics"]

    comparison_keys = [
        "pe_ttm", "pb", "ps_ttm", "roe", "operating_margin", "net_margin",
        "debt_to_equity", "dividend_yield", "revenue_growth_5y", "beta",
    ]
    percentiles = {}
    hay_negativos = False
    if target_metrics:
        for key in comparison_keys:
            con_dato = [
                r["metrics"].get(key) for r in rows if r["metrics"].get(key) is not None
            ]
            # Un múltiplo negativo no es el más bajo de la muestra: ni tiene percentil ni
            # cuenta para el de los demás, tampoco para el mínimo de tres.
            values = [v for v in con_dato if not multiplo_sin_lectura(key, v)]
            hay_negativos = hay_negativos or len(values) < len(con_dato)
            target = target_metrics.get(key)
            if target is None or multiplo_sin_lectura(key, target) or len(values) < 3:
                percentiles[key] = None
                continue
            below = sum(1 for v in values if v <= target)
            percentiles[key] = round(below / len(values) * 100)
    return {
        "symbol": symbol,
        "peers": rows,
        "percentiles": percentiles,
        "comparison_keys": comparison_keys,
        "source": peers_payload["source"],
        "as_of": peers_payload["as_of"],
        "cached": peers_payload.get("cached", False),
        "note": "Percentil = % de la muestra (empresa + pares) con valor ≤ al de la empresa."
        + (" Un múltiplo negativo (pérdidas o patrimonio negativo) queda fuera: no es que sea bajo, es que no se "
           "puede comparar." if hay_negativos else ""),
    }


# Un año de sesiones: la ventana de beta, volatilidad y drawdown.
SESIONES_RIESGO = 252


@router.get("/{symbol}/risk")
def get_risk(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    """Beta vs. SPY, volatilidad anualizada y máximo drawdown (1 año).

    Reutiliza el histórico de un año que ya descarga el análisis de la ficha (la
    misma entrada de caché): coste marginal cero.
    """
    symbol = validar_simbolo(symbol)
    history = _fetch(service, "price_history", symbol=symbol, interval="1day", outputsize=SESIONES_RIESGO)
    # Las últimas `SESIONES_RIESGO` aunque la fuente dé más: la ventana que se
    # declara abajo es la que se mide.
    barras = history["bars"][-SESIONES_RIESGO:]
    closes = pd.Series(
        [b["close"] for b in barras],
        index=[b["ts"][:10] for b in barras],
    )
    returns = daily_returns(closes)

    beta_value = None
    benchmark = "SPY"
    try:
        bench = service.get("price_history", symbol=benchmark, interval="1day", outputsize=SESIONES_RIESGO)
        bench_closes = pd.Series(
            [b["close"] for b in bench["bars"]],
            index=[b["ts"][:10] for b in bench["bars"]],
        )
        beta_value = beta(returns, daily_returns(bench_closes))
    except (DataNotFoundError, AllProvidersFailedError):
        pass

    return {
        "symbol": symbol,
        # La ventana medida, no un rótulo fijo: era «1Y (barras diarias)», en
        # inglés y tuviera la serie lo que tuviera (revisión 12, visual).
        "ventana": ventana(closes, SESIONES_RIESGO),
        "beta_vs_spy": beta_value,
        "annualized_volatility": annualized_volatility(returns),
        "max_drawdown": max_drawdown(closes),
        "source": history["source"],
        "as_of": history["as_of"],
        "cached": history.get("cached", False),
    }


@router.get("/{symbol}/filings")
def get_filings(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    """Filings recientes (10-K/10-Q/8-K...) y filings de insiders (Forms 3/4/5)
    con enlace directo a EDGAR."""
    return _fetch(service, "filings", symbol=validar_simbolo(symbol))
