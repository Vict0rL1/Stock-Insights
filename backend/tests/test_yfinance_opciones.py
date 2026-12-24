"""La cadena de opciones de yfinance: «no cotiza opciones» solo cuando de verdad
no tiene vencimientos (segunda revisión del 2.1).

Antes, una cadena que fallaba a mitad (un 429 en cada vencimiento, una respuesta
vacía) o sin precio de la acción salía como DataNotFoundError, y la ficha decía
«AAPL no cotiza opciones» sin «Reintentar»: un fallo pintado como ausencia.
"""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from app.providers.base import DataNotFoundError, ProviderError
from app.providers.yfinance_provider import YFinanceProvider


def _proveedor(monkeypatch, ticker) -> YFinanceProvider:
    p = YFinanceProvider()
    monkeypatch.setattr(p, "_ticker", lambda symbol: ticker)
    return p


def _df(strike=100.0):
    return pd.DataFrame([{"strike": strike, "impliedVolatility": 0.3, "bid": 1.0, "ask": 1.2,
                          "volume": 10, "openInterest": 100, "lastTradeDate": None}])


# Guarda de no regresión (pasa también con el código anterior): lo que de
# verdad no cotiza opciones sigue siendo una ausencia.
def test_sin_vencimientos_no_cotiza_opciones(monkeypatch):
    p = _proveedor(monkeypatch, SimpleNamespace(options=(), _underlying={"symbol": "SHOP.TO"}))
    with pytest.raises(DataNotFoundError, match="no cotiza opciones"):
        p.get_options_chain("SHOP.TO")


class _YahooContesta:
    """El cliente HTTP de yfinance, contestando siempre lo mismo."""

    def __init__(self, cuerpo):
        self.cuerpo = cuerpo

    def get(self, url, **_):
        return SimpleNamespace(json=lambda: self.cuerpo)


def test_un_401_de_yahoo_no_es_que_la_empresa_no_cotice_opciones(monkeypatch):
    """Con el `Ticker` de verdad: Yahoo raciona, contesta «Invalid Crumb» y yfinance lo da
    por una lista vacía. Se leía «KO no cotiza opciones», sin «Reintentar» (24 dic)."""
    yfinance = pytest.importorskip("yfinance")

    def pedir(cuerpo):
        ticker = yfinance.Ticker("KO")
        ticker._data = _YahooContesta(cuerpo)
        return _proveedor(monkeypatch, ticker).get_options_chain("KO")

    with pytest.raises(ProviderError, match="no ha dado los vencimientos") as e:
        pedir({"finance": {"result": None, "error": {"code": "Unauthorized", "description": "Invalid Crumb"}}})
    assert not isinstance(e.value, DataNotFoundError)
    # La ficha del valor sin fechas sí es la respuesta: no cotiza.
    with pytest.raises(DataNotFoundError, match="no cotiza opciones"):
        pedir({"optionChain": {"result": [{"expirationDates": [], "quote": {"symbol": "KO"}, "options": []}]}})


def test_un_vencimiento_que_contesta_sin_nada_cuenta_como_fallido(monkeypatch):
    def option_chain(venc):
        vacio = venc == "2036-11-21"
        return SimpleNamespace(calls=None if vacio else _df(), puts=None if vacio else _df(),
                               underlying={"regularMarketPrice": 100.0})

    p = _proveedor(monkeypatch, SimpleNamespace(options=("2036-10-17", "2036-11-21"), option_chain=option_chain))
    r = p.get_options_chain("KO")
    assert r["expiraciones"] == ["2036-10-17"] and r["vencimientos_fallidos"] == ["2036-11-21"]


def test_vencimientos_que_fallan_todos_son_un_fallo_no_una_ausencia(monkeypatch):
    def falla(venc):
        raise RuntimeError("429 Too Many Requests")

    p = _proveedor(monkeypatch, SimpleNamespace(options=("2026-10-17", "2026-11-21"), option_chain=falla))
    with pytest.raises(ProviderError, match="2 vencimientos y no llegó ningún contrato") as e:
        p.get_options_chain("AAPL")
    assert not isinstance(e.value, DataNotFoundError)


def test_una_respuesta_vacia_en_cada_vencimiento_tambien_es_un_fallo(monkeypatch):
    vacia = SimpleNamespace(calls=None, puts=None, underlying={})
    p = _proveedor(monkeypatch, SimpleNamespace(options=("2026-10-17",), option_chain=lambda v: vacia))
    with pytest.raises(ProviderError) as e:
        p.get_options_chain("AAPL")
    # DataNotFoundError hereda de ProviderError: hay que descartarlo a mano.
    assert not isinstance(e.value, DataNotFoundError)


def test_sin_precio_de_la_accion_el_spot_queda_desconocido(monkeypatch):
    """Sin `underlying` ni cotización: spot `None` (la ruta responde 502), no
    «no cotiza opciones»."""
    cadena = SimpleNamespace(calls=_df(), puts=_df(), underlying={})
    p = _proveedor(monkeypatch, SimpleNamespace(options=("2026-10-17",), option_chain=lambda v: cadena))

    def sin_cotizacion(symbol):
        raise DataNotFoundError("yfinance: sin cotización para AAPL")

    monkeypatch.setattr(p, "get_quote", sin_cotizacion)
    r = p.get_options_chain("AAPL")
    assert r["spot"] is None and len(r["contratos"]) == 2


def test_una_cadena_sin_precio_es_un_fallo_que_no_se_guarda_en_cache(session_factory):
    """Tercera pasada: devuelta con `spot: None`, la cadena se cacheaba una hora
    y «Reintentar» leía la misma cadena rota. El validador la rechaza: el router
    la trata como un fallo, y un fallo no se cachea."""
    from app.providers.base import DataProvider
    from app.providers.router import AllProvidersFailedError, DataRouter, RateLimiter

    class SinPrecio(DataProvider):
        name = "yfinance"
        capabilities = frozenset({"options_chain"})

        def __init__(self):
            self.spot = None

        def get_options_chain(self, symbol, max_expiraciones=6, resultados=None):
            return {"symbol": symbol, "spot": self.spot, "contratos": [{"tipo": "call", "bid": 1.0, "ask": 1.1}], "expiraciones": ["2026-10-17"],
                    "vencimientos_fallidos": [], "expiraciones_totales": 1, "as_of": "2026-10-11T14:00:00+00:00"}

    proveedor = SinPrecio()
    router = DataRouter({"yfinance": proveedor}, RateLimiter(session_factory, {"yfinance": (100, 60)}),
                        source_order={"options_chain": ["yfinance"]}, sleep=lambda s: None)
    with pytest.raises(AllProvidersFailedError, match="sin precio de la acción"):
        router.fetch("options_chain", symbol="AAPL")
    proveedor.spot = 230.0
    assert router.fetch("options_chain", symbol="AAPL")["spot"] == 230.0

