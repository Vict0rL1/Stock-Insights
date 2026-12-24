"""El diario de decisiones y el registro de aciertos, a través de un desdoblamiento
(hermanos de TESIS-4), y un precio que no se ha movido (TESIS-13). Revisión del 24 dic."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.analysis.track_record import classify_scenario, track_record_summary
from app.cache.cache import CacheStore, MarketDataService
from app.db.engine import get_session
from app.db.models import Decision, Instrument, Scenario, Thesis
from app.deps import get_service
from app.main import app
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError

ANTES = datetime(2025, 11, 12, 15, tzinfo=timezone.utc)
SPLITS = [{"fecha": "2025-11-17", "factor": 10.0}]  # NFLX, 10×1


class Servicio:
    def __init__(self, precio=116.0, splits=SPLITS):
        self.precio, self.splits, self.pedidos = precio, splits, []

    def get(self, tipo, **kw):
        self.pedidos.append(tipo)
        if tipo == "quote":
            return {"symbol": kw["symbol"], "price": self.precio}
        if tipo == "splits":
            if isinstance(self.splits, Exception):
                raise self.splits
            return {"splits": self.splits}
        raise DataNotFoundError(tipo)


@pytest.fixture
def montar(session_factory):
    def _montar(servicio, cuando=ANTES):
        with session_factory() as s:
            i = Instrument(symbol="NFLX")
            s.add(i)
            s.commit()
            t = Thesis(instrument_id=i.id, title="t", body_md="b", created_at=cuando)
            s.add(t)
            s.commit()
            s.add_all([
                Scenario(thesis_id=t.id, instrument_id=i.id, kind="bull", assumptions={}, value_low=1200.0, value_mid=1400.0,
                         value_high=1600.0, price_at_creation=1120.0, created_at=cuando),
                Decision(symbol="NFLX", accion="comprar", razonamiento="crece el margen", price_at_decision=1120.0,
                         contexto={"precio": 1120.0}, created_at=cuando),
            ])
            s.commit()

        def sesion():
            s = session_factory()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides.update({get_service: lambda: servicio, get_session: sesion})
        return TestClient(app)

    yield _montar
    app.dependency_overrides.clear()


def test_un_escenario_acertado_sigue_acertado_tras_el_desdoblamiento(montar):
    c = montar(Servicio())
    r = c.get("/api/theses/track-record").json()
    s = r["scenarios"][0]
    assert (s["outcome"], s["direction"]) == ("acertado", "alcista")  # antes: fallido, −90 %
    assert s["price_change_pct"] == pytest.approx(116 / 112 - 1)
    assert (s["price_at_creation"], s["value_mid"]) == (112.0, 140.0)
    assert "10×1" in s["aviso_escala"] and "1.120,00" in s["aviso_escala"]
    assert r["summary"]["hit_rate"] == 1.0
    # Y en la propia tesis, con todo su rango en la misma escala.
    e = c.get("/api/theses").json()["theses"][0]["scenarios"][0]
    assert [e[k] for k in ("value_low", "value_mid", "value_high")] == [120.0, 140.0, 160.0]
    assert e["outcome"] == "acertado"


def test_el_diario_compara_en_la_misma_escala_y_no_toca_lo_congelado(montar):
    servicio = Servicio()
    d = montar(servicio).get("/api/theses/decisiones").json()["decisiones"][0]
    assert (d["price_at_decision"], d["cambio_pct"]) == (112.0, 3.57)
    assert d["contexto"]["precio"] == 1120.0 and "se desdobló" in d["aviso_escala"]


def test_sin_poder_consultar_los_desdoblamientos_se_dice(montar):
    c = montar(Servicio(splits=AllProvidersFailedError("splits", {"yfinance": "HTTP 429"})))
    d = c.get("/api/theses/decisiones").json()["decisiones"][0]
    assert d["price_at_decision"] == 1120.0 and "No se pudo comprobar" in d["aviso_escala"]


# --- Con la caché de verdad -------------------------------------------------------------


class Fuentes:
    """El router: precio de Finnhub siempre; los desdoblamientos de Yahoo, si contesta."""

    def __init__(self, splits=()):
        self.splits, self.pedidos = splits, []

    def fetch(self, tipo, **kw):
        self.pedidos.append(tipo)
        if tipo == "quote":
            return {"symbol": kw["symbol"], "price": 116.0}
        if self.splits is None:
            raise AllProvidersFailedError("splits", {"yfinance": "HTTP 503"})
        return {"splits": list(self.splits)}


def _servicio(session_factory, fuentes, reloj) -> MarketDataService:
    return MarketDataService(fuentes, CacheStore(session_factory, now=lambda: reloj["t"]))


def _precio_de_entonces(c) -> tuple:
    d = c.get("/api/theses/decisiones").json()["decisiones"][0]
    return d["price_at_decision"], "aviso_escala" in d


def test_el_dia_del_desdoblamiento_no_vale_la_copia_de_ayer(montar, session_factory):
    """Vive 24 h y el precio, un minuto: hasta que caducaba, el diario seguía diciendo
    «−89,64 %» y el escenario, «fallido», sin aviso. Desde que abre la sesión, una nueva."""
    reloj = {"t": datetime(2025, 11, 16, 16, tzinfo=timezone.utc)}  # domingo
    fuentes = Fuentes()
    c = montar(_servicio(session_factory, fuentes, reloj))
    assert _precio_de_entonces(c) == (1120.0, False)
    fuentes.splits = SPLITS
    reloj["t"] = datetime(2025, 11, 17, 14, 15, tzinfo=timezone.utc)  # lunes, 9:15 de Nueva York: aún no hace falta
    c.get("/api/theses/decisiones")
    assert fuentes.pedidos.count("splits") == 1
    reloj["t"] = datetime(2025, 11, 17, 14, 45, tzinfo=timezone.utc)  # 9:45
    assert _precio_de_entonces(c) == (112.0, True)
    assert _precio_de_entonces(c) == (112.0, True) and fuentes.pedidos.count("splits") == 2


@pytest.mark.parametrize("con_copia", [False, True])
def test_con_yahoo_caido_no_se_insiste_en_cada_carga(montar, session_factory, con_copia):
    """Tres intentos y 3 s de espera por símbolo, en cada carga de cada pantalla: con diez
    en el diario eran 30 s cada vez. El fallo se recuerda un cuarto de hora; con la copia
    de ayer también, y mientras tanto se usa esa."""
    reloj = {"t": datetime(2025, 11, 17, 21, tzinfo=timezone.utc)}
    fuentes = Fuentes(SPLITS if con_copia else None)
    c = montar(_servicio(session_factory, fuentes, reloj))
    if con_copia:
        c.get("/api/theses/decisiones")
        fuentes.splits = None
    reloj["t"], fuentes.pedidos = datetime(2025, 11, 18, 15, tzinfo=timezone.utc), []
    for ruta in ("decisiones", "track-record", "decisiones"):
        c.get(f"/api/theses/{ruta}")
        reloj["t"] += timedelta(minutes=4)
    assert fuentes.pedidos.count("splits") == 1
    assert _precio_de_entonces(c) == ((112.0, True) if con_copia else (1120.0, True))
    if con_copia:  # lo que se sabe se ajusta, y se dice hasta cuándo se sabe
        aviso = c.get("/api/theses/decisiones").json()["decisiones"][0]["aviso_escala"]
        assert "10×1" in aviso and "desdoblado después del 17 nov 2025" in aviso
    reloj["t"] += timedelta(minutes=5)
    fuentes.splits = SPLITS
    assert _precio_de_entonces(c) == (112.0, True) and fuentes.pedidos.count("splits") == 2


def test_la_apertura_es_la_misma_que_la_de_la_vigilancia():
    from app import avisos
    from app import punto_en_el_tiempo as pit

    assert pit.APERTURA_DE_SESION == avisos.APERTURA
    # Justo antes de abrir, la del día laborable anterior; al abrir, la de hoy (con su horario de verano).
    antes = datetime(2026, 7, 6, 13, 29, tzinfo=timezone.utc)
    assert pit.ultima_apertura(antes) == datetime(2026, 7, 3, 13, 30, tzinfo=timezone.utc)
    assert pit.ultima_apertura(antes + timedelta(minutes=1)) == datetime(2026, 7, 6, 13, 30, tzinfo=timezone.utc)
    assert pit.ultima_apertura("2026-07-06") is None


def test_sin_desdoblamientos_no_se_dice_nada_y_lo_de_hoy_no_los_pide(montar):
    servicio = Servicio(precio=1160.0, splits=[])
    c = montar(servicio, cuando=datetime.now(timezone.utc))
    d = c.get("/api/theses/decisiones").json()["decisiones"][0]
    assert "aviso_escala" not in d and "splits" not in servicio.pedidos


# --- TESIS-13 ---------------------------------------------------------------------


@pytest.mark.parametrize("estimado", [320.0, 220.0, 270.0])
def test_un_precio_que_no_se_ha_movido_no_es_un_fallo(estimado):
    r = classify_scenario({"price_at_creation": 270.0, "value_mid": estimado}, 270.0)
    assert r["outcome"] is None and "no se ha movido" in r["reason"]
    resumen = track_record_summary([r])
    # Ni en la tasa ni en el error mediano, que sería la distancia al objetivo recién escrito.
    assert (resumen["evaluable"], resumen["hit_rate"], resumen["median_estimate_error_pct"]) == (0, None, None)


def test_recien_guardado_no_sale_fallido(montar):
    c = montar(Servicio(precio=1120.0), cuando=datetime.now(timezone.utc))
    r = c.get("/api/theses/track-record").json()
    assert r["scenarios"][0]["outcome"] is None and r["summary"]["misses"] == 0


# --- PANTALLAS_EMPRESA-10 -----------------------------------------------------------


def test_una_decision_no_se_enlaza_a_la_tesis_de_otra_empresa(montar, session_factory):
    """Con la tesis de NFLX en una decisión de KO, sus puntos se comprobaban con las
    cuentas de KO y quedaban congelados en un registro que no se puede corregir."""
    servicio = Servicio()
    c = montar(servicio)
    cuerpo = {"accion": "comprar", "razonamiento": "porque crece mucho", "thesis_id": 1}
    r = c.post("/api/theses/decisiones", json={**cuerpo, "symbol": "KO"})
    assert r.status_code == 422 and "es de NFLX, no de KO" in r.json()["detail"]
    assert servicio.pedidos == []
    with session_factory() as s:
        assert s.query(Decision).filter_by(symbol="KO").count() == 0
    # La suya, aunque el símbolo se escriba en minúsculas; y sin tesis, también.
    assert c.post("/api/theses/decisiones", json={**cuerpo, "symbol": " nflx "}).status_code == 200
    assert c.post("/api/theses/decisiones", json={**cuerpo, "symbol": "KO", "thesis_id": None}).status_code == 200


def test_la_misma_empresa_escrita_con_punto_o_con_guion_no_es_otra(montar, session_factory):
    """«BRK.B» y «BRK-B»: el 422 decía que la tesis era de otra empresa."""
    c = montar(Servicio())
    with session_factory() as s:
        s.query(Instrument).one().symbol = "BRK.B"
        s.commit()
    cuerpo = {"accion": "comprar", "razonamiento": "porque crece mucho", "thesis_id": 1}
    assert c.post("/api/theses/decisiones", json={**cuerpo, "symbol": "BRK-B"}).status_code == 200
    # Otra clase, u otra bolsa con las mismas letras, sí lo es.
    assert c.post("/api/theses/decisiones", json={**cuerpo, "symbol": "BRK-A"}).status_code == 422
