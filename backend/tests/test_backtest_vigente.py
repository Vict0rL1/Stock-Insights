"""Decisión 10 de Victor (30 nov): el backtest de reglas que calibra es el que
mide las reglas de ahora, y puntúa como la lista del día.

Dos fallos que se arreglan aquí:

- **Backtests guardados con la regla vieja.** Los medidos con «precio > media»
  (sin `banda_tendencia_pct`), con la volatilidad del stop anterior a la
  revisión 8 o con el z-score global seguían dando «calibrada». Ahora se juzgan
  al leerlos (`rule_backtest.vigencia`): «sin calibrar» con su motivo, sin
  borrar ninguna fila, hasta volver a ejecutar el backtest.
- **M10.** El backtest puntuaba con un z-score de todo su universo y la lista
  del día dentro de cada sector: el veredicto que se calibraba no era el que
  enseña la app. Ahora los dos llaman a `factors.puntuar_sector`.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from app.analysis import factors, rule_backtest as rb
from app.analysis.decision import BANDA_TENDENCIA_ENTRAR_PCT, _confianza, _escenarios
from app.analysis.rule_backtest import (
    VERSION_METODO,
    VOLATILIDAD_DEL_MOTOR_DESDE,
    estado_de_las_reglas,
    leer_guardado,
    marca_del_metodo,
    rebalance_dates_mensuales,
    run_rule_backtest,
    vigencia,
)
from app.db.models import LlmOutput
from tests.test_today import client  # noqa: F401 — la lista del día con el servicio simulado

PARTICION = {"corte": "2023-01-01", "holdout_mirado": False}
# Lo que un backtest fiable y rentable guarda (sin las operaciones).
CALIBRADA = {
    "n_operaciones": 120, "fiable": True, "esperanza_pct": 1.4, "ventaja_pct": 0.6,
    "distribucion": {"n": 120, "escenarios": {"bajista": -8.0, "base": 1.0, "alcista": 12.0}},
}
REFUTADA = {"n_operaciones": 90, "fiable": True, "esperanza_pct": -1.1, "ventaja_pct": -2.0}
# Guardado entre el 6 nov y hoy: con la banda, sin versión (z-score global).
CON_BANDA_SIN_VERSION = {"filtro_tendencia": True, "banda_tendencia_pct": 2.0, "umbral": 0.35}
# Guardado antes de la revisión 4: «precio > media», sin banda ni versión.
SIN_BANDA = {"filtro_tendencia": True, "umbral": 0.35}

ANTES_DEL_CAMBIO_DE_VOLATILIDAD = datetime(2026, 10, 28, 9, 0, tzinfo=timezone.utc)
DESPUES_DEL_CAMBIO_DE_VOLATILIDAD = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)


def _guardar(s, creado_en: datetime | None = None, **contenido) -> None:
    fila = LlmOutput(kind="rule_backtest", model="reglas/acciones/6a",
                     content_md=json.dumps({"particion": PARTICION, **contenido}))
    if creado_en is not None:
        fila.created_at = creado_en
    s.add(fila)
    s.commit()


# --- Los guardados con la regla o la volatilidad viejas ----------------------


def test_un_backtest_guardado_con_el_metodo_anterior_ya_no_calibra(session_factory):
    """Fiable, rentable y con la banda: daba «calibrada» aunque puntuaba con el
    z-score global (M10) y quizá con la volatilidad vieja."""
    from app.routers.signals import _stored_rule_backtest

    with session_factory() as s:
        _guardar(s, DESPUES_DEL_CAMBIO_DE_VOLATILIDAD, **CALIBRADA, **CON_BANDA_SIN_VERSION)
        reglas = _stored_rule_backtest(s)

    assert _confianza(reglas) == "sin_calibrar"
    assert reglas["vigente"] is False
    # Sin sus cifras: ni «fiable» ni escenarios de unas reglas que ya no son estas.
    assert "fiable" not in reglas and "distribucion" not in reglas
    assert _escenarios(reglas) is None
    # Lo que dijo entonces viaja aparte, para poder contarlo.
    assert reglas["medido"]["confianza"] == "calibrada"
    assert any("dentro de su sector" in d for d in reglas["diferencias"])


def test_los_de_antes_de_la_revision_4_entraban_con_precio_sobre_media(session_factory):
    from app.routers.signals import _stored_rule_backtest

    with session_factory() as s:
        _guardar(s, ANTES_DEL_CAMBIO_DE_VOLATILIDAD, **CALIBRADA, **SIN_BANDA)
        reglas = _stored_rule_backtest(s)

    assert _confianza(reglas) == "sin_calibrar"
    texto = " ".join(reglas["diferencias"])
    assert "precio por encima de la media de 200 sesiones" in texto and "sin la banda" in texto
    # Guardado antes del 6 nov: la volatilidad del stop era seguro la anterior.
    assert "su propia volatilidad" in texto


def test_la_volatilidad_vieja_solo_se_sabe_por_la_fecha_y_solo_hacia_atras():
    """Lo guardado no dice con qué volatilidad se midió el stop. Antes del 6 nov
    no pudo ser la del motor; después, una copia sin actualizar pudo usar la
    vieja: se dice que no se anotó, no que fuera la buena."""
    antes = vigencia({**CALIBRADA, **CON_BANDA_SIN_VERSION}, ANTES_DEL_CAMBIO_DE_VOLATILIDAD)
    despues = vigencia({**CALIBRADA, **CON_BANDA_SIN_VERSION}, DESPUES_DEL_CAMBIO_DE_VOLATILIDAD)
    sin_fecha = vigencia({**CALIBRADA, **CON_BANDA_SIN_VERSION}, None)
    assert any("su propia volatilidad" in d for d in antes["diferencias"])
    assert any("no anotó con qué volatilidad" in d for d in despues["diferencias"])
    assert any("no anotó con qué volatilidad" in d for d in sin_fecha["diferencias"])
    assert not antes["vigente"] and not despues["vigente"] and not sin_fecha["vigente"]
    # El instante del cambio es el del commit de la revisión 8 (79a2f2d).
    assert VOLATILIDAD_DEL_MOTOR_DESDE == datetime(2026, 11, 6, 20, 30, 47, tzinfo=timezone.utc)


def test_uno_medido_con_el_metodo_de_ahora_sigue_calibrando(session_factory):
    from app.routers.signals import _stored_rule_backtest

    with session_factory() as s:
        _guardar(s, **CALIBRADA, **marca_del_metodo())
        reglas = _stored_rule_backtest(s)
    assert reglas["vigente"] is True and reglas["guardado_en"]
    assert _confianza(reglas) == "calibrada"
    assert _escenarios(reglas) is not None


def test_otra_version_otra_banda_u_otro_umbral_tampoco_calibran():
    """Si cambia lo que el backtest simula, se sube la versión; la banda y el
    umbral, además, se comprueban solos."""
    assert vigencia({**CALIBRADA, **marca_del_metodo()})["vigente"] is True
    otra_version = vigencia({**CALIBRADA, **marca_del_metodo(), "version_metodo": VERSION_METODO - 1})
    otra_banda = vigencia({**CALIBRADA, **marca_del_metodo(), "banda_tendencia_pct": BANDA_TENDENCIA_ENTRAR_PCT + 1})
    otro_umbral = vigencia({**CALIBRADA, **marca_del_metodo(), "umbral": 0.5})
    sin_filtro = vigencia({**CALIBRADA, **marca_del_metodo(exigir_tendencia=False)})
    for v in (otra_version, otra_banda, otro_umbral, sin_filtro):
        assert v["vigente"] is False and v["diferencias"]
    assert "versión" in otra_version["diferencias"][0]
    assert "3 %" in otra_banda["diferencias"][0]
    assert "+0,5" in otro_umbral["diferencias"][0]


def test_subir_la_version_invalida_lo_medido_con_la_anterior(monkeypatch):
    guardado = {**CALIBRADA, **marca_del_metodo()}
    monkeypatch.setattr(rb, "VERSION_METODO", VERSION_METODO + 1)
    assert vigencia(guardado)["vigente"] is False


def test_mover_un_numero_del_stop_invalida_lo_medido_con_el_anterior(monkeypatch):
    """Los topes, las desviaciones y el objetivo son umbrales del motor: si se
    mueven, lo medido con los de antes deja de calibrar solo, sin acordarse de
    subir la versión."""
    guardado = {**CALIBRADA, **marca_del_metodo()}
    assert vigencia(guardado)["vigente"] is True
    monkeypatch.setattr(rb, "TOPES_STOP", {**rb.TOPES_STOP, "accion": (9.0, 25.0)})
    v = vigencia(guardado)
    assert v["vigente"] is False
    assert v["diferencias"] == ["medía el stop con otros números: los topes del stop"]
    # Los de otra clase no tocan a esta.
    monkeypatch.setattr(rb, "TOPES_STOP", {**rb.TOPES_STOP, "accion": (8.0, 25.0), "cripto": (20.0, 60.0)})
    assert vigencia(guardado)["vigente"] is True
    # Sin los números del stop, no se sabe: no calibra.
    sin_stop = {k: v for k, v in guardado.items() if k != "stop"}
    assert vigencia(sin_stop)["vigente"] is False


def test_no_se_borra_ni_se_reescribe_ninguna_fila(session_factory):
    """No destructivo: se juzga al leer."""
    from app.routers.signals import _stored_rule_backtest

    with session_factory() as s:
        _guardar(s, ANTES_DEL_CAMBIO_DE_VOLATILIDAD, **CALIBRADA, **SIN_BANDA)
        antes = [(f.id, f.content_md) for f in s.query(LlmOutput).all()]
        _stored_rule_backtest(s)
        s.commit()
        assert [(f.id, f.content_md) for f in s.query(LlmOutput).all()] == antes


def test_uno_vigente_aunque_corto_manda_sobre_uno_viejo_fiable(session_factory):
    """El viejo no cuenta ni como fiable: el vigente corto deja «sin calibrar»
    por la muestra, que es el motivo de ahora."""
    from app.routers.signals import _stored_rule_backtest

    with session_factory() as s:
        _guardar(s, ANTES_DEL_CAMBIO_DE_VOLATILIDAD, **REFUTADA, **SIN_BANDA)
        _guardar(s, n_operaciones=8, fiable=False, esperanza_pct=3.0, ventaja_pct=2.0, **marca_del_metodo())
        reglas = _stored_rule_backtest(s)
    assert reglas["n_operaciones"] == 8 and reglas["vigente"] is True
    assert "muy pocas operaciones" in estado_de_las_reglas(reglas)["frase"]


def test_una_refutacion_vieja_se_cuenta_pero_no_refuta_las_reglas_de_ahora(session_factory):
    from app.routers.signals import _stored_rule_backtest

    with session_factory() as s:
        _guardar(s, ANTES_DEL_CAMBIO_DE_VOLATILIDAD, **REFUTADA, **SIN_BANDA)
        reglas = _stored_rule_backtest(s)
    estado = estado_de_las_reglas(reglas)
    assert estado["confianza"] == "sin_calibrar" and estado["vigente"] is False
    assert "con la regla anterior" in estado["frase"] and "«refutada»" in estado["frase"]
    assert "scripts/run_rule_backtest.py" in estado["frase"]
    assert "28 oct 2026" in estado["frase"]


def test_un_resultado_nuevo_se_lee_vigente():
    """Lo que guarda el backtest de ahora es lo que la lectura acepta: sin la
    versión en el resultado, ninguno volvería a calibrar nunca."""
    fechas = rebalance_dates_mensuales(date(2021, 3, 1), date(2021, 8, 1))
    resultado = run_rule_backtest(_universo_por_sectores(), fechas)
    assert resultado["version_metodo"] == VERSION_METODO
    assert resultado["puntuacion"]["metodo"] == "por_sector"
    assert leer_guardado({**resultado, "particion": PARTICION})["vigente"] is True


# --- Dónde se dice -------------------------------------------------------------


def test_el_estado_de_las_reglas_dice_por_que_y_como_volver_a_ejecutarlo(session_factory):
    from fastapi.testclient import TestClient

    from app.db.engine import get_session
    from app.main import app

    def sesion():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    with session_factory() as s:
        _guardar(s, ANTES_DEL_CAMBIO_DE_VOLATILIDAD, **CALIBRADA, **SIN_BANDA)
    app.dependency_overrides[get_session] = sesion
    try:
        with TestClient(app) as c:
            acciones = c.get("/api/signals/rule-backtest/estado").json()
            cripto = c.get("/api/signals/rule-backtest/estado?clase=cripto").json()
    finally:
        app.dependency_overrides.clear()
    assert acciones["confianza"] == "sin_calibrar" and acciones["vigente"] is False
    assert acciones["diferencias"] and acciones["medido"]["confianza"] == "calibrada"
    assert acciones["como_ejecutar"].endswith("scripts/run_rule_backtest.py")
    assert acciones["guardado_en"].endswith("+00:00")
    # Sin ninguno de cripto, «ninguno» no es lo mismo que «viejo».
    assert cripto["vigente"] is None and cripto["como_ejecutar"].endswith("--cripto")


def test_la_lista_del_dia_lo_dice_tambien_servida_de_la_cache(client, session_factory):
    """La lista se cachea 6 h con el backtest de cuando se puntuó: uno medido con
    la regla anterior seguía dando «calibrada» en cada fila hasta volver a
    puntuar el mercado. La confianza, el pie y `validacion_reglas` se leen en
    cada visita."""
    from tests.test_today import _completar

    c, _ = client
    with session_factory() as s:
        _guardar(s, **CALIBRADA, **marca_del_metodo())
    data = _completar(c)
    decididas = [x for x in data["signals"] if x["decision"]["confidence"] != "ninguna"]
    assert decididas and all(x["decision"]["confidence"] == "calibrada" for x in decididas)

    # El vigente desaparece (p. ej. otra base) y queda uno con la regla anterior:
    # la misma lista, servida de la caché, lo dice sin volver a puntuar.
    with session_factory() as s:
        s.query(LlmOutput).delete()
        s.commit()
        _guardar(s, ANTES_DEL_CAMBIO_DE_VOLATILIDAD, **CALIBRADA, **SIN_BANDA)
    servida = c.get("/api/signals/today?market=us_sp500&budget=600").json()
    assert servida["cached"] is True
    decididas = [x for x in servida["signals"] if x["decision"]["confidence"] != "ninguna"]
    assert decididas and all(x["decision"]["confidence"] == "sin_calibrar" for x in decididas)
    assert all(x["decision"].get("escenarios") is None for x in decididas)
    assert data["validacion_reglas"]["confianza"] == "calibrada"
    assert servida["validacion_reglas"]["vigente"] is False
    assert "con la regla anterior" in servida["disclaimer"]
    assert "scripts/run_rule_backtest.py" in servida["disclaimer"]


def test_la_confianza_de_la_ficha_dice_por_que_no_calibra():
    from app.analysis import confianza
    from tests.fixtures import extremos as ex

    analisis = {"decision": {"confidence": "sin_calibrar"}}
    viejo = leer_guardado({**CALIBRADA, **SIN_BANDA, "particion": PARTICION}, ANTES_DEL_CAMBIO_DE_VOLATILIDAD)
    factor = lambda r: next(  # noqa: E731
        f for f in confianza.evaluar(analisis, ex.AHORA, r)["factores"] if f["id"] == "validacion_reglas")
    assert "regla anterior" in factor(viejo)["detalle"]
    assert "run_rule_backtest.py" in factor(viejo)["detalle"]
    # Sin backtest, lo de siempre (el golden `confianza` no cambia).
    assert factor(None)["detalle"] == "reglas razonables pero no validadas"


def test_la_confianza_no_calibra_con_un_backtest_marcado_de_otro_metodo():
    """Defensa en profundidad: aunque alguien le pase las cifras."""
    assert _confianza({**CALIBRADA, "vigente": False}) == "sin_calibrar"
    assert _escenarios({**CALIBRADA, "vigente": False}) is None


# --- M10: el backtest puntúa por sector, como la lista del día ------------------


def _empresa(eps, roe, margen, cobertura, sector, publicado="2020-02-20", fin="2019-12-31"):
    """Misma serie de precios para todas (momentum y valor contable iguales):
    solo cambian beneficio por acción, ROE, margen y cobertura de intereses."""
    return {
        "periods": [{
            "end_date": fin, "eps_diluted": eps, "equity": 1000.0, "revenue": 1000.0,
            "net_income": roe * 1000.0, "operating_income": margen * 1000.0,
            "interest_expense": margen * 1000.0 / cobertura, "shares_outstanding": 100,
        }],
        "filings": [{"type": "10-K", "filed_at": publicado}],
        "bars": [{"ts": (date(2020, 1, 1) + timedelta(days=t)).isoformat(), "close": 50 + 0.35 * t}
                 for t in range(700)],
        "sector": sector,
    }


def _universo_por_sectores() -> dict[str, dict]:
    """Dos sectores de tres. Los bancos son mejores que las tecnológicas en
    todo, y en cada sector una destaca. Contra todo el universo, ninguna
    tecnológica puntúa favorable; dentro de su sector, TEC1 sí."""
    return {
        "BAN1": _empresa(12.0, 0.30, 0.50, 40.0, "Bancos"),
        "BAN2": _empresa(10.0, 0.25, 0.45, 30.0, "Bancos"),
        "BAN3": _empresa(10.0, 0.25, 0.45, 30.0, "Bancos"),
        "TEC1": _empresa(3.0, 0.10, 0.20, 10.0, "Tecnología"),
        "TEC2": _empresa(2.0, 0.05, 0.15, 5.0, "Tecnología"),
        "TEC3": _empresa(2.0, 0.05, 0.15, 5.0, "Tecnología"),
    }


FECHAS = rebalance_dates_mensuales(date(2021, 3, 1), date(2021, 8, 1))


def test_el_backtest_puntua_dentro_de_cada_sector():
    """Con el z-score global, TEC1 —la mejor de su sector— nunca se compraba, y
    la lista del día sí la propone: se calibraba otro sistema."""
    por_sector = run_rule_backtest(_universo_por_sectores(), FECHAS)
    compradas = {o["symbol"] for o in por_sector["operaciones"]}
    assert {"BAN1", "TEC1"} <= compradas
    assert not compradas & {"BAN2", "BAN3", "TEC2", "TEC3"}
    assert {o["sector"] for o in por_sector["operaciones"] if o["symbol"] == "TEC1"} == {"Tecnología"}

    # Las mismas seis en un solo sector es la puntuación de antes: TEC1 no entra.
    global_ = {s: {**d, "sector": "Todo"} for s, d in _universo_por_sectores().items()}
    assert "TEC1" not in {o["symbol"] for o in run_rule_backtest(global_, FECHAS)["operaciones"]}


def test_la_lista_y_el_backtest_llaman_a_la_misma_funcion():
    """La misma, no una copia: una copia acabaría separándose."""
    from app.routers import signals

    assert rb.puntuar_sector is factors.puntuar_sector
    assert signals.puntuar_sector is factors.puntuar_sector


def test_la_puntuacion_de_cada_fecha_es_la_de_su_sector_en_esa_fecha():
    """La puntuación que entra es exactamente la de `puntuar_sector` sobre las
    empresas del sector con datos en esa fecha."""
    universo = _universo_por_sectores()
    for data in universo.values():
        data["_serie"] = rb._serie(data["bars"])
    puntuadas, fuera = rb._snapshot(universo, FECHAS[0])
    tec = {s: puntuadas[s]["raw"] for s in ("TEC1", "TEC2", "TEC3")}
    esperado = factors.puntuar_sector(tec)["compuestos"]
    assert {s: puntuadas[s]["score"] for s in tec} == {s: esperado[s]["score"] for s in tec}
    assert fuera == {"sin_sector": 0, "sector_pequeno": 0}


def test_un_sector_con_menos_de_tres_en_una_fecha_queda_fuera_esa_fecha():
    """Punto en el tiempo: los pares de cada fecha son los que ya habían
    publicado. Con BAN3 sin 10-K hasta junio, los bancos son dos hasta entonces
    y el sector queda fuera, como en la lista del día."""
    universo = _universo_por_sectores()
    universo["BAN3"] = _empresa(10.0, 0.25, 0.45, 30.0, "Bancos", publicado="2021-06-01", fin="2020-12-31")
    r = run_rule_backtest(universo, FECHAS)
    bancos = [o for o in r["operaciones"] if o["symbol"].startswith("BAN")]
    assert bancos, "desde junio el sector vuelve a puntuarse"
    assert all(o["entrada_fecha"] >= "2021-06-01" for o in bancos)
    # Marzo, abril y mayo: BAN1 y BAN2 fuera por sector pequeño.
    assert r["descartes"]["sector_pequeno"] == 6


def test_sin_sector_no_se_puntua_y_se_dice():
    universo = _universo_por_sectores()
    universo["SUELTA"] = {**_empresa(12.0, 0.30, 0.50, 40.0, None)}
    r = run_rule_backtest(universo, FECHAS)
    assert "SUELTA" not in {o["symbol"] for o in r["operaciones"]}
    assert r["descartes"]["sin_sector"] == len(FECHAS)
    assert r["puntuacion"]["sin_sector"] == ["SUELTA"]
    assert r["puntuacion"]["sectores"] == {"Bancos": 3, "Tecnología": 3}


def test_si_ningun_sector_llega_a_tres_lo_dice():
    """Con el universo por defecto de Señales (ocho de siete sectores) no sale
    ninguna operación: la nota dice por qué y qué hacer."""
    universo = {s: d for s, d in _universo_por_sectores().items() if s in ("BAN1", "BAN2", "TEC1", "TEC2")}
    r = run_rule_backtest(universo, FECHAS)
    assert r["n_operaciones"] == 0
    assert "Ningún sector llegó a 3" in r["nota"] and "run_rule_backtest.py" in r["nota"]


def test_el_sector_es_el_de_la_lista_de_ese_mercado():
    """Una misma empresa puede tener otro sector en otro mercado."""
    from app.analysis.markets import sectores_de

    assert sectores_de("us_sp500")["AAPL"] == "Information Technology"
    assert sectores_de("us_sp500")["ABNB"] != sectores_de("nasdaq")["ABNB"]


def test_el_boton_de_senales_puntua_con_los_sectores_del_mercado(session_factory, monkeypatch):
    """El endpoint pone a cada empresa el sector de su mercado y guarda el
    resultado con la versión del método: vuelve a calibrar."""
    from fastapi.testclient import TestClient

    from app.db.engine import get_session
    from app.deps import get_service
    from app.main import app
    from app.routers import signals as S

    vistos: list[dict] = []

    def run_falso(universo, fechas, **kw):
        vistos.append({s: d.get("sector") for s, d in universo.items()})
        return {"n_operaciones": 5, "operaciones": [], "fiable": False, "esperanza_pct": 0.4,
                "tasa_acierto": 0.6, "referencia_pct": 0.1, "ventaja_pct": 0.3, "racha_perdedora": 2,
                **marca_del_metodo()}

    class Servicio:
        def get(self, data_type, **kw):
            return {"financials": {"periods": [{"fiscal_year": 2020}]}, "filings": {"filings": []},
                    "price_history": {"bars": [{"ts": "2020-01-02", "close": 1.0}]},
                    "splits": {"splits": []}}[data_type]

    def sesion():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr(S, "run_rule_backtest", run_falso)
    app.dependency_overrides[get_service] = lambda: Servicio()
    app.dependency_overrides[get_session] = sesion
    try:
        with TestClient(app) as c:
            r = c.post("/api/signals/rule-backtest",
                       json={"symbols": ["AAPL", "MSFT", "JPM", "ZZZZ"], "years": 8})
            otro = c.post("/api/signals/rule-backtest",
                          json={"symbols": ["AAPL", "MSFT", "JPM"], "years": 8, "mercado": "marte"})
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 200, r.text
    assert vistos[0] == {"AAPL": "Information Technology", "MSFT": "Information Technology",
                         "JPM": "Financials", "ZZZZ": None}
    assert r.json()["mercado"]["key"] == "us_sp500"
    assert otro.status_code == 404
    with session_factory() as s:
        guardado = json.loads(s.query(LlmOutput).one().content_md)
    assert guardado["version_metodo"] == VERSION_METODO and guardado["mercado"] == "us_sp500"
