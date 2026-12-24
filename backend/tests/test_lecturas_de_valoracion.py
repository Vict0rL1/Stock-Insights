"""Lo que se LEE en Valoración, dicho sin afirmar más de lo que se ha calculado.

Hallazgos de la revisión del 24 dic: el DCF inverso de las acciones caras
(VALORACION-10), los comparables con un PER negativo (VALORACION-11), los «10
años» de una salida a bolsa reciente (VALORACION-12), el DCF de un banco
(VALORACION-7) y la historia de múltiplos con precios ajustados por dividendos
(VALORACION-6).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.analysis.reverse_dcf import curva_de_crecimiento_implicito, juzgar_contra_el_pasado, resumen
from app.deps import get_service
from app.main import app

# --- El DCF inverso con descuentos sin solución (VALORACION-10) ------------------


def _curva(veces_fcf: float, net_debt: float = 0.0) -> dict:
    return curva_de_crecimiento_implicito(
        market_cap=100.0 * veces_fcf, base_fcf=100.0, terminal_growth=0.025, years=5, net_debt=net_debt)


def _leer(curva: dict, **historico) -> str:
    return resumen(curva, {}, juzgar_contra_el_pasado(curva, historico))


def test_cada_punto_sin_solucion_dice_por_que_lado_se_sale():
    puntos = {p["discount_rate"]: p for p in _curva(120)["puntos"]}
    assert puntos[0.09]["crecimiento_implicito"] is not None and "texto" not in puntos[0.09]
    assert puntos[0.10]["texto"] == "más del 60\u00a0%"
    assert _curva(1.2)["puntos"][0]["texto"] == "una caída de más del 50\u00a0%"


def test_la_nota_y_el_resumen_dicen_que_descuentos_tienen_solucion_y_que_pide_el_resto():
    # A 120 veces el FCF decía «46 %–58 % anual según la tasa que uses» con el 10, 11 y 12 % sin solución.
    curva = _curva(120)
    texto = resumen(curva, {}, {})
    assert "46\u00a0%–58\u00a0%" in texto and "7\u00a0%–9\u00a0%" in texto
    assert "al 10\u00a0%–12\u00a0%, más del 60\u00a0%" in texto and "según la tasa" not in texto
    assert "7\u00a0%–12\u00a0%" not in curva["nota"]
    assert "7\u00a0%–9\u00a0%" in curva["nota"] and "al 10\u00a0%–12\u00a0%, más del 60\u00a0%" in curva["nota"]


def test_con_un_solo_descuento_medible_no_se_escribe_un_rango():
    # A 160 veces: «de entre 54,5 % y 54,5 %» para «7 %–12 %».
    curva = _curva(160)
    assert sum(p["crecimiento_implicito"] is not None for p in curva["puntos"]) == 1
    for texto in (curva["nota"], resumen(curva, {}, {})):
        assert "54,5\u00a0% y 54,5" not in texto and "%–54" not in texto and "%–55" not in texto
        assert "al 8\u00a0%–12\u00a0%, más del 60\u00a0%" in texto


def test_no_se_afirma_en_todo_el_rango_lo_que_solo_vale_en_la_mitad():
    # Histórico del 62 %: «En todo el rango de descuentos, el precio descuenta un crecimiento por debajo
    # del histórico… o el mercado espera un deterioro», falso al 10, 11 y 12 %.
    j = juzgar_contra_el_pasado(_curva(120), {"fcf_cagr": 0.62})
    assert "En todo el rango" not in j["nota"] and "deterioro" not in j["nota"]
    assert "10\u00a0%–12\u00a0%" in j["nota"] and "no se puede decir" in j["nota"]
    assert j["wacc_de_cruce"] is None


def test_con_un_historico_medible_la_frontera_puede_estar_en_un_punto_sin_solucion():
    # 59 % de histórico: hasta el 9 % el precio pide menos (58,5 %) y desde el 10 %, más del 60 %.
    j = juzgar_contra_el_pasado(_curva(120), {"fcf_cagr": 0.59})
    assert "DENTRO" in j["nota"] and j["wacc_de_cruce"] == 0.10 and "46\u00a0% o más" in j["nota"]


def test_lo_que_exige_de_mas_sigue_siendo_una_afirmacion_fuerte():
    # Los puntos sin solución por arriba la refuerzan: solo se queda corto el extremo alto.
    j = juzgar_contra_el_pasado(_curva(120), {"fcf_cagr": 0.06})
    assert "En todo el rango" in j["nota"] and "46\u00a0% o más" in j["nota"] and "46\u00a0%–58" not in j["nota"]


def test_por_abajo_es_simetrico():
    # Casi todo el valor es caja: el precio descuenta caídas que el modelo no llega a representar.
    curva = next(c for x in range(80, 300) if (c := _curva(x / 100))["disponible"]
                 and any("texto" in p for p in c["puntos"]))
    j = juzgar_contra_el_pasado(curva, {"fcf_cagr": 0.05})
    assert "En todo el rango" in j["nota"] and "o menos" in j["nota"]
    assert "caída de más del 50\u00a0%" in resumen(curva, {}, {})


def test_no_se_afirma_que_exige_mas_si_a_algun_descuento_pide_menos():
    # El simétrico: del 8 al 12 % el precio descuenta caídas del 48 al 43 %, y al 7 %, de más del 50 %.
    # Con un histórico del −49 %, «En todo el rango… exige crecer más» es falso al 7 %.
    curva = _curva(1.36)
    assert [p["discount_rate"] for p in curva["puntos"] if "texto" in p] == [0.07] and curva["rango"]["bajo"] > -0.49
    j = juzgar_contra_el_pasado(curva, {"fcf_cagr": -0.49})
    assert "En todo el rango" not in j["nota"] and "DENTRO" in j["nota"] and j["wacc_de_cruce"] == 0.08


def test_con_todos_los_descuentos_medibles_las_frases_no_cambian():
    curva = _curva(25)
    assert all("texto" not in p for p in curva["puntos"])
    assert curva["nota"].startswith("Según la tasa de descuento que uses (7\u00a0%–12\u00a0%), el precio de hoy")
    assert "anual según la tasa de descuento que uses." in resumen(curva, {}, {})


# --- Comparables con un múltiplo negativo (VALORACION-11) -------------------------


def _comparables(objetivo_pe=14.0, desplazamiento=0.0):
    from app.analysis.relative_value import ajustar_por_crecimiento_y_calidad

    # Seis pares, tres grados de libertad: el margen (t = 3,18) es más ancho que el múltiplo.
    ruido = [3.0, -4.0, 2.5, -3.0, 4.0, -2.5]
    pares = [{"symbol": f"P{i}", "crecimiento": 0.02 + 0.03 * i, "calidad": 0.10 + 0.05 * ((i * 2) % 5),
              "multiplo": 6.0 + 260 * 0.03 * i * 0.35 + 30 * 0.05 * ((i * 2) % 5) + ruido[i] + desplazamiento}
             for i in range(6)]
    return ajustar_por_crecimiento_y_calidad(
        pares, {"symbol": "OBJ", "multiplo": objetivo_pe, "crecimiento": 0.05, "calidad": 0.15})


def test_los_comparables_no_sugieren_un_per_negativo():
    r = _comparables()
    assert r["fiable"], r["r2"]
    # Salía «sugiere un P/E de -0,34–34,66».
    assert r["intervalo"]["bajo"] == 0 and r["intervalo"]["alto"] > 0
    assert "hasta " in r["nota"] and "-" not in r["nota"].replace("\u2212", "-")
    assert "Por abajo" in r["nota"] and "no pone límite" in r["nota"]
    assert r["dentro_del_intervalo"] is True


def test_un_precio_implicito_no_es_negativo():
    from app.analysis.relative_value import rango_de_precio_implicito

    r = rango_de_precio_implicito(-0.34, 34.66, 4.17, 58.0)
    assert r["precio_bajo"] == 0 and r["posicion"] == "dentro"
    # «da -1,42–144,42 … los extremos valen tanto como cualquier punto de dentro».
    assert "-1" not in r["nota"] and "hasta 144,5" in r["nota"] and "los extremos valen" not in r["nota"]


def test_un_intervalo_entero_por_debajo_de_cero_no_se_ensena():
    from app.analysis.relative_value import _intervalo_util

    assert _intervalo_util((-9.0, -1.0)) is None
    assert _intervalo_util((-9.0, 5.0)) == (0.0, 5.0)
    assert _intervalo_util((3.0, 5.0)) == (3.0, 5.0)


def _panel_de_comparables(crecimiento: float, calidad: float, ruido=(0.3, -0.4, 0.25, -0.3, 0.4, -0.25)) -> dict:
    """El panel entero (`_comparables`): seis pares casi alineados y un objetivo a 20 veces y 90,00."""
    from app.routers.valuation import _comparables

    empresas = {f"P{i}": (5 + 120 * (0.03 + 0.03 * i) + 60 * (0.10 + 0.05 * ((i * 2) % 5)) + ruido[i],
                          0.03 + 0.03 * i, 0.10 + 0.05 * ((i * 2) % 5)) for i in range(6)}
    empresas["OBJ"] = (20.0, crecimiento, calidad)

    class Servicio:
        def get(self, tipo, symbol=None, **_):
            if tipo == "peers":
                return {"peers": [s for s in empresas if s != "OBJ"], "source": "fake"}
            multiplo, crece, roe = empresas[symbol]
            return {"metrics": {"pe_ttm": multiplo, "revenue_growth_5y": crece, "roe": roe}}

    return _comparables(Servicio(), "OBJ", 90.0, 4.5)


def test_un_ajuste_fiable_que_da_un_per_negativo_no_se_cambia_por_los_cuartiles():
    # Con ingresos y ROE negativos, sus pares dicen que le toca un múltiplo muy bajo (−24,9). Salía
    # «111,94–151,31, y cotiza a 90,00 (por debajo)», o sea barata, «porque el ajuste no salió fiable».
    r = _panel_de_comparables(-0.12, -0.25)
    assert r["fiable"] and r["intervalo"] is None and r["multiplo_sugerido"] < 0
    assert "precio_implicito" not in r
    assert "da un P/E negativo" in r["nota"] and "no se traduce a precio" in r["nota"]
    assert "sin dispersión" not in r["nota"]


def test_el_precio_implicito_sigue_saliendo_con_intervalo_y_de_los_cuartiles_sin_ajuste_fiable():
    assert "ajustado" not in _panel_de_comparables(0.10, 0.15)["precio_implicito"]
    r = _panel_de_comparables(0.10, 0.15, ruido=(90, -5, 60, -10, 70, -5))
    assert not r["fiable"] and r["precio_implicito"]["ajustado"] is False
    assert "no salió fiable" in r["precio_implicito"]["aviso"]


def test_un_intervalo_en_positivo_se_escribe_como_siempre():
    from app.analysis.relative_value import rango_de_precio_implicito

    r = rango_de_precio_implicito(10.0, 20.0, 5.0, 75.0)
    assert "da 50,00–100,00, y cotiza a 75,00 (dentro)" in r["nota"] and "los extremos valen" in r["nota"]


# --- Cuánta historia hay de verdad (VALORACION-12) --------------------------------


def _ejercicios(primero: int, n: int, **mas) -> list[dict]:
    return [{"fiscal_year": str(primero + i), "end_date": f"{primero + i}-12-31",
             "filed_at": f"{primero + i + 1}-02-15", "eps_diluted": 4.0, "equity": 4_000.0, "shares_outstanding": 100.0,
             "cfo": 500.0, "capex": 100.0, "revenue": 5_000.0, **mas} for i in range(n)]


def _precios(desde: date, hasta: date, close: float = 60.0, **mas) -> list[dict]:
    return [{"ts": (desde + timedelta(days=i)).isoformat(), "close": close, **mas}
            for i in range((hasta - desde).days + 1)]


def test_la_historia_dice_desde_cuando_no_los_anos_que_se_pidieron():
    from app.analysis.valuation_history import valuation_vs_history

    # Quince meses en bolsa: «15 observaciones · 10 años».
    barras = _precios(date(2025, 10, 22), date(2026, 12, 23))
    v = valuation_vs_history(_ejercicios(2023, 3), [], barras, 60.0)
    pe = v["multiples"]["pe"]
    assert pe["n"] == 15 and (pe["desde"], pe["hasta"]) == ("2025-10-22", "2026-12-01")
    assert v["years_covered"] == pytest.approx(1.1, abs=0.05)


def test_cada_multiplo_lleva_su_propia_fecha():
    from app.analysis.valuation_history import valuation_vs_history

    # El patrimonio falta en el primer ejercicio: el P/B empieza un año después que el PER.
    ejercicios = _ejercicios(2020, 5)
    ejercicios[0]["equity"] = None
    v = valuation_vs_history(ejercicios, [], _precios(date(2021, 1, 1), date(2025, 6, 30)), 60.0)
    assert v["multiples"]["pe"]["desde"] == "2021-03-01" and v["multiples"]["pb"]["desde"] == "2022-03-01"
    assert v["years_covered"] == pytest.approx(4.25, abs=0.06)


def test_sin_ninguna_serie_no_hay_anos_que_contar():
    from app.analysis.valuation_history import valuation_vs_history

    assert valuation_vs_history(_ejercicios(2023, 2), [], [], 60.0)["years_covered"] is None


def test_la_ia_recibe_la_historia_medida():
    from app.analysis.valuation_history import valuation_vs_history
    from app.routers.deep_dive import _narrative_prompt

    v = valuation_vs_history(_ejercicios(2023, 3), [], _precios(date(2025, 10, 22), date(2026, 12, 23)), 60.0)
    texto = _narrative_prompt("ACME", {"valuation": v})
    assert "15 observaciones desde el 22 oct 2025" in texto and "10 años" not in texto


# --- El DCF de un banco (VALORACION-7) --------------------------------------------


class _Servicio:
    """Capital One (sin activo corriente en el balance) o Visa (con él): Yahoo pone a
    las dos en la misma industria, «Credit Services»."""

    def __init__(self, corriente: float | None, sector: str | None = "Financial Services"):
        self.corriente, self.sector = corriente, sector

    def get(self, tipo, **kw):
        from app.providers.base import DataNotFoundError

        comun = {"source": "fake", "as_of": "2026-12-24T12:00:00+00:00", "cached": False, "symbol": kw.get("symbol")}
        if tipo == "financials":
            return {**comun, "source": "edgar", "moneda": "USD", "periods": _ejercicios(
                2022, 4, long_term_debt=1_000.0, short_term_debt=0.0, cash=500.0, current_assets=self.corriente)}
        if tipo == "quote":
            return {**comun, "price": 170.83}
        if tipo == "profile" and self.sector:
            return {**comun, "sector": self.sector, "industry": "Credit Services"}
        raise DataNotFoundError(tipo)


def _pedir(servicio, metodo, url):
    app.dependency_overrides[get_service] = lambda: servicio
    try:
        r = getattr(TestClient(app), metodo)(url, **({"json": {}} if metodo == "post" else {}))
        assert r.status_code == 200, r.text
        return r.json()
    finally:
        app.dependency_overrides.clear()


def test_el_dcf_de_un_banco_avisa_junto_al_rango_sin_bloquearse():
    d = _pedir(_Servicio(None), "post", "/api/valuation/COF")
    assert d["rango_global"]["alto"] > 0  # se calcula igual: solo avisa
    assert "financiera" in d["aviso_financiera"] and "no mide" in d["aviso_financiera"]


def test_el_dcf_del_informe_de_un_banco_lleva_el_mismo_aviso():
    informe = _pedir(_Servicio(None), "get", "/api/deep-dive/COF")
    assert informe["dcf"]["disponible"] and "financiera" in informe["dcf"]["aviso_financiera"]


def test_visa_es_financiera_y_su_dcf_si_tiene_sentido():
    assert "aviso_financiera" not in _pedir(_Servicio(3_000.0), "post", "/api/valuation/V")
    assert "aviso_financiera" not in _pedir(_Servicio(3_000.0), "get", "/api/deep-dive/V")["dcf"]


def test_una_que_no_es_financiera_no_lleva_aviso_aunque_no_traiga_activo_corriente():
    from app.analysis.valuation import aviso_de_financiera

    sin_corriente = _ejercicios(2025, 1)
    assert aviso_de_financiera(sin_corriente, False) is None
    assert aviso_de_financiera(sin_corriente, None) is None  # sin perfil no se afirma que lo sea
    assert aviso_de_financiera(_ejercicios(2025, 1, current_assets=0.0), True) is None  # un cero es un dato
    assert aviso_de_financiera([], True) is None


def test_con_tu_propio_fcf_no_hay_nada_que_avisar():
    app.dependency_overrides[get_service] = lambda: _Servicio(None)
    try:
        d = TestClient(app).post("/api/valuation/COF", json={"base_fcf": 300.0}).json()
    finally:
        app.dependency_overrides.clear()
    assert "aviso_financiera" not in d


# --- La historia de múltiplos, sin ajustar por dividendos (VALORACION-6) ------------


def _verizon(monkeypatch, con_ajustado=True):
    """Yahoo sin ajustar: el cierre de verdad del 1 mar 2019 (56,96) y el que queda
    tras restarle todos los dividendos repartidos después (36,76)."""
    from types import SimpleNamespace

    import pandas as pd

    from app.providers.yfinance_provider import YFinanceProvider

    indice = pd.DatetimeIndex([pd.Timestamp("2019-03-01", tz="America/New_York"),
                               pd.Timestamp("2026-12-23", tz="America/New_York")])
    df = pd.DataFrame({"Open": [57.10, 40.0], "High": [57.44, 40.5], "Low": [56.62, 39.8],
                       "Close": [56.96, 40.2], "Adj Close": [36.76, 40.2], "Volume": [1e6, 1e6]}, index=indice)
    if not con_ajustado:
        df = df.drop(columns="Adj Close")
    pedidos = []

    def history(**kw):
        pedidos.append(kw)
        return df

    monkeypatch.setattr("yfinance.Ticker", lambda s: SimpleNamespace(history=history))
    return YFinanceProvider().get_price_history("VZ", "1day", 5000)["bars"], pedidos


def test_yahoo_da_las_dos_versiones_del_cierre_en_una_sola_descarga(monkeypatch):
    barras, pedidos = _verizon(monkeypatch)
    assert len(pedidos) == 1 and pedidos[0]["auto_adjust"] is False
    vieja = barras[0]
    # Las velas, el rendimiento y la beta siguen con el ajustado, como antes…
    escala = 36.76 / 56.96
    assert vieja["close"] == pytest.approx(36.76)
    assert (vieja["open"], vieja["high"], vieja["low"]) == pytest.approx((57.10 * escala, 57.44 * escala, 56.62 * escala))
    # …y el cierre de verdad va aparte, para los múltiplos.
    assert vieja["close_sin_dividendos"] == pytest.approx(56.96)


def test_sin_la_columna_ajustada_las_dos_son_el_cierre(monkeypatch):
    barras, _ = _verizon(monkeypatch, con_ajustado=False)
    assert barras[0]["close"] == barras[0]["close_sin_dividendos"] == pytest.approx(56.96)


def test_la_frontera_sanea_el_cierre_sin_dividendos():
    from app.validacion import validar

    r = validar("price_history", {"bars": [{"ts": "2026-01-02", "close": 10.0, "close_sin_dividendos": float("nan")}]})
    assert r["bars"][0]["close_sin_dividendos"] is None


def _con_dividendos() -> tuple[list[dict], list[dict]]:
    """Una empresa que siempre ha cotizado a 12 veces beneficios (60 / 5) y hoy también,
    pero que reparte: su cierre ajustado de hace siete años queda en 40."""
    barras = _precios(date(2019, 3, 1), date(2026, 12, 23), close=60.0, close_sin_dividendos=60.0)
    for i, b in enumerate(barras):
        b["close"] = 40.0 + 20.0 * i / (len(barras) - 1)
        b["close_sin_dividendos"] = 60.0 + (0.5 if i % 2 else -0.5)
    return _ejercicios(2018, 8, eps_diluted=5.0), barras


def test_una_empresa_que_reparte_dividendo_no_parece_cara_frente_a_si_misma():
    from app.analysis.valuation_history import valuation_vs_history

    ejercicios, barras = _con_dividendos()
    pe = valuation_vs_history(ejercicios, [], barras, 60.0)["multiples"]["pe"]
    # Con el ajustado, percentil ~100 y «Valoración exigente»: caso de Verizon (89 frente a 62).
    assert pe["median"] == pytest.approx(12.0, abs=0.15) and 0.3 < pe["cheapness_percentile"] < 0.7


def test_si_solo_hay_precios_ajustados_se_dice():
    from app.analysis.valuation_history import valuation_vs_history

    ejercicios, barras = _con_dividendos()
    viejas = [{k: v for k, v in b.items() if k != "close_sin_dividendos"} for b in barras]  # copia de caché de antes
    aviso = valuation_vs_history(ejercicios, [], viejas, 60.0, fuente_precios="yfinance")["caveats"][-1]
    assert "ajustados por dividendos" in aviso
    # Con el dato, o de otra fuente (Twelve Data solo ajusta por desdoblamientos), no hay nada que avisar.
    for barras_, fuente in ((barras, "yfinance"), (viejas, "twelvedata"), (viejas, None)):
        r = valuation_vs_history(ejercicios, [], barras_, 60.0, fuente_precios=fuente)
        assert not any("dividendos" in c for c in r["caveats"])


def test_los_backtests_miden_el_multiplo_con_el_precio_que_habia():
    from app.analysis import backtest, rule_backtest

    ejercicios, barras = _con_dividendos()
    cuando = date(2021, 6, 1)
    vistos = []
    real = backtest.metrics_from_period

    def espia(periodo, precio, acciones):
        vistos.append(precio)
        return real(periodo, precio, acciones)

    universo = {s: {"periods": ejercicios, "filings": [], "bars": barras, "sector": "x"} for s in ("A", "B", "C")}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(backtest, "metrics_from_period", espia)
        mp.setattr(rule_backtest, "metrics_from_period", espia)
        backtest.run_walk_forward(universo, [cuando])
        rule_backtest.run_rule_backtest(universo, [cuando])
    assert len(vistos) == 6 and all(p == pytest.approx(60.0, abs=0.5) for p in vistos)
