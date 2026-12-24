"""Anotar compras y ventas en Mi cartera (revisión del 24 dic, CARTERA-5, 7 y 12)."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.engine import Base
from app.db.models import Instrument, Position
from app.main import app
from tests.fakes_empresa import ServicioFalso
from tests.test_cartera_revision9 import _cliente


@pytest.fixture
def cartera(session_factory):
    servicio = ServicioFalso(datetime.now(timezone.utc)).empresa("KO", precio=93.59, score=None)
    yield _cliente(session_factory, servicio), servicio, session_factory
    app.dependency_overrides.clear()


def _anota(c, **extra):
    r = c.post("/api/portfolio/positions", json={"symbol": "KO", "quantity": 100, "cost_basis": 60.0, **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


# --- El doble clic -----------------------------------------------------------------------


@pytest.mark.parametrize("ya_en_la_lista", [True, False])
def test_dos_clics_a_la_vez_anotan_una_compra(tmp_path, ya_en_la_lista):
    """Con el histórico sin guardar: el segundo clic llegaba mientras el primero lo
    descargaba, no veía ninguna gemela y las dos guardaban 100 KO. Con una empresa
    nueva, una de las dos daba un 500 aunque la compra quedara anotada."""
    motor = create_engine(f"sqlite:///{tmp_path}/dos.db", connect_args={"timeout": 10})
    Base.metadata.create_all(motor)
    fabrica = sessionmaker(bind=motor, autoflush=False, expire_on_commit=False)
    juntas = threading.Barrier(2, timeout=5)

    class Lento(ServicioFalso):
        """Las dos peticiones están descargando a la vez, siempre."""

        def get(self, tipo, **kw):
            if tipo == ("price_history" if ya_en_la_lista else "profile"):
                try:
                    juntas.wait()
                except threading.BrokenBarrierError:
                    pass
            return super().get(tipo, **kw)

    if ya_en_la_lista:
        with fabrica() as s:
            s.add(Instrument(symbol="KO", name="Coca-Cola", currency="USD"))
            s.commit()
    c = _cliente(fabrica, Lento(datetime.now(timezone.utc)).empresa("KO", precio=93.59, score=None))
    codigos = []

    def clic():
        codigos.append(c.post("/api/portfolio/positions", json={"symbol": "KO", "quantity": 100, "cost_basis": 60}).status_code)

    try:
        hilos = [threading.Thread(target=clic) for _ in range(2)]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join()
    finally:
        app.dependency_overrides.clear()
    assert sorted(codigos) == [200, 409]
    with fabrica() as s:
        assert (s.query(Position).count(), s.query(Instrument).count()) == (1, 1)


def test_un_segundo_lote_igual_se_anota_si_se_confirma(cartera):
    c, _, factory = cartera
    _anota(c, opened_at="2026-03-02")
    igual = {"symbol": "KO", "quantity": 100, "cost_basis": 60.0, "opened_at": "2026-03-02"}
    r = c.post("/api/portfolio/positions", json=igual)
    assert r.status_code == 409
    assert r.json() == {"codigo": "posicion_duplicada", "detail": (
        "Ya tienes anotada esta compra de KO: 100 acciones a 60, del 2 mar 2026. "
        "Si es otra compra igual, anótala igualmente.")}
    assert c.post("/api/portfolio/positions", json={**igual, "confirmar_duplicado": True}).status_code == 200
    # Otra de otro día no es la misma.
    assert c.post("/api/portfolio/positions", json={**igual, "opened_at": "2026-03-03"}).status_code == 200


# --- Vender ---------------------------------------------------------------------------------


def test_vender_la_mitad_deja_la_otra_mitad_con_su_stop(cartera):
    c, _, factory = cartera
    pid = _anota(c, stop=50.0, opened_at="2026-03-02")
    with factory() as s:
        registrado = s.get(Position, pid).registrado_en
    r = c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 90.0, "quantity": 40})
    assert r.status_code == 200, r.text
    assert (r.json()["realized_pnl"], r.json()["restante"]) == (1200.0, 60.0)
    p = c.get("/api/portfolio").json()
    assert [(x["quantity"], x["cost_basis"], x["stop"]) for x in p["positions"]] == [(60.0, 60.0, 50.0)]
    assert [(x["quantity"], x["realized_pnl"]) for x in p["closed_positions"]] == [(40.0, 1200.0)]
    assert p["summary"]["realized_pnl"] == 1200.0
    with factory() as s:
        # La venta de hoy no convierte el resto en una compra anotada hoy.
        assert {x.registrado_en for x in s.query(Position)} == {registrado}
        assert len({x.opened_at for x in s.query(Position)}) == 1
    # Y el resto, entero.
    r = c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 90.0}).json()
    assert (r["realized_pnl"], r["restante"]) == (1800.0, 0.0)
    assert c.get("/api/portfolio").json()["positions"] == []


def test_partir_un_lote_antiguo_no_le_inventa_una_fecha_de_anotacion(cartera):
    c, _, factory = cartera
    pid = _anota(c)
    with factory() as s:
        s.get(Position, pid).registrado_en = None  # de antes de la columna
        s.commit()
    c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 90.0, "quantity": 40})
    with factory() as s:
        assert [x.registrado_en for x in s.query(Position)] == [None, None]


def test_no_se_venden_mas_de_las_que_hay(cartera):
    c, _, factory = cartera
    pid = _anota(c)
    r = c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 90.0, "quantity": 101})
    assert r.status_code == 422 and "hay 100 acciones" in r.json()["detail"]
    with factory() as s:
        assert s.get(Position, pid).closed_at is None


def test_una_venta_lleva_su_fecha(cartera):
    c, _, factory = cartera
    pid = _anota(c, opened_at="2026-03-02")
    cierra = lambda cuando: c.post(f"/api/portfolio/positions/{pid}/close",  # noqa: E731
                                   json={"exit_price": 90.0, "closed_at": cuando})
    antes = cierra("2026-03-01")
    assert antes.status_code == 422 and "no puede ser anterior a la compra (2 mar 2026)" in antes.json()["detail"]
    manana = (datetime.now(timezone.utc) + timedelta(days=3)).date().isoformat()
    assert cierra(manana).status_code == 422 and cierra("ayer").status_code == 422
    assert cierra("2026-03-02").status_code == 200  # comprada y vendida el mismo día
    assert c.get("/api/portfolio").json()["closed_positions"][0]["closed_at"].startswith("2026-03-02")


def test_comprada_hoy_y_vendida_hoy(cartera):
    c, _, _ = cartera
    pid = _anota(c)  # con la hora de ahora
    hoy = datetime.now(timezone.utc).date().isoformat()
    assert c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 61, "closed_at": hoy}).status_code == 200


def test_dos_clics_en_vender_no_cierran_dos_veces(cartera):
    c, _, _ = cartera
    pid = _anota(c)
    assert [c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 90}).status_code
            for _ in range(2)] == [200, 409]


# --- Un stop mal tecleado -------------------------------------------------------------------


def test_un_stop_por_encima_del_precio_no_se_fija(cartera):
    """736 en vez de 73,6 con KO a 93,59: se aceptaba, salía «Perforado» y ya no se
    podía bajar."""
    c, _, factory = cartera
    pid = _anota(c)
    for stop in (736.0, 93.59):
        r = c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": stop})
        assert r.status_code == 409 and "en o por encima de la cotización (93,59\u00a0USD)" in r.json()["detail"]
    assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 73.6}).json()["stop"] == 73.6


def test_el_stop_que_ya_le_toca_se_fija_aunque_este_perforado(cartera):
    """Un lote de antes del RC1, con el stop recalculado en 109 y KO a 93,59. Rechazarlo
    lo dejaría recalculándose: podría volver a quedar bajo el precio y callarse."""
    c, _, factory = cartera
    with factory() as s:
        inst = Instrument(symbol="KO", currency="USD")
        s.add(inst)
        s.flush()
        s.add(Position(instrument_id=inst.id, quantity=1, cost_basis=130.0, opened_at=datetime.now(timezone.utc)))
        s.commit()
        pid = s.query(Position).one().id
    (p,) = c.get("/api/portfolio").json()["positions"]
    assert p["stop_estado"] == "perforado" and not p["stop_fijado_al_abrir"]
    assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": p["stop"]}).status_code == 200
    assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": p["stop"] + 1}).status_code == 409


def test_con_una_cotizacion_vieja_no_se_niega_un_stop(cartera):
    c, servicio, _ = cartera
    pid = _anota(c)
    servicio.quotes["KO"]["estado"] = "viejo"
    assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 95.0}).status_code == 200
