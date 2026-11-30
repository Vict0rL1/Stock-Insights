"""Las decisiones de Victor del 30 nov sobre los stops y la lista del día.

1. Un stop sin ninguna cotización (ni siquiera vieja) es «sin comprobar»,
   citando el último cierre de la lista y su fecha; ese cierre sigue pudiendo
   perforarlo. Lo dicen igual Inicio, Mi cartera, la fila, la ficha, Explorar y
   los correos de la vigilancia, porque leen la misma regla.
7. El stop por clase de un lote abierto sin histórico es provisional: no se
   congela, se recalcula con la regla de siempre cuando haya histórico, y la
   pantalla y la traza lo dicen.
8. M3: Hoy recalcula en cada visita lo que depende de la cartera (las
   decisiones sobre tus posiciones y el tamaño de la lista corta); la
   puntuación sigue en caché.
15. Los stops guardados fuera de la rejilla de precios se leen en ella, hacia el
    lado que protege, al comparar y en pantalla.

Cada test falla sin su cambio.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.analysis.decision import _stop_pct, decide, stop_en_rejilla, stop_guardado, vol_diaria_pct
from app.analysis.markets import DEFAULT_MARKET, parametros_lista_diaria
from app.cache.cache import CacheStore
from app.contexto_cartera import estado_del_stop, posiciones_para_decidir, stops_de_la_cartera
from app.datos import redondear_precio
from app.db.engine import get_session
from app.db.models import CashBalance, Instrument, Position
from app.deps import get_llm, get_service
from app.main import app
from app.providers.base import iso_utc
from tests.fakes_empresa import ServicioFalso
from tests.fixtures import extremos as ex
from tests.test_cartera_revision9 import Servicio, _cliente, _historico, _params
from tests.test_vigilancia_correo import EN_SESION, pasada  # noqa: F401 — `pasada` es un fixture

UTC = timezone.utc


def _pedir(session_factory, service, *urls):
    c = _cliente(session_factory, service)
    try:
        return [c.get(u).json() for u in urls]
    finally:
        app.dependency_overrides.clear()


def _lote(session_factory, symbol: str, coste: float, stop: float | None, *, provisional: bool | None = None,
          dias: int = 30, moneda: str = "USD") -> None:
    with session_factory() as s:
        inst = s.query(Instrument).filter_by(symbol=symbol).one_or_none()
        if inst is None:
            inst = Instrument(symbol=symbol, name=symbol, sector="Consumer Staples", currency=moneda)
            s.add(inst)
            s.flush()
        s.add(Position(instrument_id=inst.id, quantity=10, cost_basis=coste, stop=stop, stop_provisional=provisional,
                       opened_at=datetime.now(UTC) - timedelta(days=dias)))
        s.commit()


def _lista(senales: list[dict], as_of: datetime) -> dict:
    """Una lista del día guardada con la forma que acepta Explorar (`_PAYLOAD_KEYS`)."""
    return {"signals": senales, "shortlist": {"ideas": [], "sizing": {"recortes": []}}, "counts": {},
            "thresholds": {}, "sectors": [], "scored": len(senales), "requested": len(senales),
            "complete": True, "as_of": iso_utc(as_of), "market": DEFAULT_MARKET}


def _senal(symbol: str, cierre: float, fecha: datetime, score: float = 0.1) -> dict:
    return {"symbol": symbol, "score": score, "context": {"sector_name": "Consumer Staples"},
            "price": {"last": cierre, "estado": "valido", "source": "yfinance", "as_of": iso_utc(fecha)},
            "decision": {"action": "mantener", "owned": True}}


# ---------------------------------------------------------------------------
# 1. Sin ninguna cotización, el cierre de la lista no da «por encima»
# ---------------------------------------------------------------------------

AHORA = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
CIERRE = {"precio": 117.0, "fuente": "cierre_de_la_lista", "estado": "valido", "proveedor": "yfinance",
          "fecha": "2026-11-27T21:00:00+00:00"}
LOTE = {"stop": 110.0, "stop_fijado_al_abrir": True, "abierto_en": AHORA - timedelta(days=30)}


def test_sin_cotizacion_el_cierre_de_la_lista_deja_el_stop_sin_comprobar_y_lo_cita():
    e = estado_del_stop([CIERRE], [LOTE], AHORA, "USD")
    assert (e["estado"], e["elegido"]) == ("sin_comprobar", CIERRE)
    assert e["motivo"] == "solo el último cierre de la lista, 117,00 USD el 27 nov 2026: sin cotización de ahora"
    # Sin fecha también se dice, y vale igual (fail-safe: puede ser de después de abrir).
    sin_fecha = estado_del_stop([{**CIERRE, "fecha": None}], [LOTE], AHORA, "USD")
    assert sin_fecha["motivo"] == "solo el último cierre de la lista, 117,00 USD, sin fecha: sin cotización de ahora"
    # Viejo (la lista caducada), lo mismo: no hay cotización de ahora.
    assert estado_del_stop([{**CIERRE, "estado": "viejo"}], [LOTE], AHORA, "USD")["estado"] == "sin_comprobar"


def test_ese_cierre_sigue_pudiendo_perforar_y_la_cotizacion_sigue_probando():
    assert estado_del_stop([{**CIERRE, "precio": 109.0}], [LOTE], AHORA)["estado"] == "perforado"
    assert estado_del_stop([{**CIERRE, "precio": 110.0}], [LOTE], AHORA)["estado"] == "perforado"  # en el stop
    cotizacion = {"precio": 120.0, "fuente": "cotizacion", "estado": "valido", "proveedor": "finnhub",
                  "fecha": iso_utc(AHORA)}
    con_cotizacion = estado_del_stop([cotizacion, CIERRE], [LOTE], AHORA)
    assert (con_cotizacion["estado"], con_cotizacion["elegido"]) == ("por_encima", cotizacion)


def test_inicio_mi_cartera_la_fila_la_ficha_y_explorar_lo_dicen_igual(session_factory):
    """KO, coste 120 y stop 110; ninguna fuente cotiza y la lista cerró a 117. El
    repaso de `/api/portfolio` (Inicio y la línea de Mi cartera), la fila del lote,
    la ficha y Explorar (`vencida=aceptar`, la lista que enseña al abrir) decían
    «por encima» con ese cierre; ahora, todos, «sin comprobar» con el mismo motivo."""
    ahora = datetime.now(UTC)
    sv = ServicioFalso(ahora)
    sv.empresa("KO", precio=117.0, score=None)
    del sv.quotes["KO"]  # sin cotización en ninguna fuente
    cerrada = ahora - timedelta(hours=3)
    sv.cache.set("daily_picks", parametros_lista_diaria(DEFAULT_MARKET), _lista([_senal("KO", 117.0, cerrada)], cerrada))
    _lote(session_factory, "KO", 120.0, 110.0)

    cartera, ficha, explorar = _pedir(session_factory, sv, "/api/portfolio",
                                      "/api/empresa/KO/analisis?pares=false&congelar=false",
                                      f"/api/signals/today?market={DEFAULT_MARKET}&vencida=aceptar")
    from app.formato import ZONA_MERCADO, fmt_fecha

    motivo = (f"solo el último cierre de la lista, 117,00 USD el {fmt_fecha(cerrada, zona=ZONA_MERCADO)}: "
              "sin cotización de ahora")
    for repaso in (cartera["repaso"], ficha["repaso"], explorar["cartera"]):
        (ko,) = repaso["posiciones"]
        assert (ko["estado"], ko["precio"], ko["precio_fuente"], ko["motivo"]) == (
            "sin_comprobar", 117.0, "cierre_de_la_lista", motivo)
    (fila,) = cartera["positions"]
    assert (fila["stop_estado"], fila["stop_motivo"], fila["stop_perforado"]) == ("sin_comprobar", motivo, None)


def test_los_correos_de_la_vigilancia_tambien(pasada):  # noqa: F811 — fixture
    """La vigilancia avisa de un stop sin comprobar tras varias pasadas, con el
    motivo del repaso. Con el cierre de la lista por encima y sin cotización era
    «por encima» y no avisaba nunca."""
    from app import avisos as av

    with pasada.factory() as s:
        ex._posicion(s, ex._instrumento(s, "KO", "Consumer Staples"), 10, 120.0, 110.0)
        s.commit()
    cerrada = EN_SESION - timedelta(hours=18)
    pasada.servicio.cache.set("daily_picks", parametros_lista_diaria(DEFAULT_MARKET),
                              _lista([_senal("KO", 117.0, cerrada)], cerrada))
    for i in range(av.UMBRAL_SIN_COMPROBAR):
        salida = pasada.correr(EN_SESION + timedelta(minutes=15 * i))
    assert salida["stops"]["sin_comprobar"] == 1
    (titulo, cuerpo), = pasada.escritorio
    assert titulo == "Stop de KO: no se puede comprobar"
    assert "solo el último cierre de la lista, 117,00 USD el 30 nov 2026: sin cotización de ahora" in cuerpo


# ---------------------------------------------------------------------------
# 7. El stop por clase de un lote abierto sin histórico es provisional
# ---------------------------------------------------------------------------


def test_abierta_sin_historico_el_stop_es_provisional_y_se_recalcula_al_llegar_el_historico(session_factory):
    """Sin histórico al abrir, el punto medio de su clase (83,50 con coste 100)
    quedaba congelado como «fijado al abrir»: con el histórico ya no se podía
    bajar al medido (revisión 9)."""
    service = Servicio(CacheStore(session_factory))  # no sirve histórico: no hay con qué medir
    c = _cliente(session_factory, service)
    try:
        creada = c.post("/api/portfolio/positions", json={"symbol": "NEW", "quantity": 10, "cost_basis": 100.0}).json()
        assert (creada["stop_por_clase"], creada["stop_provisional"]) == (True, True)
        with session_factory() as s:
            lote = s.query(Position).one()
            assert (lote.stop, lote.stop_provisional) == (83.5, True)
        fila = c.get("/api/portfolio").json()["positions"][0]
        assert (fila["stop"], fila["stop_fijado_al_abrir"], fila["stop_por_clase"], fila["stop_provisional"]) == (
            83.5, False, True, True)

        # Llega el histórico: el stop se recalcula desde el coste con la regla de siempre.
        historia = _historico(11, sigma=0.008)
        service.cache.set("price_history", _params("NEW"), {"bars": historia})
        medido = redondear_precio(100.0 * (1 - _stop_pct(vol_diaria_pct([b["close"] for b in historia])) / 100))
        assert medido != 83.5
        fila = c.get("/api/portfolio").json()["positions"][0]
        assert (fila["stop"], fila["stop_fijado_al_abrir"], fila["stop_por_clase"], fila["stop_provisional"]) == (
            medido, False, False, True)
        # El repaso de Hoy, Inicio y Mi cartera lo marca igual.
        repaso = c.get("/api/portfolio").json()["repaso"]["posiciones"][0]
        assert (repaso["stop"], repaso["stop_provisional"], repaso["lotes_provisionales"]) == (medido, True, 1)
    finally:
        app.dependency_overrides.clear()


def test_el_provisional_se_puede_fijar_por_debajo_y_entonces_queda_fijado(session_factory):
    """«Fijar stop» no dejaba bajar el punto medio de la clase al medido: era un
    stop fijado. Provisional, sí; y una vez fijado, ya no se baja."""
    c = _cliente(session_factory, Servicio(CacheStore(session_factory)))
    try:
        pid = c.post("/api/portfolio/positions", json={"symbol": "NEW", "quantity": 10, "cost_basis": 100.0}).json()["id"]
        r = c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 80.0})
        assert r.status_code == 200 and r.json()["anterior"] is None
        with session_factory() as s:
            lote = s.get(Position, pid)
            assert (lote.stop, lote.stop_provisional) == (80.0, False)
        assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 79.0}).status_code == 409
        fila = c.get("/api/portfolio").json()["positions"][0]
        assert (fila["stop"], fila["stop_fijado_al_abrir"], fila["stop_provisional"]) == (80.0, True, False)
    finally:
        app.dependency_overrides.clear()


def test_los_ya_guardados_se_deducen_del_valor_y_los_nuevos_lo_dicen():
    # Guardado con la rejilla (desde el 20 oct) o con `round(…, 4)` (del 30 sep al 20 oct).
    assert stop_guardado(83.5, 100.0, "accion") == {"stop": None, "provisional": True}
    assert round(57.3 * 0.835, 4) != redondear_precio(57.3 * 0.835)
    assert stop_guardado(round(57.3 * 0.835, 4), 57.3, "accion")["provisional"] is True
    assert stop_guardado(125.0, 200.0, "cripto")["provisional"] is True  # 37,5 % en cripto
    # Cualquier otro valor guardado es un stop fijado.
    assert stop_guardado(83.4, 100.0, "accion") == {"stop": 83.4, "provisional": False}
    # Un lote nuevo dice lo que es: medido (o fijado a mano) justo en el punto medio, fijado.
    assert stop_guardado(83.5, 100.0, "accion", provisional=False) == {"stop": 83.5, "provisional": False}
    assert stop_guardado(70.0, 100.0, "accion", provisional=True)["provisional"] is True


def test_el_motor_decide_con_el_provisional_recalculado_y_la_traza_lo_dice(session_factory):
    _lote(session_factory, "KO", 100.0, 83.5)  # guardado antes de la columna: se deduce
    with session_factory() as s:
        posicion = posiciones_para_decidir(s)["KO"]
    assert (posicion["stop"], posicion["stop_provisional"]) == (None, True)

    d = decide({"score": 0.1}, {"last": 90.0, "sma200": 80.0}, posicion)  # sin volatilidad: punto medio
    regla = next(r for r in d["reglas"] if r["id"] == "stop_perforado")
    assert "provisional" in regla["regla"] and regla["datos"]["provisional"] is True
    assert (d["levels"]["stop"], d["levels"]["stop_fijado_al_abrir"], d["levels"]["stop_provisional"]) == (
        83.5, False, True)
    assert any(r.startswith("El stop de esta posición es provisional") and "punto medio de su clase" in r
               for r in d["reasons"])
    assert not any("se abrió antes de que el stop se fijara" in r for r in d["reasons"])
    # Con volatilidad, recalculado y dicho.
    medido = decide({"score": 0.1}, {"last": 90.0, "sma200": 80.0, "daily_vol_pct": 1.0}, posicion)
    assert medido["levels"]["stop"] == redondear_precio(100.0 * (1 - _stop_pct(1.0) / 100))
    assert any(r.startswith("El stop de esta posición era provisional") for r in medido["reasons"])


def test_el_correo_dice_que_el_stop_es_provisional():
    from app.avisos import _descripcion_del_stop

    fila = {"stop": 83.5, "stop_fijado_al_abrir": False, "stop_por_clase": True, "stop_provisional": True}
    assert _descripcion_del_stop(fila).startswith("provisional: el punto medio de su clase")
    assert "era provisional" in _descripcion_del_stop({**fila, "stop_por_clase": False})


# ---------------------------------------------------------------------------
# 15. Stops guardados fuera de la rejilla: leídos en ella, del lado que protege
# ---------------------------------------------------------------------------


def test_la_rejilla_hacia_el_lado_que_protege():
    assert stop_en_rejilla(92.3456, 110.0) == 92.35
    assert stop_en_rejilla(0.123456, 1.0) == 0.1235  # cuatro cifras significativas bajo 1
    assert stop_en_rejilla(120.004, 100.0) == 120.01  # sobre el coste (subido para asegurar beneficio)
    # Un stop bajo el coste no se convierte en uno en el coste: como al abrir.
    assert stop_en_rejilla(99.995, 100.0) == 99.995
    assert stop_en_rejilla(92.35, 110.0) == 92.35  # ya en la rejilla, igual
    assert stop_guardado(92.3456, 110.0) == {"stop": 92.35, "provisional": False}


class Cotiza(Servicio):
    def __init__(self, cache, precio: float):
        super().__init__(cache)
        self.precio = precio

    def get(self, data_type, **kw):
        if data_type == "quote":
            return {"symbol": kw["symbol"], "price": self.precio, "currency": "USD", "source": "finnhub",
                    "as_of": iso_utc(), "estado": "valido"}
        return super().get(data_type, **kw)


def test_un_stop_guardado_con_cuatro_decimales_se_compara_y_se_escribe_en_la_rejilla(session_factory):
    """Un lote del 30 sep al 20 oct guardó 92,3456. A 92,35, la fila decía «por
    encima» (92,35 > 92,3456) y el repaso escribía el stop como 92,34: un precio
    por encima del stop escrito… y por debajo del leído hacia arriba. Ahora el
    stop es 92,35 en la comparación y en pantalla, y a 92,35 está perforado."""
    _lote(session_factory, "KO", 110.0, 92.3456)
    (cartera,) = _pedir(session_factory, Cotiza(CacheStore(session_factory), 92.35), "/api/portfolio")
    (fila,), (repaso,) = cartera["positions"], cartera["repaso"]["posiciones"]
    assert (fila["stop"], fila["stop_fijado_al_abrir"], fila["stop_estado"]) == (92.35, True, "perforado")
    assert (repaso["stop"], repaso["estado"]) == (92.35, "perforado")
    with session_factory() as s:
        assert posiciones_para_decidir(s)["KO"]["stop"] == 92.35
        assert s.query(Position).one().stop == 92.3456  # sin migración que reescriba lo guardado


def test_fijar_stop_compara_con_el_stop_leido_en_la_rejilla(session_factory):
    _lote(session_factory, "KO", 110.0, 92.3456)
    c = _cliente(session_factory, Servicio(CacheStore(session_factory)))
    try:
        with session_factory() as s:
            pid = s.query(Position).one().id
        rechazo = c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 92.34})
        assert rechazo.status_code == 409 and "de 92,35 a 92,34" in rechazo.json()["detail"]
        assert c.post(f"/api/portfolio/positions/{pid}/stop", json={"stop": 92.35}).status_code == 200
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 8. M3: Hoy recalcula en cada visita lo que depende de la cartera
# ---------------------------------------------------------------------------

HOY = f"/api/signals/today?market={DEFAULT_MARKET}&budget=600"


class ListaContada(ex.ServicioLista):
    """La lista sintética, contando cuántas veces se puntúa el universo."""

    def __init__(self):
        super().__init__("a_favor")
        self.puntuaciones = 0

    def get(self, data_type, **kwargs):
        self.puntuaciones += data_type == "bulk_momentum"
        return super().get(data_type, **kwargs)


@pytest.fixture
def hoy(session_factory):
    service = ListaContada()

    def override_session():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_llm] = lambda: None
    with TestClient(app) as c:
        yield c, service
    app.dependency_overrides.clear()


def _fila(data: dict, symbol: str) -> dict:
    return next(s for s in data["signals"] if s["symbol"] == symbol)


def test_la_lista_cacheada_se_sirve_con_la_cartera_de_ahora_sin_volver_a_puntuar(hoy, session_factory):
    """La lista se cachea 6 h con la cartera y el efectivo de cuando se puntuó, y
    Hoy solo decía qué había cambiado (`lista_desfasada`): una idea comprada
    después seguía siendo una idea con su tamaño, el efectivo anotado no movía el
    tamaño y una posición cerrada seguía diciendo «Vender»."""
    c, service = hoy
    calculada = c.get(HOY).json()
    assert calculada["complete"] and calculada["shortlist"]["ideas"]
    idea = calculada["shortlist"]["ideas"][0]
    assert calculada["shortlist"]["sizing"]["base_cartera"] == "invertido"
    puntuaciones = service.puntuaciones

    # La compras después de puntuar, y anotas efectivo.
    with session_factory() as s:
        ex._posicion(s, ex._instrumento(s, idea["symbol"], idea["context"]["sector_name"]), 10,
                     idea["price"]["last"], round(idea["price"]["last"] * 0.9, 2))
        s.add(CashBalance(moneda="USD", importe=100_000.0, as_of=datetime.now(UTC) - timedelta(minutes=1),
                          registrado_en=datetime.now(UTC) - timedelta(minutes=1)))
        s.commit()
    data = c.get(HOY).json()
    assert data["cached"] is True and service.puntuaciones == puntuaciones, "no se vuelve a puntuar"
    assert "lista_desfasada" not in data and "huella_cartera" not in data
    decision = _fila(data, idea["symbol"])["decision"]
    assert decision["owned"] is True and decision["action"] in ("mantener", "reducir", "vender")
    assert idea["symbol"] not in [i["symbol"] for i in data["shortlist"]["ideas"]]
    sizing = data["shortlist"]["sizing"]
    assert (sizing["base_cartera"], sizing["efectivo"]["usd"]) == ("capital", 100_000.0)
    assert idea["symbol"] in sizing["cartera_actual"]
    # La puntuación y el precio, los de la caché.
    assert _fila(data, idea["symbol"])["score"] == _fila(calculada, idea["symbol"])["score"]

    # La cierras: su decisión vuelve a ser la de comprar.
    with session_factory() as s:
        s.query(Position).one().closed_at = datetime.now(UTC)
        s.commit()
    data = c.get(HOY).json()
    assert _fila(data, idea["symbol"])["decision"]["owned"] is False
    assert idea["symbol"] in [i["symbol"] for i in data["shortlist"]["ideas"]]
    assert service.puntuaciones == puntuaciones


def test_tambien_la_caducada_que_se_sirve_al_momento(hoy, session_factory):
    """`vencida=aceptar` sirve la última lista guardada sin puntuar: también con
    lo que depende de la cartera recalculado."""
    c, service = hoy
    calculada = c.get(HOY).json()
    idea = calculada["shortlist"]["ideas"][0]
    params = parametros_lista_diaria(DEFAULT_MARKET)
    guardada = service.cache.get("daily_picks", params)
    service.cache.guardar_vencida("daily_picks", params, guardada, datetime.now(UTC) - timedelta(hours=9), 9 * 3600)
    service.cache.invalidate("daily_picks", params)
    puntuaciones = service.puntuaciones
    with session_factory() as s:
        ex._posicion(s, ex._instrumento(s, idea["symbol"], idea["context"]["sector_name"]), 10,
                     idea["price"]["last"], round(idea["price"]["last"] * 0.9, 2))
        s.commit()
    vieja = c.get(f"/api/signals/today?market={DEFAULT_MARKET}&vencida=aceptar").json()
    assert vieja["estado"] == "viejo" and service.puntuaciones == puntuaciones
    assert _fila(vieja, idea["symbol"])["decision"]["owned"] is True
    assert idea["symbol"] not in [i["symbol"] for i in vieja["shortlist"]["ideas"]]


def test_inicio_y_mi_cartera_leen_la_misma_decision_recalculada(hoy, session_factory):
    """El repaso de `/api/portfolio` (Inicio, Mi cartera, la ficha) lleva las filas
    de la lista guardada de lo que tienes: con la decisión de cuando se puntuó,
    una idea comprada después era «Comprar» en Inicio y una posición en Explorar."""
    from app.contexto_cartera import repaso_con_la_lista_guardada

    c, service = hoy
    idea = c.get(HOY).json()["shortlist"]["ideas"][0]
    with session_factory() as s:
        ex._posicion(s, ex._instrumento(s, idea["symbol"], idea["context"]["sector_name"]), 10,
                     idea["price"]["last"], round(idea["price"]["last"] * 0.9, 2))
        s.commit()
    explorar = _fila(c.get(HOY).json(), idea["symbol"])["decision"]
    with session_factory() as s:
        (senal,) = repaso_con_la_lista_guardada(s, service)["senales"]
    assert senal["decision"] == explorar and senal["decision"]["owned"] is True


def test_sin_posiciones_ni_cambios_la_lista_servida_es_la_calculada(hoy):
    """Recalcular al servir no cambia nada si nada cambió: la recién calculada y
    la cacheada dicen lo mismo (el golden de `hoy` es la de `_today`)."""
    c, _ = hoy
    calculada, cacheada = c.get(HOY).json(), c.get(HOY).json()
    assert cacheada["cached"] is True
    assert cacheada["shortlist"] == calculada["shortlist"]
    assert [s["decision"] for s in cacheada["signals"]] == [s["decision"] for s in calculada["signals"]]
