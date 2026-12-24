"""Lo que Yahoo contesta DE VERDAD (respuestas vistas el 24-dic-2026).

Hasta ese día nada de esto se había probado contra Yahoo: los dobles de los
demás tests contestan lo que el código esperaba. Cada caso de aquí reproduce la
forma y las cifras de una respuesta real que el proveedor leía mal.
"""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from app.providers import edgar
from app.providers.base import DataNotFoundError, ProviderError, RateLimitError
from app.providers.yfinance_provider import YFinanceProvider


def _barras(filas: list[tuple[str, float]], zona: str = "America/New_York") -> pd.DataFrame:
    """`history()` de yfinance: índice con la zona de la bolsa y columnas en inglés."""
    indice = pd.DatetimeIndex([pd.Timestamp(f, tz=zona) for f, _ in filas], name="Date")
    cierres = [c for _, c in filas]
    return pd.DataFrame({"Open": cierres, "High": cierres, "Low": cierres, "Close": cierres,
                         "Volume": [1000] * len(filas)}, index=indice)


def _proveedor(monkeypatch, *, barras=None, meta=None, info=None) -> tuple[YFinanceProvider, list[str]]:
    pedidos: list[str] = []

    def ticker(simbolo):
        pedidos.append(simbolo)
        return SimpleNamespace(history=lambda **_: barras if barras is not None else pd.DataFrame(),
                               history_metadata=meta or {}, info=info or {})

    monkeypatch.setattr("yfinance.Ticker", ticker)
    return YFinanceProvider(), pedidos


# --- La cotización ---------------------------------------------------------------

SPY = _barras([("2026-12-21", 731.47998046875), ("2026-12-22", 728.7000122070312), ("2026-12-23", 734.4400024414062)])
SPY_META = {"regularMarketPrice": 734.44, "currency": "USD", "regularMarketDayHigh": 734.81,
            "regularMarketDayLow": 726.95, "regularMarketTime": pd.Timestamp("2026-12-23 16:00:00", tz="America/New_York")}


def test_la_variacion_del_dia_se_mide_contra_el_cierre_no_contra_el_fuera_de_horario(monkeypatch):
    # `fast_info` daba 729,07 (último cruce tras el cierre) y el día salía +0,74 %.
    q = _proveedor(monkeypatch, barras=SPY, meta=SPY_META)[0].get_quote("SPY")
    assert q["prev_close"] == pytest.approx(728.70, abs=0.001)
    assert q["change_pct"] == pytest.approx(0.7877, abs=0.001)


def test_la_cotizacion_lleva_la_hora_del_precio_no_la_de_la_descarga(monkeypatch):
    q = _proveedor(monkeypatch, barras=SPY, meta=SPY_META)[0].get_quote("SPY")
    assert q["as_of"] == "2026-12-23T21:00:00+00:00"


def test_un_simbolo_que_no_existe_no_es_una_fuente_caida(monkeypatch):
    """Era `KeyError: 'currentTradingPeriod'` → ProviderError → «reintentar»."""
    proveedor = _proveedor(monkeypatch, meta={"regularMarketPrice": None, "regularMarketTime": None})[0]
    with pytest.raises(DataNotFoundError):
        proveedor.get_quote("NOEXISTE99")


def test_con_la_barra_de_hoy_a_medias_el_cierre_anterior_es_el_de_ayer(monkeypatch):
    # Londres abierto: la última barra es la de hoy y el precio, el de este minuto.
    barras = _barras([("2026-12-22", 3722.5), ("2026-12-23", 3811.5), ("2026-12-24", 3829.27)], "Europe/London")
    meta = {"regularMarketPrice": 3829.271, "currency": "GBp",
            "regularMarketTime": pd.Timestamp("2026-12-24 08:11:01", tz="Europe/London")}
    q = _proveedor(monkeypatch, barras=barras, meta=meta)[0].get_quote("SHEL.L")
    assert (q["prev_close"], q["day_open"], q["currency"]) == (3811.5, 3829.27, "GBp")


def test_sin_barra_del_dia_no_hay_apertura_pero_si_cierre_anterior(monkeypatch):
    # La cabecera ya es del día 23 y las barras aún no: el anterior es el último de verdad.
    q = _proveedor(monkeypatch, barras=SPY.iloc[:2], meta=SPY_META)[0].get_quote("SPY")
    assert q["prev_close"] == pytest.approx(728.70, abs=0.001) and q["day_open"] is None


# --- Los fundamentales -----------------------------------------------------------


def _metricas(monkeypatch, **info) -> dict:
    return _proveedor(monkeypatch, info=info)[0].get_fundamentals("X")["metrics"]


def test_los_multiplos_que_mezclan_monedas_faltan_en_vez_de_mentir(monkeypatch):
    # Sony: 153.000 M$ de capitalización entre ingresos en yenes.
    m = _metricas(monkeypatch, currency="USD", financialCurrency="JPY", trailingPE=19.69,
                  priceToSalesTrailing12Months=0.011791075, priceToBook=2.849, returnOnEquity=0.15)
    assert m["ps_ttm"] is None and m["pb"] is None
    assert m["pe_ttm"] == 19.69 and m["roe"] == 0.15  # estos no cruzan monedas


def test_los_peniques_no_son_otra_moneda_que_la_libra(monkeypatch):
    m = _metricas(monkeypatch, currency="GBp", financialCurrency="GBP", priceToSalesTrailing12Months=1.4)
    assert m["ps_ttm"] == 1.4


def test_sin_saber_la_moneda_de_las_cuentas_no_se_tira_nada(monkeypatch):
    assert _metricas(monkeypatch, currency="USD", priceToSalesTrailing12Months=1.4)["ps_ttm"] == 1.4


def test_el_precio_de_una_clase_entre_el_valor_contable_de_otra(monkeypatch):
    # BRK-B: 585 $ entre los 536.413 $ de valor contable de la clase A.
    m = _metricas(monkeypatch, currency="USD", financialCurrency="USD", priceToBook=0.0010913606, trailingPE=16.4)
    assert m["pb"] is None and m["pe_ttm"] == 16.4


def test_el_margen_bruto_cero_de_un_banco_es_que_no_aplica(monkeypatch):
    m = _metricas(monkeypatch, currency="USD", financialCurrency="USD", grossMargins=0.0, profitMargins=0.34592,
                  dividendYield=0.0)
    assert m["gross_margin"] is None and m["net_margin"] == 0.34592
    assert m["dividend_yield"] == 0.0  # un cero de verdad: no reparte


def test_un_info_con_solo_claves_vacias_no_es_una_ficha(monkeypatch):
    # Lo que yfinance devuelve de un símbolo inexistente: no está vacío.
    with pytest.raises(DataNotFoundError):
        _proveedor(monkeypatch, info={"trailingPegRatio": None})[0].get_fundamentals("NOEXISTE99")


# --- La descarga masiva ----------------------------------------------------------


def _descarga(monkeypatch, columnas: dict[str, list[float]]) -> list[str]:
    pedidos: list[str] = []
    dias = pd.bdate_range("2025-12-24", periods=251, tz=None)

    def download(tickers, **_):
        pedidos.append(tickers)
        return pd.concat({s: pd.DataFrame({"Close": v}, index=dias) for s, v in columnas.items()}, axis=1)

    monkeypatch.setattr("yfinance.download", download)
    return pedidos


def test_un_solo_simbolo_tambien_llega_agrupado_y_no_pierde_su_precio(monkeypatch):
    """Con AAPL sola salía momentum None y precio None: se leía `data["Close"]`."""
    _descarga(monkeypatch, {"AAPL": [100 + i for i in range(251)]})
    r = YFinanceProvider().get_bulk_momentum(["AAPL"])
    assert r["prices"]["AAPL"]["last"] == 350 and r["momentum"]["AAPL"] == pytest.approx(330 / 100 - 1)


def test_la_descarga_pide_y_lee_las_clases_como_yahoo_y_las_devuelve_como_la_app(monkeypatch):
    pedidos = _descarga(monkeypatch, {"BRK-B": [500 + i for i in range(251)], "KO": [60.0] * 251})
    r = YFinanceProvider().get_bulk_momentum(["BRK.B", "KO"])
    assert pedidos == ["BRK-B KO"]
    assert r["prices"]["BRK.B"]["last"] == 750 and r["prices"]["KO"]["last"] == 60


# --- Las clases de acción --------------------------------------------------------


def test_yahoo_y_la_sec_reciben_la_clase_con_guion(monkeypatch):
    proveedor, pedidos = _proveedor(monkeypatch, barras=SPY, meta=SPY_META)
    assert proveedor.get_quote("BRK.B")["symbol"] == "BRK.B"  # la app la sigue llamando igual
    assert pedidos == ["BRK-B"]
    monkeypatch.setitem(edgar._cik_cache, "map", {"BRK-B": 1067983})
    monkeypatch.setitem(edgar._cik_cache, "fetched_at", 9e12)
    p = edgar.EdgarProvider("prueba")
    assert p._cik_for("BRK.B") == p._cik_for("BRK-B") == 1067983


@pytest.mark.parametrize("dado, guion, punto", [
    ("BRK.B", "BRK-B", "BRK.B"), ("brk-b", "BRK-B", "BRK.B"), ("BF.B", "BF-B", "BF.B"),
    # Tras el punto, otra letra es una bolsa: no se toca. Ni una cripto, ni un guion de Toronto.
    ("SHEL.L", "SHEL.L", "SHEL.L"), ("SAP.F", "SAP.F", "SAP.F"), ("BTC-USD", "BTC-USD", "BTC-USD"),
    ("RCI-B.TO", "RCI-B.TO", "RCI-B.TO"), ("AAPL", "AAPL", "AAPL"),
])
def test_las_dos_escrituras_de_una_clase(dado, guion, punto):
    from app.simbolos import con_guion, con_punto

    assert (con_guion(dado), con_punto(dado)) == (guion, punto)


def test_berkshire_en_cartera_y_dentro_del_etf_es_la_misma_empresa():
    from app.analysis.portfolio_risk import look_through_etf

    r = look_through_etf([{"symbol": "BRK.B", "peso_pct": 10.0}, {"symbol": "SPY", "peso_pct": 50.0}],
                         {"SPY": [{"symbol": "BRK-B", "weight": 0.02}]})
    fila = next(e for e in r["exposicion"] if e["symbol"] == "BRK.B")
    assert (fila["directa_pct"], fila["indirecta_pct"], fila["total_pct"]) == (10.0, 1.0, 11.0)
    assert r["duplicadas"] == ["BRK.B"]


# --- «No existe» y «falló» no son lo mismo -----------------------------------------


class _ErrorHttp(Exception):
    """Como el HTTPError de curl_cffi que lanza yfinance: lleva la respuesta."""

    def __init__(self, estado: int):
        super().__init__(f"HTTP Error {estado}: ")
        self.response = SimpleNamespace(status_code=estado)


def _con_info_que_falla(monkeypatch, error: Exception, historico):
    class Ticker:
        def __init__(self, _):
            pass

        @property
        def info(self):
            raise error

        def history(self, **_):
            if isinstance(historico, Exception):
                raise historico
            return historico

    monkeypatch.setattr("yfinance.Ticker", Ticker)
    return YFinanceProvider()


def test_yfinance_no_se_traga_los_fallos():
    """Por defecto contesta a un 401 con una ficha vacía, como si no hubiera datos."""
    import yfinance as yf

    from app.providers.yfinance_provider import _yf

    _yf()
    assert yf.config.debug.hide_exceptions is False


@pytest.mark.parametrize("metodo", ["get_fundamentals", "get_profile", "get_etf_data"])
def test_un_401_de_una_empresa_que_existe_es_un_fallo_y_se_reintenta(monkeypatch, metodo):
    # Una ráfaga: Yahoo rechaza la credencial. Disney salía «sin fundamentales en ninguna fuente».
    proveedor = _con_info_que_falla(monkeypatch, _ErrorHttp(401), SPY)
    with pytest.raises(ProviderError) as exc:
        getattr(proveedor, metodo)("DIS")
    assert not isinstance(exc.value, (DataNotFoundError, RateLimitError))


@pytest.mark.parametrize("error", [_ErrorHttp(401), _ErrorHttp(404)])
def test_un_simbolo_que_no_existe_se_sabe_aunque_yahoo_conteste_401(monkeypatch, error):
    from yfinance.exceptions import YFPricesMissingError

    proveedor = _con_info_que_falla(monkeypatch, error, YFPricesMissingError("NOEXISTE99", ""))
    with pytest.raises(DataNotFoundError):
        proveedor.get_fundamentals("NOEXISTE99")


def test_con_la_red_caida_no_se_afirma_que_no_existe(monkeypatch):
    proveedor = _con_info_que_falla(monkeypatch, ConnectionError("sin red"), ConnectionError("sin red"))
    with pytest.raises(ProviderError) as exc:
        proveedor.get_fundamentals("DIS")
    assert not isinstance(exc.value, DataNotFoundError)


def test_un_429_de_yahoo_es_un_limite_no_un_fallo_que_reintentar(monkeypatch):
    with pytest.raises(RateLimitError):
        _con_info_que_falla(monkeypatch, _ErrorHttp(429), SPY).get_fundamentals("DIS")
