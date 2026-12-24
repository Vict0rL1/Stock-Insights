"""Los backtests, sin ver el futuro y contando lo que perdieron (24 dic).

El histórico de precios viene dividido por todos los desdoblamientos posteriores y el
BPA, como se publicó: NVIDIA salía en 2021 con un PER de 2 y las reglas «compraban» a
las que luego subirían (MOTOR-2). La curva contra los baselines no veía las operaciones
que saltan el stop dentro del mes (MOTOR-10), el desarrollo se resolvía con precios del
holdout (MOTOR-14) y la probabilidad medida con acciones salía en Bitcoin (MOTOR-13).
"""

from __future__ import annotations

import copy
import importlib.util
import json
import random
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from app.analysis import baselines, experiments
from app.analysis.backtest import VERSION_CALIBRACION, dias_del_horizonte, run_walk_forward
from app.analysis.rule_backtest import (
    MAX_SESIONES,
    VERSION_METODO,
    _serie,
    marca_del_metodo,
    rebalance_dates_mensuales,
    run_rule_backtest,
    simular_operacion,
    vigencia,
)
from app.db.models import LlmOutput
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.providers.yfinance_provider import YFinanceProvider
from app.routers import signals as S

_ruta = Path(__file__).resolve().parent.parent / "scripts" / "run_rule_backtest.py"
_spec = importlib.util.spec_from_file_location("run_rule_backtest", _ruta)
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)

SPLIT = [{"fecha": "2024-06-10", "factor": 10.0}]
FECHAS = rebalance_dates_mensuales(date(2020, 4, 1), date(2023, 12, 1))


def _empresas(desdobladas=()) -> dict[str, dict]:
    """Diez del mismo sector con precios al azar. Las `desdobladas` hacen un 10×1 en
    2024, después de todas las entradas: la fuente devuelve TODA su serie dividida."""
    r, universo = random.Random(7), {}
    for k in range(10):
        p, barras, d = 100.0, [], date(2019, 1, 1)
        while d <= date(2025, 6, 30):
            if d.weekday() < 5:
                p *= 1 + r.gauss(0.0004, 0.015)
                barras.append((d, p))
            d += timedelta(days=1)
        periodos = []
        for ano in range(2019, 2025):
            base = next(c for dia, c in barras if dia >= date(ano, 12, 30))
            bpa, capital, ventas = base / r.uniform(18, 26), base * 1e9 / r.uniform(3, 5), base * 1e9 / r.uniform(3, 5)
            periodos.append({
                "fiscal_year": str(ano), "end_date": f"{ano}-12-31", "filed_at": f"{ano + 1}-02-15",
                "eps_diluted": bpa, "net_income": bpa * 1e9, "equity": capital, "revenue": ventas,
                "operating_income": ventas * 0.2, "interest_expense": ventas * 0.01, "long_term_debt": capital * 0.5,
                "cfo": bpa * 1.2e9, "capex": bpa * 0.3e9, "shares_outstanding": 1e9})
        factor = 10 if f"E{k}" in desdobladas else 1
        universo[f"E{k}"] = {"periods": periodos, "filings": [], "sector": "Uno",
                             "bars": [{"ts": dia.isoformat(), "close": c / factor} for dia, c in barras]}
    return universo


class Servicio:
    """Las fuentes de un backtest. `splits`: por símbolo; una excepción, si falla."""

    def __init__(self, universo, splits):
        self.universo, self.splits = universo, splits

    def get(self, tipo, symbol=None, **_):
        datos = self.universo.get(symbol)
        if datos is None:
            raise DataNotFoundError(symbol)
        if tipo == "splits":
            r = self.splits.get(symbol, [])
            if isinstance(r, Exception):
                raise r
            return {"splits": r}
        return {"financials": {"periods": datos["periods"]}, "filings": {"filings": []},
                "price_history": {"bars": datos["bars"]}}[tipo]


# --- MOTOR-2 ------------------------------------------------------------------------


def test_un_desdoblamiento_posterior_no_cambia_ni_una_operacion():
    def operaciones(universo):
        for d in universo.values():
            d["sector"] = "Uno"
        r = run_rule_backtest(universo, FECHAS)
        return [(o["symbol"], o["entrada_fecha"], o["motivo"], o["neto_pct"]) for o in r["operaciones"]]

    sin_split = operaciones(_empresas())
    con_split = _empresas(("E0", "E1"))
    ajustado, fuera = S._universo_de_backtest(Servicio(con_split, {"E0": SPLIT, "E1": SPLIT}), list(con_split))
    assert fuera == [] and sin_split
    assert operaciones(ajustado) == sin_split
    # Con las cuentas como se presentaron, las dos que se desdoblarán se compran casi
    # cada mes: es lo que calibraba las reglas.
    crudo = operaciones(con_split)
    assert sum(1 for o in crudo if o[0] in ("E0", "E1")) > 10 * sum(1 for o in sin_split if o[0] in ("E0", "E1")) + 10


def test_sin_saber_los_desdoblamientos_la_empresa_no_entra():
    universo = _empresas()
    caido = AllProvidersFailedError("splits", {"yfinance": "yfinance: HTTP 503"})
    dentro, fuera = S._universo_de_backtest(Servicio(universo, {"E3": caido}), list(universo))
    assert fuera == ["E3"] and "E3" not in dentro
    with pytest.raises(S.HTTPException) as exc:
        S._universo_de_backtest(Servicio(universo, dict.fromkeys(universo, caido)), list(universo))
    assert "10 quedan fuera porque no se pudo consultar si hubo un desdoblamiento" in exc.value.detail


def _que_reparten(universo, simbolos, tasa=0.06) -> dict[str, dict]:
    """Las mismas empresas, pero `simbolos` reparten un 6 % al año: Yahoo resta de cada
    cierre los dividendos POSTERIORES. El cierre de aquel día viaja aparte."""
    fin = date(2025, 6, 30)
    con = copy.deepcopy(universo)
    for s in simbolos:
        for b in con[s]["bars"]:
            anos = (fin - date.fromisoformat(b["ts"])).days / 365.25
            b.update(close=b["close"] * (1 - tasa) ** anos, close_sin_dividendos=b["close"])
    return con


def test_los_dividendos_repartidos_despues_no_abaratan_a_nadie():
    """Con el cierre rebajado, dos empresas que reparten un 6 % pasaban de 6 compras a 30."""
    def compras(universo):
        for d in universo.values():
            d["sector"] = "Uno"
        r = run_rule_backtest(universo, FECHAS)
        return sum(1 for o in r["operaciones"] if o["symbol"] in ("E0", "E1"))

    con = _que_reparten(_empresas(), ("E0", "E1"))
    assert compras(S._universo_de_backtest(Servicio(con, {}), list(con))[0]) == 6
    # Lo que veía sin el cierre de aquel día: la fuga que hay que evitar.
    sin_el = copy.deepcopy(con)
    for d in sin_el.values():
        for b in d["bars"]:
            b.pop("close_sin_dividendos", None)
    assert compras(sin_el) == 30


def test_el_modelo_tampoco_ve_los_dividendos_futuros(monkeypatch):
    """`/backtest`, del que salen las probabilidades: los múltiplos, con el cierre de aquel día."""
    from app.analysis import backtest

    precios = []
    original = backtest.metrics_from_period
    monkeypatch.setattr(backtest, "metrics_from_period", lambda p, precio, n: precios.append(precio) or original(p, precio, n))
    universo = _empresas()
    run_walk_forward(universo, [date(2021, 4, 1)])
    de_aquel_dia, precios[:] = list(precios), []
    run_walk_forward(_que_reparten(universo, ("E0", "E1")), [date(2021, 4, 1)])
    assert precios == de_aquel_dia and len(precios) == 10


def _historia_de_yahoo(monkeypatch):
    """Lo que devuelve yfinance de VZ, con un dividendo y un desdoblamiento."""
    dias = pd.bdate_range("2019-03-29", periods=4, tz="America/New_York")
    df = pd.DataFrame({"Open": 59.0, "High": 60.0, "Low": 58.0, "Close": [59.09, 59.0, 58.5, 58.0], "Adj Close": [38.14, 38.1, 37.8, 58.0],
                       "Volume": 1e6, "Dividends": 0.0, "Stock Splits": [0.0, 2.0, 0.0, 0.0]}, index=dias)
    pedidos = []

    def history(**kw):
        pedidos.append(kw)
        return df

    monkeypatch.setattr("yfinance.Ticker", lambda _s: SimpleNamespace(history=history))
    return pedidos


def test_una_sola_descarga_trae_los_dos_cierres_y_los_desdoblamientos(monkeypatch):
    """Pedirlos aparte gastaba dos de las 60 llamadas por minuto por empresa."""
    pedidos = _historia_de_yahoo(monkeypatch)
    h = YFinanceProvider().get_price_history("VZ", "1day", 3)
    assert len(pedidos) == 1 and pedidos[0]["auto_adjust"] is False
    b = h["bars"][-1]
    assert (b["close"], b["close_sin_dividendos"], b["open"]) == (58.0, 58.0, 59.0)
    b = h["bars"][0]
    assert b["close"] == pytest.approx(38.1) and b["close_sin_dividendos"] == 59.0
    assert b["open"] == pytest.approx(59.0 * 38.1 / 59.0)  # la vela, en la escala de su cierre
    # Todos, también los de antes de la primera barra que se sirve; en semanal, no.
    assert h["splits"] == [{"fecha": "2019-04-01", "factor": 2.0}]
    assert "splits" not in YFinanceProvider().get_price_history("VZ", "1week", 3)


def test_con_los_desdoblamientos_en_el_historico_no_se_pregunta_por_ellos():
    universo = _empresas(("E0",))
    pedidos = []

    class ConSplits(Servicio):
        def get(self, tipo, **kw):
            pedidos.append(tipo)
            r = super().get(tipo, **kw)
            return {**r, "splits": SPLIT if kw["symbol"] == "E0" else []} if tipo == "price_history" else r

    dentro, _ = S._universo_de_backtest(ConSplits(universo, {}), list(universo))
    assert "splits" not in pedidos and len(dentro) == 10
    assert dentro["E0"]["periods"][0]["eps_diluted"] == pytest.approx(universo["E0"]["periods"][0]["eps_diluted"] / 10)


def test_un_historico_guardado_antes_no_calibra_en_silencio(session_factory):
    """Vive seis horas, y con él el backtest volvería a ver los dividendos futuros y se
    guardaría como vigente. Se pide otra vez; si no llega, la empresa no entra."""
    from app import datos_de_backtest as bt
    from app.providers.base import DataProvider, ProviderError, iso_utc
    from tests.test_motor_descarga_masiva import servicio

    params = {"symbol": "VZ", "interval": "1day", "outputsize": 5000}
    vieja = {"bars": [{"ts": "2019-04-01", "close": 38.14}], "source": "yfinance", "as_of": iso_utc()}

    class Yahoo(DataProvider):
        name, capabilities, cae = "yfinance", frozenset({"price_history"}), True

        def get_price_history(self, symbol, interval, outputsize):
            if self.cae:
                raise ProviderError("yfinance: HTTP 429")
            return {"bars": [{"ts": "2019-04-01", "close": 38.14, "close_sin_dividendos": 59.09}], "splits": [], "as_of": iso_utc()}

    yahoo = Yahoo()
    sv = servicio(session_factory, yahoo)
    sv.cache.set("price_history", params, vieja)
    with pytest.raises(bt.NoEntra) as exc:
        bt.historico(sv, "VZ")
    assert exc.value.motivo == bt.CON_DIVIDENDOS_RESTADOS and exc.value.fallo
    assert sv.cache.get("price_history", params) is not None  # la del gráfico sigue ahí
    yahoo.cae = False
    assert bt.historico(sv, "VZ")["bars"][0]["close_sin_dividendos"] == 59.09
    # A una copia de otra fuente no se le exige lo que no se le pide.
    sv.cache.set("price_history", params, {**vieja, "source": "twelvedata"})
    assert bt.historico(sv, "VZ")["source"] == "twelvedata"


def test_el_script_espera_a_la_cuota_en_vez_de_dejar_fuera_a_la_empresa(capsys):
    from app import datos_de_backtest as bt
    from app.providers.router import SIN_CUOTA

    agotada = bt.NoEntra(bt.SIN_DATOS, AllProvidersFailedError("price_history", {"twelvedata": SIN_CUOTA, "yfinance": SIN_CUOTA}))
    caida = bt.NoEntra(bt.SIN_DATOS, AllProvidersFailedError("price_history", {"yfinance": "yfinance: HTTP 503"}))
    assert (agotada.fallo, agotada.sin_cuota, caida.fallo, caida.sin_cuota) == (True, True, True, False)
    assert bt.NoEntra(bt.SIN_DATOS, DataNotFoundError("x")).fallo is False

    def pedir(*respuestas):
        cola, esperas = list(respuestas), []

        def _pedir():
            r = cola.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        return lambda: (script._con_paciencia(_pedir, dormir=esperas.append), len(esperas))

    assert pedir(agotada, agotada, "ok")() == ("ok", 2)
    with pytest.raises(bt.NoEntra):
        pedir(caida, "ok")()  # esperar no arregla una fuente caída
    with pytest.raises(bt.NoEntra):
        pedir(*[agotada] * 9)()  # y no espera para siempre
    assert not script._faltan_demasiadas(36, 110) and script._faltan_demasiadas(38, 110)


def test_el_script_no_simula_con_medio_universo(monkeypatch, capsys):
    """Guardaba igualmente, como la validación que enseña la app, lo medido con las que cupieron."""
    from app import datos_de_backtest as bt

    def leer(_service, symbol, _solo_momentum):
        if symbol != "AAPL":
            raise bt.NoEntra(bt.SIN_DATOS, AllProvidersFailedError("financials", {"edgar": "edgar: HTTP 503"}))
        return {"periods": [], "filings": [], "bars": []}

    monkeypatch.setattr(script.datos_bt, "leer", leer)
    monkeypatch.setattr(script, "get_service", object)
    monkeypatch.setattr(script, "corte_fijo", lambda *_: pytest.fail("no se debía llegar a partir las fechas"))
    monkeypatch.setattr("sys.argv", ["run_rule_backtest.py", "--simbolos", "AAPL,MSFT,NVDA"])
    assert script.main() == 1
    assert "No se ejecuta: 2 de 3 empresas se quedan fuera por un fallo de las fuentes" in capsys.readouterr().out


def test_un_backtest_medido_con_el_metodo_anterior_ya_no_calibra():
    guardado = {**marca_del_metodo(), "version_metodo": 2, "n_operaciones": 120, "fiable": True}
    v = vigencia(guardado)
    assert VERSION_METODO == 4 and v["vigente"] is False
    dicho = " ".join(v["diferencias"])
    assert "desdoblamientos" in dicho and "dividendos" in dicho and "patrimonio negativo" in dicho
    # El de la versión 3 ya tenía los desdoblamientos bien: solo se dice lo que le falta.
    de_ayer = " ".join(vigencia({**guardado, "version_metodo": 3})["diferencias"])
    assert "patrimonio negativo" in de_ayer and "desdoblamientos" not in de_ayer
    # Y el guardado sin versión, que es la 1, no puede decir menos que el de la 2.
    sin_version = " ".join(vigencia({k: x for k, x in guardado.items() if k != "version_metodo"})["diferencias"])
    assert all(t in sin_version for t in ("desdoblamientos", "dividendos", "patrimonio negativo", "tramo final"))


def test_un_backtest_de_cripto_no_caduca_por_un_ratio_que_no_usa():
    """Solo tiene momentum: el de la 3 simula lo mismo que el de la 4, operación por
    operación, y la lista de cripto decía «leía el ROE… McDonald's»."""
    guardado = {**marca_del_metodo(clase="cripto"), "clase": "cripto", "n_operaciones": 120, "fiable": True}
    assert vigencia({**guardado, "version_metodo": 3}) == {"vigente": True, "diferencias": []}
    de_la_2 = vigencia({**guardado, "version_metodo": 2})
    assert de_la_2["vigente"] is False and "tramo final" in de_la_2["diferencias"][0]
    assert not any(t in de_la_2["diferencias"][0] for t in ("ROE", "PER", "dividendos"))
    # Una versión que esta copia no conoce no se da por buena.
    for rara in (VERSION_METODO + 1, "3", 2.5, True):
        assert vigencia({**guardado, "version_metodo": rara})["vigente"] is False


def test_subir_la_version_sin_anotar_que_cambio_invalida_tambien_cripto(monkeypatch):
    """Que falte el texto es «no se sabe si le afecta», no «no le afecta»."""
    guardado = {**marca_del_metodo(clase="cripto"), "clase": "cripto", "n_operaciones": 120, "fiable": True}
    monkeypatch.setattr("app.analysis.rule_backtest.VERSION_METODO", VERSION_METODO + 1)
    assert vigencia(guardado)["vigente"] is False


# --- MOTOR-13 -----------------------------------------------------------------------


def _guardar_calibracion(session, contenido):
    session.add(LlmOutput(kind="backtest_calibration", content_md=json.dumps(contenido), model="walk-forward/12m"))
    session.commit()


TABLA = {c: {"n": 120, "hits": 72, "rate": 0.6, "ci_low": 0.51, "ci_high": 0.68, "reliable": True}
         for c in ("muy_alto", "alto", "medio", "bajo", "muy_bajo")}


def test_la_probabilidad_de_las_acciones_no_se_ensena_en_cripto(session_factory):
    class Bulk:
        cache = type("C", (), {"get": staticmethod(lambda *_: None)})()

        def get(self, tipo, **kw):
            return {"momentum": {s: i / 10 for i, s in enumerate(kw["symbols"])}, "splits": {}, "fallidos": [],
                    "prices": {s: {"last": 100.0} for s in kw["symbols"]}, "as_of": "2026-12-24T09:00:00+00:00"}

    with session_factory() as s:
        _guardar_calibracion(s, {"version_metodo": VERSION_CALIBRACION, "clase": "accion", "tabla": TABLA})
        assert S._stored_calibration(s) == TABLA
        cripto = S._score_symbols(Bulk(), s, ["BTC-USD", "ETH-USD", "SOL-USD"], solo_momentum=True)
    assert cripto["calibration"] is None
    assert all(x["probability"] is None for x in cripto["ranked"])


def test_una_calibracion_medida_con_el_metodo_anterior_no_publica_probabilidades(session_factory):
    with session_factory() as s:
        _guardar_calibracion(s, TABLA)  # como la guardaba la versión anterior: la tabla, sin más
        assert S._stored_calibration(s) is None
        # Y la 2, medida con el ROE y la deuda/capital del revés en patrimonio negativo.
        _guardar_calibracion(s, {"version_metodo": 2, "clase": "accion", "tabla": TABLA})
        assert S._stored_calibration(s) is None


def test_la_nota_no_presenta_como_fuera_de_muestra_lo_que_no_lo_es():
    from app.analysis.signal import build_signal

    nota = build_signal("KO", {"score": 0.5}, TABLA)["probability_note"]
    assert "no está comprobada fuera de muestra" in nota


# --- MOTOR-10 -----------------------------------------------------------------------


def _cae_y_se_recupera() -> dict:
    """Cae un 25 % en las dos semanas que siguen a cada día 1 y vuelve antes del siguiente."""
    barras = []
    for k in range(400):
        d = date(2024, 1, 1) + timedelta(days=k)
        n = min(d.day, 28)
        barras.append({"ts": d.isoformat(), "close": 100 - 25 * (n - 1) / 13 if n <= 14 else 75 + 25 * (n - 14) / 14})
    return {"bars": barras}


def _saltan_el_stop(fechas) -> list[dict]:
    serie = _serie(_cae_y_se_recupera()["bars"])
    ops = [simular_operacion(serie, f, 16.5, 33.0, 1.65) for f in fechas]
    return [{**o, "symbol": "X"} for o in ops if o]


def test_las_perdidas_que_empiezan_y_acaban_dentro_del_mes_estan_en_la_curva():
    fechas = rebalance_dates_mensuales(date(2024, 1, 1), date(2024, 12, 1))
    ops = _saltan_el_stop(fechas)
    assert {o["motivo"] for o in ops} == {"stop"}
    r = baselines.comparar({"X": _cae_y_se_recupera()}, fechas, ops, 1.65)
    dentro = [o["bruto_pct"] for o in ops if o["entrada_fecha"] < fechas[-1].isoformat()]
    esperado = 1.0
    for bruto in dentro:  # todo el capital en cada una, y el coste al entrar y al salir
        esperado *= (1 + bruto / 100) * (1 - 0.0165) ** 2
    assert r["curvas"]["estrategia"][-1]["capital"] == pytest.approx(esperado, rel=0.001) and esperado < 0.1
    fila = r["tabla"]["estrategia"]
    assert 0 < fila["exposicion_media_pct"] < 50
    assert fila["costes_pagados_pct"] == pytest.approx(2 * 1.65 * len(dentro), abs=0.01)
    assert r["operaciones_sin_representar"] == len(ops) - len(dentro) == 1
    # Y en los mismos meses que los baselines: el bootstrap empareja mes con mes.
    assert len(r["_retornos_estrategia"]) == len(fechas) - 1


def test_lo_vendido_en_un_stop_espera_en_liquidez():
    """Repartirlo entre las demás sería comprar más de lo que las reglas no han dicho."""
    plana = {"bars": [{"ts": (date(2024, 1, 1) + timedelta(days=k)).isoformat(), "close": 100.0} for k in range(100)]}
    ops = [{"symbol": "A", "entrada_fecha": "2024-01-02", "salida_fecha": "2024-01-10"},
           {"symbol": "B", "entrada_fecha": "2024-01-02", "salida_fecha": "2024-03-20"}]
    r = baselines.simular_cartera({"A": plana, "B": plana}, [date(2024, 1, 1), date(2024, 2, 1)],
                                  baselines.hacer_seleccion_desde_operaciones(ops), 1.0,
                                  dias_de_operacion=baselines.dias_de_las_operaciones(ops))
    # Entra al 100 % (1 %) y vende la mitad (0,5 %): nada más se mueve.
    assert r["costes_pagados_pct"] == pytest.approx(1.5, abs=0.01)


def test_los_retornos_que_se_comparan_son_netos_de_costes():
    plana = {"bars": [{"ts": (date(2024, 1, 1) + timedelta(days=k)).isoformat(), "close": 100.0} for k in range(200)]}
    fechas = rebalance_dates_mensuales(date(2024, 1, 1), date(2024, 5, 1))
    alterna = lambda u, d, primera: {"A"} if d.month % 2 else {"B"}  # noqa: E731
    r = baselines.simular_cartera({"A": plana, "B": plana}, fechas, alterna, 1.0)
    assert r["retornos"] == pytest.approx([-0.02] * 4)


def test_la_comparacion_recibe_todas_las_operaciones_y_la_api_solo_las_ultimas(session_factory, monkeypatch):
    """Con las 200 últimas, la curva pasaba en liquidez los años de las demás."""
    universo = _empresas()
    r = run_rule_backtest(universo, FECHAS, favorable_min=-99, exigir_tendencia=False)
    assert r["n_operaciones"] > 200 and len(r["operaciones"]) == r["n_operaciones"]

    monkeypatch.setattr(S, "sectores_de", lambda _m: dict.fromkeys(universo, "Uno"))
    monkeypatch.setattr(S, "run_rule_backtest", lambda *_a, **_k: r)
    with session_factory() as s:
        servida = S.run_rules_backtest(S.RuleBacktestRequest(symbols=list(universo), years=8), Servicio(universo, {}), s)
    assert len(servida["operaciones"]) == 200 and servida["n_operaciones"] == r["n_operaciones"]


# --- MOTOR-14 -----------------------------------------------------------------------


def test_ninguna_operacion_de_desarrollo_se_resuelve_dentro_del_holdout():
    corte = date(2024, 6, 15)
    fechas = rebalance_dates_mensuales(date(2020, 1, 1), date(2025, 12, 1))
    p = experiments.partir_con_corte(fechas, corte)
    # Con el calendario de Nueva York y sin que salte nada: el seguimiento más largo.
    festivos = {(1, 1), (7, 4), (12, 25)}
    dias = [date(2019, 1, 1) + timedelta(days=k) for k in range(2900)]
    serie = [(d, 100.0) for d in dias if d.weekday() < 5 and (d.month, d.day) not in festivos]
    ultima = simular_operacion(serie, p["desarrollo"][-1], 50.0, 900.0, 0.0)
    assert ultima["motivo"] == "plazo" and ultima["salida_fecha"] < corte.isoformat()
    assert len([d for d, _ in serie if p["desarrollo"][-1].isoformat() < d.isoformat() <= ultima["salida_fecha"]]) == MAX_SESIONES + 1
    assert p["purgadas"] == 12 and len(p["desarrollo"]) + p["purgadas"] + len(p["holdout"]) == len(fechas)
    assert "no entran 12 fechas" in p["nota"]


def test_el_backtest_del_modelo_tampoco_mira_en_el_holdout_y_queda_registrado(session_factory, monkeypatch):
    """Usaba fechas hasta hace un año, 7 de 24 dentro del tramo reservado, sin anotarse,
    mientras la nota decía «ninguna ejecución de desarrollo mira después»."""
    vistas = {}
    original = S.run_walk_forward

    def espia(universo, fechas, meses):
        vistas["fechas"] = fechas
        return original(universo, fechas, meses)

    monkeypatch.setattr(S, "run_walk_forward", espia)
    universo = _empresas()
    with session_factory() as s:
        r = S.run_backtest(S.BacktestRequest(symbols=list(universo)), Servicio(universo, {}), s)
        corte = experiments.corte_fijo(s, [])
        h = experiments.historial(s)
    assert vistas["fechas"][-1] + timedelta(days=dias_del_horizonte(12)) < corte
    assert h["n_pruebas"] == 1 and h["experimentos"][0]["estrategia"] == "modelo/interfaz"
    assert h["veces_holdout_abierto"] == 0 and "Holdout fijo" in r["methodology"]


def test_el_corte_es_el_mismo_lance_el_backtest_que_lance_primero(session_factory):
    """Se fija una vez y para siempre: con las fechas trimestrales del modelo caía en otro día."""
    universo = _empresas()
    with session_factory() as s:
        S.run_backtest(S.BacktestRequest(symbols=list(universo)), Servicio(universo, {}), s)
        corte = experiments.corte_fijo(s, [])
    todas = S._ventana_de_las_reglas(6)
    assert corte.isoformat() == experiments.partir_periodo(todas)["corte"]


def test_sin_fechas_antes_del_holdout_se_dice_y_no_se_mira(session_factory):
    universo = _empresas()
    with session_factory() as s:
        experiments.corte_fijo(s, S._ventana_de_las_reglas(6))
        with pytest.raises(S.HTTPException) as exc:
            S.run_backtest(S.BacktestRequest(symbols=list(universo), years=2), Servicio(universo, {}), s)
        assert exc.value.status_code == 422 and "Pide más años" in exc.value.detail
        assert experiments.historial(s)["n_pruebas"] == 0
