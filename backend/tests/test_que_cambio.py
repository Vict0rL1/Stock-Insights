"""What Changed: solo lo material, la disponibilidad siempre, y la decisión explicada
por las reglas que cambiaron — no por un modelo de lenguaje."""

from __future__ import annotations

import copy
from datetime import timedelta

import pytest

from app.analysis import cambios, confianza
from app.db.models import DecisionSnapshot, Instrument, Position, Thesis, ThesisTrigger
from app.routers.empresa import analizar_y_congelar
from tests.fakes_empresa import AHORA, ServicioFalso, financieros_base


def _analisis(**metricas):
    """Un análisis mínimo con las métricas que interesan al diff."""
    m = {k: {"valor": v} for k, v in metricas.items()}
    return {"fundamentales": {"metricas": m}, "mercado": {"precio": {"valor": 100.0, "estado": "valido"}},
            "decision": {}, "tesis": {}}


def _todas(diff):
    return [c for lista in diff["categorias"].values() for c in lista]


def test_un_cambio_material_aparece_con_su_umbral():
    d = cambios.comparar(_analisis(operating_margin=0.200), _analisis(operating_margin=0.175))
    margen = next(c for c in _todas(d) if c["clave"] == "operating_margin")
    assert margen["tipo"] == "material" and margen["direccion"] == "baja"
    assert margen["absoluto"] == pytest.approx(-0.025)
    assert margen["umbral"] == {"tipo": "absoluto", "valor": 0.01}
    assert "operating_margin" in [c["clave"] for c in d["categorias"]["fundamentales"]]


def test_un_cambio_irrelevante_no_aparece_pero_se_cuenta():
    d = cambios.comparar(_analisis(operating_margin=0.2001), _analisis(operating_margin=0.2003))
    assert not any(c["clave"] == "operating_margin" for c in _todas(d))
    assert d["irrelevantes"] >= 1


def test_un_precio_que_se_mueve_un_1_por_ciento_no_es_noticia():
    a, b = _analisis(), _analisis()
    b["mercado"]["precio"]["valor"] = 101.0
    assert not any(c["clave"] == "precio" for c in _todas(cambios.comparar(a, b)))
    b["mercado"]["precio"]["valor"] = 104.5
    precio = next(c for c in _todas(cambios.comparar(a, b)) if c["clave"] == "precio")
    assert precio["relativo"] == pytest.approx(0.045)


def test_un_dato_que_aparece_se_ensena_siempre():
    d = cambios.comparar(_analisis(fcf=None), _analisis(fcf=10.0))
    fcf = next(c for c in _todas(d) if c["clave"] == "fcf")
    assert fcf["tipo"] == "dato_nuevo" and fcf["antes"] is None


def test_perder_un_dato_es_un_deterioro_de_disponibilidad():
    d = cambios.comparar(_analisis(gross_margin=0.4), _analisis(gross_margin=None))
    perdido = next(c for c in _todas(d) if c["clave"] == "gross_margin")
    assert perdido["tipo"] == "dato_perdido" and "DESCONOCIDO" in perdido["nota"]


def test_los_umbrales_son_configurables_y_viajan_versionados():
    a, b = _analisis(operating_margin=0.200), _analisis(operating_margin=0.195)
    assert not any(c["clave"] == "operating_margin" for c in _todas(cambios.comparar(a, b)))
    estrictos = copy.deepcopy(cambios.MATERIALIDAD)
    estrictos["operating_margin"]["umbral"] = 0.001
    d = cambios.comparar(a, b, umbrales=estrictos)
    assert any(c["clave"] == "operating_margin" for c in _todas(d))
    assert d["umbrales"]["version"] != cambios.version_materialidad()


# --- La decisión: BUY → HOLD con las reglas exactas ---------------------------


@pytest.fixture
def servicio():
    return ServicioFalso(AHORA).empresa("AAPL", precio=104.0, score=0.6, periodos=financieros_base())


def test_comprar_a_vigilar_nombra_exactamente_la_regla_que_cambio(session_factory, servicio):
    with session_factory() as s:
        primero = analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)
        assert primero["analisis"]["decision"]["action"] == "comprar"
        # El precio cae dentro de la banda de la media: la tendencia ya no acompaña.
        servicio.quotes["AAPL"]["price"] = 92.0
        segundo = analizar_y_congelar("AAPL", servicio, s, ahora=AHORA + timedelta(hours=2), con_pares=False)
    d = segundo["cambios"]["decision"]
    assert (d["antes"], d["ahora"], d["cambio"]) == ("comprar", "vigilar", True)
    assert [c["regla"] for c in d["reglas_que_cambiaron"]] == ["tendencia_a_favor"]
    regla = d["reglas_que_cambiaron"][0]
    assert regla["antes"]["resultado"] == "cumple" and regla["ahora"]["resultado"] == "no_cumple"
    assert regla["ahora"]["valor"] == 92.0
    # La puntuación sigue cumpliendo; solo cambia su papel, y se dice aparte.
    assert [p["regla"] for p in d["papeles_que_cambiaron"]] == ["puntuacion_favorable"]
    assert any("tendencia" in e.lower() or "media" in e.lower() for e in d["explicacion"])
    assert d["generado_por"] == "app"


def test_comprar_a_mantener_explica_que_ahora_tienes_posicion(session_factory, servicio):
    with session_factory() as s:
        analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)
        inst = s.query(Instrument).filter_by(symbol="AAPL").one_or_none()
        if inst is None:
            inst = Instrument(symbol="AAPL")
            s.add(inst)
            s.commit()
        # Comprada y anotada entre los dos análisis (con el reloj real, anotada
        # después del segundo; decisión de Victor, 30 nov).
        s.add(Position(instrument_id=inst.id, quantity=10, cost_basis=100.0, stop=90.0,
                       opened_at=AHORA + timedelta(hours=1), registrado_en=AHORA + timedelta(hours=1)))
        s.commit()
        r = analizar_y_congelar("AAPL", servicio, s, ahora=AHORA + timedelta(hours=2), con_pares=False)
    d = r["cambios"]["decision"]
    assert (d["antes"], d["ahora"]) == ("comprar", "mantener")
    assert "tienes posición" in d["explicacion"][0]


def test_el_primer_analisis_no_inventa_cambios(session_factory, servicio):
    with session_factory() as s:
        r = analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)
    assert r["cambios"]["primer_analisis"] is True


def test_cambios_en_fundamentales_entre_dos_instantaneas(session_factory, servicio):
    with session_factory() as s:
        analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)
        # Llega el ejercicio siguiente: márgenes a la baja y un capex desconocido.
        servicio.financials["AAPL"]["periods"].append(
            {**servicio.financials["AAPL"]["periods"][-1], "fiscal_year": "2026",
             "end_date": "2026-12-31", "filed_at": "2027-02-10", "operating_income": 192.5,
             "revenue": 1100.0, "capex": None}
        )
        r = analizar_y_congelar("AAPL", servicio, s, ahora=AHORA + timedelta(days=200), con_pares=False)
    fund = {c["clave"]: c for c in r["cambios"]["categorias"]["fundamentales"]}
    assert fund["operating_margin"]["ahora"] == pytest.approx(0.175)
    assert fund["fcf"]["tipo"] == "dato_perdido"
    assert fund["ejercicio"]["antes"] == "2025" and fund["ejercicio"]["ahora"] == "2026"


# --- La tesis ------------------------------------------------------------------


def test_un_punto_que_salta_es_una_invalidacion_y_uno_nuevo_un_riesgo_vigilado():
    antes = {"disparadores": [
        {"id": 1, "descripcion": "margen < 18 %", "salta": False, "medible": True, "valor": 0.21, "umbral": 0.18},
        {"id": 2, "descripcion": "ROE < 10 %", "salta": False, "medible": True, "valor": 0.25, "umbral": 0.10},
        {"id": 3, "descripcion": "deuda", "salta": True, "medible": True, "valor": 2.0, "umbral": 1.5},
    ]}
    ahora = {"disparadores": [
        {"id": 1, "descripcion": "margen < 18 %", "salta": True, "medible": True, "valor": 0.17, "umbral": 0.18},
        {"id": 2, "descripcion": "ROE < 10 %", "salta": False, "medible": True, "valor": 0.12, "umbral": 0.10},
        {"id": 3, "descripcion": "deuda", "salta": False, "medible": True, "valor": 1.2, "umbral": 1.5},
        {"id": 4, "descripcion": "recall", "salta": False, "medible": True},
    ]}
    t = cambios.comparar_tesis(antes, ahora)
    assert [x["punto"] for x in t["invalidaciones"]] == ["margen < 18 %"]
    assert [x["punto"] for x in t["deteriorados"]] == ["ROE < 10 %"]
    assert [x["punto"] for x in t["confirmados"]] == ["deuda"]
    assert [x["punto"] for x in t["nuevos_riesgos"]] == ["recall"]


def test_un_punto_que_deja_de_medirse_es_un_riesgo_nuevo():
    antes = {"disparadores": [{"id": 1, "descripcion": "m", "salta": False, "medible": True}]}
    ahora = {"disparadores": [{"id": 1, "descripcion": "m", "salta": False, "medible": False}]}
    assert cambios.comparar_tesis(antes, ahora)["nuevos_riesgos"][0]["motivo"].startswith("ya no se puede medir")


# --- Confianza por evidencia ---------------------------------------------------


def test_la_confianza_baja_con_precio_viejo_y_lo_dice(session_factory, servicio):
    servicio.quotes["AAPL"].update(estado="viejo", antiguedad_segundos=900)
    with session_factory() as s:
        a = analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)["analisis"]
    c = a["confianza"]
    assert c["nivel"] == "baja" and c["criticos"] >= 1
    assert any("viejo" in r for r in c["razones"])
    assert c["regla"].startswith("crítico → BAJA")


def test_resultados_en_dos_dias_debilitan_la_confianza(session_factory, servicio):
    servicio.calendario = [{"symbol": "AAPL", "date": (AHORA + timedelta(days=2)).date().isoformat()}]
    with session_factory() as s:
        a = analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)["analisis"]
    factor = next(f for f in a["confianza"]["factores"] if f["id"] == "resultados_proximos")
    assert factor["estado"] == "debil" and "en 2 días" in factor["detalle"]


def test_un_factor_desconocido_cuenta_como_debil_nunca_como_bueno():
    base = {"faltan": [], "mercado": {"precio": {"estado": "valido", "valor": 1.0}, "historico": {"sesiones": 260}},
            "fundamentales": {"ejercicios_disponibles": 5}, "valoracion": {}, "decision": {"confidence": "calibrada"}}
    c = confianza.evaluar(base, AHORA)
    sens = next(f for f in c["factores"] if f["id"] == "sensibilidad_valoracion")
    assert sens["estado"] == "desconocido"
    assert c["nivel"] != "alta"


def test_una_decision_al_borde_de_su_umbral_es_menos_estable(session_factory, servicio):
    servicio.senal("AAPL", 0.37)  # a 0,02 del umbral de compra
    with session_factory() as s:
        a = analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)["analisis"]
    est = next(f for f in a["confianza"]["factores"] if f["id"] == "estabilidad")
    assert est["estado"] == "debil" and "puntuación" in est["detalle"]


def test_un_punto_que_deja_de_medirse_dice_por_que():
    """«Nuevos riesgos: Si hay un recall» a secas parecía que el recall había
    aparecido, cuando solo habían fallado las noticias (revisión de M1)."""
    antes = {"disparadores": [{"id": 1, "descripcion": "Si hay un recall", "salta": False, "medible": True}]}
    ahora = {"disparadores": [{"id": 1, "descripcion": "Si hay un recall", "salta": False, "medible": False,
                               "detalle": "Las noticias no se pudieron descargar"}]}
    motivo = cambios.comparar_tesis(antes, ahora)["nuevos_riesgos"][0]["motivo"]
    assert motivo.startswith("ya no se puede medir") and "no se pudieron descargar" in motivo


# --- Un símbolo que ninguna fuente conoce no deja instantánea --------------------


def test_un_simbolo_sin_un_solo_dato_no_deja_instantanea_inmutable(session_factory):
    """Segunda revisión del 2.1: abrir «Qué cambió» de «AAPLL» (o evaluarlo como
    idea en Cartera) congelaba una instantánea de un símbolo inexistente, que los
    triggers de la 0004 ya no dejan borrar."""
    vacio = ServicioFalso(AHORA)
    with session_factory() as s:
        r = analizar_y_congelar("AAPLL", vacio, s, ahora=AHORA, con_pares=False)
        assert s.query(DecisionSnapshot).count() == 0
    assert r["instantanea"] is None
    assert "AAPLL" in r["sin_congelar"] and "quizá no existe" in r["sin_congelar"]
    # El análisis se devuelve igual: lo que no se hace es guardarlo.
    assert r["analisis"]["decision"]["action"] == "sin_datos"


def test_con_solo_los_estados_de_edgar_si_se_congela(session_factory):
    """VACIA: sin cotización, perfil ni fundamentales, pero EDGAR la conoce."""
    sv = ServicioFalso(AHORA)
    sv.financials["VACIA"] = {"symbol": "VACIA", "source": "edgar", "as_of": AHORA.isoformat(),
                              "periods": financieros_base(), "quarters": []}
    with session_factory() as s:
        r = analizar_y_congelar("VACIA", sv, s, ahora=AHORA, con_pares=False)
        assert s.query(DecisionSnapshot).count() == 1
    assert r["instantanea"] is not None and r["sin_congelar"] is None


def test_en_una_caida_no_dice_que_quiza_no_existe_ni_vuelve_a_preguntar(session_factory):
    """Tercera pasada: con las fuentes caídas, el motivo decía que AAPL «quizá no
    existe» (un fallo contado como ausencia, con «'quote'» en crudo) y volvía a
    pedir cotización, perfil y fundamentales con sus reintentos."""
    from app.providers.router import AllProvidersFailedError

    class Caido(ServicioFalso):
        def get(self, tipo, **kw):
            self.llamadas.append((tipo, kw))
            if tipo in ("quote", "financials", "price_history"):
                raise AllProvidersFailedError(tipo, {"finnhub": "HTTP 503"})
            return super().get(tipo, **kw)

    sv = Caido(AHORA)
    with session_factory() as s:
        r = analizar_y_congelar("AAPL", sv, s, ahora=AHORA, con_pares=False)
        assert s.query(DecisionSnapshot).count() == 0
    assert "no se pudieron descargar" in r["sin_congelar"]
    assert "quizá no existe" not in r["sin_congelar"] and "'quote'" not in r["sin_congelar"]
    # Decide con lo que el análisis ya tiene: no vuelve a preguntar.
    assert [t for t, _ in sv.llamadas].count("quote") == 1
    assert not any(t == "profile" for t, _ in sv.llamadas)



def test_la_explicacion_escribe_los_precios_como_precios():
    """Revisión 4: «Qué cambió» explicaba la venta de una acción de céntimos con
    los dos decimales y el signo de la puntuación: «no cumple (+0,01 frente a
    0,00) → cumple (0,00 frente a 0,00)», el stop a cero del fallo A1."""
    from app.analysis.decision import decide

    pos = {"cost_basis": 0.005, "quantity": 1000, "stop": 0.0045}
    def precio(last):
        return {"last": last, "sma200": 0.004, "above_sma200": True, "daily_vol_pct": 1.2}
    antes = decide({"symbol": "CENT", "score": 0.6}, precio(0.0051), pos)
    ahora = decide({"symbol": "CENT", "score": 0.6}, precio(0.0044), pos)
    d = cambios.comparar_decisiones(antes, ahora, pos, pos)
    stop = next(e for e in d["explicacion"] if "stop" in e)
    assert "no cumple (0,0051 frente a 0,0045) → cumple (0,0044 frente a 0,0045)" in stop
    # Una acción de menos de 10: sin el «+» de la puntuación.
    a = decide({"symbol": "X", "score": 0.6}, {"last": 5.10, "sma200": 5.30, "above_sma200": False, "daily_vol_pct": 1.2})
    b = decide({"symbol": "X", "score": 0.6}, {"last": 5.60, "sma200": 5.30, "above_sma200": True, "daily_vol_pct": 1.2})
    tendencia = next(e for e in cambios.comparar_decisiones(a, b)["explicacion"] if "media" in e)
    assert "(5,10 frente a 5,41)" in tendencia and "+5" not in tendencia


def test_la_puntuacion_junto_a_su_umbral_no_se_escribe_igual_que_el():
    """Revisión 7: con 0,3504 → 0,3496 se explicaba «cumple (+0,35 frente a +0,35)
    → no cumple (+0,35 frente a +0,35)», y la traza «falta 0,00 puntos»."""
    from app.analysis.decision import decide

    def precio():
        return {"last": 110.0, "sma200": 100.0, "above_sma200": True, "daily_vol_pct": 1.2}
    antes = decide({"symbol": "X", "score": 0.3504}, precio())
    ahora = decide({"symbol": "X", "score": 0.3496}, precio())
    explicacion = " ".join(cambios.comparar_decisiones(antes, ahora)["explicacion"])
    assert "(+0,3504 frente a +0,35) → no cumple (+0,3496 frente a +0,35)" in explicacion
    assert any("+0,3496" in r for r in ahora["reasons"])
    comprar = next(g for g in ahora["cambiaria"] if g["hacia"] == "comprar")
    c = next(c for c in comprar["condiciones"] if c["regla"] == "puntuacion_favorable")
    assert c["actual"] == 0.3496 and c["distancia"] > 0


def test_la_puntuacion_se_sirve_frente_a_los_dos_umbrales():
    """Revisión 8: `_c_score` solo miraba su umbral. Con -0,3496, la condición de
    comprar (≥ +0,35) servía -0,35 y la de evitar (≤ -0,35), justo debajo, -0,3496;
    la cifra de una línea cumpliría la regla que la otra daba por no cumplida."""
    from app.analysis.decision import decide

    precio = {"last": 110.0, "sma200": 100.0, "above_sma200": True, "daily_vol_pct": 1.2}
    for score in (-0.3496, 0.3496):
        d = decide({"symbol": "X", "score": score}, precio)
        actuales = {c["actual"] for g in d["cambiaria"] for c in g["condiciones"] if c["regla"].startswith("puntuacion")}
        assert actuales == {score}
    # Lejos de los dos, tampoco se redondea: a tres decimales 0,1247 se servía
    # 0,125 y se pintaba «ahora 0,13» con la traza diciendo 0,12, y con 0,3004
    # la distancia 0,05 ocultaba el 0,0496 que la confianza mide contra 0,05
    # (revisión 9).
    d = decide({"symbol": "X", "score": 0.1247}, precio)
    condiciones = [c for g in d["cambiaria"] for c in g["condiciones"] if c["regla"].startswith("puntuacion")]
    assert {c["actual"] for c in condiciones} == {0.1247}
    assert {c["distancia"] for c in condiciones} == {0.2253, -0.4747}
    borde = decide({"symbol": "X", "score": 0.3004}, precio)
    base = {"faltan": [], "mercado": {"precio": {"estado": "valido", "valor": 1.0}, "historico": {"sesiones": 260}},
            "fundamentales": {"ejercicios_disponibles": 5}, "valoracion": {}, "decision": borde}
    estabilidad = next(f for f in confianza.evaluar(base, AHORA)["factores"] if f["id"] == "estabilidad")
    assert estabilidad["estado"] == "debil"


def test_una_condicion_de_precio_pendiente_no_dice_falta_cero():
    """Revisión 8: con dos decimales, en una acción de más de 200 un céntimo es
    menos de 0,005 %: «precio ≥ 510,00 (ahora 509,99; falta 0,00 %)». Y la
    confianza lo repetía: «(a 0 puntos)» con una puntuación a 0,0004."""
    from app.analysis.decision import decide

    d = decide({"symbol": "X", "score": 0.6}, {"last": 509.99, "sma200": 500.0, "above_sma200": True, "daily_vol_pct": 1.2})
    comprar = next(g for g in d["cambiaria"] if g["hacia"] == "comprar")
    c = next(c for c in comprar["condiciones"] if c["regla"] == "tendencia_a_favor")
    assert c["umbral"] == 510.0 and 0 < c["distancia"] < 0.005

    borde = decide({"symbol": "X", "score": 0.3496}, {"last": 110.0, "sma200": 100.0, "above_sma200": True, "daily_vol_pct": 1.2})
    base = {"faltan": [], "mercado": {"precio": {"estado": "valido", "valor": 1.0}, "historico": {"sesiones": 260}},
            "fundamentales": {"ejercicios_disponibles": 5}, "valoracion": {}, "decision": borde}
    estabilidad = next(f for f in confianza.evaluar(base, AHORA)["factores"] if f["id"] == "estabilidad")
    assert "(a 0,0004 puntos)" in estabilidad["detalle"] and "(a 0 puntos)" not in estabilidad["detalle"]


def test_que_cambio_escribe_la_puntuacion_frente_a_todos_sus_umbrales():
    """Revisión 9: «Qué cambió» escribía cada regla frente a su umbral. De 0,40 a
    -0,3504: «≤ -0,35: … cumple (-0,3504 frente a -0,35)» y, justo después,
    «≥ +0,35: … no cumple (-0,35 frente a +0,35)»."""
    from app.analysis.decision import decide

    precio = {"last": 110.0, "sma200": 100.0, "above_sma200": True, "daily_vol_pct": 1.2}
    antes = decide({"symbol": "X", "score": 0.40}, precio)
    ahora = decide({"symbol": "X", "score": -0.3504}, precio)
    explicacion = " ".join(cambios.comparar_decisiones(antes, ahora)["explicacion"])
    assert "(-0,3504 frente a -0,35)" in explicacion and "(-0,3504 frente a +0,35)" in explicacion
    assert "(-0,35 frente a +0,35)" not in explicacion


def test_la_distancia_al_stop_de_una_posicion_no_se_sirve_como_cero():
    """Revisión 9: con el stop en 100 y el precio en 100,04 (o 99,96, ya
    perforado) la tarjeta decía «Stop 100,00 0,0 %»."""
    from app.analysis.decision import decide

    pos = {"cost_basis": 110.0, "quantity": 10, "stop": 100.0}
    for last in (100.04, 99.96):
        d = decide({"symbol": "X", "score": 0.6},
                   {"last": last, "sma200": 90.0, "above_sma200": True, "daily_vol_pct": 1.2}, pos)
        assert d["levels"]["stop_pct"] != 0 and abs(d["levels"]["stop_pct"]) < 0.05
    lejos = decide({"symbol": "X", "score": 0.6}, {"last": 120.0, "sma200": 90.0, "above_sma200": True, "daily_vol_pct": 1.2}, pos)
    assert lejos["levels"]["stop_pct"] == -16.7



def test_el_historial_sirve_los_umbrales_de_cada_decision(session_factory, servicio):
    """Revisión 9: el historial escribía todas las filas frente a ±0,35; una
    «mantener» (solo cuenta el de vender) con 0,3496 decía «+0,3496» y su replay
    «+0,35». Cada fila lleva los de su propia traza."""
    from app import snapshots as sn

    with session_factory() as s:
        analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)
        snap = s.query(DecisionSnapshot).one()
        assert sorted(sn.umbrales_de_puntuacion(snap)) == [-0.35, 0.35]


def test_con_posicion_el_historial_sirve_solo_el_umbral_de_vender(session_factory, servicio):
    """Revisión 10: el caso que motiva los umbrales por fila no tenía test. Con
    posición, la traza solo tiene el umbral de vender, y la fila del historial
    se escribe con él, como sus razones."""
    from app import snapshots as sn

    with session_factory() as s:
        inst = Instrument(symbol="AAPL", name="Apple", sector="Tech", currency="USD")
        s.add(inst)
        s.flush()
        # Anotada el día de su compra (con el reloj real, después de AHORA).
        s.add(Position(instrument_id=inst.id, quantity=10, cost_basis=100.0, opened_at=AHORA - timedelta(days=60),
                       registrado_en=AHORA - timedelta(days=60)))
        s.commit()
        analizar_y_congelar("AAPL", servicio, s, ahora=AHORA, con_pares=False)
        snap = s.query(DecisionSnapshot).one()
        assert sn.umbrales_de_puntuacion(snap) == [-0.35]


def test_sin_datos_a_vigilar_dice_que_faltaba_y_que_decide_ahora(session_factory):
    """Revisión 12, visual: «Sin datos → Vigilar» salía sin un solo motivo, como
    si el análisis anterior no tuviera nada, cuando traía precio, P/E y márgenes
    y lo único que faltaba era la puntuación. La traza de entonces era una sola
    regla y el cruce por reglas no tenía nada que comparar."""
    sv = ServicioFalso(AHORA).empresa("AAPL", precio=92.0, score=None, periodos=financieros_base())
    with session_factory() as s:
        primero = analizar_y_congelar("AAPL", sv, s, ahora=AHORA, con_pares=False)
        assert primero["analisis"]["decision"]["action"] == "sin_datos"
        sv.senal("AAPL", 0.6)
        segundo = analizar_y_congelar("AAPL", sv, s, ahora=AHORA + timedelta(hours=2), con_pares=False)
    d = segundo["cambios"]["decision"]
    assert (d["antes"], d["cambio"]) == ("sin_datos", True)
    assert d["explicacion"][0] == (
        "Antes no había una puntuación válida («Precio y puntuación válidos»: no cumple) y el motor "
        "no podía decidir. Ahora la acción sale de sus reglas:"
    )
    # Y las reglas que deciden ahora, que antes no se evaluaron.
    assert any(e.startswith("«Puntuación ≥ +0,35»: no se evaluaba → cumple (+0,60 frente a +0,35)")
               for e in d["explicacion"][1:])


def test_perder_la_puntuacion_dice_que_ahora_falta():
    """Al revés también: «Vigilar → Sin datos» callaba que faltaba la puntuación."""
    from app.analysis.decision import decide

    precio = {"last": 92.0, "sma200": 94.78, "above_sma200": False, "daily_vol_pct": 1.2}
    antes = decide({"symbol": "X", "score": 0.6}, precio)
    ahora = decide({"symbol": "X", "score": None}, precio)
    assert cambios.comparar_decisiones(antes, ahora)["explicacion"] == [
        "Ahora no hay una puntuación válida («Precio y puntuación válidos»: no cumple) y el motor no puede decidir."
    ]
