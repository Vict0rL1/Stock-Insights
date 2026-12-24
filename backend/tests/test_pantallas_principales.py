"""Lo que el backend sirve a Inicio, Explorar y Mercado, y dice de lo que no pudo
leer (revisión del 24 dic).

Con el servicio REAL —router, caché y límites— y proveedores de mentira: los
fallos de aquí salían justo de lo que un servicio falso se salta (los reintentos,
el presupuesto que se gasta en lo mismo, la copia caducada).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.analysis.markets import load_market
from app.cache.cache import CacheStore, MarketDataService
from app.db.engine import get_session
from app.db.models import Instrument, Position
from app.deps import get_service
from app.main import app
from app.providers.base import DataNotFoundError, DataProvider, ProviderError, iso_utc
from app.providers.router import DataRouter, RateLimiter
from tests.test_multifactor_api import _periodos

SIN_TOPE = ((10**6, 60),)
FRED_CAIDO = ProviderError("fred: HTTP 503")
EDGAR_CAIDO = ProviderError("edgar: HTTP 503")


class Yahoo(DataProvider):
    name = "yfinance"
    capabilities = frozenset({"bulk_momentum", "etf_data"})

    def __init__(self, etfs=None):
        self.etfs = etfs or {}

    def get_bulk_momentum(self, symbols):
        return {
            "momentum": {s: (i % 11) / 20 - 0.25 for i, s in enumerate(symbols)},
            "prices": {s: {"last": 50.0 + (i % 40) * 3, "daily_vol_pct": 0.8 + (i % 9) * 0.25, "change_pct": 0.1,
                           "spark": [1.0, 2.0], "points": 251} for i, s in enumerate(symbols)},
            "splits": {},
            "as_of": iso_utc(),
        }

    def get_etf_data(self, symbol):
        x = self.etfs[symbol]
        if isinstance(x, Exception):
            raise x
        return {"symbol": symbol, "name": symbol, "category": None, "expense_ratio": 0.001, "aum": 1e9,
                "dividend_yield": None, "currency": "USD", "top_holdings": [], "sector_weights": {},
                "composicion_error": None, "as_of": iso_utc(), **x}


class Edgar(DataProvider):
    name = "edgar"
    capabilities = frozenset({"financials"})

    def __init__(self, responde):
        self.responde, self.pedidas = responde, []

    def get_financials(self, symbol):
        self.pedidas.append(symbol)
        r = self.responde(symbol)
        if isinstance(r, Exception):
            raise r
        return {"symbol": symbol, "periods": r, "as_of": iso_utc()}


class Fred(DataProvider):
    name = "fred"
    capabilities = frozenset({"macro"})

    def __init__(self, responde):
        self.responde, self.pedidas = responde, []

    def get_macro(self, series_id, start):
        self.pedidas.append(series_id)
        r = self.responde(series_id)
        if isinstance(r, Exception):
            raise r
        return {"series_id": series_id, "points": r, "as_of": iso_utc()}


class Finnhub(DataProvider):
    name = "finnhub"
    capabilities = frozenset({"earnings_calendar"})

    def __init__(self, eventos):
        self.eventos = eventos

    def get_earnings_calendar(self, start, end):
        return {"events": self.eventos, "as_of": iso_utc()}


@pytest.fixture
def montar(session_factory):
    """(cliente, esperas, reloj): la app con esos proveedores. `esperas` son los
    segundos que el router durmió entre reintentos."""

    def _montar(*proveedores, reloj=None):
        esperas: list[float] = []
        reloj = reloj if reloj is not None else {"ahora": datetime.now(timezone.utc)}
        limites = {p.name: SIN_TOPE for p in proveedores}
        router = DataRouter({p.name: p for p in proveedores}, RateLimiter(session_factory, limites), sleep=esperas.append)
        servicio = MarketDataService(router, CacheStore(session_factory, now=lambda: reloj["ahora"]))

        def _session():
            with session_factory() as s:
                yield s

        app.dependency_overrides[get_service] = lambda: servicio
        app.dependency_overrides[get_session] = _session
        return TestClient(app), esperas, reloj

    yield _montar
    app.dependency_overrides.clear()


def _multifactor(c, **cuerpo):
    r = c.post("/api/screener/multifactor", json=cuerpo)
    assert r.status_code == 200, r.text
    return r.json()


# --- Multifactor con EDGAR caído (PANTALLAS_PRINCIPALES-6) ---------------------


def test_con_edgar_caido_el_multifactor_no_se_da_por_completo(montar):
    """Canadá: «Universo completo: 44 empresas evaluadas», ordenadas solo por
    momentum y volatilidad, sin una palabra sobre EDGAR."""
    c, *_ = montar(Yahoo(), Edgar(lambda s: EDGAR_CAIDO))
    # Ninguna entra: con solo el precio sus notas son más extremas y encabezaban la lista.
    r = c.post("/api/screener/multifactor", json={"market": "canada"})
    assert r.status_code == 502
    assert "44 sin cuentas porque EDGAR falló" in r.json()["detail"] and "Universo completo" not in r.json()["detail"]


def test_con_edgar_caido_deja_de_preguntar_y_no_promete_seguir_por_donde_iba(montar):
    """S&P 500: 60 empresas × 3 intentos y 180 s de esperas en CADA pasada, siempre
    las mismas 60, y «Faltan 442… seguirá por donde iba»."""
    edgar = Edgar(lambda s: EDGAR_CAIDO)
    c, esperas, _ = montar(Yahoo(), edgar)
    detalle = c.post("/api/screener/multifactor", json={"market": "us_sp500"}).json()["detail"]
    # Tres seguidos y, de vez en cuando, otro por si ya contesta (`cuentas_edgar`).
    assert len(set(edgar.pedidas)) <= 10 and sum(esperas) <= 30, (len(set(edgar.pedidas)), sum(esperas))
    assert "502 sin cuentas porque EDGAR falló" in detalle and "por donde iba" not in detalle


def test_con_edgar_caido_usa_las_cuentas_de_ayer_y_lo_dice(montar):
    """Con todas las cuentas guardadas y caducadas hace dos horas, solo entraban 60
    y nada decía que eran de ayer."""
    responde = {"r": lambda s: _periodos(sum(map(ord, s)))}
    c, _, reloj = montar(Yahoo(), Edgar(lambda s: responde["r"](s)))
    assert _multifactor(c, market="canada")["completo"] is True
    reloj["ahora"] += timedelta(hours=26)
    responde["r"] = lambda s: EDGAR_CAIDO
    d = _multifactor(c, market="canada", budget=10)
    assert d["pendientes"] == [] and d["fallidas"] == []
    assert len(d["cuentas_viejas"]) == 44 and d["ranking"][0]["cobertura"] > 0.9
    assert "44 empresas van con las últimas cuentas guardadas" in d["nota_cobertura"]


def test_sin_edgar_configurado_tambien_se_dice(montar):
    """Sin EDGAR_USER_AGENT en .env era también «Universo completo»."""
    c, *_ = montar(Yahoo())
    d = _multifactor(c, market="canada")
    assert d["completo"] is False
    assert "44 empresas van sin cuentas porque falta EDGAR_USER_AGENT" in d["nota_cobertura"]


def test_que_edgar_no_tenga_una_empresa_no_es_un_fallo(montar):
    """Lo que EDGAR contesta que no tiene no lo tendrá en la pasada siguiente."""
    c, *_ = montar(Yahoo(), Edgar(lambda s: DataNotFoundError("edgar: no registrada") if s == "SHOP" else _periodos(3)))
    d = _multifactor(c, market="canada")
    assert d["completo"] is True and d["fallidas"] == []
    assert "Universo completo" in d["nota_cobertura"] and "1 no la tiene EDGAR" in d["nota_cobertura"]


def test_un_fallo_suelto_no_corta_la_pasada(montar):
    fallan = {c["symbol"] for i, c in enumerate(load_market("canada")["sectors"]["Financials"]) if i % 2 == 0}
    c, *_ = montar(Yahoo(), Edgar(lambda s: EDGAR_CAIDO if s in fallan else _periodos(3)))
    d = _multifactor(c, market="canada")
    assert {f["symbol"] for f in d["fallidas"]} == fallan


# --- La advertencia del Multifactor y los textos que mandaban a «Hoy» ----------


def test_la_advertencia_del_multifactor_no_da_por_validada_la_lista(montar):
    """Decía que el backtest «valida» «cuatro familias»: la lista puntúa tres, y las
    reglas pueden estar sin calibrar o refutadas (LIMPIEZA-6)."""
    c, *_ = montar(Yahoo(), Edgar(lambda s: _periodos(3)))
    texto = _multifactor(c, market="canada")["advertencia"]
    assert "cuatro familias" not in texto and "valida el" not in texto
    assert "mide la lista del día (valor, calidad y momentum), no este" in texto


def test_sin_referencia_se_manda_a_una_vista_que_existe():
    """«Ejecuta el barrido de mercado en «Hoy»»: no hay vista «Hoy» (LIMPIEZA-11)."""
    from app.analysis.portfolio_risk import caracteristicas_ponderadas

    nota = caracteristicas_ponderadas([{"symbol": "KO", "peso": 1.0, "metrics": {"pe_ratio": 20.0}}])["nota"]
    assert "Hoy" not in nota and "Explorar › Ideas de la app" in nota


def test_el_informe_manda_a_donde_estan_los_filings():
    """«La pestaña Filings» dejó de serlo: es una sección de Novedades (LIMPIEZA-11)."""
    from app.analysis.deep_dive import business_section

    nota = business_section([], {})["note"]
    assert "pestaña Filings" not in nota and "Novedades › Filings" in nota


# --- Lo que la lista del día no pudo puntuar (PANTALLAS_PRINCIPALES-3) ----------


def test_las_que_no_se_puntuaron_llevan_su_nombre(montar):
    """Buscar «Marsh» en Explorar contestaba «no está en el S&P 500» con MMC sin
    puntuar: la respuesta solo traía el símbolo."""
    c, *_ = montar(Yahoo(), Edgar(lambda s: DataNotFoundError("edgar: no registrada") if s == "SHOP" else _periodos(3)))
    d = c.get("/api/signals/today?market=canada&budget=600").json()
    shop = next(u for u in d["unavailable"] if u["symbol"] == "SHOP")
    assert shop["name"] == next(e["name"] for e in load_market("canada")["companies"] if e["symbol"] == "SHOP")
    assert shop["reason"]


# --- Curva y macro con FRED caído (PANTALLAS_PRINCIPALES-10) --------------------

HOY = datetime.now(timezone.utc).date()


def _serie(valor=4.0, dias=800):
    return [{"ts": (HOY - timedelta(days=d)).isoformat(), "value": valor} for d in range(dias, 0, -5)]


@pytest.mark.parametrize("ruta", ["/api/market/yield-curve", "/api/market/macro"])
def test_con_fred_caido_la_respuesta_dice_que_fallo(montar, ruta):
    """Ocho guiones, «Spread: —» y «sin fecha», como si el dato no existiera, tras
    36 s de esperas."""
    c, esperas, _ = montar(Fred(lambda s: FRED_CAIDO))
    d = c.get(ruta).json()
    assert "FRED" in d["error"] and "503" in d["error"]
    assert sum(esperas) <= 6


@pytest.mark.parametrize("ruta", ["/api/market/yield-curve", "/api/market/macro"])
def test_sin_clave_de_fred_tambien(montar, ruta):
    c, *_ = montar(Yahoo())
    assert "sin clave" in c.get(ruta).json()["error"]


def test_si_solo_falla_una_serie_se_pintan_las_demas_y_se_nombra(montar):
    c, *_ = montar(Fred(lambda s: FRED_CAIDO if s in ("DGS5", "FEDFUNDS") else _serie()))
    curva = c.get("/api/market/yield-curve").json()
    assert curva["error"] is None and "5A" in curva["aviso"] and "10A" not in curva["aviso"]
    macro = c.get("/api/market/macro").json()
    assert macro["error"] is None and "Tasa Fed" in macro["aviso"]


def test_con_todo_leido_no_hay_aviso(montar):
    c, *_ = montar(Fred(lambda s: _serie()))
    for ruta in ("/api/market/yield-curve", "/api/market/macro"):
        d = c.get(ruta).json()
        assert d["error"] is None and d["aviso"] is None


def test_fred_caido_al_dia_siguiente_sirve_la_copia_guardada(montar, monkeypatch):
    """La fecha de inicio («hoy menos 14 días») iba en la clave de la caché: al día
    siguiente era otra y la copia guardada no se encontraba nunca."""
    responde = {"r": lambda s: _serie()}
    c, _, reloj = montar(Fred(lambda s: responde["r"](s)), reloj={"ahora": datetime(2026, 12, 10, 15, tzinfo=timezone.utc)})

    class Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return reloj["ahora"]

    monkeypatch.setattr("app.routers.market.datetime", Reloj)
    for ruta in ("/api/market/yield-curve", "/api/market/macro"):
        assert c.get(ruta).json()["aviso"] is None
    reloj["ahora"] += timedelta(hours=30)
    responde["r"] = lambda s: FRED_CAIDO
    for ruta in ("/api/market/yield-curve", "/api/market/macro"):
        d = c.get(ruta).json()
        assert d["error"] is None and "última copia guardada, de hace 30 h" in d["aviso"], ruta
    assert all(p["value"] == 4.0 for p in c.get("/api/market/yield-curve").json()["curve"])


# --- Calendario: los tuyos (PANTALLAS_PRINCIPALES-12) ---------------------------


def _anotar(session_factory, *simbolos):
    with session_factory() as s:
        for symbol in simbolos:
            i = Instrument(symbol=symbol, currency="USD")
            s.add(i)
            s.flush()
            s.add(Position(instrument_id=i.id, quantity=1, cost_basis=50.0, stop=40.0,
                           opened_at=datetime.now(timezone.utc) - timedelta(days=3)))
        s.commit()


def _evento(symbol, dias):
    return {"symbol": symbol, "date": (HOY + timedelta(days=dias)).isoformat(), "hour": None, "quarter": 4, "year": 2026,
            "eps_estimate": None, "eps_actual": None, "revenue_estimate": None, "revenue_actual": None}


def test_el_calendario_reconoce_las_tuyas_se_escriban_como_se_escriban(montar, session_factory):
    """BRK-B en cartera y BRK.B en el calendario: «ninguna empresa de tu cartera
    presenta cuentas»."""
    _anotar(session_factory, "BRK-B", "KO", "SHOP.TO")
    c, *_ = montar(Finnhub([_evento("SHOP", 2), _evento("BRK.B", 4), _evento("AAPL", 1)]))
    d = c.get("/api/market/calendar").json()
    assert [(e["symbol"], e["date"]) for e in d["tuyos"]] == [("BRK-B", (HOY + timedelta(days=4)).isoformat())]
    # SHOP.TO no es SHOP: no se empareja, se dice que el calendario no la trae.
    assert d["sin_cubrir"] == ["SHOP.TO"]


def test_los_tuyos_se_buscan_en_todo_el_calendario_no_solo_en_lo_que_se_sirve(montar, session_factory):
    _anotar(session_factory, "KO")
    c, *_ = montar(Finnhub([_evento(f"AA{i}", 1) for i in range(300)] + [_evento("KO", 9)]))
    d = c.get("/api/market/calendar").json()
    assert len(d["events"]) == 120 and d["total"] == 301
    assert [e["symbol"] for e in d["tuyos"]] == ["KO"]


def test_con_el_calendario_caido_no_se_afirma_que_no_haya_ninguna_tuya(montar, session_factory):
    _anotar(session_factory, "KO")
    c, *_ = montar(Yahoo())
    d = c.get("/api/market/calendar").json()
    assert d["error"] and d["events"] is None and d["tuyos"] is None


# --- ETFs (PANTALLAS_PRINCIPALES-7 y 11) ---------------------------------------

CON_COMPOSICION = {"top_holdings": [{"symbol": "AAPL", "name": "Apple", "weight": 0.07}]}
# Yahoo contesta de dos formas lo mismo: con la lista vacía y sin error (GLD, BND y
# TLT de verdad, el 24 dic) o sin el bloque entero, que el proveedor convierte en texto.
NO_PUBLICA = [{}, {"composicion_error": "Yahoo no publica la composición de este fondo"}]
NO_LEIDA = "No se ha podido leer la composición de al menos uno de los dos"


def _solapamiento(c, simbolos):
    d = c.get(f"/api/etfs/compare/side-by-side?symbols={simbolos}").json()
    return d, d["overlaps"][0]


@pytest.mark.parametrize("gld", NO_PUBLICA)
def test_un_fondo_que_no_publica_su_composicion_no_es_uno_que_no_se_pudo_leer(montar, gld):
    """Del oro de GLD, el solapamiento decía «no se ha podido leer la composición»."""
    c, *_ = montar(Yahoo({"SPY": CON_COMPOSICION, "GLD": gld}))
    _, o = _solapamiento(c, "SPY,GLD")
    assert o["overlap_weight"] is None
    assert o["motivo"] == "Yahoo no publica la composición de GLD: no se sabe cuánto se solapan. No es 0\u00a0%, es desconocido."


def _guardar_sin_leer(symbol):
    """La copia que dejaba la app antes del 24 dic: un 429 guardado siete días como dato."""
    servicio = app.dependency_overrides[get_service]()
    servicio.cache.set("etf_data", {"symbol": symbol}, {
        "symbol": symbol, "name": symbol, "expense_ratio": 0.002, "aum": 5e9, "currency": "USD", "top_holdings": [],
        "sector_weights": {}, "composicion_error": "no se pudo leer la composición: HTTP Error 429: Too Many Requests",
        "as_of": iso_utc(), "source": "yfinance",
    })


def test_la_copia_de_una_composicion_que_no_se_leyo_se_vuelve_a_pedir(montar):
    c, *_ = montar(Yahoo({"SPY": CON_COMPOSICION, "QQQ": CON_COMPOSICION}))
    _guardar_sin_leer("SPY")
    d, o = _solapamiento(c, "SPY,QQQ")
    assert [h["symbol"] for h in d["etfs"][0]["top_holdings"]] == ["AAPL"]
    assert o["overlap_weight"] == pytest.approx(0.07)


@pytest.mark.parametrize("otro", ["QQQ", "GLD"])
def test_si_sigue_sin_poder_leerse_no_se_dice_que_no_la_publique(montar, otro):
    """De SPY, «Yahoo no publica la composición» es falso: un 429 no dice eso. Lo que
    sí llegó (su coste) no se pierde."""
    c, *_ = montar(Yahoo({"SPY": ProviderError("yfinance: 429"), "QQQ": CON_COMPOSICION, "GLD": {}}))
    _guardar_sin_leer("SPY")
    for _ in range(2):  # y la segunda vez que se mira, tampoco
        d, o = _solapamiento(c, f"SPY,{otro}")
        assert o["overlap_weight"] is None and o["motivo"].startswith(NO_LEIDA)
        assert d["etfs"][0]["expense_ratio"] == 0.002 and "429" in d["etfs"][0]["composicion_error"]


def test_si_no_se_pudo_leer_ningun_etf_se_dice_por_que(montar):
    """Un 429 al pedir solo QQQ salía «No se pudo obtener ninguno de los ETFs
    indicados», con un 422 (como si estuviera mal pedido) y sin el motivo."""
    c, *_ = montar(Yahoo({"QQQ": ProviderError("yfinance: 429 Too Many Requests")}))
    comparar = c.get("/api/etfs/compare/side-by-side?symbols=QQQ").json()
    assert "429" in comparar["errors"]["QQQ"]
    r = c.get("/api/etfs/recomendar?symbols=QQQ")
    assert r.status_code == 502 and "QQQ" in r.json()["detail"] and "429" in r.json()["detail"]


# --- La misma empresa escrita de dos formas, en los demás calendarios -----------


@pytest.mark.parametrize("tuyo", ["BRK-B", "BRK.B"])
def test_los_resultados_de_berkshire_se_encuentran_se_escriba_como_se_escriba(montar, session_factory, tuyo):
    """Opciones, expectativas y el informe a fondo comparaban el texto exacto con el
    del calendario."""
    from app.routers.options import _fechas_de_resultados, _pasados_y_proximo

    c, *_ = montar(Finnhub([{**_evento("BRK.B", 4), "eps_estimate": 5.0}]))
    servicio = app.dependency_overrides[get_service]()
    _, proximo = _pasados_y_proximo(_fechas_de_resultados(servicio, tuyo, HOY)[0], HOY)
    assert proximo == HOY + timedelta(days=4)
    r = c.post(f"/api/expectativas/{tuyo}/proximos-resultados")
    assert r.status_code == 200, r.text
    # Y el consenso de esa misma fila, al capturar las expectativas.
    assert "eps_diluted" in [x["metrica"] for x in r.json()["captura"]["registradas"]]


@pytest.mark.parametrize("tuyo", ["BRK-B", "BRK.B"])
def test_el_informe_a_fondo_encuentra_los_resultados_de_berkshire(session_factory, tuyo):
    from app.deps import get_llm
    from tests.test_deep_dive_api import DeepDiveService

    class Servicio(DeepDiveService):
        def get(self, data_type, **kwargs):
            if data_type == "earnings_calendar":
                return {"events": [_evento("BRK.B", 4)], "source": "finnhub", "as_of": iso_utc()}
            return super().get(data_type, **kwargs)

    def _session():
        with session_factory() as s:
            yield s

    app.dependency_overrides.update({get_service: Servicio, get_session: _session, get_llm: lambda: None})
    try:
        d = TestClient(app).get(f"/api/deep-dive/{tuyo}").json()
    finally:
        app.dependency_overrides.clear()
    assert (HOY + timedelta(days=4)).isoformat() in str(d["catalysts"])


def test_misma_empresa_no_quita_el_sufijo_de_una_bolsa():
    from app.simbolos import misma_empresa

    assert misma_empresa("BRK-B", "BRK.B") and misma_empresa("ko", "KO")
    assert not misma_empresa("T.TO", "T") and not misma_empresa(None, None)


def test_con_la_fuente_caida_lo_vigente_de_la_cache_no_sale_como_viejo(montar):
    """La curva a medias en la caché: con FRED caído después, los plazos ya
    guardados de hoy son de hoy."""
    responde = {"r": lambda s: _serie() if s in ("DGS10", "DGS30") else FRED_CAIDO}
    fred = Fred(lambda s: responde["r"](s))
    c, *_ = montar(fred)
    servicio = app.dependency_overrides[get_service]()
    from app.routers.market import _desde

    for serie in ("DGS10", "DGS30"):
        servicio.get("macro", series_id=serie, start=_desde(14))
    responde["r"] = lambda s: FRED_CAIDO
    d = c.get("/api/market/yield-curve").json()
    assert d["error"] is None and "última copia" not in d["aviso"] and "1M" in d["aviso"]
    assert {p["tenor"]: p["value"] for p in d["curve"]}["10A"] == 4.0
