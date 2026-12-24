"""Opciones con los datos que manda Yahoo de verdad (revisión del 24 dic).

Tres fallos con la misma raíz, dar por hecho cómo llega la cadena:

- Los seis primeros vencimientos se tomaban por tres meses. En AAPL eran 22 días y en
  SPY 15: la «implícita a 30 días» medía otra cosa y el panel negaba que cotizara lo
  que no había pedido.
- El open interest se comparaba sumando cada día los vencimientos de ese día: entraba
  el mensual y «subía un 461 %».
- Con el mercado cerrado Yahoo manda bid y ask a cero, y AAPL «no pasaba el filtro de
  liquidez». Esa cadena, además, se guardaba una hora.

Ninguno toca la red: las listas y los recuentos son los reales, copiados aquí.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from app import avisos, validacion
from app.analysis import options as op
from app.cache.cache import CacheStore, MarketDataService
from app.config import CACHE_TTL_SECONDS
from app.db.engine import get_session
from app.db.models import OptionsSnapshot
from app.deps import get_service
from app.formato import ZONA_MERCADO, fmt_fecha
from app.main import app
from app.providers.base import DataProvider, RateLimitError
from app.providers.router import DataRouter, RateLimiter
from app.routers import options as ruta_opciones
from app.routers.portfolio import SESIONES_HISTORICO
from tests.test_cache_concurrente import _fabrica
from tests.test_options import _cadena, _precios
from tests.test_options_api import HOY as HOY_API
from tests.test_options_api import VENCIMIENTOS, _barras, _contratos
from tests.test_yfinance_opciones import _df, _proveedor

# Lo que cotizaba en Yahoo el jueves 24 dic 2026 (los catorce primeros).
HOY = date(2026, 12, 24)
AAPL = [date.fromisoformat(d) for d in (
    "2026-12-24", "2026-12-28", "2026-12-30", "2026-12-31", "2027-01-08", "2027-01-15", "2027-01-22", "2027-01-29",
    "2027-02-19", "2027-03-19", "2027-04-16", "2027-05-21", "2027-06-17", "2027-07-16")]
SPY = [date.fromisoformat(d) for d in (
    "2026-12-24", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-08", "2027-01-15", "2027-01-22",
    "2027-01-29", "2027-02-19", "2027-02-26", "2027-03-19", "2027-03-31", "2027-04-16")]
RESULTADOS = date(2027, 1, 28)


def _dias(vencimientos, hoy=HOY):
    return [(v - hoy).days for v in vencimientos]


# --- Qué vencimientos se piden ------------------------------------------------


@pytest.mark.parametrize("listados", [AAPL, SPY])
def test_los_vencimientos_se_eligen_por_plazo_y_abrazan_treinta_dias(listados):
    dias = _dias(op.elegir_vencimientos(listados, HOY, 6))
    assert len(dias) == 6  # las mismas peticiones que antes
    assert 29 in dias and 36 in dias  # los dos que abrazan 30
    assert dias[0] == 4  # el más cercano; el que caduca hoy no tiene plazo que medir
    assert dias[-1] == 113  # y hasta cerca de cuatro meses


def test_el_primero_tras_los_resultados_se_pide_aunque_este_lejos():
    lejos = date(2027, 5, 20)
    assert date(2027, 5, 21) in op.elegir_vencimientos(AAPL, HOY, 6, lejos)
    assert date(2027, 5, 21) not in op.elegir_vencimientos(AAPL, HOY, 6)


def test_el_que_vence_el_dia_de_los_resultados_no_los_cubre():
    """Publican el miércoles tras el cierre, y el vencimiento de ese miércoles ya ha caducado."""
    miercoles, siguiente = date(2027, 1, 27), date(2027, 1, 29)
    assert op.primero_tras([miercoles, siguiente], miercoles) == siguiente
    r = op.panel(_cadena(100.0, {date(2024, 6, 17): 0.4, date(2024, 7, 18): 0.3}), 100.0, _precios(),
                 proxima_resultados=date(2024, 6, 17), hoy=date(2024, 6, 3))
    assert r["movimiento_esperado"]["implicito"]["vencimiento"] == "2024-07-18"


@pytest.mark.parametrize("tope", range(2, 13))
def test_nunca_se_pasa_del_tope_ni_repite(tope):
    elegidos = op.elegir_vencimientos(AAPL, HOY, tope, RESULTADOS)
    assert len(elegidos) == tope == len(set(elegidos))
    assert elegidos == sorted(elegidos)


def test_con_pocos_vencimientos_se_leen_todos():
    pocos = [HOY + timedelta(days=d) for d in (22, 57, 85, 175)]
    assert op.elegir_vencimientos(pocos, HOY, 6) == pocos


def test_el_proveedor_pide_los_elegidos_y_dice_cuales_cotizan(monkeypatch):
    # El reloj del proveedor es el de verdad: los plazos, relativos a hoy en Nueva York.
    plazos = (0, 4, 6, 7, 15, 22, 29, 36, 57, 85, 113, 148, 176)
    listadas = [(HOY_API + timedelta(days=d)).isoformat() for d in plazos]
    pedidas = []

    def option_chain(venc):
        pedidas.append(venc)
        return SimpleNamespace(calls=_df(), puts=_df(), underlying={"regularMarketPrice": 100.0})

    p = _proveedor(monkeypatch, SimpleNamespace(options=tuple(listadas), option_chain=option_chain))
    resultados = (HOY_API + timedelta(days=100)).isoformat()
    r = p.get_options_chain("AAPL", 6, resultados=resultados)
    assert pedidas == r["expiraciones"] == [(HOY_API + timedelta(days=d)).isoformat() for d in (4, 29, 36, 57, 85, 113)]
    assert r["expiraciones_listadas"] == listadas and r["resultados"] == resultados


# --- «No cotiza» no es «no se ha leído» ---------------------------------------

H = date(2024, 6, 3)
V14, V45 = H + timedelta(days=14), H + timedelta(days=45)


def _implicito(cadenas, *, listados, resultados=H + timedelta(days=20)):
    r = op.panel(cadenas, 100.0, _precios(), proxima_resultados=resultados, listados=listados, hoy=H)
    return r["movimiento_esperado"]["implicito"]


def test_un_vencimiento_que_cotiza_y_no_se_ha_leido_no_se_niega():
    imp = _implicito(_cadena(100.0, {V14: 0.4}), listados=[V14, V45])
    assert imp["disponible"] is False
    assert "no se ha leído" in imp["nota"] and "18 jul 2024" in imp["nota"]
    assert "No cotiza" not in imp["nota"]


def test_solo_con_la_lista_entera_se_afirma_que_no_cotiza():
    assert "No cotiza ningún vencimiento posterior" in _implicito(_cadena(100.0, {V14: 0.4}), listados=[V14])["nota"]
    assert "No cotiza" not in _implicito(_cadena(100.0, {V14: 0.4}), listados=None)["nota"]


def test_un_vencimiento_leido_y_sin_contratos_limpios_dice_eso():
    cadena = _cadena(100.0, {V14: 0.4, V45: 0.3})
    cadena[V45] = [{**c, "bid": 0.01} for c in cadena[V45]]
    assert "filtro de liquidez" in _implicito(cadena, listados=[V14, V45])["nota"]


def test_si_no_se_usa_el_primero_tras_los_resultados_se_dice():
    v100 = H + timedelta(days=100)
    imp = _implicito(_cadena(100.0, {V14: 0.4, v100: 0.3}), listados=[V14, V45, v100])
    assert imp["vencimiento"] == v100.isoformat()
    assert "el del 18 jul 2024" in imp["nota"] and "80 días después del anuncio" in imp["nota"]


# --- La implícita se rotula con los días que mide -----------------------------


def test_una_implicita_a_quince_dias_no_se_rotula_ni_se_compara_como_de_treinta():
    v15 = H + timedelta(days=15)
    base = {"prima": [0.01 * i for i in range(12)]}
    r = op.panel(_cadena(100.0, {v15: 0.4}), 100.0, _precios(), base=base, hoy=H)
    prima = r["prima_de_riesgo"]
    assert prima["dias"] == r["iv_30d"]["dias"] == 15
    assert prima["percentil"] is None
    assert "15 días" in prima["nota"] and "30 días" not in prima["aviso_sesgo"]

    a_30 = op.panel(_cadena(100.0, {v15: 0.4, V45: 0.3}), 100.0, _precios(), base=base, hoy=H)["prima_de_riesgo"]
    assert a_30["dias"] == 30 and a_30["percentil"] is not None


# --- El open interest, entre los mismos vencimientos --------------------------

# Contratos abiertos de AAPL por vencimiento, reales (Yahoo, 24 dic 2026).
OI_AAPL = {"2026-12-24": 216_806, "2026-12-28": 8_953, "2026-12-30": 4_849, "2026-12-31": 137_126,
           "2027-01-08": 59_431, "2027-01-15": 1_630_718, "2027-01-22": 39_955}


def _lectura(fecha, vencimientos, **cambios):
    return {"fecha": fecha, "por_vencimiento": {
        v: {"oi": cambios.get(v.replace("-", "_"), OI_AAPL[v]), "volumen": 100} for v in vencimientos}}


def _abiertos(vencimientos):
    return [{"tipo": "call", "strike": 340, "vencimiento": date.fromisoformat(v), "iv": 0.2, "medio": 2,
             "volumen": 100, "oi": OI_AAPL[v]} for v in vencimientos]


def test_que_entre_el_mensual_no_es_que_se_este_montando_algo():
    listados = list(OI_AAPL)
    ayer = _lectura("2026-12-23", listados[:5])
    v = op.actividad(_abiertos(listados[1:6]), {"lecturas": [ayer]})["variacion_oi"]
    assert v["cambio"] == 0 and v["vencimientos"] == 4
    assert v["desde"] == "2026-12-23" and "23 dic 2026" in v["nota"]
    assert "montando" not in v["nota"] and "queda igual desde" in v["nota"]


def test_que_caduque_el_mensual_no_es_que_se_cierren_posiciones():
    listados = list(OI_AAPL)
    antes = _lectura("2027-01-15", listados[4:7])
    v = op.actividad(_abiertos(["2027-01-22"]), {"lecturas": [antes]})["variacion_oi"]
    assert v["cambio"] == 0 and "cerrando" not in v["nota"]


def test_sin_vencimientos_en_comun_no_hay_variacion_ni_media():
    otras = [_lectura(f"2026-12-{10 + i}", ["2026-12-24"]) for i in range(10)]
    r = op.actividad(_abiertos(["2027-01-15"]), {"lecturas": otras})
    assert r["variacion_oi"]["disponible"] is False and "en las dos" in r["variacion_oi"]["nota"]
    assert r["open_interest"]["disponible"] is False and "calendario" in r["open_interest"]["nota"]
    assert r["volumen"]["disponible"] is False


def test_la_media_tambien_se_compara_entre_los_mismos_vencimientos():
    """Diez días con 59.000 contratos y hoy los mismos: que hoy se lea además el
    mensual de 1,63 millones no es «un salto grande»."""
    base = [_lectura(f"2026-12-{10 + i}", ["2027-01-08"], **{"2027_01_08": 59_000 + 100 * (i % 5)}) for i in range(10)]
    r = op.actividad(_abiertos(["2027-01-08", "2027-01-15"]), {"lecturas": base})
    assert r["open_interest"]["detalle"]["hoy"] == 59_431
    assert abs(r["open_interest"]["detalle"]["z"]) < 2


def test_un_open_interest_a_cero_en_todo_el_vencimiento_no_es_un_dato():
    ayer = _lectura("2026-12-23", ["2027-01-15"], **{"2027_01_15": 0})
    v = op.actividad(_abiertos(["2027-01-15"]), {"lecturas": [ayer]})["variacion_oi"]
    assert v["disponible"] is False


def test_el_open_interest_cuenta_tambien_los_strikes_que_hoy_no_cruzan():
    """Las posiciones de un strike siguen abiertas aunque nadie lo cruce en una
    semana: contadas sobre el filtro, el open interest bajaba con cada día flojo."""
    cadena = _cadena(100.0, {V45: 0.3}, oi=1000)
    quietos = {V45: [{**c, "ultimo_cruce": H - timedelta(days=10)} if c["strike"] > 115 else c for c in cadena[V45]]}
    completa = op.panel(cadena, 100.0, _precios(), hoy=H)["actividad"]["por_vencimiento"]
    parada = op.panel(quietos, 100.0, _precios(), hoy=H)["actividad"]["por_vencimiento"]
    assert parada[V45.isoformat()]["oi"] == completa[V45.isoformat()]["oi"] == 1000 * len(cadena[V45])


@pytest.mark.parametrize("limpios", [0, 3])
def test_las_horquillas_anchas_no_son_volumen_que_falta(limpios):
    """El vencimiento cruza sus 4.000 de siempre, con casi todas las horquillas por encima
    del 35 %. Contado sobre el filtro era volumen 0: «a -35,6 desviaciones de su media»."""
    base = {"lecturas": [{"fecha": f"2024-05-{10 + i}", "por_vencimiento": {
        V45.isoformat(): {"oi": 20_000, "volumen": 3_960 + 20 * (i % 5)}}} for i in range(10)]}
    cadena = _cadena(100.0, {V14: 0.4, V45: 0.3})
    cadena[V45] = [{**c, "volumen": 0} if i < limpios else
                   {**c, "volumen": 0, "bid": c["bid"] * 0.6, "ask": c["ask"] * 1.4}
                   for i, c in enumerate(cadena[V45])]
    cadena[V45][-1]["volumen"] = 4_000
    act = op.panel(cadena, 100.0, _precios(), base=base, hoy=H)["actividad"]
    assert act["por_vencimiento"][V45.isoformat()]["volumen"] == 4_000
    assert act["volumen"]["detalle"]["hoy"] == 4_000 and "Dentro de lo normal" in act["volumen"]["nota"]


def test_volumen_cero_es_que_nadie_ha_cruzado():
    """Yahoo deja en cada strike el volumen del último día que cruzó: el de hace diez no es de hoy."""
    parada = {V45: [{**c, "ultimo_cruce": H - timedelta(days=10)} for c in _cadena(100.0, {V45: 0.3})[V45]]}
    mapa = op.por_vencimiento(parada[V45], H)
    assert mapa[V45.isoformat()]["volumen"] == 0 < mapa[V45.isoformat()]["oi"]


def test_la_nota_sin_base_dice_que_hacen_falta_consultas_seguidas():
    """«La base se construye sola» no es verdad consultando cada dos semanas: entre la
    primera lectura y la décima pasan cuatro meses, y ningún vencimiento está en todas."""
    nota = op.actividad(_abiertos(["2027-01-15"]), {"lecturas": []})["volumen"]["nota"]
    assert "sola" not in nota and "cada dos semanas" in nota
    assert 9 * 14 > op.HORIZONTE


def test_la_backwardation_nombra_el_plazo_que_se_ha_leido():
    v4, v113 = H + timedelta(days=4), H + timedelta(days=113)
    e = op.estructura_temporal(_cadena(100.0, {v4: 0.6, v113: 0.3}), 100.0, H)
    assert e["forma"] == "backwardation"
    assert "no dentro de 113 días" in e["nota"] and "seis meses" not in e["nota"]


# --- El mercado cerrado -------------------------------------------------------


def _cerrada(contratos):
    """Como la sirve Yahoo de madrugada: sin bid ni ask y con una IV de relleno."""
    return [{**c, "bid": 0.0, "ask": 0.0, "iv": 1e-05} for c in contratos]


def test_con_el_mercado_cerrado_se_dice_y_no_se_culpa_a_la_liquidez():
    cadena = {V45: _cerrada(_cadena(100.0, {V45: 0.3})[V45])}
    r = op.panel(cadena, 100.0, _precios(), hoy=H, en_sesion=False)
    assert r["disponible"] is False
    assert "mercado cerrado" in r["nota"] and "9:30" in r["nota"] and "16:00 ET" in r["nota"]
    assert "filtro de liquidez" not in r["nota"]
    # Y el motivo es el precio que falta, no la IV de relleno que lo acompaña.
    assert r["calidad"]["motivos"] == {"sin_precio": len(cadena[V45])}
    assert "no tienen bid o ask" in r["calidad"]["nota"]


def test_el_horario_del_texto_es_el_de_la_vigilancia():
    for hora in (avisos.APERTURA, avisos.CIERRE):
        assert f"{hora.hour}:{hora.minute:02d}" in op.motivo_sin_horquillas(en_sesion=False)


@pytest.mark.parametrize("en_sesion", [True, None])
def test_en_sesion_o_sin_saber_la_hora_no_se_afirma_que_este_cerrado(en_sesion):
    cadena = {V45: _cerrada(_cadena(100.0, {V45: 0.3})[V45])}
    nota = op.panel(cadena, 100.0, _precios(), hoy=H, en_sesion=en_sesion)["nota"]
    assert "mercado cerrado" not in nota and "9:30" not in nota
    assert "no dice nada de la liquidez" not in nota and "con esto no se distingue" in nota


def test_una_cadena_de_cuatro_contratos_es_corta_a_cualquier_hora():
    """«Vuelve con el mercado abierto» prometía algo que esa empresa no tiene."""
    cuatro = _cerrada(_cadena(100.0, {V45: 0.3})[V45][:4])
    assert op.sin_horquillas(cuatro) is False
    nota = op.panel({V45: cuatro}, 100.0, _precios(), hoy=H, en_sesion=False)["nota"]
    assert "casi no tiene mercado de opciones" in nota and "cerrado" not in nota


def _payload(contratos):
    return {"symbol": "AAPL", "spot": 100.0, "contratos": contratos, "expiraciones": VENCIMIENTOS,
            "expiraciones_listadas": VENCIMIENTOS, "vencimientos_fallidos": [], "expiraciones_totales": 3}


def test_una_cadena_sin_horquillas_no_pasa_la_frontera():
    with pytest.raises(validacion.PayloadInvalido, match="no da horquillas"):
        validacion.validar("options_chain", _payload(_cerrada(_contratos())))


def test_una_cadena_iliquida_en_plena_sesion_si_pasa():
    """Strikes sin comprador pero con quien venda: eso es iliquidez, y se sigue diciendo."""
    sin_bid = [{**c, "bid": 0.0} for c in _contratos()]
    assert validacion.validar("options_chain", _payload(sin_bid))


def test_lo_que_cruzo_el_viernes_vale_el_lunes():
    viernes, lunes = date(2026, 12, 18), date(2026, 12, 21)
    c = {"tipo": "call", "strike": 340, "vencimiento": date(2027, 1, 15), "iv": 0.3, "bid": 5.0, "ask": 5.2}
    assert len(op.limpiar([{**c, "ultimo_cruce": viernes}], lunes)[0]) == 1
    # Tres sesiones siguen siendo tres: el miércoles anterior, no.
    assert op.limpiar([{**c, "ultimo_cruce": date(2026, 12, 16)}], lunes)[1]["motivos"] == {"sin_cruce_reciente": 1}


# --- La ruta, con la caché y el router de verdad ------------------------------
#
# Con el reloj fijo: lo que dice la ruta depende de la hora de Nueva York, y con el de
# verdad estos tests dirían una cosa por la mañana y otra por la tarde.

MARTES, MIERCOLES = date(2026, 12, 29), date(2026, 12, 30)


def _et(dia: date, hora: int, minuto: int = 0) -> datetime:
    return datetime(dia.year, dia.month, dia.day, hora, minuto, tzinfo=avisos.ET).astimezone(timezone.utc)


def _leida(dia: date, hora: int, minuto: int = 0) -> str:
    return f"del {fmt_fecha(_et(dia, hora, minuto), hora=True, zona=ZONA_MERCADO)}"


def _en(dias: int) -> str:
    return (MARTES + timedelta(days=dias)).isoformat()


# Un vencimiento que solo se lee si se sabe que los resultados caen justo antes.
LEIDOS, SOLO_CON_FECHA = [_en(14), _en(45), _en(120)], _en(75)


class Yahoo(DataProvider):
    """`pedido`: la fecha de resultados de cada descarga. Cada una son siete peticiones."""

    name = "yfinance"
    capabilities = frozenset({"options_chain"})

    def __init__(self, reloj):
        self.reloj, self.cerrado, self.caido, self.pedido = reloj, False, False, []
        self.contratos = _contratos(hoy=MARTES)

    def get_options_chain(self, symbol, max_expiraciones=6, resultados=None):
        self.pedido.append(resultados)
        if self.caido:
            raise RateLimitError("429 Too Many Requests")
        contratos = self.contratos
        if resultados and LEIDOS[1] < resultados < SOLO_CON_FECHA:
            contratos = contratos + _contratos(hoy=MARTES, dias=(75,), iv_base=(0.33,))
        return {"symbol": symbol, "spot": 100.0, "contratos": _cerrada(contratos) if self.cerrado else contratos,
                "expiraciones": sorted({c["vencimiento"] for c in contratos}), "vencimientos_fallidos": [],
                "expiraciones_listadas": sorted([*LEIDOS, SOLO_CON_FECHA]), "expiraciones_totales": 4,
                "resultados": resultados, "as_of": self.reloj[0].isoformat()}


class Calendario(DataProvider):
    name = "finnhub"
    capabilities = frozenset({"earnings_calendar"})

    def __init__(self):
        self.fechas, self.caido = [_en(20)], False

    def get_earnings_calendar(self, start, end):
        if self.caido:
            raise RateLimitError("429 Too Many Requests")
        return {"events": [{"symbol": "AAPL", "date": f} for f in self.fechas],
                "as_of": datetime.now(timezone.utc).isoformat()}


def _montar(session_factory, monkeypatch):
    reloj = [_et(MARTES, 11)]
    yahoo, calendario = Yahoo(reloj), Calendario()
    router = DataRouter(
        {"yfinance": yahoo, "finnhub": calendario},
        RateLimiter(session_factory, {"yfinance": (100, 60), "finnhub": (100, 60)}),
        source_order={"options_chain": ["yfinance"], "earnings_calendar": ["finnhub"]}, sleep=lambda s: None)
    # El calendario, sin copia que valga: cada visita ve la fecha que toca.
    cache = CacheStore(session_factory, ttls={**CACHE_TTL_SECONDS, "earnings_calendar": 0}, now=lambda: reloj[0])
    servicio = MarketDataService(router, cache)
    monkeypatch.setattr(ruta_opciones, "_ahora", lambda: reloj[0])

    def sesion():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_service] = lambda: servicio
    app.dependency_overrides[get_session] = sesion
    cliente = TestClient(app)

    def pedir(cuando: datetime | None = None):
        if cuando is not None:
            reloj[0] = cuando
        return cliente.get("/api/options/AAPL")

    def filas():
        with session_factory() as s:
            return s.execute(select(OptionsSnapshot)).scalars().all()

    yield SimpleNamespace(pedir=pedir, yahoo=yahoo, calendario=calendario, cache=cache, filas=filas,
                          sesiones=session_factory)
    app.dependency_overrides.clear()


@pytest.fixture
def ruta(session_factory, monkeypatch):
    yield from _montar(session_factory, monkeypatch)


@pytest.fixture
def ruta_en_fichero(tmp_path, monkeypatch):
    """Para lo que llega a la vez: en memoria, todas las peticiones comparten conexión."""
    yield from _montar(_fabrica(tmp_path), monkeypatch)


def _con_precios(ruta):
    """Los cierres del último año, para que haya volatilidad realizada, y con ella prima."""
    ruta.cache.set("price_history", {"symbol": "AAPL", "interval": "1day", "outputsize": SESIONES_HISTORICO},
                   {"symbol": "AAPL", "bars": _barras(300, hoy=MARTES)})


def test_la_ruta_pide_la_cadena_sabiendo_cuando_son_los_resultados(ruta):
    assert ruta.pedir().json()["disponible"] is True
    assert ruta.yahoo.pedido == [_en(20)]


def test_de_noche_y_sin_copia_la_ruta_lo_dice_y_no_guarda_nada(ruta):
    ruta.yahoo.cerrado = True
    r = ruta.pedir(_et(MARTES, 9, 25))
    assert r.status_code == 200
    assert r.json() == {"symbol": "AAPL", "disponible": False, "nota": op.motivo_sin_horquillas(en_sesion=False)}
    assert ruta.filas() == []
    # Abre el mercado: ni la cadena de ceros ni el «está cerrado» se quedan una hora.
    ruta.yahoo.cerrado = False
    assert ruta.pedir(_et(MARTES, 9, 30)).json()["disponible"] is True


def test_de_noche_se_ensena_la_ultima_buena_con_su_fecha_y_sus_dias(ruta):
    ruta.pedir(_et(MARTES, 15, 12))
    with ruta.sesiones() as s:
        s.execute(text("UPDATE options_snapshots SET rv_30d = 0.123"))  # lo que se midió ayer
        s.commit()
    antes = [(f.fecha, f.rv_30d) for f in ruta.filas()]
    assert len(antes) == 1

    ruta.yahoo.cerrado = True
    r = ruta.pedir(_et(MIERCOLES, 4)).json()
    assert r["disponible"] is True
    assert r["aviso_copia"].startswith("Mercado cerrado") and _leida(MARTES, 15, 12) in r["aviso_copia"]
    # Los días se cuentan desde el día de la lectura, no desde hoy…
    assert [p["dias"] for p in r["estructura_temporal"]["puntos"]] == [14, 45, 120]
    # …y la lectura de ayer ni se guarda como la de hoy ni se rehace con los cierres de hoy.
    assert [(f.fecha, f.rv_30d) for f in ruta.filas()] == antes


# --- No se vuelve a preguntar lo que ya se sabe --------------------------------


@pytest.mark.parametrize("con_copia", [True, False])
def test_con_el_mercado_cerrado_se_pregunta_una_vez_y_no_en_cada_visita(ruta, con_copia):
    """La cadena sin horquillas no se guarda, y cada visita la pedía entera otra vez: 35
    peticiones a Yahoo en cinco visitas, donde antes eran siete por hora."""
    if con_copia:
        ruta.pedir(_et(MARTES, 15))
    ruta.yahoo.pedido.clear()
    ruta.yahoo.cerrado = True
    visitas = [ruta.pedir(_et(MIERCOLES, 4) + timedelta(hours=h)).json() for h in range(5)]
    assert len(ruta.yahoo.pedido) == 1
    assert all(v == visitas[0] for v in visitas) and visitas[0]["disponible"] is con_copia
    # Y con la apertura, otra vez, sin esperar a que caduque nada.
    ruta.yahoo.cerrado = False
    abierto = ruta.pedir(_et(MIERCOLES, 9, 30)).json()
    assert len(ruta.yahoo.pedido) == 2 and abierto["disponible"] is True and abierto["aviso_copia"] is None


def test_el_sabado_se_espera_al_lunes(ruta):
    sabado, lunes = date(2027, 1, 2), date(2027, 1, 4)
    ruta.yahoo.cerrado = True
    for cuando in (_et(sabado, 12), _et(sabado, 23), _et(lunes, 9, 29)):
        assert ruta.pedir(cuando).json()["disponible"] is False
    assert len(ruta.yahoo.pedido) == 1
    ruta.pedir(_et(lunes, 9, 30))
    assert len(ruta.yahoo.pedido) == 2


def test_en_plena_sesion_se_vuelve_a_probar_a_los_pocos_minutos(ruta):
    ruta.yahoo.cerrado = True
    for minuto in (0, 5, 9):
        ruta.pedir(_et(MARTES, 11, minuto))
    assert len(ruta.yahoo.pedido) == 1
    ruta.yahoo.cerrado = False
    assert ruta.pedir(_et(MARTES, 11, 10)).json()["disponible"] is True


def _a_la_vez(n, hacer):
    salida = threading.Barrier(n)

    def esperar_y_hacer(_):
        salida.wait()
        return hacer()

    with ThreadPoolExecutor(n) as ex:
        return list(ex.map(esperar_y_hacer, range(n)))


def test_dos_visitas_a_la_vez_no_piden_dos_veces_la_cadena_que_se_rechaza(ruta_en_fichero):
    ruta = ruta_en_fichero
    ruta.yahoo.cerrado = True
    descargar = ruta.yahoo.get_options_chain

    def lento(*a, **kw):
        time.sleep(0.05)
        return descargar(*a, **kw)

    ruta.yahoo.get_options_chain = lento
    assert [r.json()["disponible"] for r in _a_la_vez(2, ruta.pedir)] == [False, False]
    assert len(ruta.yahoo.pedido) == 1


def test_un_fallo_de_yahoo_no_se_recuerda_como_mercado_cerrado(ruta):
    ruta.yahoo.caido = True
    assert ruta.pedir(_et(MARTES, 4)).status_code == 502
    ruta.yahoo.caido = False
    assert ruta.pedir().json()["disponible"] is True


def test_una_cadena_de_ceros_guardada_por_la_version_anterior_no_es_una_lectura_buena(ruta):
    ruta.cache.set("options_chain", {"symbol": "AAPL", "max_expiraciones": 6}, {
        "symbol": "AAPL", "spot": 100.0, "contratos": _cerrada(ruta.yahoo.contratos), "expiraciones": LEIDOS,
        "as_of": _et(MARTES, 11).isoformat()})
    ruta.yahoo.cerrado = True
    r = ruta.pedir(_et(MIERCOLES, 4)).json()
    assert r["disponible"] is False and "aviso_copia" not in r


# --- La hora a la que se dice -------------------------------------------------


def test_en_plena_sesion_no_se_dice_que_el_mercado_este_cerrado(ruta):
    """Un martes a las 11:00 ET se leía «Mercado cerrado… vuelve entre las 9:30 y las 16:00»."""
    ruta.yahoo.cerrado = True
    sin_copia = ruta.pedir(_et(MARTES, 11)).json()
    assert sin_copia["disponible"] is False and sin_copia["nota"] == op.motivo_sin_horquillas(en_sesion=True)

    ruta.yahoo.cerrado = False
    ruta.pedir(_et(MARTES, 12))
    ruta.yahoo.cerrado = True
    con_copia = ruta.pedir(_et(MARTES, 14)).json()["aviso_copia"]
    assert "cerrado" not in con_copia and "9:30" not in con_copia
    assert "no da horquillas" in con_copia and _leida(MARTES, 12) in con_copia


# --- La última copia buena no depende de los resultados -----------------------


@pytest.mark.parametrize("yahoo", ["cerrado", "caido"])
@pytest.mark.parametrize("cambio", ["publicados anoche", "calendario caído"])
def test_la_copia_se_encuentra_aunque_cambie_la_fecha_de_resultados(ruta, yahoo, cambio):
    """La mañana después de publicar, la fecha de los próximos ya es otra: con ella en la
    clave, la copia de ayer estaba ahí y no se encontraba."""
    ruta.calendario.fechas = [_en(0), _en(90)] if cambio == "publicados anoche" else [_en(20)]
    leida = ruta.pedir(_et(MARTES, 15)).json()
    ruta.calendario.caido = cambio == "calendario caído"
    setattr(ruta.yahoo, yahoo, True)

    r = ruta.pedir(_et(MIERCOLES, 8))
    assert r.status_code == 200 and r.json()["disponible"] is True
    assert _leida(MARTES, 15) in r.json()["aviso_copia"]
    if cambio == "publicados anoche":
        # La copia es de ANTES de publicar: lo que se pagaba por esos resultados.
        assert r.json()["movimiento_esperado"]["implicito"] == leida["movimiento_esperado"]["implicito"]
        assert leida["movimiento_esperado"]["implicito"]["resultados"] == MARTES.isoformat()


def test_una_copia_leida_sin_saber_la_fecha_se_completa_una_vez(ruta):
    """El calendario vuelve a los cinco minutos: falta el vencimiento de los resultados."""
    ruta.calendario.fechas, ruta.calendario.caido = [_en(60)], True
    assert ruta.pedir(_et(MARTES, 11)).json()["movimiento_esperado"]["implicito"]["disponible"] is False
    ruta.calendario.caido = False
    for minuto in (5, 6, 7):
        imp = ruta.pedir(_et(MARTES, 11, minuto)).json()["movimiento_esperado"]["implicito"]
        assert imp["vencimiento"] == SOLO_CON_FECHA
    assert ruta.yahoo.pedido == [None, _en(60)]


@pytest.mark.parametrize("yahoo", ["cerrado", "caido"])
def test_si_no_se_puede_completar_la_copia_de_hace_un_rato_sigue_valiendo(ruta, yahoo):
    ruta.calendario.fechas, ruta.calendario.caido = [_en(60)], True
    ruta.pedir(_et(MARTES, 15, 50))
    ruta.calendario.caido = False
    setattr(ruta.yahoo, yahoo, True)
    r = ruta.pedir(_et(MARTES, 16, 30)).json()
    assert r["disponible"] is True and r["cacheado"] is True and r["aviso_copia"] is None
    nota = r["movimiento_esperado"]["implicito"]["nota"]
    assert f"el del {fmt_fecha(SOLO_CON_FECHA)}" in nota and "no se ha leído" in nota


def test_la_que_completa_no_sustituye_a_la_de_ahora_si_es_mas_vieja(ruta):
    """Al volver el calendario con Yahoo caído, la única copia leída con la fecha es la de
    hace una hora: la de hace ocho minutos vale más, aunque le falte un vencimiento."""
    ruta.calendario.fechas = [_en(60)]
    for hora, minuto, caido in ((11, 0, True), (11, 5, False), (12, 2, True)):
        ruta.calendario.caido = caido
        ruta.pedir(_et(MARTES, hora, minuto))
    assert ruta.yahoo.pedido == [None, _en(60), None]
    ruta.calendario.caido, ruta.yahoo.caido = False, True
    r = ruta.pedir(_et(MARTES, 12, 10)).json()
    assert r["as_of"] == _et(MARTES, 12, 2).isoformat() and r["aviso_copia"] is None


def test_si_el_vencimiento_de_los_resultados_fallo_no_se_repite_la_cadena_en_cada_visita():
    cadena = {"expiraciones": LEIDOS, "expiraciones_listadas": [*LEIDOS, SOLO_CON_FECHA], "resultados": _en(60),
              "vencimientos_fallidos": [SOLO_CON_FECHA]}
    resultados = date.fromisoformat(_en(60))
    assert op.falta_el_de_resultados(cadena, resultados) is False
    assert op.falta_el_de_resultados({**cadena, "resultados": None}, resultados) is True
    # Sin fecha, o si no cotiza ninguno posterior, no hay nada que pedir.
    assert op.falta_el_de_resultados({**cadena, "resultados": None}, None) is False
    assert op.falta_el_de_resultados({**cadena, "resultados": None}, date(2028, 1, 1)) is False


# --- Lo que se guarda de cada día ---------------------------------------------


def test_una_lectura_fresca_no_lleva_aviso_de_copia(ruta):
    assert ruta.pedir().json()["aviso_copia"] is None


def test_la_implicita_que_no_es_a_treinta_dias_no_se_guarda_como_tal(ruta):
    _con_precios(ruta)
    ruta.yahoo.contratos = _contratos(hoy=MARTES, dias=(15,), iv_base=(0.4,))
    r = ruta.pedir().json()
    # La pantalla sí la da, con sus días; sin cierres no habría prima, y no probaría nada.
    assert r["iv_30d"]["dias"] == 15 and r["prima_de_riesgo"]["prima"] is not None
    (fila,) = ruta.filas()
    assert fila.iv_30d is None and fila.prima is None and fila.rv_30d is not None
    assert set(fila.por_vencimiento) == {_en(15)}


def test_a_treinta_dias_se_guarda_con_su_desglose(ruta):
    _con_precios(ruta)
    r = ruta.pedir().json()
    (fila,) = ruta.filas()
    assert fila.iv_30d == r["iv_30d"]["iv"] and fila.prima == r["prima_de_riesgo"]["prima"] is not None
    assert set(fila.por_vencimiento) == set(LEIDOS)


def _lo_medido(fila):
    return (fila.iv_30d, fila.rv_30d, fila.prima, fila.skew_25d, fila.oi_total)


def test_una_segunda_lectura_a_medias_no_borra_la_buena_del_dia(ruta):
    """Cinco de los seis vencimientos en 429 por la tarde: la fila pasaba de una implícita
    del 30 % y 118.000 contratos a None y 14.000, y Yahoo no vuelve a dar la de la mañana."""
    _con_precios(ruta)
    ruta.pedir(_et(MARTES, 11))
    (antes,) = ruta.filas()
    completa = ruta.yahoo.get_options_chain

    def a_medias(symbol, **kw):
        r = completa(symbol, **kw)
        contratos = [{**c, "volumen": 777} for c in r["contratos"] if c["vencimiento"] == LEIDOS[0]]
        return {**r, "contratos": contratos, "expiraciones": LEIDOS[:1], "vencimientos_fallidos": LEIDOS[1:]}

    ruta.yahoo.get_options_chain = a_medias
    assert ruta.pedir(_et(MARTES, 12, 1)).json()["vencimientos_fallidos"] == LEIDOS[1:]
    (despues,) = ruta.filas()
    assert None not in _lo_medido(antes) and _lo_medido(despues) == _lo_medido(antes)
    # El desglose se funde: el que se ha vuelto a leer, con lo nuevo; los demás, como estaban.
    assert despues.por_vencimiento[LEIDOS[0]]["volumen"] % 777 == 0
    assert {v: despues.por_vencimiento[v] for v in LEIDOS[1:]} == {v: antes.por_vencimiento[v] for v in LEIDOS[1:]}


def test_al_reves_la_completa_mejora_la_que_se_quedo_a_medias(ruta):
    _con_precios(ruta)
    todos, ruta.yahoo.contratos = ruta.yahoo.contratos, _contratos(hoy=MARTES, dias=(14,), iv_base=(0.42,))
    ruta.pedir(_et(MARTES, 11))
    assert ruta.filas()[0].iv_30d is None
    ruta.yahoo.contratos = todos
    ruta.pedir(_et(MARTES, 12, 1))
    (fila,) = ruta.filas()
    assert None not in _lo_medido(fila) and set(fila.por_vencimiento) == set(LEIDOS)


def test_sin_cierres_por_la_tarde_no_se_borra_la_prima_de_la_manana(ruta):
    """La implícita, la realizada y la prima van juntas: la prima es la resta de las otras."""
    _con_precios(ruta)
    ruta.pedir(_et(MARTES, 11))
    (antes,) = ruta.filas()
    ruta.cache.invalidate("price_history", {"symbol": "AAPL", "interval": "1day", "outputsize": SESIONES_HISTORICO})
    ruta.yahoo.contratos = [{**c, "iv": c["iv"] + 0.05} for c in ruta.yahoo.contratos]
    assert ruta.pedir(_et(MARTES, 12, 1)).json()["prima_de_riesgo"]["disponible"] is False
    (despues,) = ruta.filas()
    assert _lo_medido(despues)[:3] == _lo_medido(antes)[:3]


def test_sin_strikes_de_25_delta_por_la_tarde_no_se_borra_el_skew_de_la_manana(ruta):
    ruta.pedir(_et(MARTES, 11))
    (antes,) = ruta.filas()
    ruta.yahoo.contratos = [c for c in ruta.yahoo.contratos if abs(c["strike"] - 100) <= 5]
    assert ruta.pedir(_et(MARTES, 12, 1)).json()["skew"]["disponible"] is False
    assert ruta.filas()[0].skew_25d == antes.skew_25d is not None


def test_dos_primeras_visitas_a_la_vez_dejan_una_fila_y_ningun_error(ruta_en_fichero):
    """Las dos veían que no había fila de hoy y las dos la insertaban: la segunda moría
    con un 500 teniendo el panel hecho (15 de 40 aperturas con dos peticiones a la vez)."""
    panel = {"spot": 100.0, "iv_30d": {"iv": 0.3, "dias": 30},
             "actividad": {"por_vencimiento": {LEIDOS[0]: {"oi": 10, "volumen": 1}}}}

    def guardar():
        with ruta_en_fichero.sesiones() as s:
            ruta_opciones._guardar_instantanea(s, "AAPL", panel, MARTES, LEIDOS)

    _a_la_vez(6, guardar)
    (fila,) = ruta_en_fichero.filas()
    assert fila.iv_30d == 0.3 and fila.creado_en is not None


def test_lo_guardado_hoy_por_la_version_anterior_no_se_da_por_implicita_a_treinta(ruta):
    with ruta.sesiones() as s:
        s.add(OptionsSnapshot(symbol="AAPL", fecha=MARTES.isoformat(), iv_30d=0.1984, prima=0.07))
        s.commit()
    ruta.yahoo.contratos = _contratos(hoy=MARTES, dias=(15,), iv_base=(0.4,))
    ruta.pedir()
    (fila,) = ruta.filas()
    assert fila.iv_30d is None and fila.prima is None and fila.por_vencimiento


def test_las_lecturas_sin_desglose_no_se_comparan_y_se_dice(ruta):
    """Las de antes de la 0014: no se sabe a qué plazo era su implícita."""
    ayer = MARTES - timedelta(days=1)
    with ruta.sesiones() as s:
        for i in range(12):
            s.add(OptionsSnapshot(symbol="AAPL", fecha=(ayer - timedelta(days=i + 1)).isoformat(),
                                  prima=0.01 * i, oi_total=50_000, volumen_total=30_000))
        s.add(OptionsSnapshot(symbol="AAPL", fecha=ayer.isoformat(), prima=0.02,
                              por_vencimiento={v: {"oi": 1000, "volumen": 200} for v in LEIDOS}))
        s.commit()
    r = ruta.pedir().json()
    assert r["base_historica"]["n"] == 1
    assert "12 más antiguas que no cuentan" in r["base_historica"]["nota"]
    assert r["prima_de_riesgo"].get("percentil") is None
    assert r["actividad"]["variacion_oi"]["desde"] == ayer.isoformat()
    # Y las fechas, para una persona.
    assert ayer.isoformat() not in r["base_historica"]["nota"]
    assert len(ruta.filas()) == 14  # ninguna se borra


# --- Migración 0014 -----------------------------------------------------------


def _alembic(engine, orden, version):
    from alembic import command

    from app.db.migraciones import _config

    cfg = _config()
    with engine.begin() as c:
        cfg.attributes["connection"] = c
        getattr(command, orden)(cfg, version)


def test_la_0014_no_toca_las_lecturas_que_hay_y_no_se_deshace_con_desgloses(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'x.db'}")
    _alembic(engine, "upgrade", "0013")
    with engine.begin() as c:
        c.execute(text("INSERT INTO options_snapshots (id, symbol, fecha, creado_en, iv_30d, oi_total) "
                       "VALUES (1, 'AAPL', '2026-12-23', '2026-12-23 15:00:00', 0.1984, 232867)"))
    _alembic(engine, "upgrade", "0014")
    with engine.connect() as c:
        fila = c.execute(text("SELECT * FROM options_snapshots")).mappings().one()
    assert (fila["iv_30d"], fila["oi_total"], fila["por_vencimiento"]) == (0.1984, 232867, None)

    _alembic(engine, "downgrade", "0013")  # sin desgloses, se puede
    _alembic(engine, "upgrade", "0014")
    with engine.begin() as c:
        c.execute(text("UPDATE options_snapshots SET por_vencimiento = '{}'"))
    with pytest.raises(RuntimeError, match="no se puede reconstruir"):
        _alembic(engine, "downgrade", "0013")
