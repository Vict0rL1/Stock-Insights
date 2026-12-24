"""Las cuentas y el precio, en la misma acción.

El precio viene ajustado por los desdoblamientos y el BPA y las acciones, como se
presentaron. Hoy, Booking (25×1 en abril de 2026, después de su 10-K) tenía un PER de
0,9; el informe de Netflix (10×1 en noviembre de 2025) la daba por cara frente a una
historia que era cara de verdad, y PDD, cuyo ADR son cuatro acciones, un PER de 38
(revisión del 24 dic). Las cifras, redondeadas de las de verdad."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import analisis_empresa, desdoblamientos, pregunta_ia
from app.analysis import cambios
from app.analysis.fundamentals import growth_summary, salto_de_acciones
from app.analysis.valuation import MARGEN_DE_CAPITALIZACION, base_de_acciones
from app.deps import get_service
from app.main import app
from app.providers.base import DataNotFoundError
from app.providers.edgar import parse_companyfacts
from app.providers.router import AllProvidersFailedError
from app.routers import theses
from tests.companyfacts import ejercicio, montar

AHORA = datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc)


def _cuentas(bpa: list[float], acciones: list[float], *, ingresos=20e9, fcf=6e9) -> dict:
    """Los ejercicios que acaban en 2025, tal como se presentaron."""
    primero = 2026 - len(bpa)
    anos = [
        ejercicio(f"{a}-01-01", f"{a}-12-31", a, n, Revenues=ingresos * 1.1**i, NetIncomeLoss=5e9,
                  EarningsPerShareDiluted=e, NetCashProvidedByUsedInOperatingActivities=fcf * 1.08**i,
                  PaymentsToAcquirePropertyPlantAndEquipment=0.3e9, Assets=30e9, StockholdersEquity=10e9,
                  LongTermDebtNoncurrent=8e9, LongTermDebtCurrent=1e9, CashAndCashEquivalentsAtCarryingValue=5e9)
        for i, (a, e, n) in enumerate(zip(range(primero, 2026), bpa, acciones))
    ]
    return {"symbol": "X", "source": "edgar", "moneda": "USD", "as_of": AHORA.isoformat(), "quarters": [],
            "periods": parse_companyfacts(montar(anos))}


# Seis ejercicios con beneficio y acciones casi constantes: el BPA crece porque recompra.
BPA = [100.0, 110.0, 121.0, 133.1, 146.4, 161.0]
ACCIONES = [41e6, 40e6, 38e6, 36e6, 34e6, 32e6]
# 25×1 el 6 abr 2026, con todas las cuentas ya presentadas; y 10×1 el 17 nov 2025,
# antes del último 10-K, que ya trae el BPA y las acciones nuevos.
BOOKING = (_cuentas(BPA, ACCIONES), [{"fecha": "2026-04-06", "factor": 25.0}], 150.0)
NETFLIX = (_cuentas([*BPA[:5], 16.10], [*ACCIONES[:5], 320e6]), [{"fecha": "2025-11-17", "factor": 10.0}], 375.0)


def _periodo(ano: int, **campos) -> dict:
    return {"fiscal_year": str(ano), "end_date": f"{ano}-12-31", "filed_at": f"{ano + 1}-02-14", **campos}


class Servicio:
    """`splits`: lista, o un error que lanzar. `capitalizacion`: la del perfil, o None."""

    def __init__(self, cuentas, splits, precio, capitalizacion=None, moneda_perfil="USD", barras=()):
        self.cuentas, self.splits, self.precio = cuentas, splits, precio
        self.capitalizacion, self.moneda_perfil, self.barras = capitalizacion, moneda_perfil, list(barras)
        self.cache = self

    def get(self, tipo, params=None, **kw):
        if params is not None:
            return None  # `cache.get`: nada guardado
        comun = {"source": "falso", "as_of": AHORA.isoformat(), "symbol": kw.get("symbol")}
        if tipo == "splits":
            if isinstance(self.splits, Exception):
                raise self.splits
            return {**comun, "splits": self.splits}
        if tipo == "financials":
            return {**self.cuentas}
        if tipo == "quote":
            return {**comun, "price": self.precio, "currency": "USD", "estado": "valido"}
        if tipo == "profile" and self.capitalizacion is not None:
            return {**comun, "market_cap": self.capitalizacion, "currency": self.moneda_perfil, "sector": "Technology"}
        if tipo == "price_history" and self.barras:
            return {**comun, "bars": self.barras}
        raise DataNotFoundError(tipo)


@pytest.fixture
def pedir():
    def cliente(servicio):
        app.dependency_overrides[get_service] = lambda: servicio
        return TestClient(app)

    yield cliente
    app.dependency_overrides.clear()


SIN_YAHOO = AllProvidersFailedError("splits", {"yfinance": "HTTP 429"})


# --- El valor por acción y los múltiplos -----------------------------------------------


@pytest.mark.parametrize("caso, acciones", [(BOOKING, 800e6), (NETFLIX, 320e6)])
def test_el_modulo_valora_con_las_acciones_de_hoy(pedir, caso, acciones):
    r = pedir(Servicio(*caso)).post("/api/valuation/X").json()
    assert r["entradas"]["shares_outstanding"] == pytest.approx(acciones)
    assert r["dcf_inverso"]["market_cap"] == pytest.approx(caso[2] * acciones)
    assert 0 < r["rango_global"]["bajo"] < r["rango_global"]["alto"] < 2000  # con 32 M de acciones, 25 veces más
    dicho = "se desdobló 25×1 el 6 abr 2026" in r["nota_supuestos"]
    assert dicho is (caso is BOOKING)  # en Netflix, el último 10-K ya va en la escala nueva


def test_la_ficha_da_el_per_de_verdad_y_lo_congela_en_esa_escala(session_factory):
    with session_factory() as s:
        a = analisis_empresa.analizar("X", Servicio(*BOOKING), s, ahora=AHORA, con_pares=False)
    assert a["valoracion"]["pe"]["valor"] == pytest.approx(150.0 / (161.0 / 25), rel=1e-4)
    assert a["valoracion"]["fcf_yield"]["valor"] < 0.1
    assert a["fundamentales"]["metricas"]["eps_diluted"]["valor"] == pytest.approx(6.44)
    assert "25×1" in a["fundamentales"]["nota_escala"] and a["desdoblamientos"] == BOOKING[1]


@pytest.mark.parametrize("caso", [BOOKING, NETFLIX])
def test_el_informe_compara_cada_ano_en_la_misma_escala(pedir, caso):
    # El precio, ya ajustado, sube con el BPA: el PER de siempre ronda 23.
    hoy = AHORA.date()
    bpa_hoy = caso[0]["periods"][-1]["eps_diluted"] / (25 if caso is BOOKING else 1)
    barras = [{"ts": (hoy - timedelta(days=30 * k)).isoformat(), "close": 23.3 * bpa_hoy / 1.1 ** (k / 12)}
              for k in range(48, -1, -1)]
    r = pedir(Servicio(*caso, barras=barras)).get("/api/deep-dive/X").json()
    pe = r["valuation"]["multiples"]["pe"]
    assert pe["current"] == pytest.approx(caso[2] / bpa_hoy) and 20 < pe["median"] < 30
    assert pe["max"] / pe["min"] < 1.5  # antes, un salto de 10 o 25 veces
    assert r["growth"]["eps_cagr"] == pytest.approx(0.10, abs=0.001)
    assert any("en la escala del precio de hoy" in c for c in r["valuation"]["caveats"])
    dcf = r["dcf"]["entradas"]["shares_outstanding"]
    assert dcf == pytest.approx(800e6 if caso is BOOKING else 320e6)


def test_un_desdoblamiento_no_es_una_dilucion_ni_un_bpa_que_se_hunde(pedir):
    c = pedir(Servicio(*NETFLIX))
    senal = next(x for x in c.get("/api/stocks/X/health").json()["piotroski_f"]["signals"] if x["name"].startswith("Dilución"))
    assert senal["passed"] is True  # de 340 M a 320 M; sin ajustar, de 34 M a 320 M
    f = c.get("/api/stocks/X/financials").json()
    assert f["growth"]["eps_cagr"] == pytest.approx(0.10, abs=0.001)
    assert [round(p["eps_diluted"], 2) for p in f["periods"]][:2] == [10.0, 11.0]
    assert "se desdobló 10×1 el 17 nov 2025" in f["nota_escala"]


def test_vigilancia_mide_el_mismo_crecimiento_que_la_ficha():
    datos = theses._datos_para_vigilar(Servicio(*NETFLIX), "X", con_noticias=False)
    assert datos["crecimiento"]["eps_cagr"] == pytest.approx(0.10, abs=0.001)


def test_multifactor_con_los_del_ano_y_sin_saber_los_de_antes():
    from app.routers.screener import _reunir

    mercado = {"sectors": {"Tech": [{"symbol": "X", "name": "X"}]}}

    def metricas(cuentas, splits, precio):
        sv = Servicio(cuentas, None, precio)
        masiva = {"momentum": {"X": 0.1}, "prices": {"X": {"last": precio}}, **splits}
        sv_get = sv.get
        sv.get = lambda tipo, params=None, **kw: masiva if tipo == "bulk_momentum" else sv_get(tipo, params, **kw)
        return _reunir(sv, mercado, budget=5)["empresas"][0]

    booking = metricas(BOOKING[0], {"splits": {"X": BOOKING[1]}}, 150.0)
    assert booking["metrics"]["pe_ttm"] == pytest.approx(23.29, abs=0.01)
    assert booking["market_cap"] == pytest.approx(150.0 * 800e6)
    assert booking["crecimiento"]["eps_cagr"] == pytest.approx(0.10, abs=0.001)
    # El 10×1 de Netflix es de hace más de un año: la descarga masiva no lo trae.
    netflix = metricas(NETFLIX[0], {"splits": {}}, 375.0)
    assert netflix["metrics"]["pe_ttm"] == pytest.approx(23.29, abs=0.01)
    assert netflix["crecimiento"]["eps_cagr"] is None and netflix["crecimiento"]["revenue_cagr"] is not None
    # Una descarga guardada antes de que trajera los desdoblamientos no dice que no los haya.
    vieja = metricas(BOOKING[0], {}, 150.0)
    assert vieja["metrics"]["pe_ttm"] is None and vieja["metrics"]["fcf_yield"] is None
    assert vieja["metrics"]["roe"] is not None


def test_un_salto_del_numero_de_acciones_deja_dudoso_el_bpa():
    assert not salto_de_acciones(BOOKING[0]["periods"])
    assert salto_de_acciones(NETFLIX[0]["periods"])
    assert not salto_de_acciones([])


# W. R. Berkley desdobló 3×2 el 24 mar 2022 y el 11 jul 2024. Con las recompras del año,
# las acciones que se deducen del BPA solo saltan ×1,47.
BERKLEY = [_periodo(a, net_income=ni, eps_diluted=bpa, revenue=v, shares_outstanding=n) for a, ni, bpa, v, n in (
    (2022, 1.381e9, 4.94, 11.17e9, 279.5e6), (2023, 1.381e9, 5.06, 12.14e9, 273.3e6),
    (2024, 1.756e9, 4.36, 13.64e9, 403.2e6), (2025, 1.779e9, 4.45, 14.71e9, 399.9e6))]


def test_un_3x2_con_recompras_tambien_salta():
    """Con el margen en 1,5 pasaba por bueno: Multifactor le daba un BPA que caía un 3,4 %
    anual, y crece un 10,6 %."""
    assert growth_summary(BERKLEY)["eps_cagr"] == pytest.approx(-0.034, abs=0.001)  # el dato falso
    assert salto_de_acciones(BERKLEY)
    de_verdad = desdoblamientos.ajustar_cuentas({"periods": BERKLEY}, [{"fecha": "2024-07-11", "factor": 1.5}])["periods"]
    assert not salto_de_acciones(de_verdad) and growth_summary(de_verdad)["eps_cagr"] == pytest.approx(0.106, abs=0.001)

    def con(acciones: list[float]) -> bool:
        return salto_de_acciones([_periodo(2020 + i, net_income=1e9, eps_diluted=1e9 / n) for i, n in enumerate(acciones)])

    assert con([100e6, 125e6 * 0.98])  # un 5×4
    assert not con([100e6, 90e6, 104e6])  # una recompra del 10 % y una ampliación del 15 %


def test_sin_saber_si_se_desdoblo_un_3x2_no_cuadra():
    """Las cuentas de 2023 de W. R. Berkley a 57 USD, ya desdoblada: 0,72 veces la
    capitalización «cuadraba» y el PER salía a 11,3 en vez de a 16,9, sin decir nada."""
    cuentas = desdoblamientos.ajustar_cuentas({"periods": BERKLEY[1:2], "moneda": "USD"}, None)

    def base(acciones_de_verdad: float) -> dict:
        return base_de_acciones(cuentas, {"price": 57.0, "currency": "USD"},
                                {"market_cap": 57.0 * acciones_de_verdad, "currency": "USD"})

    for acciones in (380.8e6, 403.2e6, 273.3e6 * 4):
        b = base(acciones)
        assert b["estado"] == "sin_comprobar" and b["motivo"].startswith("no se pudo consultar si la acción se ha desdoblado")
        assert "ADR" not in b["motivo"] and "la capitalización del perfil es" in b["motivo"]
    assert base(273.3e6 * 0.95)["estado"] == "cuadra"


# --- Sin saber si se desdobló --------------------------------------------------------------


def test_sin_los_desdoblamientos_no_hay_multiplo_con_cara_de_dato(pedir, session_factory):
    sv = Servicio(BOOKING[0], SIN_YAHOO, 150.0)
    c = pedir(sv)
    v = c.post("/api/valuation/X")
    assert v.status_code == 422 and v.headers["X-Dato-Que-Falta"] == "shares_outstanding"
    assert "no se pudo consultar si la acción se ha desdoblado" in v.json()["detail"]
    r = c.get("/api/deep-dive/X").json()
    assert not any(m["available"] for m in r["valuation"]["multiples"].values())
    assert "no se pudo consultar" in r["valuation"]["reading"] and "no se pudo consultar" in r["dcf"]["motivo"]
    assert r["growth"]["eps_cagr"] is None and r["growth"]["revenue_cagr"] is not None
    f = c.get("/api/stocks/X/financials").json()
    assert f["nota_escala"].startswith("Sin comprobar") and f["periods"][-1]["eps_diluted"] == 161.0
    dilucion = c.get("/api/stocks/X/health").json()["piotroski_f"]["signals"][6]
    assert dilucion["passed"] is None
    with session_factory() as s:
        a = analisis_empresa.analizar("X", sv, s, ahora=AHORA, con_pares=False)
    assert a["valoracion"]["pe"]["valor"] is None and "no se pudo consultar" in a["valoracion"]["pe"]["motivo"]
    assert "no se pudo consultar" in a["valoracion"]["dcf_inverso"]["motivo"]
    # El BPA de 161 junto a un precio de 150 se congela, y no se puede corregir: con su marca,
    # también para la IA, que con los dos delante sacaría un PER de 0,9.
    assert a["fundamentales"]["desdoblamientos_sin_comprobar"] is True
    assert a["fundamentales"]["nota_escala"] == f["nota_escala"]
    texto = " ".join(pregunta_ia._texto_analisis(a))
    assert "BPA diluido 161,00\u00a0USD (— = sin dato). Sin comprobar: no se pudo" in texto
    assert "Sin PER: no se pudo consultar" in texto


def test_si_la_capitalizacion_cuadra_el_ultimo_ejercicio_si_vale(pedir, session_factory):
    """No hace falta la lista si el perfil confirma que el último 10-K va en la escala
    del precio; los anteriores siguen sin saberse."""
    sv = Servicio(NETFLIX[0], SIN_YAHOO, 375.0, capitalizacion=375.0 * 318e6)
    c = pedir(sv)
    assert c.post("/api/valuation/X").json()["entradas"]["shares_outstanding"] == 320e6
    r = c.get("/api/deep-dive/X").json()
    assert r["dcf"]["disponible"] is True and r["growth"]["eps_cagr"] is None
    assert not r["valuation"]["multiples"]["pe"]["available"]
    with session_factory() as s:
        a = analisis_empresa.analizar("X", sv, s, ahora=AHORA, con_pares=False)
    assert a["valoracion"]["pe"]["valor"] == pytest.approx(23.29, abs=0.01)
    assert "cuadra con la capitalización" in a["fundamentales"]["nota_escala"]
    assert a["fundamentales"]["desdoblamientos_sin_comprobar"] is True


# --- El ADR -----------------------------------------------------------------------------------

# PDD: 5.694 M de acciones ordinarias en las cuentas y un ADR que reúne cuatro.
PDD = (_cuentas([2.0, 2.1, 2.2, 2.3, 2.35, 2.36], [5.6e9] * 5 + [5.694e9]), [], 89.88)


def test_un_adr_no_se_valora_con_las_acciones_ordinarias(pedir, session_factory):
    sv = Servicio(*PDD, capitalizacion=128e9)
    c = pedir(sv)
    r = c.post("/api/valuation/X")
    assert r.status_code == 422 and r.headers["X-Dato-Que-Falta"] == "shares_outstanding"
    detalle = r.json()["detail"].replace("\u00a0", " ")
    assert "511,8 mil M USD" in detalle and "128 mil M USD, que son 1,4 mil M acciones" in detalle
    # Con las acciones en la escala del precio, sí.
    con_las_tuyas = c.post("/api/valuation/X", json={"shares_outstanding": 1.4234e9})
    assert con_las_tuyas.status_code == 200
    assert con_las_tuyas.json()["dcf_inverso"]["market_cap"] == pytest.approx(128e9, rel=0.01)
    assert "ADR" not in con_las_tuyas.json()["nota_supuestos"]

    informe = c.get("/api/deep-dive/X").json()
    assert informe["dcf"]["disponible"] is False and "ADR" in informe["dcf"]["motivo"]
    assert informe["valuation"]["cheapness_score"] is None and "ADR" in informe["valuation"]["reading"]
    with session_factory() as s:
        a = analisis_empresa.analizar("X", sv, s, ahora=AHORA, con_pares=False)
        # El perfil de hoy no dice nada de hace un año: entonces, sin comprobar.
        antes = analisis_empresa.analizar("X", sv, s, ahora=AHORA - timedelta(days=200), con_pares=False)
    for clave in ("pe", "fcf_yield"):
        assert a["valoracion"][clave]["valor"] is None
    assert "ADR" in a["valoracion"]["pe"]["motivo"] and "ADR" in a["valoracion"]["dcf_inverso"]["motivo"]
    assert "motivo" not in antes["valoracion"]["pe"]


def _base(precio, capitalizacion, moneda_perfil="USD", moneda_precio="USD", **cuentas):
    perfil = {"market_cap": capitalizacion, "currency": moneda_perfil}
    return base_de_acciones({"periods": [{"shares_outstanding": 1e9}], "moneda": "USD", **cuentas},
                            {"price": precio, "currency": moneda_precio}, perfil)


def test_el_margen_deja_pasar_una_recompra_y_no_un_adr_de_dos():
    m = MARGEN_DE_CAPITALIZACION
    assert _base(100.0, 100e9 / m * 1.001)["estado"] == _base(100.0, 100e9 * m * 0.999)["estado"] == "cuadra"
    assert _base(100.0, 100e9 / m * 0.999)["estado"] == _base(100.0, 100e9 * m * 1.001)["estado"] == "no_cuadra"
    assert _base(100.0, 50e9)["estado"] == _base(100.0, 200e9)["estado"] == "no_cuadra"


def test_no_poder_contrastar_no_es_que_cuadre():
    for caso in (_base(100.0, None), _base(100.0, 720e9, moneda_perfil="CNY"), _base(100.0, 25e9, moneda_precio="CAD")):
        assert caso["estado"] == "sin_comprobar" and caso["motivo"] is None and "No se pudo comprobar" in caso["aviso"]
    # Finnhub no da la moneda de la cotización: vale la de las cuentas; sin ella, no se supone.
    assert _base(100.0, 25e9, moneda_precio=None)["estado"] == "no_cuadra"
    assert _base(100.0, 25e9, moneda_precio=None, moneda=None)["estado"] == "sin_comprobar"
    # Un perfil que no llegó no es uno que no trae la capitalización.
    assert "el perfil de la empresa no trae su capitalización" in _base(100.0, None)["aviso"]
    sin_perfil = base_de_acciones({"periods": [{"shares_outstanding": 1e9}], "moneda": "USD"},
                                  {"price": 100.0, "currency": "USD"}, None)
    assert sin_perfil["aviso"].endswith(": no se pudo consultar el perfil de la empresa.")
    # Sin precio no hay nada que contrastar ni múltiplo del que avisar.
    assert _base(None, 25e9) == {"estado": "sin_comprobar", "motivo": None, "aviso": None}


def test_el_aviso_dice_por_que_no_hubo_perfil(pedir, session_factory):
    """«El perfil no trae su capitalización», con la fuente caída o con un perfil de otra
    fecha que sí la traía."""
    class PerfilCaido(Servicio):
        def get(self, tipo, params=None, **kw):
            if tipo == "profile" and params is None:
                raise AllProvidersFailedError("profile", {"finnhub": "HTTP 500", "yfinance": "HTTP 429"})
            return super().get(tipo, params, **kw)

    caido = PerfilCaido(*NETFLIX, capitalizacion=375.0 * 318e6)
    c = pedir(caido)
    dicho = "no se pudo consultar el perfil de la empresa"
    assert dicho in c.post("/api/valuation/X").json()["nota_supuestos"]
    with session_factory() as s:
        a = analisis_empresa.analizar("X", caido, s, ahora=AHORA, con_pares=False)
        barras = [{"ts": (AHORA - timedelta(days=n)).date().isoformat(), "open": 375.0, "high": 375.0, "low": 375.0,
                   "close": 375.0, "volume": 1} for n in range(600, -1, -1)]
        antes = analisis_empresa.analizar("X", Servicio(*NETFLIX, capitalizacion=375.0 * 318e6, barras=barras), s,
                                          ahora=AHORA - timedelta(days=100), con_pares=False)
    assert dicho in a["valoracion"]["pe"]["nota"]
    assert "el perfil de la empresa es de hoy y el análisis, de una fecha anterior" in antes["valoracion"]["pe"]["nota"]
    # En el informe, el relleno del perfil lo hacía pasar por uno sin capitalización.
    caido.barras = [{"ts": b["ts"], "close": b["close"]} for b in barras]
    assert any(dicho in x for x in c.get("/api/deep-dive/X").json()["valuation"]["caveats"])


# --- Qué cambió, con un desdoblamiento en medio --------------------------------------------


def test_un_desdoblamiento_entre_dos_analisis_no_es_un_cambio(session_factory):
    entonces, hoy = datetime(2026, 3, 20, 15, 0, tzinfo=timezone.utc), AHORA
    antes_del_split = Servicio(BOOKING[0], [], 150.0 * 25)
    with session_factory() as s:
        a = analisis_empresa.analizar("X", antes_del_split, s, ahora=hoy, con_pares=False)
        a["analizado_en"] = entonces.isoformat()
        b = analisis_empresa.analizar("X", Servicio(*BOOKING), s, ahora=hoy, con_pares=False)
    claves = {x["clave"] for grupo in cambios.comparar(a, b)["categorias"].values() for x in grupo}
    assert not claves & {"precio", "eps_diluted", "pe", "fcf_yield"}


def _congelado(session_factory, servicio, dia: datetime) -> dict:
    with session_factory() as s:
        a = analisis_empresa.analizar("X", servicio, s, ahora=AHORA, con_pares=False)
    return {**a, "analizado_en": dia.isoformat()}


def _filas(antes: dict, ahora: dict) -> dict:
    return {x["clave"]: x for grupo in cambios.comparar(antes, ahora)["categorias"].values() for x in grupo}


def test_un_dia_sin_yahoo_no_cambia_el_bpa(session_factory):
    """Con Yahoo racionando, el BPA se congela como se presentó (161). De ahí al siguiente
    (6,44) salía una caída del 96 %, y al revés, una subida del 2.400 %."""
    ayer = AHORA - timedelta(days=2)
    bien, sin_yahoo = Servicio(*BOOKING), Servicio(BOOKING[0], SIN_YAHOO, 150.0)
    for a, b in ((sin_yahoo, bien), (bien, sin_yahoo), (sin_yahoo, sin_yahoo)):
        filas = _filas(_congelado(session_factory, a, ayer), _congelado(session_factory, b, AHORA))
        assert "eps_diluted" not in filas and "precio" not in filas
    # Las instantáneas de antes de que se ajustara nada son así: sin marca y sin ajustar.
    vieja = _congelado(session_factory, sin_yahoo, ayer)
    for clave in ("desdoblamientos_sin_comprobar", "nota_escala"):
        del vieja["fundamentales"][clave]
    assert "eps_diluted" not in _filas(vieja, _congelado(session_factory, bien, AHORA))


def test_con_cuentas_nuevas_y_sin_yahoo_el_bpa_no_se_puede_comparar(session_factory):
    antes = Servicio(BOOKING[0], [], 3750.0)
    nuevas = Servicio(_cuentas([*BPA[1:], 7.1], [*ACCIONES[1:], 780e6]), SIN_YAHOO, 150.0)
    a = _congelado(session_factory, antes, datetime(2026, 3, 20, 15, 0, tzinfo=timezone.utc))
    b = _congelado(session_factory, nuevas, AHORA)
    b["fundamentales"]["metricas"]["eps_diluted"]["publicado"] = "2027-02-14"
    d = cambios.comparar(a, b)
    filas = {x["clave"]: x for grupo in d["categorias"].values() for x in grupo}
    fila = filas["eps_diluted"]
    assert (fila["tipo"], fila["antes"], fila["ahora"]) == ("no_comparable", 161.0, 7.1) and "relativo" not in fila
    assert "no se pudo consultar si la acción se ha desdoblado" in fila["nota"]
    assert d["materiales"] == len(filas) - 1  # se enseña, y no se cuenta como cambio
    # El precio sí: puede ser una caída de verdad. Pero se dice lo que no se sabe.
    assert filas["precio"]["tipo"] == "material" and "puede ser un desdoblamiento" in filas["precio"]["nota"]


# --- El crecimiento acaba en el último ejercicio -----------------------------------------------


def _anual(ano: int, **campos) -> dict:
    return {"fiscal_year": str(ano), "end_date": f"{ano}-12-31", **campos}


def test_sin_ingresos_en_el_ultimo_ejercicio_no_hay_crecimiento_de_hoy():
    """«Crecimiento fuerte (26,5 % anual a 2 años)» en 2025, con los datos de 2018 a 2020."""
    viejos = [_anual(2018 + i, revenue=v, eps_diluted=1.0, cfo=10.0, capex=1.0) for i, v in enumerate((100.0, 125.0, 160.0))]
    sin = [_anual(2021 + i, eps_diluted=1.1 ** (i + 1), cfo=11.0, capex=1.0) for i in range(5)]
    g = growth_summary(viejos + sin)
    assert g["revenue_cagr"] is None and g["motivos"] == ["el último ejercicio (2025) no trae ingresos"]
    # Lo que sí trae se mide, y hasta hoy.
    assert g["years"] == 5 and g["eps_cagr"] == pytest.approx(0.10, abs=0.001) and g["fcf_cagr"] > 0


def test_los_anos_se_cuentan_por_fechas_y_no_por_posiciones():
    """Con 2020 perdido, seis años pasaban por cinco."""
    serie = [_anual(a, revenue=100.0 * 1.05 ** (a - 2019)) for a in (2019, 2021, 2022, 2023, 2024, 2025)]
    g = growth_summary(serie)
    assert (g["years"], round(g["revenue_cagr"], 6)) == (4, 0.05)
    assert growth_summary([serie[0], serie[-1]])["years"] == 0  # a seis años, fuera de la ventana


def test_el_informe_no_cuenta_a_favor_un_crecimiento_de_hace_cinco_anos():
    from app.analysis.deep_dive import _riesgos, build_verdict, growth_section, margins_section

    periodos = [_anual(2018 + i, revenue=v) for i, v in enumerate((100.0, 125.0, 160.0, 200.0))]
    periodos += [_anual(a, net_income=1.0) for a in (2022, 2023, 2024, 2025)]
    g = growth_section(periodos)
    assert g["revenue_cagr_3y"] is None and g["acceleration"] is None
    assert g["reading"] == ("No se puede medir el crecimiento de los ingresos: el último ejercicio (2025) no trae ingresos.")
    v = build_verdict(None, {}, g, {}, margins_section([]))
    assert not any("ingresos" in p for p in v["positives"]) and "crecimiento de los ingresos" in v["sin_comprobar"]
    assert "crecimiento de los ingresos" in _riesgos(periodos, [], None, {})[1]


def test_dos_ejercicios_que_no_van_seguidos_no_dan_un_crecimiento_anual():
    from app.analysis.deep_dive import growth_section

    g = growth_section([_anual(a, revenue=v) for a, v in ((2021, 100.0), (2023, 150.0), (2024, 165.0), (2025, 181.5))])
    assert [(y["year"], y["growth"] and round(y["growth"], 4)) for y in g["yoy"]] == [("2023", None), ("2024", 0.1), ("2025", 0.1)]


def test_con_varias_clases_se_contrasta_con_las_acciones_del_bpa():
    """Berkshire B: el BPA de las cuentas es el de la clase A, 1.500 veces mayor."""
    def con(bpa, precio, capitalizacion):
        periodo = {"net_income": 89e9, "eps_diluted": bpa}
        return base_de_acciones({"periods": [periodo], "moneda": "USD"}, {"price": precio, "currency": "USD"},
                                {"market_cap": capitalizacion, "currency": "USD"})["estado"]

    assert con(61_900.0, 500.0, 1_080e9) == "no_cuadra" and con(61_900.0, 750_000.0, 1_080e9) == "cuadra"
    assert con(0.01, 500.0, 1_080e9) == con(None, 500.0, 1_080e9) == "sin_comprobar"
