"""El endpoint del screener multifactor, con su presupuesto y su coste.

Lo que se fija aquí es sobre todo la promesa de coste: este screener no puede
gastar ni una llamada más que la lista diaria. Si algún día alguien enruta los
fundamentales por el proveedor de pago «porque es más cómodo», la cuota se seca
en los primeros 60 símbolos y el resto del mercado queda sin puntuar — que es
exactamente el fallo que ya costó una vez.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.analysis.markets import load_market
from app.db.engine import get_session
from app.deps import get_service
from app.main import app
from app.providers.base import iso_utc
from tests.test_scan import FakeCache

MERCADO = "us_sp500"


def _periodos(semilla: int, n: int = 8) -> list[dict]:
    """Ocho ejercicios anuales con la forma que produce EDGAR."""
    salida = []
    for i in range(n):
        escala = 1.0 + i * 0.1
        salida.append(
            {
                "fiscal_year": 2017 + i,
                "end_date": f"{2017 + i}-12-31",
                "revenue": 1_000e6 * escala * (1 + semilla % 5),
                "gross_profit": 400e6 * escala,
                "operating_income": 200e6 * escala * (1 + semilla % 3),
                "net_income": 150e6 * escala,
                "eps_diluted": 3.0 * escala,
                "equity": 1_200e6,
                "total_assets": 3_000e6,
                "current_assets": 900e6,
                "current_liabilities": 600e6,
                "long_term_debt": 500e6 + semilla * 1e6,
                "short_term_debt": 100e6,
                "cash": 300e6,
                "interest_expense": 30e6,
                "cfo": 250e6 * escala,
                "capex": 80e6,
                "shares_outstanding": 100e6,
            }
        )
    return salida


class FakeService:
    """Devuelve datos deterministas y CUENTA las llamadas de cada tipo."""

    def __init__(self):
        self.cache = FakeCache()
        self.llamadas: dict[str, int] = {}

    def get(self, data_type, **kwargs):
        self.llamadas[data_type] = self.llamadas.get(data_type, 0) + 1
        common = {"source": "fake", "as_of": iso_utc(), "cached": False}
        if data_type == "bulk_momentum":
            symbols = kwargs["symbols"]
            return {
                **common,
                "splits": {},
                "momentum": {s: (i % 11) / 20 - 0.25 for i, s in enumerate(symbols)},
                "prices": {
                    s: {
                        "last": 50.0 + (i % 40) * 3,
                        "daily_vol_pct": 0.8 + (i % 9) * 0.25,
                        "spark": [90.0, 95.0, 100.0],
                        "points": 251,
                    }
                    for i, s in enumerate(symbols)
                },
            }
        if data_type == "financials":
            symbol = kwargs["symbol"]
            payload = {
                **common,
                "symbol": symbol,
                "periods": _periodos(sum(ord(c) for c in symbol)),
            }
            # El servicio real cachea lo que descarga; el presupuesto depende de
            # ello, así que el doble tiene que hacer lo mismo.
            self.cache.set("financials", {"symbol": symbol}, payload)
            return payload
        raise AssertionError(f"tipo inesperado: {data_type}")


@pytest.fixture
def client(session_factory):
    service = FakeService()

    def override_session():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as c:
        yield c, service
    app.dependency_overrides.clear()


def _correr(c, **body):
    r = c.post("/api/screener/multifactor", json={"market": MERCADO, **body})
    assert r.status_code == 200, r.text
    return r.json()


def test_devuelve_un_ranking_con_las_seis_familias(client):
    c, _ = client
    data = _correr(c, budget=120)
    assert data["ranking"], data["nota_cobertura"]
    fila = data["ranking"][0]
    assert fila["puesto"] == 1
    assert set(fila["familias"]) == {
        "value", "quality", "momentum", "growth", "low_volatility", "size"
    }
    assert fila["name"] and fila["price"]


def test_no_gasta_ni_una_llamada_al_proveedor_de_pago(client):
    """La palanca de coste más grande de la app: `fundamentals` va a Finnhub
    (60/min) y `financials` a EDGAR (gratis). Este screener usa EDGAR."""
    c, service = client
    _correr(c, budget=120)
    assert service.llamadas.get("fundamentals", 0) == 0
    assert service.llamadas.get("quote", 0) == 0
    assert service.llamadas.get("financials", 0) > 0


def test_el_presupuesto_limita_las_descargas_nuevas_y_deja_el_resto_pendiente(client):
    c, service = client
    data = _correr(c, budget=20)
    assert service.llamadas.get("financials", 0) <= 20
    assert data["pendientes"]
    assert data["completo"] is False
    assert "seguirá por donde iba" in data["nota_cobertura"]


def test_una_segunda_pasada_avanza_porque_lo_cacheado_es_gratis(client):
    c, service = client
    _correr(c, budget=20)
    primera = service.llamadas["financials"]
    _correr(c, budget=20)
    # La segunda tanda descarga 20 NUEVAS, no vuelve a pagar las 20 anteriores.
    assert service.llamadas["financials"] <= primera + 20


def test_los_pesos_del_cliente_cambian_el_orden(client):
    c, _ = client
    por_value = _correr(c, budget=150, weights={"value": 1})
    por_momentum = _correr(c, budget=150, weights={"momentum": 1})
    assert por_value["pesos"] == {"value": 1.0}
    assert [f["symbol"] for f in por_value["ranking"][:5]] != [
        f["symbol"] for f in por_momentum["ranking"][:5]
    ]


def test_un_peso_negativo_se_rechaza_con_422(client):
    c, _ = client
    r = c.post(
        "/api/screener/multifactor",
        json={"market": MERCADO, "weights": {"value": -1}, "budget": 20},
    )
    assert r.status_code == 422
    assert "en contra" in r.json()["detail"]


def test_las_primeras_traen_su_percentil_historico(client):
    c, _ = client
    data = _correr(c, budget=150, con_historia=5)
    con = [f for f in data["ranking"] if "historia" in f]
    assert len(con) == 5
    historia = con[0]["historia"]
    assert historia["ejercicios"] == 8
    assert historia["metricas"]["roe"]["disponible"] is True
    assert 0.0 <= historia["metricas"]["roe"]["percentil"] <= 1.0
    # Y las que están más abajo no la traen: 500 tablas de percentiles no las
    # lee nadie.
    assert "historia" not in data["ranking"][50]


def test_un_mercado_desconocido_da_404(client):
    c, _ = client
    r = c.post("/api/screener/multifactor", json={"market": "no_existe"})
    assert r.status_code == 404


def test_la_meta_expone_familias_y_pesos_de_partida(client):
    c, _ = client
    meta = c.get("/api/screener/multifactor/meta").json()
    assert set(meta["familias"]) == {
        "value", "quality", "momentum", "growth", "low_volatility", "size"
    }
    assert abs(sum(meta["pesos_por_defecto"].values()) - 1.0) < 1e-9
    assert any(m["key"] == MERCADO for m in meta["markets"])


def test_el_universo_real_se_puntua_por_sector_no_en_bloque(client):
    """Los 11 sectores GICS del S&P 500 dan 11 cortes transversales, no uno."""
    c, _ = client
    # El S&P 500 pasa de 500 empresas y el tope por petición es 500: la segunda
    # pasada termina el mercado gratis, porque lo de la primera ya está cacheado.
    _correr(c, budget=500)
    data = _correr(c, budget=500)
    assert data["completo"] is True, data["nota_cobertura"]
    assert len(data["sectores"]) == len(load_market(MERCADO)["sectors"])
    # Ningún sector debe copar el podio si la normalización es sectorial.
    sectores_top = {f["sector"] for f in data["ranking"][:10]}
    assert len(sectores_top) >= 3, sectores_top


# --- Un fallo de las fuentes no es un universo completo (24 dic) -------------------


def _con_edgar(client, falla):
    from app.providers.router import AllProvidersFailedError

    c, service = client
    sano = service.get

    def get(tipo, **kw):
        if tipo == "financials" and falla(kw["symbol"]):
            service.llamadas["financials"] = service.llamadas.get("financials", 0) + 1
            raise AllProvidersFailedError(tipo, {"edgar": service.motivo})
        return sano(tipo, **kw)

    service.motivo = "edgar: HTTP 503"
    service.get = get
    return c, service


def test_con_edgar_caido_no_dice_universo_completo_ni_ordena_por_medio_dato(client):
    """Caía mientras se pedían las financieras: las cinco primeras del S&P 500 eran
    financieras sin una cuenta leída (cobertura 35 %), con «completo: true»."""
    from app.analysis.markets import sectores_de

    sector = sectores_de(MERCADO)
    c, service = _con_edgar(client, lambda s: sector[s] == "Financials")
    d = _correr(c, budget=500)
    caidas = {f["symbol"] for f in d["fallidas"]}
    # Ninguna de ellas, ni las pocas del sector siguiente hasta que se vio que volvía.
    assert {s for s, x in sector.items() if x == "Financials"} <= caidas
    assert len(caidas) < 160
    puntuadas = {f["symbol"] for f in d["ranking"]}
    assert puntuadas and not caidas & puntuadas
    assert min(f["cobertura"] for f in d["ranking"]) > 0.5
    assert d["completo"] is False and "Universo completo" not in d["nota_cobertura"]
    assert "sin cuentas porque EDGAR falló" in d["nota_cobertura"]
    # No «vuelve a lanzarlo y seguirá por donde iba»: lo que falta no es presupuesto.
    assert "por donde iba" not in d["nota_cobertura"]


def test_tras_tres_fallos_seguidos_deja_de_insistir_y_no_gasta_presupuesto(client):
    """Cada pasada pedía las mismas 60, 180 intentos y tres minutos, y siempre
    faltaban 442."""
    c, service = _con_edgar(client, lambda _s: True)
    r = c.post("/api/screener/multifactor", json={"market": MERCADO, "budget": 10})
    assert r.status_code == 502 and "sin cuentas porque EDGAR falló" in r.json()["detail"]
    # Tres, y siete pruebas cada vez más espaciadas en las otras 499.
    assert service.llamadas["financials"] <= 10


def test_sin_edgar_configurado_se_ordena_pero_se_dice_que_faltan_las_cuentas(client):
    from app.providers.router import SIN_CLAVE

    c, service = _con_edgar(client, lambda _s: True)
    service.motivo = SIN_CLAVE
    d = _correr(c, budget=10)
    assert d["ranking"] and d["fallidas"] == [] and d["completo"] is False
    assert d["pendientes"] == []  # no hay nada que descargar en otra pasada
    assert "falta EDGAR_USER_AGENT" in d["nota_cobertura"]


def test_un_desdoblamiento_no_abarata_a_nadie(client):
    """Booking, 25×1 tras su 10-K: el precio ya venía dividido y sus cuentas, no."""
    c, service = client
    sano = service.get
    antes = {f["symbol"]: f["familias"] for f in _correr(c, budget=500)["ranking"]}
    service.cache = FakeCache()

    def get(tipo, **kw):
        r = sano(tipo, **kw)
        if tipo == "bulk_momentum":
            return {**r, "splits": {"BKNG": [{"fecha": "2026-04-06", "factor": 25.0}]}}
        if kw["symbol"] == "BKNG":
            r = {**r, "periods": [{**p, "eps_diluted": p["eps_diluted"] * 25,
                                   "shares_outstanding": p["shares_outstanding"] / 25} for p in r["periods"]]}
            service.cache.set("financials", {"symbol": "BKNG"}, r)
        return r

    service.get = get
    despues = {f["symbol"]: f["familias"] for f in _correr(c, budget=500)["ranking"]}
    assert despues == {s: pytest.approx(f) for s, f in antes.items()}


def test_una_escision_no_multiplica_el_tamano_de_la_empresa(client):
    """Yahoo la cuenta como un desdoblamiento: Corteva, con un factor de 6,665 al separar
    una filial, capitalizaba 6,7 veces lo que vale (y el factor Tamaño, con ella)."""
    from app.routers.screener import _reunir

    c, service = client
    sano = service.get

    def con(factor):
        def get(tipo, **kw):
            r = sano(tipo, **kw)
            return {**r, "splits": {"CTVA": [{"fecha": "2026-10-01", "factor": factor}]}} if tipo == "bulk_momentum" else r

        service.get, service.cache = get, FakeCache()
        mercado = {"sectors": {"Materials": [{"symbol": s, "name": s} for s in ("CTVA", "LIN", "SHW")]}}
        return {e["symbol"]: e for e in _reunir(service, mercado, 500)["empresas"]}["CTVA"]

    escision, desdoblada = con(6.665), con(2.0)
    # Los múltiplos llevan el precio a la escala de las cuentas; las acciones no se saben.
    assert escision["market_cap"] is None and escision["metrics"]["pb"] is not None
    assert desdoblada["market_cap"] == pytest.approx(2 * sano("financials", symbol="CTVA")["periods"][-1]["shares_outstanding"]
                                                     * desdoblada["price"])


def test_sin_saber_los_desdoblamientos_no_hay_multiplos(client):
    """Un bloque guardado sin ellos, con Yahoo caído: un PER de 0,9 no es «sin comprobar»."""
    from app.routers.screener import _reunir

    c, service = client
    sano = service.get

    def get(tipo, **kw):
        r = sano(tipo, **kw)
        return {k: v for k, v in r.items() if k != "splits"} if tipo == "bulk_momentum" else r

    service.get = get
    mercado = {"sectors": {"Materials": [{"symbol": "CTVA", "name": "CTVA"}]}}
    (e,) = _reunir(service, mercado, 500)["empresas"]
    assert e["metrics"]["pe_ttm"] is None and e["market_cap"] is None and e["metrics"]["roe"] is not None


def test_los_desdoblamientos_recientes_son_los_de_la_descarga_del_precio():
    """Abierta ayer la ficha y desdoblada 10×1 hoy, la copia de ayer decía «ninguno» y el
    PER salía 2,5 donde la lista del día decía 25."""
    from types import SimpleNamespace

    from app.routers.screener import _splits

    viejo, hoy = {"fecha": "2020-08-31", "factor": 4.0}, {"fecha": "2026-12-24", "factor": 10.0}

    def con(guardados, del_bloque):
        cache = SimpleNamespace(get=lambda *_: None if guardados is None else {"splits": guardados})
        bloque = {"splits": {} if del_bloque is None else {"X": del_bloque},
                  "precios": {"X": {"last": 150.0, "as_of": "2026-12-24T15:00:00+00:00"}}}
        return _splits(SimpleNamespace(cache=cache), "X", bloque)

    assert con([viejo], [hoy]) == [viejo, hoy]
    # Al revés: el precio se bajó antes de abrir y la ficha después. Va en la escala del precio.
    assert con([viejo, hoy], []) == [viejo]
    assert con(None, [hoy]) == [hoy]
    assert con([viejo], None) is None  # el bloque no los trae: no se sabe


def test_con_el_precio_de_una_copia_no_dice_universo_completo(client):
    from app.datos import Estado

    c, service = client
    sano = service.get
    service.get = lambda tipo, **kw: (
        {**sano(tipo, **kw), "estado": Estado.VIEJO.value, "as_of": "2026-12-19T21:00:00+00:00"}
        if tipo == "bulk_momentum" else sano(tipo, **kw))
    d = _correr(c, budget=500)
    assert d["completo"] is False and "Universo completo" not in d["nota_cobertura"]
    assert "con el precio del 19 dic 2026: Yahoo no responde ahora" in d["nota_cobertura"]
    assert len(d["precios_viejos"]) == len(d["ranking"])
