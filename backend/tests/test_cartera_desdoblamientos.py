"""La cartera tras un desdoblamiento (revisión del 24 dic, CARTERA-3).

Con las cifras reales de NVIDIA: cerró a 397,70 el 1 jun 2023 (39,77 desde el 10×1 del
10 jun 2024) y cotizaba a 140,81. Diez acciones de entonces son cien de hoy y ganan un
254 %; la app decía −64,6 %, «Perforado» y «vende»."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app import contexto_cartera as cc
from app import desdoblamientos, vigilancia
from app.cache.cache import CacheStore, MarketDataService
from app.db.models import Alert, DecisionSnapshot, Instrument, Position
from app.desdoblamientos import Consulta
from app.main import app
from app.pregunta_ia import SoloLoGuardado
from app.providers.base import DataNotFoundError, ProviderError
from app.providers.router import AllProvidersFailedError, DataRouter, RateLimiter
from tests.fakes_empresa import CacheFalsa, ServicioFalso
from tests.test_cartera_revision9 import _cliente

NVDA = [{"fecha": "2021-07-20", "factor": 4.0}, {"fecha": "2024-06-10", "factor": 10.0}]
ANTES = datetime(2023, 6, 1, 15, 0, tzinfo=timezone.utc)
UTC = timezone.utc


class Servicio(ServicioFalso):
    """El de siempre, con los desdoblamientos y el cierre sin ajustar por dividendos."""

    def __init__(self):
        super().__init__(datetime.now(UTC))
        self.splits: dict[str, list[dict]] = {}
        self.sin_yahoo = False

    def cotiza(self, symbol, precio, cierres=None, splits=()):
        self.quotes[symbol] = {"symbol": symbol, "price": precio, "currency": "USD", "source": "finnhub",
                               "as_of": self.ahora.isoformat(), "estado": "valido"}
        self.historias[symbol] = [{"ts": d.isoformat(), "close": v, "close_sin_dividendos": v}
                                  for d, v in (cierres or [(date(2023, 1, 2), precio)])]
        self.splits[symbol] = list(splits)
        return self

    def get(self, tipo, **kw):
        if tipo != "splits":
            return super().get(tipo, **kw)
        self.llamadas.append((tipo, kw))
        if self.sin_yahoo:
            raise AllProvidersFailedError("splits", {"yfinance": "HTTP 503"})
        return {"splits": self.splits.get(kw["symbol"], [])}


@pytest.fixture
def cartera(session_factory):
    servicio = Servicio().cotiza("NVDA", 140.81, splits=NVDA)
    yield _cliente(session_factory, servicio), servicio, session_factory
    app.dependency_overrides.clear()


def _lote(factory, symbol="NVDA", cantidad=10.0, coste=397.7, stop=298.28, registrado=ANTES, abierta=ANTES,
          provisional=False):
    with factory() as s:
        inst = s.query(Instrument).filter_by(symbol=symbol).one_or_none()
        if inst is None:
            inst = Instrument(symbol=symbol, name=symbol, sector="Technology", currency="USD")
            s.add(inst)
            s.flush()
        lote = Position(instrument_id=inst.id, quantity=cantidad, cost_basis=coste, opened_at=abierta, stop=stop,
                        stop_provisional=provisional)
        s.add(lote)
        s.flush()
        lote.registrado_en = registrado
        s.commit()
        return lote.id


# --- Al leer -------------------------------------------------------------------------


def test_diez_acciones_de_antes_son_cien_de_hoy_y_ganan(cartera):
    c, _, factory = cartera
    pid = _lote(factory)
    r = c.get("/api/portfolio").json()
    (p,) = r["positions"]
    assert (p["quantity"], p["cost_basis"], p["stop"]) == (100.0, 39.77, 29.83)  # el stop, a la rejilla hacia arriba
    assert p["unrealized_pnl"] == pytest.approx(10104.0)
    assert (p["stop_estado"], p["stop_perforado"]) == ("por_encima", False)
    assert p["desdoblamiento"] == "se desdobló 10×1 el 10 jun 2024"
    assert r["summary"]["total_invested"] == pytest.approx(3977.0)  # el dinero es el mismo
    # La fila no se reescribe, ni con los `commit` de la propia lectura: otra lectura
    # la ajustaría otra vez.
    assert c.get("/api/portfolio").json()["positions"][0]["quantity"] == 100.0
    with factory() as s:
        fila = s.get(Position, pid)
        assert (fila.quantity, fila.cost_basis, fila.stop) == (10.0, 397.7, 298.28)


def test_todos_los_que_leen_posiciones_dicen_lo_mismo(cartera):
    c, servicio, factory = cartera
    dias = [date(2023, 6, 1) + timedelta(days=i) for i in range(30)]
    servicio.cotiza("NVDA", 140.81, [(d, 39.77) for d in dias] + [(date(2024, 6, 11), 121.0)], NVDA)
    servicio.cotiza("KO", 60.0, [(d, 60.0) for d in dias])
    _lote(factory)
    _lote(factory, "KO", 100.0, 60.0, 50.0)
    with factory() as s:
        motor = cc.posiciones_para_decidir(s, service=servicio)["NVDA"]
        ctx = next(p for p in cc.construir(s, servicio)["posiciones"] if p["symbol"] == "NVDA")
        repaso = {f["symbol"]: f for f in cc.stops_de_la_cartera(s, servicio, [])["posiciones"]}
    assert (motor["quantity"], motor["cost_basis"], motor["stop"]) == (100.0, 39.77, 29.83)
    assert (ctx["cantidad"], ctx["coste_medio"], ctx["stop"]) == (100.0, pytest.approx(39.77), 29.83)
    assert ctx["valor_usd"] == 14081.0 and repaso["NVDA"]["estado"] == "por_encima"
    riesgo = c.get("/api/portfolio/riesgo").json()["posiciones"]
    assert {p["symbol"]: round(p["peso_pct"], 1) for p in riesgo} == {"NVDA": 70.1, "KO": 29.9}
    # La curva empieza valiendo lo que costó, no la décima parte.
    curva = c.get("/api/portfolio/historial").json()["puntos"]
    assert curva[0]["valor"] == curva[0]["invertido"] == 9977.0


def test_una_cerrada_antes_del_desdoblamiento_tambien_entra_ajustada_en_la_curva(cartera):
    c, servicio, factory = cartera
    dias = [date(2023, 6, 1) + timedelta(days=i) for i in range(30)]
    servicio.cotiza("NVDA", 140.81, [(d, 39.77) for d in dias], NVDA)
    pid = _lote(factory)
    with factory() as s:
        s.get(Position, pid).closed_at = datetime(2023, 6, 20, tzinfo=UTC)
        s.commit()
    assert c.get("/api/portfolio/historial").json()["puntos"][0]["valor"] == 3977.0


def test_un_agrupamiento_no_esconde_un_stop_perforado(cartera):
    """Al revés es peor: 1.000 acciones a 1 con el stop en 0,75, agrupadas 1×20, son 50
    a 20 con el stop en 15. A 12 está perforado; sin ajustar, «por encima» de 0,75."""
    c, servicio, factory = cartera
    servicio.cotiza("AMC", 12.0, splits=[{"fecha": "2024-03-01", "factor": 0.05}])
    _lote(factory, "AMC", 1000.0, 1.0, 0.75)
    (p,) = c.get("/api/portfolio").json()["positions"]
    assert (p["quantity"], p["cost_basis"], p["stop"], p["stop_estado"]) == (50.0, 20.0, 15.0, "perforado")
    assert p["desdoblamiento"] == "se agrupó 1×20 el 1 mar 2024"


def test_un_stop_provisional_antiguo_lo_sigue_siendo_ajustado(cartera):
    """De antes de la columna: se deduce de que sea EXACTAMENTE el punto medio de su
    clase, y 332,08 entre diez ya no lo es de 39,77."""
    c, _, factory = cartera
    _lote(factory, stop=332.08, provisional=None)
    (p,) = c.get("/api/portfolio").json()["positions"]
    assert p["stop_provisional"] is True and p["stop_fijado_al_abrir"] is False
    assert p["stop"] == 33.21  # el punto medio desde el coste de hoy


def test_la_escala_es_la_del_dia_en_que_se_anoto_no_la_de_la_compra(cartera):
    """Comprada en 2023 y anotada en 2025, ya con las acciones de después."""
    c, _, factory = cartera
    _lote(factory, cantidad=100.0, coste=39.77, stop=30.0, registrado=datetime(2025, 1, 2, tzinfo=UTC))
    (p,) = c.get("/api/portfolio").json()["positions"]
    assert (p["quantity"], p["cost_basis"], p["desdoblamiento"]) == (100.0, 39.77, None)


@pytest.mark.parametrize("splits, guardado, leido, precio, estado", [
    # Cien a 39,77 ya son las de después del 10×1: otra vez ajustadas eran mil a 3,977 con
    # el stop en 3,50, y a 30 salían «por encima» y ganando un 654 %.
    (NVDA, (100.0, 39.77, 35.0), (100.0, 39.77, 35.0), 30.0, "perforado"),
    (NVDA, (100.0, 39.77, 35.0), (100.0, 39.77, 35.0), 140.81, "por_encima"),
    # Con un agrupamiento, el stop más alto es el ajustado.
    ([{"fecha": "2024-03-01", "factor": 0.1}], (100.0, 14.0, 12.0), (10.0, 140.0, 120.0), 110.0, "perforado"),
])
def test_un_lote_que_no_dice_cuando_se_anoto_se_lee_con_el_stop_mas_alto(cartera, splits, guardado, leido, precio, estado):
    """Anotado por la API con una fecha atrasada antes de que existiera `registrado_en`:
    no se sabe si sus cifras son de antes o de después."""
    c, servicio, factory = cartera
    servicio.cotiza("NVDA", precio, splits=splits)
    _lote(factory, cantidad=guardado[0], coste=guardado[1], stop=guardado[2], registrado=None,
          abierta=datetime(2023, 6, 1, tzinfo=UTC))
    r = c.get("/api/portfolio").json()
    (p,) = r["positions"]
    assert (p["quantity"], p["cost_basis"], p["stop"], p["stop_estado"]) == (*leido, estado)
    assert "no se sabe si la anotaste antes o después: comprueba las acciones" in p["desdoblamiento"]
    assert p["escala_dudosa"] in r["note"]
    r = c.post(f"/api/portfolio/positions/{p['id']}/close", json={"exit_price": precio, "quantity": 5000})
    assert r.status_code == 422 and p["escala_dudosa"] in r.json()["detail"]
    r = c.post(f"/api/portfolio/positions/{p['id']}/close", json={"exit_price": precio, "quantity": 5}).json()
    assert r["aviso_desdoblamiento"].startswith(f"NVDA {p['escala_dudosa']}: la venta se guarda con las acciones")


def test_el_que_anoto_la_pantalla_si_lo_dice(cartera):
    """Antes de `registrado_en`, su `opened_at` lo ponía la app al anotar, con la hora."""
    c, _, factory = cartera
    _lote(factory, registrado=None, abierta=datetime(2023, 6, 1, 15, 0, 3, 141592, tzinfo=UTC))
    (p,) = c.get("/api/portfolio").json()["positions"]
    assert (p["quantity"], p["stop_estado"], p["desdoblamiento"]) == (100.0, "por_encima", "se desdobló 10×1 el 10 jun 2024")
    assert "escala_dudosa" not in p


@pytest.mark.parametrize("anotado, cantidad", [
    (datetime(2024, 6, 10, 0, 30, tzinfo=UTC), 100.0),  # el 9 a las 20:30 de Nueva York: ya es 10 en UTC
    (datetime(2024, 6, 10, 12, 0, tzinfo=UTC), 100.0),  # el 10 a las 8:00, sin abrir
    (datetime(2024, 6, 10, 14, 0, tzinfo=UTC), 10.0),  # el 10 a las 10:00: ya en la nueva
])
def test_lo_anotado_antes_de_abrir_va_en_la_escala_vieja(cartera, anotado, cantidad):
    c, servicio, factory = cartera
    servicio.cotiza("NVDA", 121.8, splits=NVDA)
    _lote(factory, coste=1200.0, stop=1000.0, registrado=anotado, abierta=anotado)
    assert c.get("/api/portfolio").json()["positions"][0]["quantity"] == cantidad


# --- Sin poder consultarlos -----------------------------------------------------------


class Yahoo:
    """Las fuentes de verdad por debajo: con su router, su caché y sus reintentos."""

    capabilities = {"splits", "quote", "price_history_long"}

    def __init__(self, precio, splits=None, caidos=()):
        self.precio, self.splits, self.caidos, self.preguntas = precio, splits, set(caidos), []

    def fetch(self, tipo, symbol, **_):
        ahora = datetime.now(UTC).isoformat()
        if tipo == "quote":
            return {"symbol": symbol, "price": self.precio, "currency": "USD", "as_of": ahora}
        if tipo != "splits":
            raise DataNotFoundError(symbol)
        self.preguntas.append(symbol)
        if self.splits is None or symbol in self.caidos:
            raise ProviderError("yfinance: HTTP 401")
        return {"symbol": symbol, "splits": self.splits, "as_of": ahora}


def _de_verdad(factory, yahoo) -> tuple:
    esperas = []
    fuentes = DataRouter({"yfinance": yahoo}, RateLimiter(factory),
                         {t: ["yfinance"] for t in ("splits", "quote", "price_history", "price_history_long", "profile")},
                         sleep=esperas.append)
    servicio = MarketDataService(fuentes, CacheStore(factory))
    return _cliente(factory, servicio), servicio, esperas


def _hace(dias):
    return datetime.now(UTC) - timedelta(days=dias)


def _ultima_sesion() -> str:
    """Un desdoblamiento de ahora mismo, sea fin de semana o antes de abrir: hace tres
    días como mucho, así que lo de hace cuatro siempre es de antes."""
    return desdoblamientos.ultima_apertura(datetime.now(UTC)).isoformat()


@pytest.fixture
def copia_vieja(session_factory):
    """Yahoo caído y la copia de hace cuatro días, que no sabe del 10×1 de ayer."""
    CacheStore(session_factory, now=lambda: _hace(4)).set("splits", {"symbol": "NVDA"}, {"symbol": "NVDA", "splits": []})
    pid = _lote(session_factory, coste=900.0, stop=None, registrado=_hace(30), abierta=_hace(30))
    yahoo = Yahoo(95.0)
    yield *_de_verdad(session_factory, yahoo)[:2], yahoo, pid
    app.dependency_overrides.clear()


def test_una_copia_de_hace_dias_no_dice_que_no_haya_otro(copia_vieja):
    """Se leía como «comprobado, ninguno»: nada lo avisaba, y un stop de 85 se guardaba
    en la escala vieja. Al volver Yahoo era 8,50, y a 60 salía «por encima»."""
    c, servicio, yahoo, pid = copia_vieja
    r = c.get("/api/portfolio").json()
    (p,) = r["positions"]
    assert p["stop_estado"] == "perforado" and p["desdoblamientos_sin_comprobar"] is True
    assert "No se pudo comprobar si NVDA se ha desdoblado" in r["note"]
    r = c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 85.0})
    assert r.status_code == 503 and "El que ya tenía no cambia" in r.json()["detail"]
    # En cuanto vuelve Yahoo se puede, sin esperar a que se olvide el fallo.
    yahoo.splits = [{"fecha": _ultima_sesion(), "factor": 10.0}]
    assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 85.0}).status_code == 200
    yahoo.precio = 60.0
    servicio.cache.invalidate("quote", {"symbol": "NVDA"})
    (p,) = c.get("/api/portfolio").json()["positions"]
    assert (p["quantity"], p["cost_basis"], p["stop"], p["stop_estado"]) == (100.0, 90.0, 85.0, "perforado")


def test_un_dos_por_uno_tampoco_se_cuela(cartera):
    """Con el margen de vez y media sobre el coste, un 2×1 pasaba sin control: coste 100,
    cotiza a 72, stop 68; luego se leía 34."""
    c, servicio, factory = cartera
    servicio.cotiza("ACME", 72.0)
    servicio.sin_yahoo = True
    pid = _lote(factory, "ACME", 10.0, 100.0, None, registrado=_hace(60), abierta=_hace(60))
    assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 68.0}).status_code == 503


def test_sin_comprobarlo_no_se_afirma_que_este_por_encima(cartera):
    """Un agrupamiento que aún no se conoce: 110 frente a un stop de 12 que hoy es 120."""
    c, servicio, factory = cartera
    servicio.cotiza("GE", 110.0)
    servicio.sin_yahoo = True
    _lote(factory, "GE", 100.0, 14.0, 12.0, registrado=_hace(60), abierta=_hace(60))
    r = c.get("/api/portfolio").json()
    (p,), (fila,) = r["positions"], r["repaso"]["posiciones"]
    assert p["stop_estado"] == fila["estado"] == "sin_comprobar"
    assert p["stop_motivo"] == fila["motivo"] and "no se pudo comprobar si se ha desdoblado" in fila["motivo"]


def test_con_yahoo_caido_la_cartera_no_espera_por_cada_posicion(session_factory):
    """Diez posiciones eran treinta intentos y 30 s más por pantalla."""
    for x in "ABCDEFGHIJ":
        _lote(session_factory, f"AA{x}", 10.0, 80.0, 70.0)
    yahoo = Yahoo(90.0)
    c, _, esperas = _de_verdad(session_factory, yahoo)
    try:
        r = c.get("/api/portfolio").json()
        assert len(set(yahoo.preguntas)) == 2 and sum(esperas) == 6.0
        assert all(p["desdoblamientos_sin_comprobar"] for p in r["positions"])  # y de ninguna se calla
        c.get("/api/portfolio")
        assert len(yahoo.preguntas) == 6
    finally:
        app.dependency_overrides.clear()


def test_un_simbolo_que_falla_siempre_no_deja_a_los_demas_sin_comprobar(session_factory):
    for x in "ABCD":
        _lote(session_factory, f"AA{x}", 10.0, 80.0, 70.0)
    c, *_ = _de_verdad(session_factory, Yahoo(90.0, splits=[], caidos=["AAA", "AAC"]))
    try:
        filas = {p["symbol"]: p["stop_estado"] for p in c.get("/api/portfolio").json()["positions"]}
        assert filas == {"AAA": "sin_comprobar", "AAB": "por_encima", "AAC": "sin_comprobar", "AAD": "por_encima"}
    finally:
        app.dependency_overrides.clear()


def test_sin_poder_consultarlos_el_stop_sigue_avisando_y_se_dice(cartera):
    c, servicio, factory = cartera
    servicio.sin_yahoo = True
    _lote(factory)
    r = c.get("/api/portfolio").json()
    (p,) = r["positions"]
    assert (p["quantity"], p["stop_estado"], p["desdoblamiento"]) == (10.0, "perforado", None)
    assert p["desdoblamientos_sin_comprobar"] is True
    assert "No se pudo comprobar si NVDA se ha desdoblado desde que se anotó" in r["note"]
    # Toda la pantalla, y las siguientes, con un solo intento.
    c.get("/api/portfolio")
    assert [t for t, _ in servicio.llamadas].count("splits") == 1


def test_sin_copia_guardada_no_es_que_no_hubiera():
    """Los servicios que solo leen la caché dicen «no encontrado», que aquí se leería
    como «no se ha desdoblado nunca»."""
    from tests.test_revisar_alertas import _cargar

    for solo in (_cargar()._SoloCache(Servicio()), SoloLoGuardado(Servicio())):
        assert cc.desdoblamientos_desde(solo, "NVDA", ANTES) == Consulta(None, False)
        solo.cache = CacheFalsa()
        solo.cache.set("splits", {"symbol": "KO"}, {"splits": NVDA})
        assert cc.desdoblamientos_desde(solo, "KO", ANTES) == Consulta(NVDA, True)


@pytest.mark.parametrize("ahora, esperado", [
    (datetime(2024, 6, 10, 13, 45, tzinfo=UTC), 10.0),  # 9:45 ET del día del 10×1
    (datetime(2024, 6, 10, 13, 0, tzinfo=UTC), 1.0),    # antes de abrir: aún no hace falta
    (datetime(2024, 6, 10, 23, 0, tzinfo=UTC), 10.0),
])
def test_el_de_esta_manana_no_espera_a_que_caduque_la_copia_de_ayer(session_factory, monkeypatch, ahora, esperado):
    """Vive 24 h: con la de las 16:00 de ayer, la vigilancia mandaba «vende» a las 9:45."""
    class Fuentes:
        def __init__(self, splits):
            self.splits, self.veces = splits, 0

        def fetch(self, tipo, **_):
            self.veces += 1
            if self.splits is None:
                raise AllProvidersFailedError(tipo, {"yfinance": "HTTP 503"})
            return {"splits": self.splits}

    class Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return ahora

    monkeypatch.setattr(cc, "datetime", Reloj)
    reloj = {"t": datetime(2024, 6, 9, 20, 0, tzinfo=UTC)}
    cache = CacheStore(session_factory, now=lambda: reloj["t"])
    cache.set("splits", {"symbol": "NVDA"}, {"splits": NVDA[:1]})
    cache.set("splits", {"symbol": "KO"}, {"splits": NVDA})
    reloj["t"] = ahora
    servicio = MarketDataService(Fuentes(NVDA), cache)
    assert desdoblamientos.factor_desde(cc.desdoblamientos_desde(servicio, "NVDA", ANTES).splits, ANTES) == esperado
    cc.desdoblamientos_desde(servicio, "NVDA", ANTES)
    assert servicio.router.veces == (1 if esperado == 10.0 else 0)
    # Con Yahoo caído, la copia de ayer sigue ajustando, sin pasar por la de hoy.
    sin_red = MarketDataService(Fuentes(None), cache)
    assert cc.desdoblamientos_desde(sin_red, "KO", ANTES) == Consulta(NVDA, esperado == 1.0)


def test_antes_de_abrir_el_lote_y_la_lista_van_en_la_misma_escala(session_factory, monkeypatch):
    """Lunes 10 jun, 9:00 de Nueva York: Yahoo ya da el agrupamiento de hoy, y la lista es
    del viernes por la tarde, tras la última apertura."""
    class Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2024, 6, 10, 13, 0, tzinfo=UTC)

    monkeypatch.setattr(cc, "datetime", Reloj)
    servicio = Servicio().cotiza("GE", 140.8, splits=[{"fecha": "2024-06-10", "factor": 0.1}])
    _lote(session_factory, "GE", 100.0, 14.0, 12.0)
    senal = {"symbol": "GE", "price": {"last": 14.08, "as_of": "2024-06-07T20:00:00+00:00"}}
    with session_factory() as s:
        (fila,) = cc.stops_de_la_cartera(s, servicio, [senal])["posiciones"]
    assert (fila["stop"], fila["estado"], [p["precio"] for p in fila["precios"]]) == (120.0, "por_encima", [140.8, 140.8])
    assert cc.senal_de_hoy(servicio, cc.senal_de_hoy(servicio, senal))["price"]["last"] == 140.8


def test_lo_anotado_hoy_no_pregunta_nada(cartera):
    c, servicio, _ = cartera
    assert c.post("/api/portfolio/positions", json={"symbol": "NVDA", "quantity": 1, "cost_basis": 130}).status_code == 200
    c.get("/api/portfolio")
    assert not [t for t, _ in servicio.llamadas if t == "splits"]


# --- Al escribir ----------------------------------------------------------------------


MAYO_2024 = {"symbol": "NVDA", "opened_at": "2024-05-06"}


@pytest.fixture
def anotar(cartera):
    c, servicio, factory = cartera
    servicio.cotiza("NVDA", 140.81, [(date(2024, 5, 3), 88.8), (date(2024, 5, 6), 92.14)], NVDA)

    def _anotar(**cuerpo):
        r = c.post("/api/portfolio/positions", json={**MAYO_2024, **cuerpo})
        assert r.status_code == 200, r.text
        return r.json(), c.get("/api/portfolio").json()["positions"][-1]
    return _anotar


def test_la_compra_escrita_como_en_el_extracto_se_guarda_en_la_escala_de_hoy(anotar):
    r, p = anotar(quantity=5, cost_basis=900, stop=675)
    assert r["aviso_desdoblamiento"] == "NVDA se desdobló 10×1 el 10 jun 2024: 5 acciones a 900,00 son hoy 50 a 90,00."
    assert (p["quantity"], p["cost_basis"], p["stop"], p["desdoblamiento"]) == (50.0, 90.0, 67.5, None)


def test_la_que_ya_viene_ajustada_no_se_toca(anotar):
    r, p = anotar(quantity=50, cost_basis=90)
    assert r["aviso_desdoblamiento"] is None and (p["quantity"], p["cost_basis"]) == (50.0, 90.0)


def test_la_que_no_casa_con_ninguna_se_guarda_tal_cual_y_se_dice(anotar):
    r, p = anotar(quantity=5, cost_basis=300)
    assert (p["quantity"], p["cost_basis"]) == (5.0, 300.0)
    assert "se desdobló 10×1 el 10 jun 2024" in r["aviso_desdoblamiento"]
    assert "300,00 no se puede casar con el precio de aquel día" in r["aviso_desdoblamiento"]


def test_la_misma_compra_en_las_dos_escalas_es_un_duplicado(cartera, anotar):
    c, _, factory = cartera
    _lote(factory, cantidad=5.0, coste=900.0, stop=675.0, abierta=datetime(2024, 5, 6), registrado=datetime(2024, 5, 7))
    r = c.post("/api/portfolio/positions", json={**MAYO_2024, "quantity": 50, "cost_basis": 90})
    assert r.status_code == 409 and r.json()["codigo"] == "posicion_duplicada"
    assert "50 acciones a 90, del 6 may 2024" in r.json()["detail"]


@pytest.mark.parametrize("precio, cierre, factor, esperado", [
    (900.0, 92.14, 10.0, True), (90.0, 92.14, 10.0, False), (300.0, 92.14, 10.0, None),
    (0.5, 9.8, 0.05, True), (10.0, 9.8, 0.05, False),  # un agrupamiento
    (102.5, 100.0, 1.05, None),  # con un 5 % de diferencia no se decide por ruido
    (100.0, None, 10.0, None), (0.0, 92.14, 10.0, None), (100.0, 100.0, 1.0, None),
])
def test_en_que_escala_se_escribio(precio, cierre, factor, esperado):
    from app.analysis.portfolio import tecleado_sin_ajustar

    assert tecleado_sin_ajustar(precio, cierre, factor) is esperado


class FuentesDelLargo:
    def __init__(self, barras):
        self.barras = barras

    def fetch(self, tipo, **_):
        if self.barras is None:
            raise AllProvidersFailedError(tipo, {"yfinance": "HTTP 401"})
        return {"bars": self.barras}


@pytest.mark.parametrize("nuevas", [
    [{"ts": "2024-05-06", "close": 92.1, "close_sin_dividendos": 92.14}],
    None,  # Yahoo no contesta: el cierre ajustado por dividendos basta para distinguir 900 de 90
])
def test_un_historico_guardado_sin_los_dos_cierres_no_deja_la_compra_sin_ajustar(anotar, cartera, nuevas):
    """La semana de después de actualizar: las 5 NVDA a 900 se guardaban tal cual, «no se
    puede casar con el precio de aquel día», y salían perforadas y con un −84 %."""
    servicio = cartera[1]
    viejo = {"bars": [{"ts": "2024-05-03", "close": 88.8}, {"ts": "2024-05-06", "close": 92.1}]}
    servicio.cache.set("price_history_long", {"symbol": "NVDA"}, viejo)
    servicio.router = FuentesDelLargo(nuevas)
    # Con fuentes, los desdoblamientos también salen de ellas: aquí, ya guardados.
    servicio.cache.set("splits", {"symbol": "NVDA"}, {"splits": NVDA})
    r, p = anotar(quantity=5, cost_basis=900)
    assert r["aviso_desdoblamiento"] == "NVDA se desdobló 10×1 el 10 jun 2024: 5 acciones a 900,00 son hoy 50 a 90,00."
    assert (p["quantity"], p["cost_basis"]) == (50.0, 90.0)
    # La copia se cambia por la nueva; si no la hay, se queda: la usan el riesgo y el estrés.
    assert servicio.cache.get("price_history_long", {"symbol": "NVDA"})["bars"] == (nuevas or viejo["bars"])


def test_anotar_sin_poder_comprobarlo_lo_dice(cartera, anotar):
    cartera[1].sin_yahoo = True
    r, p = anotar(quantity=5, cost_basis=900)
    assert (p["quantity"], p["cost_basis"]) == (5.0, 900.0)
    assert r["aviso_desdoblamiento"].startswith(
        "No se pudo comprobar si NVDA se ha desdoblado desde el 6 may 2024: se guarda como lo has escrito.")


def test_vender_no_espera_a_yahoo(cartera):
    """KO de 100 a 60, sin ningún desdoblamiento: 503 y «prueba dentro de un rato»,
    mientras el stop de algo ya vendido seguía mandando vender."""
    c, servicio, factory = cartera
    servicio.cotiza("KO", 60.0)
    servicio.sin_yahoo = True
    pid = _lote(factory, "KO", 100.0, 100.0, 80.0, registrado=_hace(30), abierta=_hace(30))
    de_mas = c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 60.0, "quantity": 400})
    assert de_mas.status_code == 422 and "No se pudo comprobar si KO se ha desdoblado" in de_mas.json()["detail"]
    r = c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 60.0})
    assert r.status_code == 200 and r.json()["realized_pnl"] == -4000.0
    assert r.json()["aviso_desdoblamiento"] == (
        "No se pudo comprobar si KO se ha desdoblado desde que la anotaste: la venta se guarda con las acciones y el "
        "precio de compra que ves en el lote. Si van en otra escala que el precio, ni el resultado ni las acciones que "
        "quedan son esos.")


def test_subir_el_stop_de_un_lote_desdoblado(cartera):
    c, _, factory = cartera
    pid = _lote(factory)
    r = c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 100.1})
    assert r.status_code == 200 and (r.json()["stop"], r.json()["anterior"]) == (100.1, 29.83)
    assert c.get("/api/portfolio").json()["positions"][0]["stop"] == 100.1
    # Y bajarlo sigue siendo bajarlo, en la escala de hoy.
    assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 99.0}).status_code == 409


def test_un_stop_que_podria_ir_en_otra_escala_no_se_guarda(cartera):
    c, servicio, factory = cartera
    servicio.sin_yahoo = True
    pid = _lote(factory, stop=None)
    r = c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 100.0})
    assert r.status_code == 503 and "se ha desdoblado" in r.json()["detail"]
    with factory() as s:
        assert s.get(Position, pid).stop is None


def test_vender_parte_de_un_lote_desdoblado(cartera):
    c, _, factory = cartera
    pid = _lote(factory)
    r = c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 140.0, "quantity": 40}).json()
    assert r["realized_pnl"] == pytest.approx(40 * (140.0 - 39.77)) and r["restante"] == 60.0
    (p,) = c.get("/api/portfolio").json()["positions"]
    assert (p["id"], p["quantity"], p["cost_basis"], p["stop"]) == (pid, 60.0, 39.77, 29.83)
    # Una venta de antes del desdoblamiento, con el precio del extracto.
    r = c.post(f"/api/portfolio/positions/{pid}/close",
               json={"exit_price": 420.0, "quantity": 2, "closed_at": "2023-06-20"}).json()
    assert r["aviso_desdoblamiento"].startswith("NVDA se desdobló 10×1 el 10 jun 2024")


# --- Las alertas ------------------------------------------------------------------------


def _alerta(factory, precio=900.0, creada=datetime(2024, 5, 6, tzinfo=UTC), op="lt"):
    with factory() as s:
        inst = Instrument(symbol="NVDA", name="NVDA", currency="USD")
        s.add(inst)
        s.flush()
        s.add(Alert(instrument_id=inst.id, kind="price", condition={"op": op, "price": precio}, created_at=creada))
        s.commit()


# Corteva separó una filial: Yahoo lo apunta en la columna de desdoblamientos.
ESCISION = [{"fecha": "2026-10-01", "factor": 6.665}]
EN_JUNIO = datetime(2026, 6, 2, 15, 0, tzinfo=UTC)


def test_una_escision_baja_el_precio_y_deja_las_mismas_acciones(cartera):
    """Cien Corteva salían 666,5 en la fila, los pesos y el tamaño de las ideas, y al
    vender las cien quedaban 566,5 abiertas y vigiladas."""
    c, servicio, factory = cartera
    servicio.cotiza("CTVA", 12.0, splits=ESCISION)
    pid = _lote(factory, "CTVA", 100.0, 75.0, 60.0, registrado=EN_JUNIO, abierta=EN_JUNIO)
    (p,) = c.get("/api/portfolio").json()["positions"]
    assert (p["quantity"], p["cost_basis"], p["market_value"]) == (100.0, pytest.approx(75 / 6.665), 1200.0)
    assert p["stop"] == 9.01 and p["stop_estado"] == "por_encima"  # el stop sí va en la escala del precio
    assert p["desdoblamiento"].endswith("tus acciones siguen como las anotaste, compruébalas en tu broker")
    r = c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 12.0, "quantity": 40}).json()
    assert r["restante"] == 60.0
    assert c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 12.0, "quantity": 60}).json()["restante"] == 0.0
    assert c.get("/api/portfolio").json()["positions"] == []


def test_anotar_hoy_una_compra_de_antes_de_una_escision_guarda_sus_acciones(cartera):
    c, servicio, factory = cartera
    # El histórico viene ya dividido: aquel día cerró a 75.
    servicio.cotiza("CTVA", 12.0, [(date(2026, 9, 1), 75 / 6.665), (date(2026, 12, 1), 12.0)], ESCISION)
    r = c.post("/api/portfolio/positions", json={
        "symbol": "CTVA", "quantity": 100, "cost_basis": 75, "opened_at": "2026-09-01"}).json()
    assert "100 acciones a 75,00 son hoy 100 a 11,25" in r["aviso_desdoblamiento"]
    with factory() as s:
        assert s.get(Position, r["id"]).quantity == 100.0


def test_lo_vendido_se_ensena_con_las_acciones_que_se_vendieron(cartera):
    """Se anotaba la venta de 40 y «Posiciones cerradas» decía «4 acciones»."""
    c, servicio, factory = cartera
    pid = _lote(factory)
    c.post(f"/api/portfolio/positions/{pid}/close", json={"exit_price": 140.81, "quantity": 40})
    servicio.cache.set("splits", {"symbol": "NVDA"}, {"splits": NVDA})  # la que dejó la propia venta
    servicio.llamadas.clear()
    (x,) = c.get("/api/portfolio").json()["closed_positions"]
    assert (x["quantity"], x["cost_basis"]) == (40.0, 39.77)
    # Sin copia no se pregunta por ella: sale como se anotó, que es el mismo dinero.
    servicio.cache = CacheFalsa()
    (x,) = c.get("/api/portfolio").json()["closed_positions"]
    assert (x["quantity"], x["cost_basis"]) == (4.0, 397.7)


@pytest.mark.parametrize("fallo, detalle, dice", [
    (vigilancia.VIEJO, "de hace 11 min", "solo hay un precio viejo para MSFT (de hace 11 min"),
    (vigilancia.NO_COTIZA, "no ha vuelto a cotizar desde el 30 oct 2026", "ya no puede saltar"),
])
def test_no_saber_si_se_desdoblo_no_tapa_por_que_no_vale_el_precio(fallo, detalle, dice):
    alerta = Alert(id=1, condition={"op": "gt", "price": 500.0}, active=True, created_at=ANTES, consecutive_errors=0)
    v = vigilancia.evaluar_y_registrar(alerta, "MSFT", 490.0, fallo, detalle, datetime.now(UTC), Consulta())["veredicto"]
    assert v["evaluable"] is False and dice in v["motivo"]
    assert v["motivo"].endswith("Tampoco se pudo comprobar si MSFT se ha desdoblado desde que la pusiste.")
    assert detalle in alerta.last_error


def test_una_alerta_de_antes_no_salta_por_el_desdoblamiento(cartera):
    c, servicio, factory = cartera
    _alerta(factory)
    (a,) = c.get("/api/portfolio/alerts").json()["alerts"]
    assert (a["triggered"], a["condition"]) == (False, {"op": "lt", "price": 90.0})
    assert a["motivo"] == ("NVDA a 140,81; el umbral es 90,00 (pusiste 900,00; NVDA se desdobló 10×1 el 10 jun 2024)")
    # La misma, escrita hoy, es la misma.
    assert c.post("/api/portfolio/alerts", json={"symbol": "NVDA", "op": "lt", "price": 90}).json()["duplicada"] is True
    servicio.cotiza("NVDA", 88.0, splits=NVDA)
    assert c.get("/api/portfolio/alerts").json()["alerts"][0]["triggered"] is True
    with factory() as s:
        assert s.query(Alert).one().condition == {"op": "lt", "price": 900.0}


def test_sin_poder_consultarlos_la_alerta_avisa_igual(cartera):
    c, servicio, factory = cartera
    servicio.sin_yahoo = True
    _alerta(factory)
    (a,) = c.get("/api/portfolio/alerts").json()["alerts"]
    assert a["triggered"] is True
    assert "(no se pudo comprobar si NVDA se ha desdoblado desde que la pusiste)" in a["motivo"]


def test_sin_poder_consultarlos_una_que_no_se_cumple_queda_sin_comprobar(cartera):
    """«Sube de 1.000», puesta antes del 10×1, es hoy «sube de 100» y con NVDA a 140,81
    está cumplida: decía «ok, no se cumple»."""
    c, servicio, factory = cartera
    servicio.sin_yahoo = True
    _alerta(factory, precio=1000.0, op="gt")
    (a,) = c.get("/api/portfolio/alerts").json()["alerts"]
    assert (a["triggered"], a["estado"], a["consecutive_errors"]) == (None, "sin_precio", 0)  # abrir la app no es una pasada
    assert a["motivo"] == ("no se pudo comprobar si NVDA se ha desdoblado desde que la pusiste: su precio podría ir en "
                           "otra escala que la cotización. NVDA a 140,81; el umbral es 1.000,00.")
    servicio.sin_yahoo = False
    cc._consultados.clear()
    assert c.get("/api/portfolio/alerts").json()["alerts"][0]["triggered"] is True


def test_el_resumen_del_dia_escribe_el_precio_de_hoy(session_factory):
    from app import avisos as av

    _alerta(session_factory)
    with session_factory() as s:
        alerta = s.query(Alert).one()
        alerta.triggered_at = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
        (saltada,) = av.alertas_del_dia([(alerta, "NVDA")], date(2026, 12, 1), {}, {alerta.id: NVDA})["saltaron"]
    assert saltada["motivo"] == "NVDA: alerta «por debajo de 90,00»"


def test_una_condicion_rota_no_se_ajusta():
    assert vigilancia.condicion_de_hoy(Alert(condition={"op": "lt"}, created_at=ANTES), NVDA) == {"op": "lt"}


# --- Los históricos y la lista guardados antes ---------------------------------------------


def _largo_de_antes(servicio, precio):
    """Bajado hace cinco días, con un 10×1 hace dos: los cierres, en la escala vieja."""
    servicio.cotiza("NVDA", precio / 10, splits=[{"fecha": _ultima_sesion(), "factor": 10.0}])
    servicio.cache.set("price_history_long", {"symbol": "NVDA"}, {"fetched_at": _hace(5).isoformat(), "bars": [
        {"ts": _hace(d).date().isoformat(), "close": precio, "close_sin_dividendos": precio} for d in range(30, 5, -1)]})


def test_una_reconstruccion_con_el_largo_de_antes_no_vale_por_diez(cartera):
    _, servicio, factory = cartera
    _largo_de_antes(servicio, 900.0)
    _lote(factory, coste=800.0, stop=700.0, registrado=_hace(60), abierta=_hace(60))
    with factory() as s:
        ctx = cc.construir(s, servicio, ahora=_hace(10))
    assert (ctx["posiciones"][0]["cantidad"], ctx["posiciones"][0]["precio"], ctx["total_usd"]) == (100.0, 90.0, 9000.0)


def test_la_curva_con_el_largo_de_antes_empieza_en_lo_invertido(cartera):
    c, servicio, factory = cartera
    _largo_de_antes(servicio, 900.0)
    _lote(factory, coste=900.0, stop=700.0, registrado=_hace(25), abierta=_hace(25))
    primero = c.get("/api/portfolio/historial").json()["puntos"][0]
    assert primero["valor"] == primero["invertido"] == 9000.0


def _lista_de_antes(servicio, symbol, cierre):
    """La del día, calculada hace cuatro con el cierre de entonces."""
    from app.analysis.markets import parametros_lista_diaria
    from app.routers.signals import _PAYLOAD_KEYS

    servicio.senal(symbol, 0.5)
    lista = servicio.cache.get("daily_picks", parametros_lista_diaria("us_sp500"))
    lista["signals"][0]["price"] = {
        "last": cierre, "as_of": _hace(4).isoformat(), "estado": "valido", "points": 252, "daily_vol_pct": 1.0,
        "sma50": cierre, "sma200": cierre * 0.9, "above_sma200": True, "low_52w": cierre / 2, "high_52w": cierre * 2,
        "spark": [cierre] * 32}
    lista.update({k: lista.get(k) for k in _PAYLOAD_KEYS}, as_of=_hace(4).isoformat(), complete=True)
    return lista["signals"][0]["price"]


@pytest.mark.parametrize("factor, antes, ahora, coste, stop, rinde", [
    (0.1, 14.08, 140.8, 14.0, 12.0, "+0,57\u00a0%"),  # agrupada 1×10: «Stop perforado, tu regla dice vender»
    (10.0, 900.0, 90.0, 800.0, 700.0, "+12,50\u00a0%"),  # 10×1: «Llevas un +1.025 %»
])
def test_el_cierre_de_la_lista_se_mira_en_la_escala_de_hoy(cartera, factor, antes, ahora, coste, stop, rinde):
    c, servicio, factory = cartera
    servicio.cotiza("GE", ahora, splits=[{"fecha": _ultima_sesion(), "factor": factor}])
    guardado = _lista_de_antes(servicio, "GE", antes)
    _lote(factory, "GE", 100.0, coste, stop, registrado=_hace(200), abierta=_hace(200))
    for _ in range(2):  # la lista guardada no se toca: la segunda lectura da lo mismo
        r = c.get("/api/portfolio").json()["repaso"]
        (fila,), (senal,) = r["posiciones"], r["senales"]
        assert (fila["estado"], fila["precio_fuente"]) == ("por_encima", "cotizacion")
        assert {p["fuente"]: round(p["precio"], 6) for p in fila["precios"]} == {
            "cotizacion": ahora, "cierre_de_la_lista": pytest.approx(ahora)}
        assert senal["decision"]["action"] == "mantener" and rinde in " ".join(senal["decision"]["reasons"])
        assert senal["price"]["sma200"] == pytest.approx(ahora * 0.9) and senal["price"]["spark"][0] == pytest.approx(ahora)
    assert guardado["last"] == antes and "escala" not in guardado
    with factory() as s:  # y sin pasar antes por la decisión
        (fila,) = cc.stops_de_la_cartera(s, servicio, [{"symbol": "GE", "price": guardado}])["posiciones"]
    assert fila["estado"] == "por_encima"


def test_la_decision_que_se_congela_tampoco_mezcla_escalas(session_factory):
    """La descarga masiva vive seis horas: al puntuar puede ser de antes de abrir, y la
    instantánea del día es inmutable."""
    from tests.test_today import MarketService

    class ListaDeAntes(MarketService):
        def get(self, tipo, **kw):
            if tipo == "splits":
                return {"splits": [{"fecha": _ultima_sesion(), "factor": 0.1}] if kw["symbol"] == "RY" else []}
            r = super().get(tipo, **kw)
            if tipo == "bulk_momentum":
                r["as_of"] = _hace(4).isoformat()
                if "RY" in r["prices"]:
                    r["prices"]["RY"].update(last=14.08, low_52w=10.0, high_52w=16.0, spark=[14.0] * 3)
            return r

    _lote(session_factory, "RY", 100.0, 14.0, 12.0, registrado=_hace(200), abierta=_hace(200))
    try:
        c = _cliente(session_factory, ListaDeAntes())
        lista = c.get("/api/signals/today", params={"market": "canada", "budget": 600}).json()
    finally:
        app.dependency_overrides.clear()
    assert lista["instantaneas"]["guardadas"] > 0
    with session_factory() as s:
        # Mantener no se congela; un «vender» falso, sí.
        assert [(x.accion, x.precio) for x in s.query(DecisionSnapshot).filter_by(symbol="RY")] == []


def test_un_agrupamiento_con_la_lista_de_antes_no_manda_vender(session_factory, tmp_path, monkeypatch):
    servicio = Servicio().cotiza("GE", 140.8, splits=[{"fecha": _ultima_sesion(), "factor": 0.1}])
    _lista_de_antes(servicio, "GE", 14.08)
    _lote(session_factory, "GE", 100.0, 14.0, 12.0, registrado=_hace(200), abierta=_hace(200))
    avisos, salida = _pasada(session_factory, tmp_path, monkeypatch, servicio)()
    assert avisos == [] and (salida["stops"]["perforadas"], salida["stops"]["sin_comprobar"]) == (0, 0)


# --- La vigilancia con la app cerrada ----------------------------------------------------


def _pasada(session_factory, tmp_path, monkeypatch, servicio):
    """Una pasada de `scripts/revisar_alertas.py`: (títulos avisados hasta ahora, su salida)."""
    from app import notify
    from tests.test_revisar_alertas import _cargar

    modulo, avisos = _cargar(), []
    monkeypatch.setattr(modulo, "init_db", lambda: None)
    monkeypatch.setattr(modulo, "mantener", lambda *_: None)
    monkeypatch.setattr(modulo, "SessionLocal", session_factory)
    monkeypatch.setattr(modulo, "get_service", lambda: servicio)
    monkeypatch.setattr(modulo.settings, "database_path", str(tmp_path / "app.db"))
    monkeypatch.setattr(notify, "notificar", lambda titulo, cuerpo: avisos.append(titulo) or {
        "enviado": True, "motivo": None, "via": "prueba"})
    return lambda: (avisos, modulo.revisar(siempre=True))


def test_ni_el_stop_ni_la_alerta_mandan_un_correo_por_un_desdoblamiento(session_factory, tmp_path, monkeypatch):
    servicio = Servicio().cotiza("NVDA", 140.81, splits=NVDA)
    _alerta(session_factory)
    _lote(session_factory)
    pasada = _pasada(session_factory, tmp_path, monkeypatch, servicio)
    avisos, salida = pasada()
    assert avisos == [] and salida["stops"]["perforadas"] == 0
    # Y si no se pudo consultar, avisa y lo dice (fail-safe).
    servicio.sin_yahoo = True
    cc._consultados.clear()
    avisos, _ = pasada()
    assert avisos == ["Alerta: NVDA", "Stop perforado: NVDA"]
