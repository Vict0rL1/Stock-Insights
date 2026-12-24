"""Un ETF dentro de otro, y las empresas de Toronto dentro de un fondo canadiense
(revisión del 24 dic: CARTERA-11, PROVEEDORES-7 y 8, LIMPIEZA-4).

Las composiciones son las que dio Yahoo ese día."""

from __future__ import annotations

import pytest

from app.analysis import etf
from app.analysis import portfolio_risk as pr
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.routers import etfs as re
from app.routers import portfolio as rp
from app.simbolos import clave_de_empresa


def _h(**pesos):
    return [{"symbol": s.replace("_", "."), "name": None, "weight": w} for s, w in pesos.items()]


SP500 = _h(AAPL=0.0815, NVDA=0.0582, MSFT=0.0571, AMZN=0.0401)
VOO = [{"symbol": "VOO", "name": "Vanguard S&P 500 ETF", "weight": 1.0}]
TSX60 = _h(RY=0.092, TD=0.067, SHOP=0.059, BMO_TO=0.039)
XEQT = _h(XTOT_TO=0.315, XIC_TO=0.255, XEF_TO=0.242, ITOT=0.137, XEC_TO=0.05)


class Servicio:
    """Los ETF de `composiciones`; de lo demás, «no es un ETF» o la fuente caída."""

    def __init__(self, composiciones, caidos=()):
        self.composiciones, self.caidos, self.pedidos = composiciones, set(caidos), []

    def get(self, tipo, symbol=None, **_):
        if tipo != "etf_data":
            raise DataNotFoundError(tipo)
        self.pedidos.append(symbol)
        if symbol in self.caidos:
            raise AllProvidersFailedError("etf_data", {"yfinance": "HTTP 429"})
        if symbol not in self.composiciones:
            raise DataNotFoundError(f"{symbol} no es un ETF")
        return {"symbol": symbol, "name": symbol, "top_holdings": self.composiciones[symbol]}


def _comparar(composiciones, caidos=(), simbolos="VFV.TO,SPY"):
    r = re.compare_etfs(symbols=simbolos, service=Servicio(composiciones, caidos))
    (par,) = r["overlaps"]
    return par


def _riesgo(posiciones, composiciones, caidos=()):
    simbolos = [p["symbol"] for p in posiciones]
    holdings, sin_mirar = rp._composicion_de_etfs(Servicio(composiciones, caidos), simbolos, descargar=True)
    return pr.look_through_etf([{**p, "es_etf": p["symbol"] in holdings} for p in posiciones], holdings, sin_mirar)


# --- Comparar ----------------------------------------------------------------------------


def test_dos_fondos_del_sp500_no_salen_con_un_cero():
    par = _comparar({"VFV.TO": VOO, "VOO": SP500, "SPY": SP500})
    assert par["desconocido"] is False and par["overlap_weight"] == pytest.approx(0.2369)
    assert par["shared_count"] == 4


def test_el_fondo_que_lleva_al_otro_dentro_es_el_otro():
    par = _comparar({"VFV.TO": VOO, "VOO": SP500}, simbolos="VFV.TO,VOO")
    assert par["overlap_weight"] == 1.0 and par["common_holdings"][0]["symbol"] == "VOO"


def test_si_no_se_pudo_abrir_el_solapamiento_es_desconocido():
    par = _comparar({"VFV.TO": VOO, "SPY": SP500}, caidos=["VOO"])
    assert par["overlap_weight"] is None and par["desconocido"] is True
    assert "lleva dentro VOO, otro fondo que no se ha podido abrir" in par["motivo"]


def test_lo_que_ensena_cada_fondo_sigue_siendo_lo_suyo():
    r = re.compare_etfs(symbols="VFV.TO,VOO", service=Servicio({"VFV.TO": VOO, "VOO": SP500}))
    assert r["etfs"][0]["top_holdings"] == VOO and "abiertos" not in r["etfs"][0]


def test_recomendar_avisa_de_que_son_el_mismo_fondo(monkeypatch):
    monkeypatch.setattr("app.analysis.etf_picks.evaluar_etf",
                        lambda e, _: {"symbol": e["symbol"], "action": "comprar", "valor": 1.0})
    (aviso,) = re.recomendar_etfs(symbols="VFV.TO,VOO", service=Servicio({"VFV.TO": VOO, "VOO": SP500}))["avisos"]
    assert aviso.startswith("VFV.TO y VOO comparten un 100\u00a0% de su cartera")


def test_un_fondo_de_fondos_se_abre_entero_y_se_suma():
    """XEQT.TO llega a Apple por dos fondos. Sin nombre que lo diga, porque cinco líneas
    que suman el 99,9 % no son los diez mayores de un fondo de acciones."""
    s = Servicio({"XTOT.TO": _h(AAPL=0.07), "ITOT": _h(AAPL=0.06), "XIC.TO": TSX60, "XEF.TO": []}, caidos=["XEC.TO"])
    abierto = re.composicion_abierta(s, {"symbol": "XEQT.TO", "top_holdings": XEQT})
    lineas = {h["symbol"]: h for h in abierto}
    apple = 0.315 * 0.07 + 0.137 * 0.06
    assert etf.overlap_weight(abierto, _h(AAPL=1.0))["overlap_weight"] == pytest.approx(apple)
    r = _riesgo([{"symbol": "AAPL", "peso_pct": 50.0}, {"symbol": "XEQT.TO", "peso_pct": 50.0}],
                {**s.composiciones, "XEQT.TO": XEQT}, caidos=["XEC.TO"])
    assert r["exposicion"][0]["indirecta_pct"] == pytest.approx(50 * apple, abs=0.01)
    assert lineas["RY"]["weight"] == pytest.approx(0.255 * 0.092)
    assert lineas["XEF.TO"]["sin_abrir"] is True  # es un fondo y no publica lo suyo
    assert "sin_abrir" not in lineas["XEC.TO"]  # ni se pudo mirar ni lo dice su nombre


def test_no_se_pregunta_por_cada_empresa():
    s = Servicio({})
    re.composicion_abierta(s, {"symbol": "SPY", "top_holdings": SP500})
    assert s.pedidos == []


# --- Tu exposición -------------------------------------------------------------------------


def test_apple_en_tu_cartera_y_dentro_de_vfv():
    r = _riesgo([{"symbol": "AAPL", "peso_pct": 20.0}, {"symbol": "VFV.TO", "peso_pct": 80.0}],
                {"VFV.TO": VOO, "VOO": SP500})
    assert r["duplicadas"] == ["AAPL"]
    aapl = next(e for e in r["exposicion"] if e["symbol"] == "AAPL")
    assert aapl["indirecta_pct"] == pytest.approx(6.52) and aapl["via"][0]["etf"] == "VFV.TO"
    assert r["cobertura_por_etf_pct"] == {"VFV.TO": 23.7}  # no «100 % del fondo»


def test_el_fondo_que_tienes_y_llevas_dentro_de_otro_es_doble_via():
    """Al abrir VFV.TO, su línea «VOO, 100 %» desaparecía: con VOO al lado se leía
    «ninguna posición directa se solapa» siendo el mismo fondo."""
    r = _riesgo([{"symbol": "VOO", "peso_pct": 50.0}, {"symbol": "VFV.TO", "peso_pct": 50.0}], {"VFV.TO": VOO, "VOO": SP500})
    assert r["duplicadas"] == ["VOO"] and "(VOO)" in r["nota"]
    assert r["cobertura_por_etf_pct"]["VFV.TO"] == 23.7  # abrirlo no suma cobertura dos veces
    apple = next(e for e in r["exposicion"] if e["symbol"] == "AAPL")
    assert apple["indirecta_pct"] == 8.15

    r = _riesgo([{"symbol": "XIC.TO", "peso_pct": 40.0}, {"symbol": "XEQT.TO", "peso_pct": 60.0}],
                {"XEQT.TO": XEQT, "XIC.TO": TSX60, "ITOT": SP500, "XTOT.TO": SP500})
    xic = next(e for e in r["exposicion"] if e["symbol"] == "XIC.TO")
    assert r["duplicadas"] == ["XIC.TO"] and (xic["directa_pct"], xic["indirecta_pct"]) == (40.0, 15.3)
    assert xic["via"] == [{"etf": "XEQT.TO", "peso_en_etf_pct": 25.5}]
    # El que no tienes aparte no se lista: ya va por lo que lleva.
    assert "ITOT" not in {e["symbol"] for e in r["exposicion"]}


def test_dos_fondos_con_el_mismo_dentro_no_lo_cuentan_dos_veces():
    composiciones = {"XEQT.TO": XEQT, "XGRO.TO": _h(XIC_TO=0.2, XTOT_TO=0.75), "XIC.TO": TSX60, "XTOT.TO": _h(AAPL=0.07)}
    par = _comparar(composiciones, simbolos="XEQT.TO,XGRO.TO")
    assert par["overlap_weight"] == pytest.approx(0.2 * 0.257 + 0.315 * 0.07)


def test_un_fondo_que_no_se_pudo_abrir_no_cuenta_como_leido():
    r = _riesgo([{"symbol": "AAPL", "peso_pct": 20.0}, {"symbol": "VFV.TO", "peso_pct": 80.0}],
                {"VFV.TO": VOO}, caidos=["VOO"])
    assert r["cobertura_por_etf_pct"] == {"VFV.TO": 0.0}
    assert "VFV.TO lleva dentro VOO, que no se pudo abrir: esa parte no está leída." in r["nota"]


def test_royal_bank_es_la_misma_en_nueva_york_y_en_toronto():
    r = _riesgo([{"symbol": "RY.TO", "peso_pct": 20.0}, {"symbol": "TD.TO", "peso_pct": 10.0},
                 {"symbol": "BMO.TO", "peso_pct": 10.0}, {"symbol": "XIU.TO", "peso_pct": 60.0}], {"XIU.TO": TSX60})
    assert sorted(r["duplicadas"]) == ["BMO.TO", "RY.TO", "TD.TO"]
    assert next(e for e in r["exposicion"] if e["symbol"] == "RY.TO")["total_pct"] == pytest.approx(25.52)
    assert "RY" not in {e["symbol"] for e in r["exposicion"]}


@pytest.mark.parametrize("composiciones", [
    {"SPY": _h(T=0.05)},  # AT&T en un fondo de EE. UU…
    {"ZDY.TO": _h(T=0.05, VZ=0.05)},  # …en uno de Toronto que lleva bolsa de EE. UU…
    {"VFV.TO": [{**VOO[0]}], "VOO": _h(T=0.05)},  # …y en uno canadiense que lleva uno de EE. UU. dentro
])
def test_telus_no_es_at_and_t(composiciones):
    fondo = next(iter(composiciones))
    r = _riesgo([{"symbol": "T.TO", "peso_pct": 50.0}, {"symbol": fondo, "peso_pct": 50.0}], composiciones)
    assert r["duplicadas"] == [] and "T" in {e["symbol"] for e in r["exposicion"]}


def test_dos_fondos_canadienses_escriben_royal_bank_distinto():
    a, b = etf.abrir_fondos(TSX60, {}), etf.abrir_fondos(_h(RY_TO=0.17, TD_TO=0.17), {})
    par = etf.overlap_weight(a, b)
    assert par["overlap_weight"] == pytest.approx(0.159)
    assert [c["symbol"] for c in par["common_holdings"]] == ["RY", "TD"]  # como lo escribe el primero


def test_royal_bank_de_nueva_york_dentro_de_un_fondo_de_toronto():
    """El caso más probable aquí: el mercado Canadá de la app usa los tickers de Nueva York."""
    r = _riesgo([{"symbol": "BMO", "peso_pct": 30.0}, {"symbol": "ENB", "peso_pct": 10.0}, {"symbol": "XIU.TO", "peso_pct": 60.0}],
                {"XIU.TO": TSX60 + _h(ENB_TO=0.037)})
    assert sorted(r["duplicadas"]) == ["BMO", "ENB"]
    assert {e["symbol"]: e["indirecta_pct"] for e in r["exposicion"] if e["directa_pct"]} == {
        "XIU.TO": 0.0, "BMO": 2.34, "ENB": 2.22}
    assert not {"BMO.TO", "ENB.TO"} & {e["symbol"] for e in r["exposicion"]}


@pytest.mark.parametrize("nueva_york, toronto", [
    ("BMO", "BMO.TO"), ("TU", "T.TO"), ("CNI", "CNR.TO"), ("IAG", "IMG.TO"), ("BRK.B", "BRK-B"),
])
def test_la_misma_empresa_en_las_dos_bolsas(nueva_york, toronto):
    assert clave_de_empresa(nueva_york) == clave_de_empresa(toronto)


@pytest.mark.parametrize("uno, otro", [
    ("T", "T.TO"),  # AT&T y Telus
    ("IAG", "IAG.TO"),  # IAMGOLD e iA Financial
    ("MGA", "MGA.TO"),  # Magna y Mega Uranium
    ("KO", "KO.TO"),  # no está entre las canadienses: no se supone
])
def test_el_mismo_ticker_no_es_siempre_la_misma_empresa(uno, otro):
    assert clave_de_empresa(uno) != clave_de_empresa(otro)


# --- Lo que no se pudo leer, dicho -----------------------------------------------------------


def test_el_etf_que_fallo_se_nombra_con_lo_que_pesa():
    """QQQ, el 40 % de la cartera, sin leer: «Ninguna posición directa se solapa…» y
    nada más."""
    r = _riesgo([{"symbol": "KO", "peso_pct": 30.0}, {"symbol": "VOO", "peso_pct": 30.0}, {"symbol": "QQQ", "peso_pct": 40.0}],
                {"VOO": SP500}, caidos=["QQQ"])
    assert "No se pudo mirar qué lleva dentro QQQ (40\u00a0% de la cartera): no se sabe si se solapa." in r["nota"]


def test_el_que_no_publica_su_composicion_tambien():
    posiciones = [{"symbol": "AAPL", "peso_pct": 40.0}, {"symbol": "VOO", "peso_pct": 40.0}, {"symbol": "BND", "peso_pct": 20.0}]
    r = _riesgo(posiciones, {"VOO": SP500, "BND": []})
    assert r["etfs_sin_composicion"] == ["BND"]
    assert "BND (20\u00a0% de la cartera) no publica su composición: no se sabe si se solapa." in r["nota"]
    # Y si es el único fondo, no «ninguna de tus posiciones es un ETF».
    solo = _riesgo([{"symbol": "GLD", "peso_pct": 100.0}], {"GLD": []})
    assert solo["nota"].startswith("GLD (100\u00a0% de la cartera) no publica su composición")
