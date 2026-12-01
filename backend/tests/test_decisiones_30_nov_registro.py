"""La decisión 20 de Victor del 30 nov: lo que la app sabía, y cuándo.

- **Cuándo se anotó cada lote** (`positions.registrado_en`, migración 0012).
  `opened_at` es la fecha de compra que escribe el usuario: un lote anotado hoy
  con fecha de hace un mes entraba en las reconstrucciones de ayer, cuando la
  app aún no sabía nada de él. Los lotes de antes de la columna (NULL) entran
  como hasta ahora, por su fecha de compra, y la reconstrucción lo dice.
- **El rastro de los puntos de tesis quitados** (`thesis_triggers.borrado_en`,
  migración 0013). Quitar un punto borraba la fila, y el punto desaparecía
  también de las reconstrucciones de cuando existía.
- Las dos migraciones, aditivas, sobre una base con datos: suben sin tocar una
  fila y solo se deshacen si no hay nada que perder.

Cada test falla sin su cambio. Todas las bases son de memoria o temporales.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, text

from app import analisis_empresa, contexto_cartera
from app import expectativas as seguimiento
from app.cache.cache import CacheStore
from app.db.migraciones import _config, migrar, version_actual, version_objetivo
from app.db.models import CatalystEvent, Instrument, Position, Thesis, ThesisTrigger
from app.main import app
from tests.fakes_empresa import AHORA, ServicioFalso
from tests.test_cartera_revision9 import Servicio, _cliente

UTC = timezone.utc


def _alembic(engine, accion: str, version: str) -> None:
    from alembic import command

    cfg = _config()
    with engine.begin() as c:
        cfg.attributes["connection"] = c
        getattr(command, accion)(cfg, version)


def _columnas(engine, tabla: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(tabla)}


def _filas(engine, tabla: str) -> list[dict]:
    with engine.connect() as c:
        return [dict(f) for f in c.execute(text(f"SELECT * FROM {tabla} ORDER BY id")).mappings()]


# ---------------------------------------------------------------------------
# Lotes: cuándo se anotaron
# ---------------------------------------------------------------------------


def _instrumento(s, symbol="KO") -> Instrument:
    inst = Instrument(symbol=symbol, name=symbol, sector="Consumer Staples", currency="USD")
    s.add(inst)
    s.flush()
    return inst


def test_un_lote_anotado_hoy_con_fecha_atrasada_no_estaba_en_la_reconstruccion_de_ayer(session_factory):
    hoy = datetime.now(UTC)
    ayer = hoy - timedelta(days=1)
    c = _cliente(session_factory, Servicio(CacheStore(session_factory)))
    try:
        r = c.post("/api/portfolio/positions", json={
            "symbol": "KO", "quantity": 10, "cost_basis": 50.0, "stop": 45.0,
            "opened_at": (hoy - timedelta(days=30)).date().isoformat()})
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 200, r.text
    with session_factory() as s:
        lote = s.get(Position, r.json()["id"])
        # La anotación la fecha el código, no el usuario: es la de hoy, no la de compra.
        assert lote.registrado_en is not None
        assert abs((contexto_cartera.pit.marca(lote.registrado_en)[0] - hoy).total_seconds()) < 60
        assert contexto_cartera.pit.marca(lote.opened_at)[0] < ayer

        assert "KO" not in contexto_cartera.posiciones_para_decidir(s, ayer)
        assert "KO" in contexto_cartera.posiciones_para_decidir(s)
        ctx = contexto_cartera.construir(s, Servicio(CacheStore(session_factory)), ahora=ayer)
        assert "KO" not in [p["symbol"] for p in ctx["posiciones"]], ctx["posiciones"]


def test_el_analisis_de_una_fecha_pasada_solo_ve_los_lotes_ya_anotados(session_factory):
    servicio = ServicioFalso(AHORA).empresa("KO", precio=60.0, score=0.6)
    with session_factory() as s:
        inst = _instrumento(s)
        lote = Position(instrument_id=inst.id, quantity=10, cost_basis=50.0, stop=45.0,
                        opened_at=AHORA - timedelta(days=30))  # anotado hoy, por defecto
        s.add(lote)
        s.commit()
        antes = analisis_empresa.analizar("KO", servicio, s, ahora=AHORA, con_pares=False)
        lote.registrado_en = AHORA - timedelta(days=30)
        s.commit()
        a_tiempo = analisis_empresa.analizar("KO", servicio, s, ahora=AHORA, con_pares=False)
    assert antes["posicion"] is None
    assert antes["decision"].get("owned") is not True
    assert a_tiempo["posicion"]["quantity"] == 10
    assert "lotes_sin_registro" not in a_tiempo["posicion"]


def test_un_lote_sin_fecha_de_registro_entra_como_antes_y_la_reconstruccion_lo_dice(session_factory):
    hoy = datetime.now(UTC)
    entonces = hoy - timedelta(days=10)
    with session_factory() as s:
        viejo = _instrumento(s, "KO")
        nuevo = _instrumento(s, "PEP")
        # Uno de antes de la columna y otro anotado el día de su compra. El ORM
        # pone la fecha siempre (también con `registrado_en=None`): la fila vieja
        # se deja como la deja la migración, con NULL.
        lote_viejo = Position(instrument_id=viejo.id, quantity=10, cost_basis=50.0, stop=45.0,
                              opened_at=hoy - timedelta(days=60))
        s.add(lote_viejo)
        s.add(Position(instrument_id=nuevo.id, quantity=5, cost_basis=150.0, stop=140.0,
                       opened_at=hoy - timedelta(days=60), registrado_en=hoy - timedelta(days=60)))
        s.commit()
        s.execute(text("UPDATE positions SET registrado_en = NULL WHERE id = :i"), {"i": lote_viejo.id})
        s.commit()
        s.expire_all()
        assert s.query(Position).filter(Position.registrado_en.is_(None)).count() == 1

        pasado = contexto_cartera.posiciones_para_decidir(s, entonces)
        de_hoy = contexto_cartera.posiciones_para_decidir(s)
        ctx = contexto_cartera.construir(s, Servicio(CacheStore(session_factory)), ahora=entonces)

    # Entra, como hasta ahora, por su fecha de compra…
    assert pasado["KO"]["quantity"] == 10
    # …y se dice que no se pudo comprobar cuándo se anotó.
    assert pasado["KO"]["lotes_sin_registro"] == 1
    assert "antes de que la app guardara cuándo se anota" in pasado["KO"]["aviso_registro"]
    ko = next(p for p in ctx["posiciones"] if p["symbol"] == "KO")
    assert ko["lotes_sin_registro"] == 1
    # El anotado a tiempo no lleva aviso, y en vivo no hace falta decir nada.
    assert "lotes_sin_registro" not in pasado["PEP"]
    assert "lotes_sin_registro" not in de_hoy["KO"]


# ---------------------------------------------------------------------------
# Puntos de tesis quitados: dejan rastro
# ---------------------------------------------------------------------------


def _tesis_con_punto(session_factory, dias: int = 10) -> tuple[int, int, int]:
    creado = datetime.now(UTC) - timedelta(days=dias)
    with session_factory() as s:
        inst = _instrumento(s, "KO")
        t = Thesis(instrument_id=inst.id, title="Demanda", body_md="La demanda aguanta.",
                   created_at=creado, updated_at=creado)
        s.add(t)
        s.flush()
        d = ThesisTrigger(thesis_id=t.id, kind="noticia", descripcion="Si cae la demanda",
                          config={"palabras": ["demanda"]}, created_at=creado)
        s.add(d)
        s.commit()
        return inst.id, t.id, d.id


def test_un_punto_quitado_sigue_en_las_reconstrucciones_de_cuando_existia(session_factory):
    inst_id, tesis_id, punto = _tesis_con_punto(session_factory)
    entonces = datetime.now(UTC) - timedelta(days=5)
    c = _cliente(session_factory, Servicio(CacheStore(session_factory)))
    try:
        assert c.delete(f"/api/theses/triggers/{punto}").status_code == 200
        vigilancia = c.get("/api/theses/vigilancia").json()
        # Quitado es quitado: ni se quita dos veces ni se le confirma la unidad.
        assert c.delete(f"/api/theses/triggers/{punto}").status_code == 404
        assert c.patch(f"/api/theses/triggers/{punto}/unidad", json={"lectura": "guardado"}).status_code == 404
    finally:
        app.dependency_overrides.clear()

    # Hoy ya no se vigila.
    fila = next(t for t in vigilancia["tesis"] if t["thesis_id"] == tesis_id)
    assert fila["estado"] == "sin_puntos" and fila["vigilancia"]["total"] == 0

    hoy = datetime.now(UTC)  # después de quitarlo
    with session_factory() as s:
        inst = s.get(Instrument, inst_id)
        # El análisis de cuando existía lo ve; el de hoy, no.
        pasado = analisis_empresa.seccion_tesis(s, inst, {}, [], entonces)
        de_hoy = analisis_empresa.seccion_tesis(s, inst, {}, [], hoy)
        assert [d["id"] for d in pasado["disparadores"]] == [punto]
        assert de_hoy["disparadores"] == []
        # El seguimiento de expectativas de entonces, también.
        evento = CatalystEvent(symbol="KO", tipo="earnings", periodo="2026-Q3", creado_en=hoy - timedelta(days=20))
        s.add(evento)
        s.commit()
        impacto_entonces = seguimiento.evaluar(s, evento, entonces)["impacto_en_tesis"]
        impacto_hoy = seguimiento.evaluar(s, evento)["impacto_en_tesis"]
        assert [x["disparador_id"] for x in impacto_entonces] == [punto]
        assert impacto_hoy == []
        # El rastro: la fila sigue, con la fecha de la baja.
        quitado = s.get(ThesisTrigger, punto)
        assert quitado is not None and quitado.borrado_en is not None


def test_la_tesis_que_hereda_el_id_de_una_borrada_no_hereda_sus_puntos(session_factory):
    """Encontrado al aplicar la decisión: SQLite reutiliza el id de la última
    fila borrada, y la tesis siguiente heredaba en la vigilancia los puntos de la
    borrada, que se quedaban huérfanos y vigentes."""
    c = _cliente(session_factory, Servicio(CacheStore(session_factory)))
    try:
        primera = c.post("/api/theses", json={"symbol": "KO", "title": "Una", "body_md": "Por qué."}).json()["id"]
        r = c.post(f"/api/theses/{primera}/triggers", json={
            "kind": "noticia", "descripcion": "Si cae la demanda", "config": {"palabras": ["demanda"]}})
        assert r.status_code == 200, r.text
        assert c.delete(f"/api/theses/{primera}").status_code == 200
        segunda = c.post("/api/theses", json={"symbol": "KO", "title": "Otra", "body_md": "Otra razón."}).json()["id"]
        vigilancia = c.get("/api/theses/vigilancia").json()
    finally:
        app.dependency_overrides.clear()
    assert segunda == primera  # el caso: el id se reutiliza
    fila = next(t for t in vigilancia["tesis"] if t["thesis_id"] == segunda)
    assert fila["title"] == "Otra"
    assert fila["estado"] == "sin_puntos" and fila["vigilancia"]["total"] == 0
    # Y el punto de la borrada conserva su rastro.
    with session_factory() as s:
        assert s.get(ThesisTrigger, r.json()["id"]).borrado_en is not None


# ---------------------------------------------------------------------------
# Las migraciones, sobre una base con datos
# ---------------------------------------------------------------------------


@pytest.fixture
def base_en_0011(tmp_path):
    """Una base en la 0011 con lotes, una tesis y sus puntos, como la de Victor antes de esto."""
    engine = create_engine(f"sqlite:///{tmp_path / 'datos.db'}")
    _alembic(engine, "upgrade", "0011")
    with engine.begin() as c:
        c.execute(text("INSERT INTO instruments (id, symbol, name, type, currency) VALUES (1, 'KO', 'Coca-Cola', 'stock', 'USD')"))
        c.execute(text("INSERT INTO positions (id, instrument_id, quantity, cost_basis, opened_at, stop, stop_provisional) "
                       "VALUES (1, 1, 10, 50.5, '2026-09-01 15:00:00.000000', 45.0, 0), "
                       "(2, 1, 5, 52.0, '2026-10-01 15:00:00.000000', NULL, NULL)"))
        c.execute(text("INSERT INTO theses (id, instrument_id, title, body_md, created_at, updated_at) "
                       "VALUES (1, 1, 'Demanda', 'Por qué', '2026-09-01 15:00:00', '2026-09-01 15:00:00')"))
        c.execute(text("INSERT INTO thesis_triggers (id, thesis_id, kind, descripcion, config, activo, created_at) "
                       "VALUES (1, 1, 'noticia', 'Si cae la demanda', '{\"palabras\": [\"demanda\"]}', 1, "
                       "'2026-09-02 15:00:00')"))
    yield engine
    engine.dispose()


def test_0012_y_0013_suben_sobre_una_base_con_datos_sin_tocar_ninguna_fila(base_en_0011):
    engine = base_en_0011
    antes = {t: _filas(engine, t) for t in ("instruments", "positions", "theses", "thesis_triggers")}
    assert "registrado_en" not in _columnas(engine, "positions")

    migrar(engine)

    assert version_actual(engine) == version_objetivo()
    for tabla, filas in antes.items():
        despues = _filas(engine, tabla)
        assert len(despues) == len(filas), f"{tabla}: se perdieron filas"
        for a, d in zip(filas, despues):
            assert {k: d[k] for k in a} == a, f"{tabla}: cambió una fila"
    # Las columnas nuevas, vacías: no se inventa cuándo se anotó nada.
    assert [f["registrado_en"] for f in _filas(engine, "positions")] == [None, None]
    assert [f["borrado_en"] for f in _filas(engine, "thesis_triggers")] == [None]


def test_sin_nada_que_perder_se_deshacen_y_las_filas_siguen(base_en_0011):
    engine = base_en_0011
    antes = {t: _filas(engine, t) for t in ("positions", "thesis_triggers")}
    migrar(engine)
    assert "registrado_en" in _columnas(engine, "positions") and "borrado_en" in _columnas(engine, "thesis_triggers")
    _alembic(engine, "downgrade", "0011")
    assert version_actual(engine) == "0011"
    assert "registrado_en" not in _columnas(engine, "positions")
    assert "borrado_en" not in _columnas(engine, "thesis_triggers")
    assert {t: _filas(engine, t) for t in antes} == antes
    # Y se vuelve a subir sin problema.
    migrar(engine)
    assert version_actual(engine) == version_objetivo()


def test_con_un_punto_quitado_la_0013_no_se_deshace_ni_toca_nada(base_en_0011):
    engine = base_en_0011
    migrar(engine)
    with engine.begin() as c:
        c.execute(text("UPDATE thesis_triggers SET borrado_en = '2026-11-30 10:00:00' WHERE id = 1"))
    antes = _filas(engine, "thesis_triggers")
    with pytest.raises(RuntimeError, match="No se deshace"):
        _alembic(engine, "downgrade", "0012")
    assert version_actual(engine) == version_objetivo()
    assert _filas(engine, "thesis_triggers") == antes


def test_con_un_lote_registrado_la_0012_no_se_deshace_ni_toca_nada(base_en_0011):
    engine = base_en_0011
    migrar(engine)
    _alembic(engine, "downgrade", "0012")  # la 0013 sí: ningún punto quitado
    with engine.begin() as c:
        c.execute(text("UPDATE positions SET registrado_en = '2026-11-30 10:00:00' WHERE id = 2"))
    antes = _filas(engine, "positions")
    with pytest.raises(RuntimeError, match="No se deshace"):
        _alembic(engine, "downgrade", "0011")
    assert version_actual(engine) == "0012"
    assert _filas(engine, "positions") == antes
