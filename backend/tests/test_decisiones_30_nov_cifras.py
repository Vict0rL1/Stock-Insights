"""Las decisiones de Victor del 30 nov sobre cifras y contratos.

13. Lo servido se redondea como lo escrito: con el redondeo del formateador, no
    con `round()`. En los empates de medio céntimo la tarjeta decía «Stop 2,67» y
    el disparador «2,68».
14. El umbral de la banda de tendencia se compara de forma exacta: un cierre
    justo en la media + 2 % compra, y uno justo por debajo no, sin depender del
    ruido de la coma flotante ni de podarlo a nueve decimales.
16. El tope por correlación con una sola posición no tiene parejas que medir:
    «no aplica», ni cumplido ni sin comprobar, y no cuenta contra
    `todos_los_limites_aplicados` (visto bueno del golden, 1 dic).
17. El dimensionador dice a qué ideas afecta cada recorte, sin que la pantalla
    lo deduzca del texto; y la lista del día sirve la banda de tendencia en sus
    `thresholds`.
18. Los valores de partida del DCF llevan la moneda de los estados financieros,
    para rotular el FCF y la deuda con su código; también las entradas del
    módulo de Valoración y el DCF del informe a fondo (visto bueno del golden,
    1 dic).

Cada test falla sin su cambio.
"""

from __future__ import annotations

import pytest

from app.analysis.decision import _stop_pct, decide, stop_guardado
from app.datos import redondear_precio
from app.formato import fmt_precio

# ---------------------------------------------------------------------------
# 13. Servir con el redondeo del formateador
# ---------------------------------------------------------------------------


def test_lo_servido_es_la_cifra_que_se_escribe_en_los_empates_de_medio_centimo():
    # 2,675 es 2,67499999… en binario: `round()` daba 2,67 y el formateador «2,68».
    for exacto, servido in ((2.675, 2.68), (90.615, 90.62), (0.86005, 0.8601), (1.005, 1.01)):
        assert redondear_precio(exacto) == servido
        assert fmt_precio(redondear_precio(exacto)) == fmt_precio(exacto)


def test_la_tarjeta_y_el_disparador_dicen_el_mismo_stop():
    # Precio 105 y volatilidad 1,5 → stop al 13,7 %: 90,615 exacto.
    d = decide({"score": 0.6}, {"last": 105.0, "sma200": 100.0, "daily_vol_pct": 1.5}, None)
    assert d["action"] == "comprar"
    assert d["levels"]["stop"] == 90.62
    assert fmt_precio(d["levels"]["stop"]) == fmt_precio(105.0 * (1 - _stop_pct(1.5) / 100))
    assert "Salir si cierra en o por debajo de 90,62 (-13,7 %)" in d["triggers"]


def test_un_provisional_guardado_con_round_se_sigue_leyendo_provisional():
    # El punto medio de las acciones desde un coste de 1,03 es 0,86005: hasta
    # este cambio se guardaba 0,86 (`round()`) y ahora 0,8601. Los dos son el
    # provisional de su clase; sin reconocer el de antes, un stop que nadie fijó
    # se leería como fijado al abrir y ya no se recalcularía.
    assert stop_guardado(0.86, 1.03) == {"stop": None, "provisional": True}
    assert stop_guardado(0.8601, 1.03) == {"stop": None, "provisional": True}


# ---------------------------------------------------------------------------
# 14. La banda de tendencia, comparada de forma exacta
# ---------------------------------------------------------------------------

# Una media de céntimos de céntimo (una altcoin, una acción de céntimos): el
# umbral exacto de entrada es 0,000012592104; podado a nueve decimales era
# 0,000012592, y un cierre ahí, POR DEBAJO de la media + 2 %, compraba.
MEDIA_DIMINUTA = 0.0000123452


def test_un_cierre_por_debajo_de_la_media_mas_2_no_compra_aunque_la_poda_lo_igualara():
    d = decide({"score": 0.6}, {"last": 0.000012592, "sma200": MEDIA_DIMINUTA, "daily_vol_pct": 1.5}, None)
    assert d["action"] == "vigilar"
    tendencia = next(r for r in d["reglas"] if r["id"] == "tendencia_a_favor")
    assert tendencia["resultado"] == "no_cumple"


def test_un_cierre_justo_en_la_media_mas_2_compra():
    # Con 0,0000123456 el umbral exacto es 0,000012592512 y la poda lo subía a
    # 0,000012593: un cierre justo en la media + 2 % se quedaba en «vigilar».
    for media, cierre in ((0.0000123456, 0.000012592512), (MEDIA_DIMINUTA, 0.000012592104), (14.0, 14.28),
                          (100.004, 102.00408)):
        d = decide({"score": 0.6}, {"last": cierre, "sma200": media, "daily_vol_pct": 1.5}, None)
        assert d["action"] == "comprar", (media, cierre)


def test_un_cierre_por_encima_de_la_media_menos_1_no_reduce_aunque_la_poda_lo_igualara():
    # Umbral exacto de reducir 0,000012221946; podado, 0,000012222: un cierre ahí,
    # por ENCIMA de la media − 1 %, reducía la posición.
    posicion = {"cost_basis": 0.00001, "quantity": 10, "stop": 0.000008}
    d = decide({"score": 0.0}, {"last": 0.000012222, "sma200": 0.0000123454, "daily_vol_pct": 1.5}, posicion)
    assert d["action"] == "mantener"
    d = decide({"score": 0.0}, {"last": 0.000012221946, "sma200": 0.0000123454, "daily_vol_pct": 1.5}, posicion)
    assert d["action"] == "reducir"


def test_los_etf_usan_la_misma_banda_del_motor():
    # Aprobado por Victor (30 nov): el ETF dentro de la banda no tiene la
    # tendencia a favor, igual que una acción.
    from app.analysis.etf_picks import evaluar_etf

    dentro = evaluar_etf({"symbol": "MINI"}, {"last": 0.000012592, "sma200": MEDIA_DIMINUTA})
    justo = evaluar_etf({"symbol": "MINI"}, {"last": 0.000012592104, "sma200": MEDIA_DIMINUTA})
    assert "dentro de la banda" in dentro["reasons"][1]
    assert "con margen" in justo["reasons"][1]


# ---------------------------------------------------------------------------
# 16. Correlación sin parejas que medir: «no aplica»
# ---------------------------------------------------------------------------


def _correlacion(r: dict) -> dict:
    return next(c for c in r["controles"] if c["limite"] == "correlación")


@pytest.mark.parametrize("cartera", [None, [{"symbol": "A", "sector": "Tech", "peso_pct": 4.0, "vol_anual_pct": 25.0}]],
                         ids=["una_idea_y_nada_en_cartera", "reforzar_la_unica_posicion"])
def test_con_una_sola_posicion_la_correlacion_no_aplica(cartera):
    from app.analysis.sizing import dimensionar

    r = dimensionar([_idea("A", "Tech", 5.0, 25.0)], cartera=cartera)
    c = _correlacion(r)
    # Ni cumplido (`True`) ni sin comprobar (`False`): no aplica.
    assert c["aplicado"] is None and c["no_aplica"] is True
    assert c["parejas_posibles"] == 0
    assert c["motivo"] == "No aplica: una sola posición, sin parejas que medir."
    assert "comprobado" not in c["motivo"]
    # Lo que no aplica no cuenta como no aplicado.
    assert r["todos_los_limites_aplicados"] is True


def test_lo_que_no_aplica_no_queda_en_el_registro_como_no_aplicado(caplog):
    import logging

    from app.analysis.sizing import dimensionar

    # Como en `test_fail_safe_sizing`: `registro.configurar()` corta la propagación.
    registro = logging.getLogger("app.riesgo")
    registro.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.WARNING, logger="app.riesgo"):
            dimensionar([_idea("A", "Tech", 5.0, 25.0)])
    finally:
        registro.removeHandler(caplog.handler)
    assert not [r for r in caplog.records if "correlación" in r.getMessage()]


def test_el_coste_de_oportunidad_copia_el_no_aplica_y_no_lo_pone_en_el_veredicto(session_factory):
    from datetime import datetime, timedelta, timezone

    from app import analisis_empresa
    from app.db.models import CashBalance
    from tests.fakes_empresa import ServicioFalso, financieros_base

    ahora = datetime.now(timezone.utc)
    servicio = ServicioFalso(ahora).empresa("CCC", precio=104.0, score=0.6, periodos=financieros_base())
    with session_factory() as s:
        s.add(CashBalance(moneda="USD", importe=1000.0, as_of=ahora - timedelta(hours=1),
                          registrado_en=ahora - timedelta(hours=1)))
        s.commit()
        co = analisis_empresa.analizar("CCC", servicio, s, con_pares=False)["coste_oportunidad"]
    c = _correlacion(co["sizing"])
    assert c["aplicado"] is None and c["no_aplica"] is True
    assert co["sizing"]["todos_los_limites_aplicados"] is True
    assert "Tope por" not in co["veredicto"]["motivo"]


# ---------------------------------------------------------------------------
# 17. Recortes del tamaño estructurados y la banda en `thresholds`
# ---------------------------------------------------------------------------


def _idea(symbol, sector, peso=9.0, vol=20.0, **kw):
    return {"symbol": symbol, "sector": sector, "peso_bruto_pct": peso, "vol_anual_pct": vol, **kw}


def test_cada_recorte_dice_a_que_ideas_afecta():
    from app.analysis.sizing import dimensionar

    # «KO» está dentro de «KOF»: buscando el símbolo en el texto, el recorte de
    # KOF tocaba también a KO.
    r = dimensionar([
        _idea("KO", "Consumer Staples", 6.0, confianza="baja"),
        _idea("KOF", "Consumer Staples", 15.0),
        *(_idea(s, "Tech") for s in ("A", "B", "C")),
    ])
    estructurados = r["recortes_ideas"]
    assert [e["texto"] for e in estructurados] == r["recortes"]
    por_texto = {e["texto"].split(":")[0]: e for e in estructurados}
    assert por_texto["KO"] | {"texto": None} == {"texto": None, "limite": "evidencia", "ideas": ["KO"], "todas": False}
    assert por_texto["KOF"]["ideas"] == ["KOF"] and por_texto["KOF"]["limite"] == "posición"
    sector = next(e for e in estructurados if e["limite"] == "sector")
    assert sorted(sector["ideas"]) == ["A", "B", "C"] and sector["todas"] is False


def test_el_recorte_de_volatilidad_vale_para_todas_las_ideas():
    from app.analysis.sizing import dimensionar

    sin_hueco = dimensionar([_idea("A", "Tech", 5.0)],
                            cartera=[{"symbol": "X", "sector": "Energy", "peso_pct": 60.0, "vol_anual_pct": 40.0}])
    vol = [e for e in sin_hueco["recortes_ideas"] if e["limite"] == "volatilidad"]
    assert len(vol) == 1 and vol[0]["todas"] is True and vol[0]["ideas"] == ["A"]
    assert dimensionar([])["recortes_ideas"] == []


def test_la_lista_del_dia_sirve_la_banda_de_tendencia(session_factory):
    import time_machine

    from app.analysis.decision import BANDA_TENDENCIA_ENTRAR_PCT, BANDA_TENDENCIA_SALIR_PCT
    from app.routers.signals import _today
    from tests.fixtures import extremos as ex

    with time_machine.travel(ex.AHORA, tick=False), session_factory() as s:
        hoy = _today("us_sp500", False, 600, ex.servicio_lista("dia_sin_candidatas"), s)
    assert hoy["thresholds"]["banda_tendencia_entrar_pct"] == BANDA_TENDENCIA_ENTRAR_PCT == 2.0
    assert hoy["thresholds"]["banda_tendencia_salir_pct"] == BANDA_TENDENCIA_SALIR_PCT == 1.0


# ---------------------------------------------------------------------------
# 18. La moneda de los valores de partida del DCF
# ---------------------------------------------------------------------------


def test_edgar_declara_la_moneda_de_sus_estados_financieros(monkeypatch):
    from app.providers.edgar import EdgarProvider

    hecho = {"val": 1000.0, "start": "2025-01-01", "end": "2025-12-31", "filed": "2026-02-10", "form": "10-K",
             "fy": 2025, "fp": "FY", "accn": "A1"}
    facts = {"entityName": "Prueba", "facts": {"us-gaap": {"Revenues": {"units": {"USD": [hecho]}}}}}
    proveedor = EdgarProvider(user_agent="Prueba prueba@example.com")
    monkeypatch.setattr(proveedor, "_cik_for", lambda symbol: 1)
    monkeypatch.setattr(proveedor, "_get", lambda url: facts)
    assert proveedor.get_financials("PRB")["moneda"] == "USD"


def _valores_de_partida(session_factory, moneda):
    from fastapi.testclient import TestClient

    from app.db.engine import get_session
    from app.deps import get_service
    from app.main import app
    from tests.test_valuation_api import FakeService

    class ConMoneda(FakeService):
        def get(self, data_type, **kwargs):
            r = super().get(data_type, **kwargs)
            return {**r, "moneda": moneda} if data_type == "financials" and moneda else r

    app.dependency_overrides[get_service] = lambda: ConMoneda()
    app.dependency_overrides[get_session] = session_factory
    try:
        return TestClient(app).get("/api/stocks/AAPL/valuation/defaults").json()
    finally:
        app.dependency_overrides.clear()


def test_los_valores_de_partida_del_dcf_llevan_la_moneda_de_los_estados(session_factory):
    d = _valores_de_partida(session_factory, "USD")
    assert d["moneda"] == "USD" and d["base_fcf"] is not None and d["net_debt"] is not None
    # Una copia en caché de antes, sin moneda declarada: ausente, no supuesta.
    assert _valores_de_partida(session_factory, None)["moneda"] is None


def _dcf_del_modulo_y_del_informe(session_factory, moneda) -> tuple[dict, dict]:
    from fastapi.testclient import TestClient

    from app.db.engine import get_session
    from app.deps import get_llm, get_service
    from app.main import app
    from tests.test_deep_dive_api import DeepDiveService

    class ConMoneda(DeepDiveService):
        def get(self, data_type, **kwargs):
            r = super().get(data_type, **kwargs)
            return {**r, "moneda": moneda} if data_type == "financials" and moneda else r

    def sesion():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_service] = ConMoneda
    app.dependency_overrides[get_session] = sesion
    app.dependency_overrides[get_llm] = lambda: None
    try:
        c = TestClient(app)
        return c.post("/api/valuation/AAPL").json(), c.get("/api/deep-dive/AAPL").json()["dcf"]
    finally:
        app.dependency_overrides.clear()


def test_las_entradas_del_modulo_y_del_informe_llevan_la_moneda_de_los_estados(session_factory):
    modulo, informe = _dcf_del_modulo_y_del_informe(session_factory, "USD")
    assert modulo["entradas"]["moneda"] == "USD" and modulo["entradas"]["base_fcf"] is not None
    assert informe["disponible"] is True and informe["entradas"]["moneda"] == "USD"
    # Una copia en caché de antes, sin moneda declarada: ausente, no supuesta.
    modulo, informe = _dcf_del_modulo_y_del_informe(session_factory, None)
    assert modulo["entradas"]["moneda"] is None and informe["entradas"]["moneda"] is None
