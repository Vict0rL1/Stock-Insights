"""Patrimonio negativo: un cociente que cambia de signo cuando la empresa empeora.

McDonald's debe 40 mil millones con −1,8 mil millones de patrimonio y su informe
decía «Deuda/capital -22,33 (bajo)», sin riesgo de apalancamiento. ABBV pasó de
20,19 veces (cierre de 2024) a −20,64 (cierre de 2025) y la tesis «deuda/capital
> 3» volvió sola a «intacta» (revisión del 24 dic; VALORACION-3, TESIS-2 y
MOTOR-5). Los importes de aquí son los de esos casos, redondeados.
"""

from __future__ import annotations

import pytest

from app.analysis import thesis_watch as tw
from app.analysis.backtest import metrics_from_period
from app.analysis.cambios import comparar_tesis
from app.analysis.deep_dive import _riesgos, debt_section
from app.analysis.factors import build_raw_factors, puntuar_sector
from app.analysis.fundamentals import derive_ratio_series
from app.analysis.multifactor import factores_crudos, historia_de_la_empresa, resumen_historico
from app.analysis.screener import evaluate_filters

M = 1e6


def _ejercicio(ano: int, equity, deuda=54_000 * M, neto=8_500 * M, ebit=11_700 * M, **mas) -> dict:
    return {"fiscal_year": str(ano), "end_date": f"{ano}-12-31", "revenue": 26_000 * M, "operating_income": ebit,
            "net_income": neto, "equity": equity, "long_term_debt": deuda, "short_term_debt": 0.0,
            "cash": 1_000 * M, "interest_expense": 1_500 * M, "total_assets": 55_000 * M, "eps_diluted": 11.0,
            "cfo": 9_400 * M, "capex": 2_800 * M, "shares_outstanding": 715 * M, **mas}


# De 15 veces a patrimonio negativo, como Lowe's, Booking o ABBV.
ANTES = [_ejercicio(2022, 6_000 * M), _ejercicio(2023, 5_000 * M), _ejercicio(2024, 3_600 * M)]
DESPUES = [*ANTES, _ejercicio(2025, -1_790 * M)]
PUNTO = {"id": 1, "kind": "metrica", "descripcion": "si la deuda/capital pasa de 3",
         "config": {"metrica": "debt_to_equity", "op": "gt", "umbral": 3.0, "unidad": "veces"}}


# --- El ratio ------------------------------------------------------------------


def test_roe_y_deuda_capital_no_salen_con_patrimonio_negativo_y_dicen_por_que():
    fila = derive_ratio_series(DESPUES)[-1]
    assert fila["roe"] is None and fila["debt_to_equity"] is None
    assert "patrimonio neto negativo" in fila["sin_lectura"]["debt_to_equity"]
    assert "patrimonio neto negativo" in fila["sin_lectura"]["roe"]
    # El ROIC se sigue midiendo: el capital invertido (patrimonio + deuda − caja) es positivo.
    assert fila["roic"] is not None and "roic" not in fila["sin_lectura"]


def test_con_perdidas_y_patrimonio_negativo_el_roe_no_sale_positivo():
    # −2.000 / −3.797 salía +53 %: Boeing (10-K de 2024) salía entre los cinco industriales de más calidad.
    fila = derive_ratio_series([_ejercicio(2024, -3_797 * M, neto=-2_000 * M)])[0]
    assert fila["roe"] is None


def test_con_patrimonio_cero_tampoco_hay_cociente():
    fila = derive_ratio_series([_ejercicio(2025, 0.0)])[0]
    assert fila["debt_to_equity"] is None and "patrimonio neto de cero" in fila["sin_lectura"]["debt_to_equity"]


def test_el_roic_no_sale_con_capital_invertido_negativo():
    # Más caja que patrimonio y deuda juntos (BKNG daba −1,81): con pérdidas salía positivo.
    fila = derive_ratio_series([_ejercicio(2025, 500 * M, deuda=100 * M, ebit=-300 * M, cash=2_000 * M)])[0]
    assert fila["roic"] is None and "capital invertido" in fila["sin_lectura"]["roic"]
    assert fila["roe"] is not None  # el patrimonio es positivo


def test_con_patrimonio_positivo_nada_cambia():
    fila = derive_ratio_series(ANTES)[-1]
    assert fila["debt_to_equity"] == pytest.approx(15.0)
    assert "sin_lectura" not in fila  # la clave solo existe cuando pasa


def test_sin_patrimonio_en_el_filing_es_un_dato_que_falta_no_un_patrimonio_negativo():
    fila = derive_ratio_series([_ejercicio(2025, None)])[0]
    assert fila["debt_to_equity"] is None and "sin_lectura" not in fila


# --- La tesis ------------------------------------------------------------------


def _vigilar(periodos, punto=PUNTO):
    return tw.vigilar([punto], {"ratios": derive_ratio_series(periodos)})


def test_una_tesis_cruzada_sigue_cruzada_cuando_el_patrimonio_se_hace_negativo():
    """Primero volvía a «intacta» y después quedaba «sin comprobar»: las dos apagaban el
    «Revisar» de la posición justo al empeorar (decisión de Victor, 25 dic)."""
    assert tw.estado_de_la_tesis(_vigilar(ANTES)) == "puntos_cruzados"
    despues = _vigilar(DESPUES)
    assert tw.estado_de_la_tesis(despues) == "puntos_cruzados" and despues["sin_medir"] == 0
    d = despues["disparadores"][0]
    # Las pantallas piden las dos cosas para decir «cruzado» (`avisos.ts`, Inicio, Vigilancia).
    assert d["salta"] and d["medible"] and "valor" not in d
    assert d["detalle"] == (
        "Deuda / capital no tiene lectura en el último ejercicio (patrimonio neto negativo: la deuda/capital no mide el "
        "apalancamiento). Es peor que pasar de cualquier umbral, así que cuenta como cruzado; el punto salta si sube por "
        "encima de 3,00.")
    # Ni una serie de años anteriores «bajando» al lado de un año que no tiene cifra.
    assert "serie" not in d and "tendencia" not in d


def _punto(op="gt", umbral=3.0, metrica="debt_to_equity", **config):
    return {**PUNTO, "config": {"metrica": metrica, "op": op, "umbral": umbral, "unidad": "veces", **config}}


@pytest.mark.parametrize("punto, equity, salta", [
    (_punto("gte"), -1_790 * M, True),
    (_punto(umbral=50.0), -1_790 * M, True),
    (_punto(), 0.0, True),  # sin nada de capital, tampoco hay cifra más alta
    (_punto("lt"), -1_790 * M, False),  # «baja de 3» no lo cumple una empresa peor
    (_punto("lte"), -1_790 * M, False),
    (_punto("gt", 0.5, "roe"), -1_790 * M, False),  # en el ROE el signo no dice si es mejor
    (_punto(), None, False),  # el patrimonio no está en el filing: es un dato que falta
])
def test_solo_cruza_el_punto_que_vigila_que_la_deuda_suba(punto, equity, salta):
    d = _vigilar([*ANTES, _ejercicio(2025, equity)], punto)["disparadores"][0]
    assert (d["salta"], d["medible"]) == (salta, salta)


def test_un_punto_sin_unidad_guardada_cruza_con_las_dos_lecturas_y_conserva_la_duda():
    d = _vigilar(DESPUES, _punto(umbral=0.025, unidad=None))["disparadores"][0]
    assert d["salta"] and d["lecturas"] == {"guardado": 0.025, "escrito": 2.5}
    assert "el umbral guardado, 0,025, puede ser 2,5 escrito por ti. Con las dos lecturas salta" in d["aviso"]


def test_un_ano_intermedio_en_negativo_no_se_salta_sin_decirlo():
    # 3,0, 6,0, (2024 en negativo) y 2,7: salía «serie [3, 6, 2.7], bajando», sin el peor año.
    periodos = [_ejercicio(a, e * M) for a, e in ((2022, 18_000), (2023, 9_000), (2024, -1_790), (2025, 20_000))]
    v = _vigilar(periodos)
    d = v["disparadores"][0]
    assert d["medible"] and "2,70" in d["detalle"]  # el punto se sigue midiendo con el último
    assert "serie" not in d and "tendencia" not in d
    assert debt_section(periodos, derive_ratio_series(periodos), None)["leverage_trend"] is None  # lo mismo que el informe
    # Fuera de la ventana de cuatro ya no estorba, y sin él la tendencia sale como siempre.
    siguen = [*periodos[2:], *(_ejercicio(a, e * M) for a, e in ((2026, 18_000), (2027, 15_000), (2028, 12_000)))]
    assert _vigilar(siguen)["disparadores"][0]["tendencia"] == "subiendo"


def test_un_punto_sin_medir_entre_otros_tambien_dice_que_puede_no_tener_lectura():
    margen = {"id": 2, "kind": "metrica", "config": {"metrica": "operating_margin", "op": "lt", "umbral": 0.10}}
    nota = tw.vigilar([_punto("lt", 0.10, "roe"), margen], {"ratios": derive_ratio_series(DESPUES)})["nota"]
    assert "1 no se pudo comprobar (falta un dato, el ratio no tiene lectura o" in nota


def test_que_cambio_lo_cuenta_como_invalidacion_y_no_como_confirmado():
    def tesis(periodos):
        v = _vigilar(periodos)
        return {"id": 1, "cuerpo_sha256": "x", "estado": tw.estado_de_la_tesis(v), "disparadores": v["disparadores"]}
    sana = [_ejercicio(2024, 40_000 * M)]  # 1,35 veces: el punto no se había cruzado
    r = comparar_tesis(tesis(sana), tesis([*sana, _ejercicio(2025, -1_790 * M)]))
    assert r["confirmados"] == r["nuevos_riesgos"] == []
    assert "patrimonio neto negativo" in r["invalidaciones"][0]["detalle"]
    # Si ya estaba cruzado, sigue cruzado: no es una novedad ni «vuelve a cumplirse».
    r = comparar_tesis(tesis(ANTES), tesis(DESPUES))
    assert r["invalidaciones"] == r["confirmados"] == r["nuevos_riesgos"] == []


def test_un_punto_de_roe_no_salta_por_un_patrimonio_negativo():
    # MCD, con 8.560 M de beneficio, salía con ROE −478 % y el punto «ROE < 10 %» saltaba.
    punto = {"kind": "metrica", "config": {"metrica": "roe", "op": "lt", "umbral": 0.10}}
    d = _vigilar(DESPUES, punto)["disparadores"][0]
    assert not d["salta"] and not d["medible"] and "patrimonio neto negativo" in d["motivo"]


# --- El informe a fondo --------------------------------------------------------


def test_el_informe_no_llama_bajo_a_un_apalancamiento_con_patrimonio_negativo():
    # Siete ejercicios: con menos de cuatro años en positivo `_trend` calla sola, y la guarda
    # de la tendencia no se probaba.
    periodos = [_ejercicio(2019 + i, (2_000 + 900 * i) * M) for i in range(6)] + DESPUES[-1:]
    ratios = derive_ratio_series(periodos)
    assert debt_section(periodos[:-1], ratios[:-1], None)["leverage_trend"] == "deteriorándose"  # la cifra, a menos
    deuda = debt_section(periodos, ratios, market_cap=None)
    assert "(bajo)" not in deuda["reading"]
    assert "Patrimonio neto negativo" in deuda["reading"]
    # Ni «falta deuda/capital» (el dato está) ni una tendencia que salta ese año.
    assert "deuda/capital" not in deuda["reading"].split("; falta")[-1]
    assert deuda["leverage_trend"] is None and "bajando" not in deuda["reading"]
    assert "patrimonio neto negativo" in deuda["deuda_capital_motivo"]


def test_solo_con_el_patrimonio_en_el_filing_se_dice_lo_que_hay():
    # Todo lo demás falta: «Sin datos de endeudamiento» callaba lo único que se sabe, y es lo peor.
    solo = [{"fiscal_year": "2025", "end_date": "2025-12-31", "equity": -1_790 * M}]
    lectura = debt_section(solo, derive_ratio_series(solo), market_cap=None)["reading"]
    assert lectura.startswith("Patrimonio neto negativo") and "Sin datos de endeudamiento" not in lectura


def test_el_informe_lo_lista_como_riesgo_y_no_como_dato_que_falta():
    riesgos, sin_comprobar = _riesgos(DESPUES, derive_ratio_series(DESPUES), None, {})
    r = next(r for r in riesgos if r["type"] == "Patrimonio negativo")
    assert r["severity"] == "alto"
    assert "deuda/capital" not in sin_comprobar


def test_el_informe_de_una_empresa_con_patrimonio_positivo_queda_igual():
    deuda = debt_section(ANTES, derive_ratio_series(ANTES), market_cap=None)
    assert "deuda_capital_motivo" not in deuda and "Deuda/capital 15,00 (apalancamiento alto)" in deuda["reading"]


# --- La puntuación (lista del día, Multifactor y backtest) ---------------------


def test_metrics_from_period_no_da_roe_ni_deuda_capital_con_patrimonio_negativo():
    m = metrics_from_period(DESPUES[-1], 300.0, 715 * M)
    assert m["roe"] is None and m["debt_to_equity"] is None and m["pb"] is None
    assert m["operating_margin"] == pytest.approx(0.45)
    assert metrics_from_period(ANTES[-1], 300.0, 715 * M)["debt_to_equity"] == pytest.approx(15.0)


def test_la_mas_endeudada_no_puntua_como_la_de_menos_deuda():
    sector = {f"S{i}": _ejercicio(2025, 50_000 * M, deuda=(20_000 + 2_000 * i) * M) for i in range(9)}
    sector["BA"] = _ejercicio(2025, -3_908 * M, neto=-11_817 * M, ebit=-10_707 * M)
    crudos = {s: build_raw_factors(metrics_from_period(p, 100.0, 715 * M)) for s, p in sector.items()}
    assert crudos["BA"]["low_leverage"] is None and crudos["BA"]["roe"] is None
    calidad = {s: c["families"]["quality"] for s, c in puntuar_sector(crudos)["compuestos"].items()}
    assert calidad["BA"] == min(calidad.values())  # antes, en mitad de la tabla


def test_una_deuda_capital_negativa_de_otra_fuente_tampoco_es_poca_deuda():
    # El respaldo (Finnhub, Yahoo) manda el cociente hecho: no pasa por `metrics_from_period`.
    assert build_raw_factors({"debt_to_equity": -22.3})["low_leverage"] is None
    assert factores_crudos({"debt_to_equity": -22.3})["low_leverage"] is None
    assert build_raw_factors({"debt_to_equity": 0.0})["low_leverage"] == 0.0  # sin deuda es un dato
    assert factores_crudos({"debt_to_equity": 1.5})["low_leverage"] == -1.5


def test_el_percentil_historico_no_da_su_mejor_marca_al_patrimonio_negativo():
    ratios = derive_ratio_series([_ejercicio(2018 + i, (9_000 - 900 * i) * M) for i in range(7)] + DESPUES[-1:])
    actuales = metrics_from_period(DESPUES[-1], 300.0, 715 * M)
    historia = historia_de_la_empresa(ratios, actuales)
    assert historia["debt_to_equity"]["disponible"] is False
    # «Sin valor actual con el que comparar»: el dato está, y es peor que un ratio alto.
    assert "patrimonio neto negativo" in historia["debt_to_equity"]["motivo"]
    # La tabla solo pinta lo medible, así que se avisa aparte: el paso a negativo no se decía.
    aviso = next(a for a in resumen_historico(historia)["avisos"] if a["tipo"] == "sin_lectura")
    assert aviso["metricas"] == ["debt_to_equity", "roe"]
    assert "el patrimonio neto no es positivo" in aviso["advertencia"]


def test_la_historia_avisa_tambien_con_pocos_ejercicios():
    # Una salida a bolsa con pérdidas acumuladas: nada medible todavía, y el patrimonio ya en negativo.
    # Sin deuda en el filing el ROIC falta de verdad: no se cuenta entre los que no tienen lectura.
    ratios = derive_ratio_series([_ejercicio(2025, -1_790 * M, deuda=None, short_term_debt=None)])
    resumen = resumen_historico(historia_de_la_empresa(ratios, ratios[-1]))
    assert resumen["medidas"] == 0 and resumen["avisos"][0]["metricas"] == ["debt_to_equity", "roe"]


def test_la_historia_de_una_empresa_con_patrimonio_positivo_no_lleva_aviso():
    ratios = derive_ratio_series([_ejercicio(2018 + i, 9_000 * M) for i in range(8)])
    historia = historia_de_la_empresa(ratios, ratios[-1])
    assert all("sin_lectura" not in d for d in historia.values())
    assert all(a["tipo"] != "sin_lectura" for a in resumen_historico(historia)["avisos"])
    # Y un dato que falta sigue siendo un dato que falta.
    sin_patrimonio = derive_ratio_series([_ejercicio(2025, None)])
    d = historia_de_la_empresa(sin_patrimonio, sin_patrimonio[-1])["roe"]
    assert d["motivo"] == "Sin valor actual con el que comparar." and "sin_lectura" not in d


# --- El screener simple ---------------------------------------------------------


@pytest.mark.parametrize("metrica", ["pb", "pe_ttm", "ps_ttm", "debt_to_equity"])
def test_un_multiplo_negativo_no_pasa_un_filtro_de_maximo(metrica):
    # MCD con un P/B de −586 (Yahoo) «pasaba» un «P/B ≤ 3».
    r = evaluate_filters({metrica: -586.0}, {metrica: {"op": "lte", "value": 3.0}})
    assert r["estado"] == "sin_comprobar" and not r["passes"]
    assert r["checks"][0]["estado"] == "sin_dato" and "negativo" in r["checks"][0]["motivo"]


def test_un_crecimiento_negativo_si_se_compara():
    # Solo los múltiplos: una magnitud con signo se compara como siempre.
    r = evaluate_filters({"revenue_growth_5y": -0.02}, {"revenue_growth_5y": {"op": "lte", "value": 0.0}})
    assert r["estado"] == "pasa" and "motivo" not in r["checks"][0]


# --- La comparativa con pares -----------------------------------------------------

# P/B de Yahoo el 24 dic: cinco de los siete, en negativo.
PB_DE_YAHOO = {"MCD": -586.0905, "YUM": -7.231434, "SBUX": -15.668202, "CMG": 19.082947, "DPZ": -3.0951886,
               "DRI": 13.758904, "BKNG": -10.840143}


def _pares(simbolo: str, metricas: dict[str, dict]) -> dict:
    from fastapi.testclient import TestClient

    from app.deps import get_service
    from app.main import app

    class Servicio:
        def get(self, tipo, symbol=None, **_):
            comun = {"source": "fake", "as_of": "2026-12-24T12:00:00+00:00", "cached": False, "symbol": symbol}
            if tipo == "peers":
                return {**comun, "peers": [s for s in metricas if s != symbol]}
            assert tipo == "fundamentals"
            return {**comun, "metrics": metricas[symbol]}

    app.dependency_overrides[get_service] = Servicio
    try:
        r = TestClient(app).get(f"/api/stocks/{simbolo}/peers")
        assert r.status_code == 200, r.text
        return r.json()
    finally:
        app.dependency_overrides.clear()


def test_un_pb_negativo_no_es_el_mas_bajo_de_sus_pares():
    # McDonald's salía «P14», de las más baratas, y Chipotle «P100» con solo dos P/B legibles.
    pares = {s: {"pb": v} for s, v in PB_DE_YAHOO.items()}
    for simbolo in ("MCD", "CMG"):
        assert _pares(simbolo, pares)["percentiles"]["pb"] is None
    assert "queda fuera" in _pares("CMG", pares)["note"]


@pytest.mark.parametrize("metrica", ["pb", "pe_ttm", "ps_ttm", "debt_to_equity"])
def test_el_percentil_sale_solo_de_los_multiplos_que_se_leen(metrica):
    muestra = {"A": {metrica: 10.0}, "B": {metrica: 5.0}, "C": {metrica: 20.0}, "D": {metrica: 40.0},
               "N": {metrica: -586.0}}
    r = _pares("A", muestra)
    assert r["percentiles"][metrica] == 50  # 2 de 4; con el negativo dentro, 60
    assert next(f for f in r["peers"] if f["symbol"] == "N")["metrics"][metrica] == -586.0  # la cifra se sigue viendo
    assert _pares("N", muestra)["percentiles"][metrica] is None


def test_sin_multiplos_negativos_los_pares_quedan_igual():
    # Una magnitud con signo sí se ordena en negativo, y la nota no habla de lo que no pasa.
    r = _pares("A", {"A": {"revenue_growth_5y": -0.02, "pb": 3.0}, "B": {"revenue_growth_5y": 0.05, "pb": 2.0},
                     "C": {"revenue_growth_5y": 0.10, "pb": 4.0}})
    assert r["percentiles"]["revenue_growth_5y"] == 33 and r["percentiles"]["pb"] == 67
    assert r["note"] == "Percentil = % de la muestra (empresa + pares) con valor ≤ al de la empresa."
