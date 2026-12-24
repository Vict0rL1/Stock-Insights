"""Un stop sin fijar no cambia de estado porque falte un dato (revisión del 24 dic,
AVISOS-2), ni uno recién anotado porque la bolsa esté cerrada (PROVEEDORES-2)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app import avisos as av
from app.analysis.decision import _stop_pct, vol_diaria_pct
from app.cache.cache import CacheStore
from app.main import app
from app.providers.router import AllProvidersFailedError
from tests.fakes_empresa import ServicioFalso
from tests.test_cartera_revision9 import _cliente
from tests.test_vigilancia_correo import _cotiza, _cuerpo, _posicion, pasada, smtp  # noqa: F401 — fixtures

UTC = timezone.utc
LUNES = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def _barras(fin: datetime, vol_pct: float, n: int = 252) -> list[dict]:
    barras, precio = [], 100.0
    for i in range(n):
        precio *= 1 + (vol_pct / 100) * (1 if i % 2 else -1)
        barras.append({"ts": (fin - timedelta(days=n - i)).date().isoformat(), "close": round(precio, 4)})
    return barras


def _stop(vol_pct: float) -> float:
    """El de un lote con coste 100 y ese histórico."""
    return round(100 * (1 - _stop_pct(vol_diaria_pct([b["close"] for b in _barras(LUNES, vol_pct)])) / 100), 2)


@pytest.fixture
def escena(pasada, monkeypatch):  # noqa: F811
    """KO con coste 100 y sin stop fijado, con la caché de verdad y su reloj."""
    from app import mantenimiento

    reloj = {"ahora": LUNES}
    servicio = pasada.servicio
    servicio.cache = CacheStore(pasada.factory, now=lambda: reloj["ahora"])
    # `mantener` limpia la caché con el reloj de verdad.
    monkeypatch.setattr(mantenimiento, "CacheStore", lambda f: servicio.cache)
    original, vol = servicio.get, {"pct": 0.8}

    def get(tipo, **kw):
        if tipo != "price_history":
            return original(tipo, **kw)
        servicio.llamadas.append((tipo, kw))
        guardado = servicio.cache.get(tipo, kw)
        if guardado is None:
            if vol["pct"] is None:
                raise AllProvidersFailedError(tipo, {"yfinance": "HTTP 503"})
            guardado = {"bars": _barras(reloj["ahora"], vol["pct"]), "as_of": reloj["ahora"].isoformat()}
            servicio.cache.set(tipo, kw, guardado)
        return guardado

    monkeypatch.setattr(servicio, "get", get)

    def corre(cuando, precio, vol_pct=0.8, **kw):
        reloj["ahora"], vol["pct"] = cuando, vol_pct
        _cotiza(servicio, "KO", precio)
        pasada.escritorio.clear()
        salida = pasada.correr(cuando, **kw)
        return salida, [t for t, _ in pasada.escritorio]

    _posicion(pasada.factory, "KO", 100.0, None)
    return corre, servicio


def test_un_dia_sin_abrir_la_ficha_no_levanta_un_stop_perforado(escena, smtp):  # noqa: F811
    """El stop medido es 92 y KO está a 88. Pasadas 24 h sin que nadie bajara el
    histórico, el stop volvía a 83,50 y el correo decía «por encima de su stop»."""
    corre, servicio = escena
    assert _stop(0.8) == 92.0
    assert corre(LUNES, 88.0)[1] == ["Stop perforado: KO"]
    salida, avisos = corre(LUNES + timedelta(days=2), 88.0)
    assert avisos == [] and salida["stops"]["perforadas"] == 1  # ni se levanta ni se repite
    corre(datetime(2026, 12, 2, 21, 15, tzinfo=UTC), 88.0)
    resumen = smtp.enviados[-1]
    assert "1 stop perforado" in resumen["Subject"]
    assert "stop 92,00\u00a0USD, recalculado desde el coste (no se fijó al abrir)" in _cuerpo(resumen)


def test_sin_conseguir_el_historico_no_se_afirma_que_este_por_encima(escena, smtp):  # noqa: F811
    corre, servicio = escena
    corre(LUNES, 88.0)
    salida, _ = corre(LUNES + timedelta(days=2), 88.0, vol_pct=None)
    assert salida["stops"] == {"posiciones": 1, "perforadas": 0, "sin_comprobar": 1, "error": None}
    corre(datetime(2026, 12, 2, 21, 15, tzinfo=UTC), 88.0, vol_pct=None)
    texto = _cuerpo(smtp.enviados[-1])
    assert "KO · SIN COMPROBAR: sin histórico con que medir su stop: 83,50\u00a0USD es solo el punto medio de su clase, " \
           "y el último medido (92,00\u00a0USD) sigue por encima del precio." in texto
    # No se rearmó: al volver el histórico no se repite el aviso. Si recupera, sí.
    assert corre(LUNES + timedelta(days=3), 88.0)[1] == []
    corre(LUNES + timedelta(days=3, hours=1), 95.0)
    assert corre(LUNES + timedelta(days=3, hours=2), 88.0)[1] == ["Stop perforado: KO"]


def test_un_stop_que_se_recalcula_cada_dia_no_avisa_cada_dia(escena):
    """86,1 → 86,0 → 85,8: nadie lo ha cambiado."""
    corre, _ = escena
    stops = [_stop(v) for v in (1.50, 1.52, 1.56)]
    assert len(set(stops)) == 3
    avisos = [corre(LUNES + timedelta(days=d), 80.0, vol_pct=v)[1] for d, v in enumerate((1.50, 1.52, 1.56))]
    assert avisos == [["Stop perforado: KO"], [], []]


def test_con_solo_cache_no_se_descarga(escena):
    corre, servicio = escena
    corre(LUNES, 88.0, solo_cache=True)
    assert servicio.llamadas == []


def test_un_stop_que_cambiaste_si_vuelve_a_avisar():
    previo = {"stop": 90.0, "seguidas": 0, "atasco_avisado_en": None}
    fila = {"estado": "perforado", "stop": 95.0, "stop_fijado_al_abrir": True}
    assert av.transicion_del_stop(previo, fila, LUNES)[1] == ["perforado"]
    nuevo, avisos = av.transicion_del_stop(previo, {**fila, "stop_fijado_al_abrir": False}, LUNES)
    assert avisos == [] and nuevo["stop"] == 90.0  # el que se avisó


# --- Anotada con la bolsa cerrada ------------------------------------------------------------


@pytest.mark.parametrize("obtenido, estado", [
    (timedelta(0), "perforado"),  # la cotización de ahora, aunque sea del cierre del viernes
    (timedelta(hours=-1), "sin_comprobar"),  # una rescatada de antes de comprar no dice nada
])
def test_anotada_el_domingo_la_cotizacion_de_ahora_cuenta(session_factory, obtenido, estado):
    """AAPL a 400 con el stop en 380 y el último cruce, del viernes, a 342,43."""
    ahora = datetime.now(UTC)
    servicio = ServicioFalso(ahora).empresa("AAPL", precio=342.43, score=None)
    servicio.quotes["AAPL"].update(as_of=(ahora - timedelta(hours=40)).isoformat(),
                                   fetched_at=(ahora + obtenido).isoformat())
    c = _cliente(session_factory, servicio)
    try:
        assert c.post("/api/portfolio/positions", json={
            "symbol": "AAPL", "quantity": 1, "cost_basis": 400, "stop": 380}).status_code == 200
        r = c.get("/api/portfolio").json()
    finally:
        app.dependency_overrides.clear()
    assert r["positions"][0]["stop_estado"] == estado == r["repaso"]["posiciones"][0]["estado"]
