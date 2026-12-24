"""Lo que quedaba entre los arreglos de la revisión del 24 dic.

Nueve zonas se arreglaron a la vez y cada una dio por supuesto algo de la otra: quién
sabe si la lista de desdoblamientos llega hasta hoy, qué factor lleva cada cifra, en qué
escala está un histórico guardado. Cada prueba cita lo que se veía."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import analisis_empresa, desdoblamientos, expectativas
from app.analysis.decision import decide
from app.cache.cache import CacheStore, MarketDataService
from app.db.models import EarningsAnalysis
from app.providers.router import SIN_CUOTA, AllProvidersFailedError
from app.routers import theses
from tests.fakes_empresa import AHORA
from tests.test_cartera_desdoblamientos import EN_JUNIO, _lote, cartera  # noqa: F401 — fixture
from tests.test_earnings_comparar import _guardar, montar  # noqa: F401 — fixture
from tests.test_escala_de_las_cuentas import BOOKING, NETFLIX, Servicio, pedir  # noqa: F401 — fixture

UTC = timezone.utc


class ConLaCopiaDeAyer(Servicio):
    """Yahoo no contesta y la caché sirve la última lista, marcada como vieja."""

    def get(self, tipo, params=None, **kw):
        r = super().get(tipo, params, **kw)
        return {**r, "estado": "viejo", "fetched_at": "2026-12-14T20:00:00+00:00"} if tipo == "splits" and r else r


# --- Saber si la lista llega hasta hoy -----------------------------------------------------


def test_la_copia_de_ayer_no_da_un_per_como_bueno(session_factory, pedir):  # noqa: F811
    """Con un 25×1 de esta mañana y Yahoo caído, la ficha daba un PER de 0,93, «válido»."""
    cuentas, _, precio = BOOKING
    sv = ConLaCopiaDeAyer(cuentas, [], precio)
    with session_factory() as s:
        a = analisis_empresa.analizar("X", sv, s, ahora=AHORA, con_pares=False)
    assert a["valoracion"]["pe"]["valor"] is None and "se ha desdoblado" in a["valoracion"]["pe"]["motivo"]
    assert a["fundamentales"]["desdoblamientos_sin_comprobar"] is True
    r = pedir(sv).post("/api/valuation/X")
    assert r.status_code == 422 and "se ha desdoblado" in r.json()["detail"]
    assert pedir(sv).get("/api/stocks/X/financials").json()["desdoblamientos_sin_comprobar"] is True


def test_lo_que_la_copia_si_sabe_se_ajusta_igual():
    """No se tira: el 25×1 de abril ya estaba en la lista de ayer."""
    cuentas, splits, precio = BOOKING
    c = desdoblamientos.cuentas_de_hoy(ConLaCopiaDeAyer(cuentas, splits, precio), "X", cuentas)
    assert c["periods"][-1]["eps_diluted"] == pytest.approx(161.0 / 25) and c["desdoblamientos_sin_comprobar"] is True


@pytest.mark.parametrize("motivos, recuerda", [({"yfinance": SIN_CUOTA}, False), ({"yfinance": "HTTP 503"}, True)])
def test_quedarse_sin_cuota_un_minuto_no_dura_un_cuarto_de_hora(session_factory, motivos, recuerda):
    llamadas = []

    def fetch(tipo, **kw):
        llamadas.append(tipo)
        raise AllProvidersFailedError(tipo, motivos)

    sv = MarketDataService(SimpleNamespace(fetch=fetch), CacheStore(session_factory))
    for _ in range(2):
        with pytest.raises(AllProvidersFailedError):
            sv.get("splits", symbol="AAA")
    assert len(llamadas) == (1 if recuerda else 2)


# --- Una escisión no es un desdoblamiento ---------------------------------------------------

FEDEX = [{"fecha": "2026-11-20", "factor": 1.241}]


def test_el_bpa_publicado_antes_de_una_escision_se_guarda_como_se_publico():
    """5,00 se guardaba como 4,03 en una fila que no se corrige, y salía «deterioro»."""
    trimestre = {"end_date": "2026-09-30", "filed_at": "2026-10-28", "eps_diluted": 5.0, "shares_outstanding": 240e6}
    sv = SimpleNamespace(get=lambda *_, **__: {"quarters": [trimestre], "as_of": "2026-12-10T12:00:00+00:00"})
    ahora = datetime(2026, 12, 10, 12, tzinfo=UTC)
    (q,) = expectativas._trimestres(sv, "FDX", ahora, FEDEX)
    assert q["eps_diluted"] == 5.0
    (q,) = expectativas._trimestres(sv, "FDX", ahora, [{"fecha": "2026-11-20", "factor": 10.0}])
    assert q["eps_diluted"] == 0.5


def test_tras_una_escision_la_valoracion_no_habla_de_un_adr(pedir):  # noqa: F811
    """Con el factor de Corteva decía «las acciones del filing (8,5 mil M)» y «suele ser un ADR»."""
    cuentas = NETFLIX[0]
    escision = [{"fecha": "2026-06-01", "factor": 6.665}]
    r = pedir(Servicio(cuentas, escision, 50.0, capitalizacion=50.0 * 320e6)).post("/api/valuation/X")
    assert r.status_code == 200, r.text
    aviso = r.json()["aviso_acciones"]
    assert "una escisión u otra operación" in aviso and "orientativos" in aviso and "ADR" not in aviso
    r = pedir(Servicio(cuentas, escision, 50.0, capitalizacion=5e12)).post("/api/valuation/X")
    assert r.status_code == 422 and "acciones del filing (320 M)" in r.json()["detail"].replace("\u00a0", " ")


# --- El día de un desdoblamiento ------------------------------------------------------------


def _historia(bajado, cierre):
    return {"as_of": bajado, "bars": []}, [{"ts": "2026-12-23", "close": cierre, "high": cierre}]


@pytest.mark.parametrize("splits, cotizacion, cierre, dudoso", [
    ([{"fecha": "2024-06-10", "factor": 10.0}], 90.0, 90.0, False),  # la media, en la escala del precio
    (AllProvidersFailedError("splits", {"yfinance": "HTTP 503"}), 90.0, 900.0, True),  # no se sabe: ni «perdida»
    (AllProvidersFailedError("splits", {"yfinance": "HTTP 503"}), 880.0, 900.0, False),  # nada que haga dudar
])
def test_un_historico_de_antes_del_desdoblamiento_no_gira_la_tendencia(splits, cotizacion, cierre, dudoso):
    """A las 10:30, precio 90 frente a una media de 830: «Reducir», y en Inicio, «Mantener»."""
    def get(tipo, **_):
        if isinstance(splits, Exception):
            raise splits
        return {"splits": splits}

    historia, barras = _historia("2024-05-31T12:00:00+00:00", 900.0)
    salida, duda = analisis_empresa.barras_de_hoy(SimpleNamespace(get=get), "NVDA", historia, barras, cotizacion)
    assert (salida[-1]["close"], duda) == (cierre, dudoso)


def test_el_informe_no_cruza_un_historico_viejo_con_las_cuentas_de_hoy(pedir):  # noqa: F811
    """El BPA va ya en la escala nueva y el histórico, bajado antes del 25×1, en la vieja: la
    mediana de sus múltiplos salía 25 veces más alta."""
    cuentas, splits, precio = BOOKING
    hoy, bpa = AHORA.date(), 161.0 / 25
    barras = [{"ts": (hoy - timedelta(days=30 * k)).isoformat(), "close": 23.3 * bpa / 1.1 ** (k / 12) * 25}
              for k in range(48, -1, -1)]

    class DeAntes(Servicio):
        def get(self, tipo, params=None, **kw):
            r = super().get(tipo, params, **kw)
            return {**r, "as_of": "2026-04-01T12:00:00+00:00"} if tipo == "price_history" and r else r

    pe = pedir(DeAntes(cuentas, splits, precio, barras=barras)).get("/api/deep-dive/X").json()["valuation"]["multiples"]["pe"]
    assert 20 < pe["median"] < 30


def test_lo_escrito_antes_de_abrir_se_compara_en_su_escala(monkeypatch):
    """Una decisión anotada a las 9:00 UTC del día de un 10×1 salía «−90 %» hasta medianoche."""
    hoy = datetime.now(UTC)
    sv = SimpleNamespace(get=lambda tipo, **_: {"splits": [{"fecha": hoy.date().isoformat(), "factor": 10.0}]})
    monkeypatch.setattr(desdoblamientos, "ultima_apertura", lambda _: hoy.date())
    monkeypatch.setattr(theses, "_price_of", lambda *_: 112.0)
    creado = datetime(hoy.year, hoy.month, hoy.day, 0, 1, tzinfo=UTC)
    fila = theses._Hoy(sv).en_su_escala("NFLX", {"price_at_decision": 1120.0}, ("price_at_decision",), creado)
    assert fila["price_at_decision"] == 112.0 and "se desdobló 10×1" in fila["aviso_escala"]


# --- Lo que la traza no podía dar por comprobado ----------------------------------------------


def test_la_traza_no_da_por_comprobado_un_stop_en_otra_escala(cartera):  # noqa: F811
    """GE a 110 con el stop en 12 y un 1×10 sin conocer: el aviso decía «sin comprobar» y la
    regla de la misma ficha, «no cumplida», que es lo que se congela."""
    from app.contexto_cartera import posiciones_para_decidir

    _, servicio, factory = cartera
    servicio.cotiza("GE", 110.0)
    servicio.sin_yahoo = True
    _lote(factory, "GE", 100.0, 14.0, 12.0, registrado=EN_JUNIO, abierta=EN_JUNIO)
    with factory() as s:
        pos = posiciones_para_decidir(s, service=servicio)["GE"]
    senal, precio = {"symbol": "GE", "score": 0.1}, {"last": 110.0, "sma200": 100.0, "above_sma200": True}
    d = decide(senal, precio, position=pos)
    stop = next(r for r in d["reglas"] if r["id"] == "stop_perforado")
    assert stop["resultado"] == "desconocido" and d["action"] == "mantener"  # cambia la traza, no la acción
    assert any("No se pudo comprobar si se ha desdoblado" in r for r in d["reasons"])
    # Perforado sigue mandando.
    assert decide(senal, {**precio, "last": 11.0}, position=pos)["action"] == "vender"


def test_de_algo_que_ya_no_cotiza_y_no_tienes_se_dice_aunque_falte_la_puntuacion():
    """De Kenvue, «le falta la puntuación frente a su sector», como si fuera a llegar."""
    d = decide({"symbol": "KVUE"}, {"last": 17.2, "estado": "viejo", "ya_no_cotiza": True, "as_of": "2026-10-30T20:00:00+00:00"})
    assert d["action"] == "sin_datos" and d["ya_no_cotiza_desde"].startswith("2026-10-30")


# --- Un 8-K del que solo se leyó la portada ---------------------------------------------------


def test_una_portada_no_se_compara_ni_se_paga(montar, session_factory):  # noqa: F811
    c, _, llm = montar()
    _guardar(session_factory, "A-1", "2026-07-30", "8-K")
    _guardar(session_factory, "A-2", "2026-08-20", "8-K")
    with session_factory() as s:
        s.query(EarningsAnalysis).filter_by(accession_no="A-1").one().verificacion = {"documento": "comunicado"}
        # La comparación que se hizo entonces con esa portada.
        s.add(EarningsAnalysis(symbol="AAPL", kind="comparacion", form_type="8-K", accession_no="A-2", filed_at="2026-08-20",
                               source_url="u", doc_hash="x", datos={"resumen": "retira su previsión"}, model="m"))
        s.commit()
    h = c.get("/api/earnings/AAPL").json()
    cese = next(e for e in h["extracciones"] if e["accession_no"] == "A-2")
    assert cese["comparable_con"] is None and cese["analizado"] is False and h["comparaciones"] == []
    r = c.get("/api/earnings/AAPL/comparar?accession_no=A-2")
    assert r.status_code == 409 and "solo se leyó la portada" in r.json()["detail"]
    r = c.post("/api/earnings/AAPL/comparar", json={"accession_no": "A-2"}).json()
    assert r["disponible"] is False and "solo se leyó la portada" in r["nota"]
    # Releída por su comunicado, la comparación vieja sigue fuera: es de otro texto.
    with session_factory() as s:
        f = s.query(EarningsAnalysis).filter_by(accession_no="A-2", kind="extraccion").one()
        f.verificacion, f.doc_hash = {"documento": "comunicado"}, "otro"
        s.commit()
    assert c.get("/api/earnings/AAPL").json()["comparaciones"] == []


# --- La misma empresa escrita de dos formas ----------------------------------------------------


def test_la_ficha_reconoce_tu_berkshire_se_escriba_como_se_escriba(cartera):  # noqa: F811
    c, servicio, factory = cartera
    for forma in ("BRK.B", "BRK-B"):
        servicio.cotiza(forma, 585.0)
    _lote(factory, "BRK.B", 3.0, 470.0, 432.4, registrado=EN_JUNIO, abierta=EN_JUNIO)
    for forma in ("BRK-B", "BRK.B"):
        r = c.get(f"/api/empresa/{forma}/analisis?pares=false").json()
        assert r["analisis"]["symbol"] == "BRK.B" and r["analisis"]["decision"]["owned"] is True
        assert [p["symbol"] for p in r["repaso"]["posiciones"]] == ["BRK.B"]
