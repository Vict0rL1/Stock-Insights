"""Lo que un hueco en la descarga masiva quiere decir (revisión del motor, 24 dic).

Yahoo falló justo al pedir Tecnología y la lista salió completa, congelada y sin
74 empresas (MOTOR-3); de Warner Bros. (WBD), comprada en octubre, enseñaba el
último cierre como precio de hoy (MOTOR-7); y Booking, desdoblada 25×1 en abril,
puntuaba con un PER de 0,9 (MOTOR-1). Los dobles contestan lo que Yahoo contestó.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from app import descarga_masiva
from app import punto_en_el_tiempo as pit
from app.analysis.markets import load_market
from app.cache.cache import CacheStore, MarketDataService
from app.providers.base import DataNotFoundError, DataProvider, ProviderError, iso_utc
from app.providers.router import DataRouter, RateLimiter
from app.providers.yfinance_provider import YFinanceProvider
from app.routers.signals import _today

HOY = datetime.now(timezone.utc).date()
# Tres sectores del S&P 500, con seis de cada uno: lo mismo que con 502, en un segundo.
TECNOLOGIA = ["AAPL", "MSFT", "NVDA", "ORCL", "CSCO", "ADBE"]
SECTORES = {
    "Information Technology": TECNOLOGIA,
    "Consumer Discretionary": ["BKNG", "MCD", "NKE", "SBUX", "TJX", "LOW"],
    "Communication Services": ["WBD", "NFLX", "DIS", "T", "VZ", "CMCSA"],
}


@pytest.fixture(autouse=True)
def mercado_pequeno(monkeypatch):
    from app.routers import signals

    real = load_market("us_sp500")
    monkeypatch.setattr(signals, "load_market", lambda _k: {**real, "sectors": {
        sector: [{"symbol": s, "name": s} for s in symbols] for sector, symbols in SECTORES.items()}})


def _precio(symbol: str, **cambios) -> dict:
    last = 100.0 + sum(map(ord, symbol)) % 50
    return {"last": last, "change_pct": 0.5, "low_52w": last * 0.8, "high_52w": last * 1.2, "range_position": 0.5,
            "sma50": last * 0.97, "sma200": last * 0.9, "above_sma200": True, "daily_vol_pct": 1.4,
            "drawdown_pct": -8.0, "spark": [last] * 32, "points": 251, "fecha_cierre": HOY.isoformat(), **cambios}


class Yahoo(DataProvider):
    """`bulk(symbols)` puede lanzar, o devolver qué cambia del bloque sano."""

    name = "yfinance"
    capabilities = frozenset({"bulk_momentum"})

    def __init__(self, bulk=lambda symbols: {}):
        self.bulk, self.pedidos = bulk, []

    def get_bulk_momentum(self, symbols):
        self.pedidos.append(list(symbols))
        return {"momentum": {s: (sum(map(ord, s)) % 7) / 10 - 0.3 for s in symbols},
                "prices": {s: _precio(s) for s in symbols}, "splits": {}, "fallidos": [], "as_of": iso_utc(),
                **self.bulk(symbols)}


class Edgar(DataProvider):
    name = "edgar"
    capabilities = frozenset({"financials"})

    def __init__(self, cae=False, periodo=None):
        self.cae, self.periodo, self.pedidos = cae, periodo or {}, []

    def get_financials(self, symbol):
        self.pedidos.append(symbol)
        if self.cae:
            raise ProviderError("edgar: HTTP 503")
        semilla, acciones = sum(map(ord, symbol)), 1e9
        capital = _precio(symbol)["last"] * acciones
        return {"symbol": symbol, "periods": [{
            "fiscal_year": "2025", "end_date": "2025-12-31", "filed_at": f"{HOY.year}-02-15",
            "eps_diluted": capital / acciones / (12 + semilla % 20), "net_income": capital / (12 + semilla % 20),
            "equity": capital / (2 + semilla % 5), "revenue": capital / (1 + semilla % 4),
            "operating_income": capital / 20, "interest_expense": capital / 900, "long_term_debt": capital / 9,
            "cfo": capital / 15, "capex": capital / 60, "shares_outstanding": acciones,
            **self.periodo.get(symbol, {}),
        }], "quarters": [], "as_of": iso_utc()}


class Finnhub(DataProvider):
    name = "finnhub"
    capabilities = frozenset({"earnings_calendar"})

    def __init__(self, eventos):
        self.eventos = eventos

    def get_earnings_calendar(self, start, end):
        if isinstance(self.eventos, Exception):
            raise self.eventos
        return {"events": self.eventos, "as_of": iso_utc()}


def servicio(session_factory, *proveedores, now=None) -> MarketDataService:
    limites = {p.name: (10**6, 60) for p in proveedores}
    return MarketDataService(
        DataRouter({p.name: p for p in proveedores}, RateLimiter(session_factory, limites), sleep=lambda _s: None),
        CacheStore(session_factory, now=now))


def lista(session_factory, sv, budget=600) -> dict:
    with session_factory() as s:
        return _today("us_sp500", True, budget, sv, s)


# --- MOTOR-3: un fallo de Yahoo no es una lista completa --------------------------


def test_un_sector_que_yahoo_no_dio_deja_la_lista_a_medias_y_sin_congelar(session_factory):
    def cae(symbols):
        if set(symbols) <= set(TECNOLOGIA):
            raise ProviderError("yfinance: la descarga masiva llegó vacía")
        return {}

    edgar = Edgar()
    d = lista(session_factory, servicio(session_factory, Yahoo(cae), edgar))
    assert d["complete"] is False and d["fallidas"] == len(TECNOLOGIA)
    motivos = {u["reason"] for u in d["unavailable"] if u["symbol"] in TECNOLOGIA}
    assert motivos == {descarga_masiva.SIN_PRECIO_POR_UN_FALLO}
    assert d["instantaneas"]["guardadas"] == 0 and "por un fallo de las fuentes" in d["instantaneas"]["sin_congelar"]
    # Sin precio no hay múltiplo que pedir a EDGAR.
    assert not set(edgar.pedidos) & set(TECNOLOGIA)


def test_los_huecos_de_un_bloque_guardado_se_vuelven_a_pedir_solos(session_factory):
    """El bloque incompleto se guarda seis horas: la pasada siguiente pide las que
    faltaban y no tira las que sí llegaron."""
    faltan = {"MSFT", "NVDA"}

    def a_medias(symbols):
        malos = faltan & set(symbols) if len(symbols) > len(faltan) else set()
        return {"prices": {s: None if s in malos else _precio(s) for s in symbols}, "fallidos": sorted(malos)}

    yahoo = Yahoo(a_medias)
    sv = servicio(session_factory, yahoo, Edgar())
    primera = lista(session_factory, sv)
    assert primera["fallidas"] == 2 and primera["complete"] is False
    yahoo.pedidos.clear()
    segunda = lista(session_factory, sv)
    assert yahoo.pedidos == [sorted(faltan)]
    assert segunda["complete"] is True and faltan <= {s["symbol"] for s in segunda["signals"]}


def _yahoo_real(monkeypatch, dan: set[str], al_preguntar: dict[str, object]):
    """`yf.download` deja vacías las que no pudo dar, sin decir por qué; `Ticker` sí
    lo dice, una a una."""
    dias = pd.bdate_range(end="2026-12-23", periods=251)

    def download(tickers, **_):
        return pd.concat({s: pd.DataFrame({"Close": [100.0 if s in dan else float("nan")] * 251}, index=dias)
                          for s in tickers.split()}, axis=1)

    preguntadas = []

    def ticker(symbol):
        def history(**_):
            preguntadas.append(symbol)
            r = al_preguntar[symbol]
            if isinstance(r, Exception):
                raise r
            return r

        return SimpleNamespace(history=history)

    monkeypatch.setattr("yfinance.download", download)
    monkeypatch.setattr("yfinance.Ticker", ticker)
    return preguntadas


def test_el_proveedor_separa_la_que_no_existe_de_la_que_fallo(monkeypatch):
    from yfinance.exceptions import YFPricesMissingError

    grupo = ["AAPL", "KO", "V", "PEP", "JNJ", "PG", "MSFT", "CERN"]
    _yahoo_real(monkeypatch, set(grupo) - {"MSFT", "CERN"},
                {"MSFT": ConnectionError("se cortó"), "CERN": YFPricesMissingError("CERN", "")})
    r = YFinanceProvider().get_bulk_momentum(grupo)
    assert r["fallidos"] == ["MSFT"]
    assert r["prices"]["AAPL"]["fecha_cierre"] == "2026-12-23"


def test_con_un_429_no_se_sigue_preguntando(monkeypatch):
    from yfinance.exceptions import YFRateLimitError

    grupo = ["AAPL", "KO", "V", "PEP", "JNJ", "PG", "MSFT", "NVDA"]
    preguntadas = _yahoo_real(monkeypatch, set(grupo) - {"MSFT", "NVDA"},
                              {"MSFT": YFRateLimitError(), "NVDA": YFRateLimitError()})
    assert YFinanceProvider().get_bulk_momentum(grupo)["fallidos"] == ["MSFT", "NVDA"]
    assert preguntadas == ["MSFT"]


def test_con_mas_de_un_tercio_vacio_ninguna_se_da_por_inexistente(monkeypatch):
    """Decía `fallidos: []`: «no falló ninguna», y quien no pasa por el router las daba por muertas."""
    grupo = ["ABNB", "ACGL", "ADBE", "ADI", "ADP", "ADSK", "AEIS"]
    preguntadas = _yahoo_real(monkeypatch, set(grupo[:4]), {})
    assert YFinanceProvider().get_bulk_momentum(grupo)["fallidos"] == ["ADP", "ADSK", "AEIS"]
    assert preguntadas == []


def test_pedir_uno_solo_que_falla_no_es_que_no_exista(monkeypatch):
    _yahoo_real(monkeypatch, set(), {"MSFT": ConnectionError("se cortó")})
    monkeypatch.setattr("yfinance.download", lambda *_, **__: pd.DataFrame())
    with pytest.raises(ProviderError):
        YFinanceProvider().get_bulk_momentum(["MSFT"])


# --- MOTOR-7: un cierre de hace semanas no es el precio de hoy ---------------------


def test_una_empresa_que_ya_no_cotiza_sale_con_su_motivo_y_sin_precio(session_factory):
    ultimo = HOY - timedelta(days=80)

    def con_muertas(symbols):
        return {"prices": {s: _precio(s, **({"fecha_cierre": ultimo.isoformat(), "points": 1} if s == "WBD" else {}))
                           for s in symbols}}

    d = lista(session_factory, servicio(session_factory, Yahoo(con_muertas), Edgar()))
    assert "WBD" not in {s["symbol"] for s in d["signals"]}
    motivo = next(u["reason"] for u in d["unavailable"] if u["symbol"] == "WBD")
    assert motivo == descarga_masiva.motivo_sin_cotizar(ultimo.isoformat()) and "sin cotizar desde el" in motivo
    # No es un fallo: preguntar otra vez no la va a traer.
    assert d["complete"] is True and d["fallidas"] == 0


@pytest.mark.parametrize("descargado, cripto, cerrada", [
    ("2026-12-24T10:14:35+00:00", True, False),   # Bitcoin: le quedan 14 horas de día
    ("2026-12-25T00:00:01+00:00", True, True),
    ("2026-12-24T18:00:00+00:00", False, False),  # 13:00 ET
    ("2026-12-24T21:19:00+00:00", False, False),  # 16:19 ET: el cierre aún se está publicando
    ("2026-12-24T21:20:00+00:00", False, True),
    ("2026-12-25T03:00:00+00:00", False, True),   # las 22:00 ET del mismo día
    ("2026-12-27T10:00:00+00:00", False, True),
    ("2026-12-24", False, None), (None, False, None),  # sin hora no se puede saber
])
def test_un_precio_a_media_sesion_no_es_un_cierre(descargado, cripto, cerrada):
    assert pit.sesion_cerrada("2026-12-24", descargado, todo_el_dia=cripto) is cerrada


def test_la_descarga_dice_si_el_dia_de_su_ultimo_precio_habia_acabado(monkeypatch):
    import time_machine

    _yahoo_real(monkeypatch, {"BTC-USD", "KO"}, {})  # la última barra, del 23
    with time_machine.travel("2026-12-23T18:00:00+00:00", tick=False):
        abierta = YFinanceProvider().get_bulk_momentum(["BTC-USD", "KO"])["prices"]
    with time_machine.travel("2026-12-23T22:00:00+00:00", tick=False):
        noche = YFinanceProvider().get_bulk_momentum(["BTC-USD", "KO"])["prices"]
    assert [p["sesion_cerrada"] for p in (abierta["BTC-USD"], abierta["KO"])] == [False, False]
    assert [p["sesion_cerrada"] for p in (noche["BTC-USD"], noche["KO"])] == [False, True]


def test_un_puente_no_deja_sin_precio_a_nadie():
    descarga = "2026-04-07T08:00:00+00:00"
    assert not pit.sin_cotizar("2026-04-02", descarga)  # de Jueves Santo al martes
    assert pit.sin_cotizar("2026-03-20", descarga)
    assert not pit.sin_cotizar(None, descarga)  # sin fecha no se puede afirmar


class _Cotiza(DataProvider):
    name = "yfinance"
    capabilities = frozenset({"quote"})

    def __init__(self, as_of):
        self.as_of = as_of

    def get_quote(self, symbol):
        return {"symbol": symbol, "price": 19.31, "currency": "USD", "as_of": self.as_of}


def test_una_cotizacion_de_hace_dos_meses_es_vieja_aunque_se_acabe_de_pedir(session_factory):
    """Kenvue: «Mantener. Llevas un +13,59 %» y el stop «por encima», con un precio
    del 30 de octubre descargado el 24 de diciembre."""
    ahora = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
    sv = servicio(session_factory, _Cotiza("2026-10-30T20:00:00+00:00"), now=lambda: ahora)
    for _ in range(2):  # recién pedida y de la caché
        q = sv.get("quote", symbol="KVUE")
        assert q["estado"] == "viejo" and "30 oct 2026" in q["aviso"] and q["ya_no_cotiza"] is True
        assert q["antiguedad_segundos"] > 50 * 86400
    viva = servicio(session_factory, _Cotiza("2026-12-23T21:00:00+00:00"), now=lambda: ahora)
    assert viva.get("quote", symbol="KO")["estado"] == "valido" and "ya_no_cotiza" not in viva.get("quote", symbol="KO")


def test_rescatar_la_copia_de_hace_cinco_minutos_no_rejuvenece_un_precio_de_octubre(session_factory):
    """Sin ninguna fuente, la copia «de hace 5 min» llevaba dentro el cruce del 30 de octubre."""
    reloj = [datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)]
    proveedor = _Cotiza("2026-10-30T20:00:00+00:00")
    sv = servicio(session_factory, proveedor, now=lambda: reloj[0])
    sv.get("quote", symbol="KVUE")
    reloj[0] += timedelta(minutes=5)

    def cae(symbol):
        raise ProviderError("yfinance: HTTP 503")

    proveedor.get_quote = cae
    q = sv.get("quote", symbol="KVUE")
    assert q["ya_no_cotiza"] is True and q["antiguedad_segundos"] > 50 * 86400


KVUE = {"last": 19.31, "sma200": 15.0, "daily_vol_pct": 1.4, "estado": "viejo", "antiguedad_segundos": 55 * 86400,
        "as_of": "2026-10-30T20:00:00+00:00", "ya_no_cotiza": True}


@pytest.mark.parametrize("nota", [0.9, 0.0, -0.9])
def test_de_lo_que_ya_no_cotiza_el_motor_no_ofrece_una_compra_futura(nota):
    """«La app sugerirá comprar cuando vuelva a haber un precio actual», de una empresa comprada en octubre."""
    from app.analysis.decision import decide

    d = decide({"score": nota}, KVUE)
    assert d["action"] != "comprar" and d["reasons"][0] == "No ha vuelto a cotizar desde el 30 oct 2026: hoy no se puede comprar."
    assert d["cambiaria"] == [] and d["triggers"] == [] and d["levels"] is None
    assert d["ya_no_cotiza_desde"] == KVUE["as_of"] and "fallaron" not in str(d)


def test_el_precio_rescatado_de_siempre_sigue_igual():
    from app.analysis.decision import decide

    rescatado = {**{k: v for k, v in KVUE.items() if k != "ya_no_cotiza"}, "antiguedad_segundos": 1200}
    d = decide({"score": 0.9}, rescatado)
    assert "de hace 20 min: todas las fuentes fallaron" in d["reasons"][0] and "ya_no_cotiza_desde" not in d
    assert [a["hacia"] for a in d["cambiaria"]][0] == "comprar"


def test_en_cartera_dice_que_mires_el_broker_y_un_stop_perforado_sigue_mandando():
    from app.analysis.decision import decide

    mantener = decide({"score": 0.2}, KVUE, {"quantity": 10, "cost_basis": 17.0, "stop": 15.0})
    assert mantener["action"] == "mantener" and mantener["cambiaria"] == [] and mantener["triggers"] == []
    assert any("mira en tu broker qué ha sido de tus acciones" in r for r in mantener["reasons"])
    assert "fallaron" not in str(mantener)
    assert decide({"score": 0.2}, KVUE, {"quantity": 10, "cost_basis": 22.0, "stop": 20.0})["action"] == "vender"


# Lo que lee la cotización en cada pantalla (24 dic): todas decían «las fuentes fallaron».


def _kvue(session_factory):
    ahora = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
    return servicio(session_factory, _Cotiza("2026-10-30T20:00:00+00:00"), now=lambda: ahora)


def _alerta_de_kvue(session_factory, op, precio):
    from app import vigilancia
    from app.db.models import Alert, Instrument

    sv = _kvue(session_factory)
    leido = vigilancia.obtener_precio(lambda s: sv.get("quote", symbol=s), "KVUE")
    with session_factory() as s:
        i = Instrument(symbol="KVUE", name="KVUE", currency="USD")
        s.add(i)
        s.flush()
        alerta = Alert(instrument_id=i.id, kind="price", condition={"op": op, "price": precio})
        s.add(alerta)
        s.flush()
        r = vigilancia.evaluar_y_registrar(alerta, "KVUE", *leido, datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc))
        return r["veredicto"], alerta.last_error, alerta.consecutive_errors


def test_la_alerta_de_algo_que_ya_no_cotiza_no_culpa_a_las_fuentes(session_factory):
    v, error, seguidos = _alerta_de_kvue(session_factory, "lt", 15.0)
    assert v["evaluable"] is False and v["motivo"].startswith("KVUE no ha vuelto a cotizar desde el 30 oct 2026")
    # Es lo que llega al aviso de alerta atascada: «Última causa: …».
    assert error == "no ha vuelto a cotizar desde el 30 oct 2026" and seguidos == 1


def test_la_que_se_cumplio_con_su_ultimo_precio_salta(session_factory):
    v, _, _ = _alerta_de_kvue(session_factory, "gt", 15.0)
    assert v["cumple"] is True and "no ha vuelto a cotizar desde el 30 oct 2026" in v["motivo"]


def test_el_stop_la_ficha_y_el_correo_dicen_que_ya_no_cotiza(session_factory):
    from app import avisos, contexto_cartera
    from app.analisis_empresa import datos_desconocidos, seccion_mercado
    from app.analysis import confianza

    ahora = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
    sv = _kvue(session_factory)
    precios, _ = contexto_cartera._precios_para_el_stop(sv, "KVUE", None)
    lote = {"stop": 15.0, "stop_fijado_al_abrir": True, "abierto_en": datetime(2026, 1, 2, tzinfo=timezone.utc)}
    e = contexto_cartera.estado_del_stop(precios, [lote], ahora, "USD")
    assert e["estado"] == "sin_comprobar" and "no ha vuelto a cotizar desde el 30 oct 2026" in e["motivo"]
    # Fail-safe: por debajo del stop sigue perforado.
    assert contexto_cartera.estado_del_stop(precios, [{**lote, "stop": 20.0}], ahora, "USD")["estado"] == "perforado"
    assert "no ha vuelto a cotizar" in avisos._de_donde(precios[0], ahora)

    mercado, bloque = seccion_mercado(sv, "KVUE", ahora)
    assert bloque["ya_no_cotiza"] is True
    a = {"mercado": mercado, "fundamentales": {"estado": "error", "motivo": "x"}}
    motivo = next(f["motivo"] for f in datos_desconocidos({**a, "valoracion": {}, "senal": {}, "tesis": {}})
                  if f["dato"] == "precio actual")
    assert motivo == "solo hay un precio viejo (no ha vuelto a cotizar desde el 30 oct 2026)"
    assert "no ha vuelto a cotizar" in confianza.por_que_es_viejo(mercado["precio"])


def test_mi_cartera_separa_lo_que_ya_no_cotiza_de_los_precios_viejos(session_factory):
    from app.db.models import Instrument, Position
    from app.main import app
    from tests.fakes_empresa import ServicioFalso
    from tests.test_cartera_revision9 import _cliente

    ahora = datetime.now(timezone.utc)
    falso = ServicioFalso(ahora)
    aviso = "Su último precio es del 30 oct 2026: no ha vuelto a cotizar desde entonces."
    base = {"currency": "USD", "source": "yfinance", "estado": "viejo", "as_of": ahora.isoformat()}
    falso.quotes = {"KVUE": {**base, "price": 19.31, "antiguedad_segundos": 55 * 86400, "ya_no_cotiza": True, "aviso": aviso},
                    "KO": {**base, "price": 60.0, "antiguedad_segundos": 660, "aviso": "Dato viejo: todas las fuentes…"}}
    with session_factory() as s:
        for symbol in falso.quotes:
            i = Instrument(symbol=symbol, name=symbol, currency="USD")
            s.add(i)
            s.flush()
            s.add(Position(instrument_id=i.id, quantity=10, cost_basis=17.0, stop=15.0, opened_at=ahora - timedelta(days=90)))
        s.commit()
    try:
        r = _cliente(session_factory, falso).get("/api/portfolio").json()
    finally:
        app.dependency_overrides.clear()
    filas = {p["symbol"]: p for p in r["positions"]}
    assert filas["KVUE"]["precio_ya_no_cotiza"] == aviso and "precio_ya_no_cotiza" not in filas["KO"]
    assert r["summary"]["precios_viejos"] == ["KO"] and r["summary"]["ya_no_cotizan"] == ["KVUE"]
    assert filas["KVUE"]["stop_estado"] == "sin_comprobar" and "no ha vuelto a cotizar" in filas["KVUE"]["stop_motivo"]


def test_quien_solo_lee_la_cache_tampoco_lo_da_por_valido(session_factory):
    """La pregunta a la IA y la vigilancia con `--solo-cache` no pasan por el servicio:
    marcaban «valido» el precio del 30 de octubre y su stop salía «por encima»."""
    from app.pregunta_ia import SoloLoGuardado
    from tests.test_revisar_alertas import _cargar

    sv = _kvue(session_factory)
    sv.get("quote", symbol="KVUE")
    script = _cargar()
    for solo in (SoloLoGuardado(sv), script._SoloCache(sv)):
        q = solo.get("quote", symbol="KVUE")
        assert q["estado"] == "viejo" and q["ya_no_cotiza"] is True
    # Y la alerta, con el precio pelado, salía «no cumplida».
    assert script._buscador_de_precio(sv, True, {})("KVUE")["ya_no_cotiza"] is True


# --- El motivo del stop sin cotización: de qué día es el precio de la lista ----------


@pytest.mark.parametrize("bloque, motivo", [
    # Descargado el domingo: es el cierre del viernes, y se decía «el 27 dic».
    ({"fecha_cierre": "2026-12-25", "sesion_cerrada": True, "as_of": "2026-12-27T10:00:00+00:00"},
     "solo el último cierre de la lista, 112,00\xa0USD el 25 dic 2026: sin cotización de ahora"),
    ({"fecha_cierre": "2026-12-28", "sesion_cerrada": False, "as_of": "2026-12-28T15:00:00+00:00"},
     "solo un precio de la lista de antes del cierre, 112,00\xa0USD el 28 dic 2026 (hace 3 h): sin cotización de ahora"),
    # Una lista guardada antes de que lo trajera.
    ({"as_of": "2026-12-27T10:00:00+00:00"},
     "solo el último cierre de la lista, 112,00\xa0USD el 27 dic 2026: sin cotización de ahora"),
])
def test_el_motivo_del_stop_dice_el_dia_del_precio_y_no_el_de_la_descarga(bloque, motivo):
    from app.contexto_cartera import _precios_para_el_stop, estado_del_stop

    def get(*_a, **_k):
        raise DataNotFoundError("sin cotización")

    precios, _ = _precios_para_el_stop(SimpleNamespace(get=get), "KO", {"price": {"last": 112.0, "source": "yfinance", **bloque}})
    lote = {"stop": 100.0, "stop_fijado_al_abrir": True, "abierto_en": datetime(2026, 1, 2, tzinfo=timezone.utc)}
    e = estado_del_stop(precios, [lote], datetime(2026, 12, 28, 18, 0, tzinfo=timezone.utc), "USD")
    assert e["estado"] == "sin_comprobar" and e["motivo"] == motivo


# --- MOTOR-1: las cuentas, en la escala del precio ----------------------------------


def _booking(symbol: str) -> dict:
    """Su 10-K, de antes del 25×1: BPA 25 veces mayor y 25 veces menos acciones."""
    sano = Edgar().get_financials(symbol)["periods"][0]
    return {"eps_diluted": sano["eps_diluted"] * 25, "shares_outstanding": sano["shares_outstanding"] / 25}


def _split(symbol: str) -> dict:
    return {symbol: [{"fecha": (date(HOY.year, 2, 15) + timedelta(days=50)).isoformat(), "factor": 25.0}]}


def test_un_desdoblamiento_no_cambia_la_puntuacion_de_nadie(session_factory):
    def notas(d):
        return {s["symbol"]: (s["score"], s["decision"]["action"]) for s in d["signals"]}

    sana = notas(lista(session_factory, servicio(session_factory, Yahoo(), Edgar())))
    with session_factory() as s:  # la segunda empieza sin caché
        from app.db.models import ApiCache

        s.query(ApiCache).delete()
        s.commit()
    con_split = notas(lista(session_factory, servicio(
        session_factory, Yahoo(lambda symbols: {"splits": _split("BKNG") if "BKNG" in symbols else {}}),
        Edgar(periodo={"BKNG": _booking("BKNG")}))))
    assert con_split.keys() == sana.keys()
    for symbol, (nota, accion) in sana.items():
        assert con_split[symbol][0] == pytest.approx(nota, abs=1e-9), symbol
        assert con_split[symbol][1] == accion, symbol


def test_un_bloque_guardado_sin_desdoblamientos_se_vuelve_a_pedir(session_factory):
    """El que dejó en la caché la versión anterior seguía vigente seis horas."""
    yahoo = Yahoo()
    sv = servicio(session_factory, yahoo)
    sv.cache.set("bulk_momentum", {"symbols": ["BKNG"]},
                 {"momentum": {"BKNG": 0.1}, "prices": {"BKNG": _precio("BKNG")}, "as_of": iso_utc()})
    assert descarga_masiva.leer(sv, ["BKNG"])["splits"] == {"BKNG": []}
    assert yahoo.pedidos == [["BKNG"]]


def _de_una_version_anterior(session_factory, horas, yahoo, *quitar):
    """Un bloque en la caché desde hace `horas`, sin `fallidos` y sin lo de `quitar`."""
    grupo = ["AAPL", "MSFT", "NVDA"]
    reloj = [datetime.now(timezone.utc) - timedelta(hours=horas)]
    sv = servicio(session_factory, yahoo, now=lambda: reloj[0])
    bloque = {"momentum": dict.fromkeys(grupo, 0.1), "prices": {s: _precio(s) for s in grupo}, "splits": {},
              "source": "yfinance", "as_of": iso_utc()}
    sv.cache.set("bulk_momentum", {"symbols": grupo}, {k: v for k, v in bloque.items() if k not in quitar})
    reloj[0] = datetime.now(timezone.utc)
    return sv, grupo


def _cae(_symbols):
    raise ProviderError("yfinance: HTTP 429")


@pytest.mark.parametrize("horas, estado", [(1, "valido"), (20, "viejo")])
def test_tras_actualizar_con_yahoo_caido_se_sirve_la_copia_que_habia(session_factory, horas, estado):
    """Se borraba antes de saber si Yahoo contestaba, por no llevar `fallidos`: 0 precios."""
    sv, grupo = _de_una_version_anterior(session_factory, horas, Yahoo(_cae))
    r = descarga_masiva.leer(sv, grupo)
    assert {s: p["estado"] for s, p in r["precios"].items()} == dict.fromkeys(grupo, estado) and r["fallidas"] == set()
    assert sv.cache.get_vencido("bulk_momentum", {"symbols": grupo}) is not None


def test_la_copia_sin_desdoblamientos_vuelve_marcada_como_vieja_si_yahoo_no_contesta(session_factory):
    sv, grupo = _de_una_version_anterior(session_factory, 1, Yahoo(_cae), "splits")
    r = descarga_masiva.leer(sv, grupo)
    assert {p["estado"] for p in r["precios"].values()} == {"viejo"} and r["splits"] == {}
    # Y sin precios no hay nada que servir: es un fallo, no «no las tiene».
    sv, grupo = _de_una_version_anterior(session_factory, 1, Yahoo(_cae), "prices")
    assert descarga_masiva.leer(sv, grupo)["fallidas"] == set(grupo)


def test_de_una_vacia_en_un_bloque_de_antes_se_pregunta(session_factory):
    """Sin `fallidos` no se sabe si falló o no existe: no se da por inexistente."""
    yahoo = Yahoo()
    sv, grupo = _de_una_version_anterior(session_factory, 1, yahoo)
    bloque = sv.cache.get("bulk_momentum", {"symbols": grupo})
    sv.cache.set("bulk_momentum", {"symbols": grupo}, {**bloque, "prices": {**bloque["prices"], "MSFT": None}})
    assert descarga_masiva.leer(sv, grupo)["precios"]["MSFT"]["last"] == _precio("MSFT")["last"]
    assert yahoo.pedidos == [["MSFT"]]


def test_la_que_se_repregunta_y_no_existe_deja_de_contar_como_fallida(session_factory):
    def no_esta(_symbols):
        raise DataNotFoundError("yfinance: sin datos para CERN")

    sv = servicio(session_factory, Yahoo(no_esta))
    sv.cache.set("bulk_momentum", {"symbols": ["AAPL", "CERN"]}, {
        "momentum": {}, "prices": {"AAPL": _precio("AAPL"), "CERN": None}, "splits": {}, "fallidos": ["CERN"], "as_of": iso_utc()})
    assert descarga_masiva.leer(sv, ["AAPL", "CERN"])["fallidas"] == set()


def test_sin_saber_los_desdoblamientos_no_se_afirma_que_no_hubo():
    sv = SimpleNamespace(get=lambda *_a, **_k: {"prices": {"BKNG": _precio("BKNG")}, "momentum": {}, "as_of": iso_utc()})
    assert descarga_masiva.leer(sv, ["BKNG"])["splits"] == {}


def test_yahoo_que_no_la_tiene_no_es_un_fallo():
    def get(*_a, **_k):
        raise DataNotFoundError("yfinance: sin datos para CERN")

    r = descarga_masiva.leer(SimpleNamespace(get=get), ["CERN"])
    assert r["fallidas"] == set() and r["precios"] == {}
    # De un grupo entero no es creíble.
    assert descarga_masiva.leer(SimpleNamespace(get=get), ["CERN", "KO"])["fallidas"] == {"CERN", "KO"}


# --- Hermano: con EDGAR caído, la lista de ayer sigue cubriendo el mercado ----------


def test_con_edgar_caido_se_puntua_con_las_cuentas_de_ayer_sin_gastar_presupuesto(session_factory):
    """La copia rescatada no se renueva: cada pasada volvía a gastar el presupuesto en
    las mismas y el resto se quedaba «pendiente por los límites gratuitos»."""
    reloj = [datetime.now(timezone.utc) - timedelta(hours=26)]
    sv = servicio(session_factory, Yahoo(), Edgar(), now=lambda: reloj[0])
    assert lista(session_factory, sv)["pending"] == 0
    reloj[0] = datetime.now(timezone.utc)
    caido = Edgar(cae=True)
    sv.router.providers["edgar"] = caido
    d = lista(session_factory, sv, budget=5)
    assert d["pending"] == 0 and d["fallidas"] == 0
    # A la tercera empresa se deja de preguntar por todas, y se vuelve a probar a las
    # cinco siguientes: 4 de 18, no 18 (cada una, tres intentos y tres segundos).
    assert len(set(caido.pedidos)) == 4
    # Y se dice: el Multifactor lo decía y la lista, con las mismas cuentas, no.
    assert d["cuentas_viejas"] == d["scored"] == 18
    assert "18 van con las últimas cuentas guardadas" in d["note"]
    assert all(s["context"]["cuentas_viejas"] for s in d["signals"])


def test_edgar_que_se_recupera_a_mitad_se_vuelve_a_usar(session_factory):
    """Un corte de un minuto no puede dejar sin cuentas al resto del mercado."""
    class Corte(Edgar):
        def get_financials(self, symbol):
            self.cae = len(set(self.pedidos) | {symbol}) <= 3
            return super().get_financials(symbol)

    edgar = Corte()
    d = lista(session_factory, servicio(session_factory, Yahoo(), edgar))
    # Las tres del corte y las cinco que se saltaron; de la novena en adelante, bien.
    assert d["fallidas"] == 8 and d["scored"] == 10
    segunda = lista(session_factory, servicio(session_factory, Yahoo(), Edgar()))
    assert segunda["complete"] is True
