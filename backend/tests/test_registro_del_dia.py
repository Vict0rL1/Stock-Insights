"""Qué día se guarda en el historial de decisiones (decisión de Victor, 25 dic).

El registro mide si la app acierta, y no se puede corregir: es mejor un hueco que un día
decidido con datos viejos. Con EDGAR caído la lista se puntúa con cuentas de hasta una
semana y se congelaba igual; con los precios rescatados de la caché ninguna compra pasaba
de «Vigilar», y el día constaba como registrado solo con lo de «Evitar».
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, time, timedelta, timezone

import pytest
import time_machine

from app import cuota
from app.db.models import ApiCallLog, DecisionSnapshot, Instrument, Position
from app.providers.base import DataNotFoundError, DataProvider, ProviderError, iso_utc
from tests.test_motor_descarga_masiva import (  # noqa: F401  (`mercado_pequeno` es autouse)
    HOY,
    TECNOLOGIA,
    Edgar,
    Finnhub,
    Yahoo,
    _precio,
    lista,
    mercado_pequeno,
    servicio,
)

NADA = {"guardadas": 0, "ya_existian": 0, "error": None}
DOS_CAIDAS = [pytest.param({"edgar_cae": True}, id="edgar"), pytest.param({"yahoo_cae": True}, id="yahoo")]


class EdgarPorEmpresa(Edgar):
    """`cae`: True, o las empresas que no da. `sin`: las que contesta que no tiene."""

    sin: frozenset = frozenset()

    def get_financials(self, symbol):
        if symbol in self.sin:
            raise DataNotFoundError(f"edgar: {symbol} no está registrada")
        cae, self.cae = self.cae, self.cae is True or (self.cae and symbol in self.cae)
        try:
            return super().get_financials(symbol)
        finally:
            self.cae = cae


class Dia:
    """Ayer a las 10:00 se puntuó el mercado: hoy a las 8:00 las cuentas siguen vigentes
    (24 h), y a las 15:00 ni las cuentas ni los precios (6 h)."""

    def __init__(self, session_factory, reloj, *otras, limites=None):
        self.sf, self.reloj = session_factory, reloj
        self.yahoo, self.edgar = Yahoo(), EdgarPorEmpresa()
        self.sv = servicio(session_factory, self.yahoo, self.edgar, *otras)
        self.sv.router.limiter.limits.update({k: (v,) for k, v in (limites or {}).items()})

    def a_las(self, hora: int, *, edgar_cae=False, yahoo_cae=False, momentum=None, completa=True) -> dict:
        self.reloj.move_to(datetime.combine(HOY, time(hora), timezone.utc))
        return self.puntuar(edgar_cae=edgar_cae, yahoo_cae=yahoo_cae, momentum=momentum, completa=completa)

    def puntuar(self, *, edgar_cae=False, yahoo_cae=False, momentum=None, completa=True) -> dict:
        def bulk(symbols):
            if yahoo_cae is True or (yahoo_cae and set(symbols) <= set(yahoo_cae)):
                raise ProviderError("yfinance: la descarga masiva llegó vacía")
            return {"momentum": {s: momentum(s) for s in symbols}} if momentum else {}

        self.edgar.cae, self.yahoo.bulk = edgar_cae, bulk
        d = lista(self.sf, self.sv)
        assert d["complete"] is completa
        return d

    def registro(self) -> Counter:
        with self.sf() as s:
            return Counter((x.symbol, x.accion) for x in s.query(DecisionSnapshot).filter_by(fecha=HOY.isoformat()))


@pytest.fixture
def reloj():
    with time_machine.travel(datetime.combine(HOY - timedelta(days=1), time(10), timezone.utc), tick=False) as t:
        yield t


@pytest.fixture
def dia(session_factory, reloj):
    d = Dia(session_factory, reloj)
    d.puntuar()
    return d


def _acciones(d: dict) -> dict:
    return {s["symbol"]: s["decision"]["action"] for s in d["signals"]}


# --- El día sin registro ---------------------------------------------------------


def test_con_edgar_caido_el_dia_no_se_registra_y_se_dice(dia):
    d = dia.a_las(15, edgar_cae=True)
    assert d["cuentas_viejas"] == d["scored"]
    assert d["instantaneas"] == {**NADA, "sin_congelar": (
        "La decisión de hoy aún no se registra en el historial: se registra con la primera lista que se "
        "calcule con las cuentas al día («Actualizar»).")}
    assert not dia.registro()
    # La lista se sirve igual, con sus decisiones: solo deja de contar para el registro.
    assert "comprar" in _acciones(d).values()
    # EDGAR vuelve el mismo día: ahí sí.
    assert dia.a_las(16)["instantaneas"]["sin_congelar"] is None and dia.registro()


def test_con_los_precios_rescatados_tampoco(dia):
    d = dia.a_las(15, yahoo_cae=True)
    assert {s["price"]["estado"] for s in d["signals"]} == {"viejo"}
    assert "se calcule con precios actuales" in d["instantaneas"]["sin_congelar"] and not dia.registro()


def test_basta_con_un_sector_sin_precios(dia):
    """El 24 dic Yahoo falló solo en Tecnología: el día quedaría sin sus compras."""
    d = dia.a_las(15, yahoo_cae=TECNOLOGIA)
    assert "comprar" in _acciones(d).values()
    assert "precios actuales" in d["instantaneas"]["sin_congelar"] and not dia.registro()


@pytest.mark.parametrize("caida,falta", [
    ({"edgar_cae": True}, "el calendario de resultados y las cuentas al día"),
    # Con el precio viejo nada va aplazado por el calendario, pero también falta: se
    # prometía el registro con precios actuales y, al llegar, pedía el calendario.
    ({"yahoo_cae": True}, "el calendario de resultados y precios actuales"),
    ({"edgar_cae": True, "yahoo_cae": True}, "el calendario de resultados, las cuentas al día y precios actuales"),
])
def test_lo_que_falta_se_dice_junto(session_factory, reloj, caida, falta):
    d = Dia(session_factory, reloj, Finnhub(ProviderError("finnhub: HTTP 502")))
    d.puntuar()
    assert f"se calcule con {falta} («Actualizar»)" in d.a_las(15, **caida)["instantaneas"]["sin_congelar"]


def test_las_cuentas_de_otra_fuente_tambien_son_viejas(session_factory, reloj):
    """Las canadienses que presentan 40-F no están en EDGAR: salen de Finnhub o Yahoo, y su
    copia vieja se congelaba en silencio con compras decididas con ella."""
    class Respaldo(DataProvider):
        name, capabilities, cae = "finnhub", frozenset({"fundamentals", "earnings_calendar"}), False

        def get_earnings_calendar(self, start, end):
            return {"events": [], "as_of": iso_utc()}

        def get_fundamentals(self, symbol):
            if self.cae:
                raise ProviderError("finnhub: HTTP 502")
            n = sum(map(ord, symbol))
            return {"symbol": symbol, "as_of": iso_utc(), "metrics": {
                "pe_ttm": 10.0 + n % 20, "pb": 2.0 + n % 5, "roe": 0.1 + n % 7 / 50, "operating_margin": 0.2}}

    r = Respaldo()
    d = Dia(session_factory, reloj, r)
    d.edgar.sin = frozenset(TECNOLOGIA)
    d.puntuar()
    r.cae = True
    tarde = d.a_las(15)
    assert tarde["cuentas_viejas"] == len(TECNOLOGIA) and "no se han podido actualizar" in tarde["note"]
    assert "las cuentas al día" in tarde["instantaneas"]["sin_congelar"] and not d.registro()


# --- Lo que no es una fuente caída ------------------------------------------------


def test_una_empresa_suelta_no_deja_sin_registro_al_mercado(dia):
    """Con WBD fallando siempre, eran seis días seguidos sin registro: lo que dura su copia.
    Se registra el día, sin ella."""
    sana = dia.a_las(8)
    una = next(s for s in sana["shortlist"]["ideas"])["symbol"]
    with dia.sf() as s:  # como si fuera la primera del día
        for x in s.query(DecisionSnapshot).filter_by(fecha=HOY.isoformat()):
            s.expunge(x)
        s.connection().exec_driver_sql("DELETE FROM decision_snapshots")
        s.commit()
    d = dia.a_las(15, edgar_cae=frozenset({una}))
    assert d["cuentas_viejas"] == 1 and una in {i["symbol"] for i in d["shortlist"]["ideas"]}
    assert d["instantaneas"]["sin_congelar"] is None
    guardadas = {s for s, _ in dia.registro()}
    assert guardadas and una not in guardadas


def test_agotar_la_cuota_propia_espera_en_vez_de_puntuar_con_lo_viejo(session_factory, reloj, monkeypatch):
    """EDGAR contesta a todo, pero la app se pone un tope por minuto. La caché rescataba la
    copia de ayer, la pantalla decía que EDGAR no respondía y el día se quedaba sin registro."""
    esperas = []
    monkeypatch.setattr(cuota.time, "sleep", lambda s: (esperas.append(s), reloj.shift(s)))
    d = Dia(session_factory, reloj, limites={"edgar": (18, 60)})
    d.puntuar()
    d.sv.router.limiter.limits["edgar"] = ((10, 60),)
    hoy = d.a_las(15)
    assert "cuentas_viejas" not in hoy and hoy["instantaneas"]["guardadas"] > 0
    assert 0 < sum(esperas) <= cuota.ESPERA_POR_PASADA
    # Y si otro se lo está quedando todo, no espera para siempre: vale la copia.
    esperas.clear()
    reloj.shift(timedelta(hours=26))
    d.sv.router.limiter.limits["edgar"] = ((0, 60),)
    assert lista(d.sf, d.sv)["cuentas_viejas"] == 18 and sum(esperas) == cuota.ESPERA_POR_PASADA


@pytest.mark.parametrize("contestaba", [False, True])
def test_una_fuente_caida_que_agota_el_tope_no_hace_esperar(session_factory, reloj, monkeypatch, contestaba):
    """Con Yahoo sin contestar, Inicio gasta sus 60 llamadas en reintentos: «falta cuota»,
    pero esperar no trae nada, y «Actualizar» pasaba de 2 s a 74. Si las últimas aún
    contestaron, se espera una vez y, al ver que falla, no más."""
    esperas = []
    monkeypatch.setattr(cuota.time, "sleep", lambda s: (esperas.append(s), reloj.shift(s)))
    d = Dia(session_factory, reloj)
    d.puntuar()
    d.sv.router.limiter.limits["yfinance"] = ((45, 60),)
    reloj.move_to(datetime.combine(HOY, time(15), timezone.utc))
    with d.sf() as s:
        s.add_all(ApiCallLog(provider="yfinance", endpoint="quote", status="ok" if contestaba else "error")
                  for _ in range(45))
        s.commit()
    tarde = d.puntuar(yahoo_cae=True)
    assert {s["price"]["estado"] for s in tarde["signals"]} == {"viejo"}
    assert sum(esperas) <= (62 if contestaba else 0)


def test_en_cripto_no_se_pide_un_calendario_que_no_usa(session_factory, reloj, monkeypatch):
    from app.routers import signals

    de_antes = signals.load_market
    monkeypatch.setattr(signals, "load_market", lambda k: {**de_antes(k), "asset_class": "cripto", "solo_momentum": True})
    d = Dia(session_factory, reloj, Finnhub(ProviderError("finnhub: HTTP 502")))
    d.puntuar()
    texto = d.a_las(15, yahoo_cae=True)["instantaneas"]["sin_congelar"]
    assert "se calcule con precios actuales" in texto and "calendario" not in texto


def test_un_fallo_de_verdad_no_espera(dia, monkeypatch):
    monkeypatch.setattr(cuota.time, "sleep", lambda s: pytest.fail("EDGAR está caída: esperar no la trae"))
    assert dia.a_las(15, edgar_cae=True)["cuentas_viejas"] == 18


# --- El día ya registrado ---------------------------------------------------------


def _posicion(sf, symbol: str, stop: float, coste: float):
    with sf() as s:
        inst = s.query(Instrument).filter_by(symbol=symbol).one_or_none() or Instrument(symbol=symbol, name=symbol)
        s.add(inst)
        s.flush()
        cuando = datetime.now(timezone.utc) - timedelta(days=40)
        s.add(Position(instrument_id=inst.id, quantity=10, cost_basis=coste, stop=stop, opened_at=cuando,
                       registrado_en=cuando))
        s.commit()


def _al_reves(symbol: str) -> float:
    """El momentum de la mañana, del revés: por la tarde las mejores son otras."""
    return 0.3 - (sum(map(ord, symbol)) % 7) / 10


@pytest.mark.parametrize("caida", DOS_CAIDAS)
def test_por_la_tarde_solo_entra_una_venta_que_no_salga_de_lo_viejo(dia, caida):
    """El stop perforado lo dice el precio de ahora, no las cuentas. Con el precio viejo, no.
    Ni las compras y los «evitar» nuevos de esa lista, ni una venta por su puntuación."""
    d = dia.a_las(8)
    manana = dia.registro()
    perforada, floja = [s for s in _acciones(d) if s not in {x for x, _ in manana}][:2]
    _posicion(dia.sf, perforada, stop=_precio(perforada)["last"] * 1.05, coste=_precio(perforada)["last"] * 1.1)
    _posicion(dia.sf, floja, stop=_precio(floja)["last"] * 0.5, coste=_precio(floja)["last"] * 0.9)
    con_edgar = "edgar_cae" in caida
    tarde = dia.a_las(15, **caida, momentum=lambda s: -0.9 if s == floja else _al_reves(s))
    assert tarde["instantaneas"]["sin_congelar"] is None  # el día ya tiene registro: no se niega
    if con_edgar:
        # Había qué colar: ideas y «evitar» que por la mañana no estaban, y la venta floja.
        corta = {(x["symbol"], x["decision"]["action"]) for x in tarde["shortlist"]["ideas"] + tarde["shortlist"]["evitar"]}
        assert {"comprar", "evitar"} <= {a for _, a in corta - set(manana)}
        assert _acciones(tarde)[perforada] == _acciones(tarde)[floja] == "vender"
    assert dia.registro() - manana == (Counter({(perforada, "vender"): 1}) if con_edgar else Counter())


def test_una_lista_a_medias_no_niega_el_registro_de_la_manana(dia):
    dia.a_las(8)
    with dia.sf() as s:  # sin copia que rescatar: Tecnología se queda sin puntuar
        s.connection().exec_driver_sql("DELETE FROM api_cache WHERE endpoint = 'bulk_momentum'")
        s.commit()
    d = dia.a_las(15, yahoo_cae=TECNOLOGIA, completa=False)
    assert d["instantaneas"] == {**NADA, "sin_congelar": None}
