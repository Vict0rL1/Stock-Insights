"""Lo que se vio al usar la app con datos reales el 24-dic-2026 (base vacía, sin
claves, siete posiciones), que ningún doble había enseñado."""

from __future__ import annotations

import pytest

from app.analysis import portfolio_risk as pr
from app.analysis.risk_budget import presupuesto_de_riesgo
from app.db.models import Instrument
from app.etiquetas import nombre_de_pais
from app.formato import fmt_num
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.routers import portfolio as rp


class _Servicio:
    """Cada llamada a `get` consume la siguiente respuesta de su tipo."""

    def __init__(self, **respuestas):
        self.respuestas, self.pedidos, self.cache = respuestas, [], None

    def get(self, tipo, **kw):
        self.pedidos.append((tipo, kw.get("symbol")))
        r = self.respuestas[tipo]
        r = r.pop(0) if isinstance(r, list) else r
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def _sin_memoria_de_intentos(monkeypatch):
    monkeypatch.setattr(rp, "_perfil_intentado", {})


CAIDA = AllProvidersFailedError("profile", {"yfinance": "HTTP Error 401"})
APPLE = {"name": "Apple Inc.", "sector": "Technology", "currency": "USD"}


def test_el_perfil_que_no_llego_al_anotar_la_compra_se_vuelve_a_pedir(session_factory):
    """Con Yahoo dando 401 justo entonces, Apple se quedaba «Sin clasificar» para siempre."""
    with session_factory() as s:
        servicio = _Servicio(profile=[CAIDA, APPLE])
        apple = rp.get_or_create_instrument(s, "AAPL", servicio)
        assert apple.sector is None
        rp._completar_perfiles(s, servicio, [apple])
        s.expire_all()
        assert (apple.name, apple.sector) == ("Apple Inc.", "Technology")
        rp._completar_perfiles(s, servicio, [apple])  # ya está: no se pide más
        assert len(servicio.pedidos) == 2


def test_con_la_fuente_caida_la_cartera_no_insiste_en_cada_visita(session_factory):
    with session_factory() as s:
        servicio = _Servicio(profile=CAIDA)
        filas = [Instrument(symbol="AAPL"), Instrument(symbol="NVDA")]
        s.add_all(filas)
        s.commit()
        for _ in range(5):
            rp._completar_perfiles(s, servicio, filas)
        assert servicio.pedidos == [("profile", "AAPL"), ("profile", "NVDA")]  # uno por visita y hora


def test_una_cripto_sin_sector_no_se_vuelve_a_pedir(session_factory):
    with session_factory() as s:
        servicio = _Servicio(profile={"name": "Bitcoin USD", "sector": None, "currency": "USD"})
        btc = rp.get_or_create_instrument(s, "BTC-USD", servicio)
        rp._completar_perfiles(s, servicio, [btc])
        assert len(servicio.pedidos) == 1


def test_el_mismo_pais_de_dos_fuentes_es_una_sola_barra():
    servicio = _Servicio(profile=[{"country": "US"}, {"country": "United States"}, {"country": "Narnia"}, {}])
    paises = rp._paises(servicio, ["AAPL", "KO", "ASLAN", "X"], descargar=True)
    assert paises == {"AAPL": "Estados Unidos", "KO": "Estados Unidos", "ASLAN": "Narnia", "X": None}
    assert nombre_de_pais("") is None


def test_la_frase_y_el_recuadro_de_apuestas_dicen_lo_mismo():
    # Tres posiciones con 3,449… apuestas daban «3,5» arriba y «3,4» en la frase: aquí se
    # recorren correlaciones hasta cruzar un redondeo.
    for i in range(1, 200):
        rho = i / 200
        r = pr.numero_efectivo_de_apuestas([[1, rho, 0, 0], [rho, 1, 0, 0], [0, 0, 1, rho / 2], [0, 0, rho / 2, 1]])
        assert f"se comportan como {fmt_num(r['apuestas_efectivas'], 1)} apuestas" in r["nota"]


def test_sin_sector_no_es_un_grupo_que_caiga_junto():
    posiciones = [{"symbol": s, "market_value": 5000.0, "price": 100.0, "stop": 90.0, "sector": "Sin clasificar"}
                  for s in ("AAPL", "SPY")]
    avisos = " ".join(presupuesto_de_riesgo(posiciones, 10_000.0)["avisos"])
    assert "sin sector conocido" in avisos and "caen juntas" not in avisos


def test_un_etf_sin_mirar_no_es_una_cartera_sin_etf():
    servicio = _Servicio(etf_data=[AllProvidersFailedError("etf_data", {"yfinance": "HTTP 401"}),
                                   DataNotFoundError("no es un ETF")])
    holdings, sin_mirar = rp._composicion_de_etfs(servicio, ["SPY", "KO"], descargar=True)
    assert (holdings, sin_mirar) == ({}, ["SPY"])
    nota = pr.look_through_etf([{"symbol": "SPY", "peso_pct": 50.0}], holdings, sin_mirar)["nota"]
    assert "Falta por mirar si SPY es un fondo" in nota
    assert pr.look_through_etf([{"symbol": "KO", "peso_pct": 50.0}], {}, [])["nota"].startswith("Ninguna de tus posiciones")


def test_los_grupos_por_correlacion_no_se_numeran():
    medidas = [{"symbol": s, "contribucion": 0.5} for s in ("NVDA", "SPY", "KO")]
    salida = pr.clusters_de_riesgo(medidas, [], {("NVDA", "SPY"): 0.9},
                                   [{"symbol": s, "peso": 0.3} for s in ("NVDA", "SPY", "KO")])
    grupos = [g for g in salida if g["dimension"] == "correlacion"]
    assert [(g["etiqueta"], g["miembros"]) for g in grupos] == [("Se mueven juntas", ["NVDA", "SPY"])]


def test_berkshire_se_anota_como_la_escribe_la_lista(session_factory):
    """«BRK-B» en cartera no casaba con el «BRK.B» de la lista del día, que podía decir
    «Comprar» de algo que ya tenías."""
    with session_factory() as s:
        assert rp.get_or_create_instrument(s, "BRK-B").symbol == "BRK.B"
        assert rp.get_or_create_instrument(s, "brk.b").id == rp.get_or_create_instrument(s, "BRK-B").id
        # La que ya estaba de la otra forma se usa, no se duplica; y un par de cripto no es una clase.
        s.add(Instrument(symbol="BF-B"))
        s.commit()
        assert rp.get_or_create_instrument(s, "BF.B").symbol == "BF-B"
        assert rp.get_or_create_instrument(s, "BTC-USD").symbol == "BTC-USD"
