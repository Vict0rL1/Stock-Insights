"""«No se pudo consultar el calendario» no es «no presenta» (MOTOR-4 / TESIS-3).

Con Finnhub caído, o sin su clave —es la única fuente—, la lista recomendaba comprar
una empresa la víspera de sus resultados, con la regla «no cumple» en la traza y «sin
resultados en los próximos 7 días» como dato bueno en la confianza (24 dic). Aquí se
comprueba que se vea como desconocido, y la regla que decidió Victor ese día: si la fuente
ha fallado, la compra se aplaza; si no hay clave, solo se avisa.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime, timedelta, timezone

import pytest
import time_machine

from app import calendario
from app.analysis import cambios, confianza
from app.analysis.decision import CALENDARIO_CAIDO, decide
from app.analisis_empresa import analizar
from app.calendario import SIN_CLAVE as SIN_CLAVE_DEL_CALENDARIO
from app.calendario import Calendario
from app.cache.cache import CacheStore, MarketDataService
from app.db.models import ApiCallLog, DecisionSnapshot
from app.pregunta_ia import SoloLoGuardado
from app.providers.base import DataProvider, ProviderError
from app.providers.finnhub import FinnhubProvider
from app.providers.router import (
    SIN_CLAVE,
    SIN_CUOTA,
    AllProvidersFailedError,
    DataRouter,
    RateLimiter,
    trabajo_de_fondo,
)
from app.routers.signals import _proximos_resultados
from tests.fakes_empresa import ServicioFalso, periodo
from tests.fixtures.extremos import ServicioLista

AHORA = datetime(2026, 9, 12, 14, 35, tzinfo=timezone.utc)
SANO = {"last": 104.0, "sma200": 92.0, "daily_vol_pct": 1.2, "estado": "valido"}
MOTIVOS = [{"finnhub": SIN_CLAVE}, {"finnhub": "finnhub: HTTP 502"}]


def _regla(d: dict) -> dict:
    return next(r for r in d["reglas"] if r["id"] == "resultados_proximos")


class SinCalendario(ServicioFalso):
    motivos = MOTIVOS[0]

    def get(self, tipo, **kw):
        if tipo == "earnings_calendar":
            raise AllProvidersFailedError(tipo, self.motivos)
        return super().get(tipo, **kw)


def test_sin_clave_la_regla_queda_desconocida_y_se_avisa_sin_cambiar_la_accion():
    sabido = decide({"score": 0.8}, SANO)
    d = decide({"score": 0.8}, SANO, sin_calendario=SIN_CLAVE_DEL_CALENDARIO)
    assert d["action"] == sabido["action"] == "comprar" and d["levels"] == sabido["levels"]
    assert _regla(sabido)["resultado"] == "no_cumple" and "sin_calendario" not in sabido
    assert _regla(d)["resultado"] == "desconocido" and d["sin_calendario"] is True
    assert "No se sabe si presenta resultados" in " ".join(d["reasons"]) and "aplazada_por_calendario" not in d


def _hacia_comprar(d: dict) -> list[str]:
    return [c["condicion"] for a in d["cambiaria"] if a["hacia"] == "comprar" for c in a["condiciones"]]


def test_con_el_calendario_caido_la_compra_se_aplaza_y_dice_que_espera():
    d = decide({"score": 0.8}, SANO, sin_calendario=CALENDARIO_CAIDO)
    assert d["action"] == "vigilar" and d["aplazada_por_calendario"] is True and d["sin_calendario"] is True
    r = _regla(d)
    assert (r["resultado"], r["papel"], r["datos"]["fecha"]) == ("desconocido", "modifica", None)
    assert d["reasons"][0].startswith("No se ha podido consultar el calendario de resultados")
    assert "calendario" in d["triggers"][0]
    # Con puntuación y tendencia cumplidas era una lista vacía: «Compra cuando …» sin cuándo.
    assert _hacia_comprar(d) == ["poder consultar el calendario de resultados"]


def test_el_calendario_caido_solo_aplaza_compras():
    for score in (0.1, -0.8):
        antes, d = decide({"score": score}, SANO), decide({"score": score}, SANO, sin_calendario=CALENDARIO_CAIDO)
        assert d["action"] == antes["action"] and "aplazada_por_calendario" not in d
    mia = {"cost_basis": 80.0, "quantity": 10, "stop": 70.0}
    assert decide({"score": 0.8}, SANO, mia, sin_calendario=CALENDARIO_CAIDO) == decide({"score": 0.8}, SANO, mia)
    # La que ya no cotiza no espera al calendario: hoy no se puede comprar, y punto.
    kvue = {**SANO, "estado": "viejo", "antiguedad_segundos": 9e6, "ya_no_cotiza": True, "as_of": "2026-06-01T20:00:00+00:00"}
    d = decide({"score": 0.8}, kvue, sin_calendario=CALENDARIO_CAIDO)
    assert "aplazada_por_calendario" not in d and "No ha vuelto a cotizar" in d["reasons"][0]
    assert "calendario" not in " ".join(d["reasons"])


def test_con_el_precio_viejo_manda_el_precio():
    """Sin red fallan los dos a la vez, y el calendario callaba que la zona de compra
    salía de un precio de hacía dos horas."""
    viejo = {**SANO, "estado": "viejo", "antiguedad_segundos": 7200}
    d = decide({"score": 0.8}, viejo, sin_calendario=CALENDARIO_CAIDO)
    assert d["action"] == "vigilar" and "aplazada_por_calendario" not in d
    assert "El precio es viejo" in d["reasons"][0] and "precio actual" in d["triggers"][0]
    assert _hacia_comprar(d) == ["poder consultar el calendario de resultados", "volver a tener precio actual"]


def test_cripto_no_tiene_resultados_que_consultar():
    d = decide({"score": 0.8}, SANO, clase="cripto", sin_calendario=CALENDARIO_CAIDO)
    assert d["action"] == "comprar" and _regla(d)["resultado"] == "no_cumple" and "sin_calendario" not in d


@pytest.mark.parametrize("motivo,falta", [
    (SIN_CLAVE, SIN_CLAVE_DEL_CALENDARIO), ("finnhub: HTTP 502", CALENDARIO_CAIDO), (SIN_CUOTA, CALENDARIO_CAIDO),
    # Una clave rechazada no es «sin clave»: está puesta y falla. Aplaza, y el motivo dice cuál es.
    ("finnhub: API key inválida o sin permiso", CALENDARIO_CAIDO)])
def test_la_lista_distingue_por_que_no_hay_calendario(motivo, falta):
    sv = SinCalendario(datetime.now(timezone.utc))
    sv.motivos = {"finnhub": motivo}
    cal = _proximos_resultados(sv)
    assert cal.falta == falta and cal.fechas == {} and "Finnhub" in cal.motivo
    vivo = ServicioFalso(datetime.now(timezone.utc))
    assert _proximos_resultados(vivo) == Calendario()
    vivo.calendario = [{"symbol": "TRV", "date": datetime.now(timezone.utc).date().isoformat()}]
    assert set(_proximos_resultados(vivo).fechas) == {"TRV"}


def test_un_fallo_inesperado_del_calendario_tambien_aplaza():
    class Roto(ServicioFalso):
        def get(self, tipo, **kw):
            raise RuntimeError("la base está bloqueada")

    cal = _proximos_resultados(Roto(AHORA))
    # El detalle, al registro: el motivo se lee en Inicio, y salía «OperationalError: …».
    assert cal.falta == CALENDARIO_CAIDO and "Error" not in cal.motivo and "bloqueada" not in cal.motivo


def test_el_motivo_se_lee_dentro_de_una_frase():
    sv = SinCalendario(AHORA)
    sv.motivos = {"finnhub": "finnhub: error de red: [Errno -3] Temporary failure in name resolution"}
    assert _proximos_resultados(sv).motivo == "Finnhub: error de red."
    sv.motivos = MOTIVOS[1]
    assert _proximos_resultados(sv).motivo == "Finnhub: HTTP 502."


@pytest.mark.parametrize("cuerpo", [{}, [], {"error": "You don't have access"}, {"earningsCalendar": None},
                                    {"earningsCalendar": [{}]}, {"earningsCalendar": [None]},
                                    {"earningsCalendar": [{"symbol": 123, "date": "2026-12-28"}]}])
def test_un_200_sin_calendario_no_es_que_nadie_presente(monkeypatch, cuerpo):
    fh = FinnhubProvider("clave")
    monkeypatch.setattr(fh, "_get", lambda *a, **kw: cuerpo)
    with pytest.raises(ProviderError):
        fh.get_earnings_calendar("2026-12-24", "2026-12-31")
    monkeypatch.setattr(fh, "_get", lambda *a, **kw: {"earningsCalendar": []})
    assert fh.get_earnings_calendar("2026-12-24", "2026-12-31")["events"] == []
    buena = {"symbol": "KO", "date": "2026-12-28"}
    monkeypatch.setattr(fh, "_get", lambda *a, **kw: {"earningsCalendar": [None, buena]})
    assert [e["symbol"] for e in fh.get_earnings_calendar("2026-12-24", "2026-12-31")["events"]] == ["KO"]


class _Finnhub(DataProvider):
    """El calendario de verdad detrás del router, el limitador y la caché de verdad."""

    name, capabilities = "finnhub", frozenset({"earnings_calendar"})

    def __init__(self):
        self.fallo, self.llamadas = None, 0

    def get_earnings_calendar(self, start, end):
        self.llamadas += 1
        if self.fallo:
            raise ProviderError(self.fallo)
        return {"events": [{"symbol": "KO", "date": start}], "as_of": datetime.now(timezone.utc).isoformat()}


def _servicio_real(session_factory, fh, limite=60) -> MarketDataService:
    limitador = RateLimiter(session_factory, {"finnhub": (limite, 60)})
    return MarketDataService(DataRouter({"finnhub": fh}, limitador, sleep=lambda s: None), CacheStore(session_factory))


def test_una_copia_caducada_da_sus_fechas_y_aplaza_las_demas(session_factory):
    """Consultado a las 8:00; a las 20:05 ha caducado y Finnhub falla. La lista compraba sin una palabra."""
    fh = _Finnhub()
    sv = _servicio_real(session_factory, fh)
    with time_machine.travel(datetime(2026, 12, 24, 8, 0, tzinfo=timezone.utc), tick=False):
        assert calendario.consultar(sv, date(2026, 12, 24), 7).falta is None
    fh.fallo = "finnhub: HTTP 502"
    with time_machine.travel(datetime(2026, 12, 24, 20, 5, tzinfo=timezone.utc), tick=False):
        cal = calendario.consultar(sv, date(2026, 12, 24), 7)
        assert cal.falta == CALENDARIO_CAIDO and cal.fecha("KO") == "2026-12-24" and "hace 12 h" in cal.motivo
        # La IA lee la misma copia, y que haya caducado no dice que Finnhub falle.
        assert calendario.consultar(SoloLoGuardado(sv), date(2026, 12, 24), 7).falta == calendario.NO_CONSULTADO


def test_puntuar_de_fondo_no_deja_al_calendario_sin_cuota(session_factory):
    """Con 45 de 60 llamadas gastadas, la lista se puntuaba sin calendario —lo de fondo deja
    15 libres— y un instante después, en la misma respuesta, se servía con él."""
    with session_factory() as s:
        s.add_all(ApiCallLog(provider="finnhub", endpoint="quote", status="ok") for _ in range(45))
        s.commit()
    with trabajo_de_fondo():
        assert calendario.consultar(_servicio_real(session_factory, _Finnhub()), date(2026, 12, 24), 7).falta is None


def test_reintentar_pregunta_siempre(session_factory):
    """El fallo se recuerda solo al servir la lista: recordado para todos, «Reintentar» y
    la captura de expectativas devolvían el de antes con Finnhub ya sano."""
    fh = _Finnhub()
    fh.fallo = "finnhub: HTTP 502"
    sv = _servicio_real(session_factory, fh)
    assert calendario.volver_a_consultar(sv, date(2026, 12, 24), 7).falta == CALENDARIO_CAIDO
    antes = fh.llamadas
    assert calendario.volver_a_consultar(sv, date(2026, 12, 24), 7).falta == CALENDARIO_CAIDO
    assert fh.llamadas == antes
    fh.fallo = None
    assert calendario.consultar(sv, date(2026, 12, 24), 7).falta is None


def test_con_una_clave_rechazada_el_motivo_es_la_clave_y_no_que_tarda(session_factory, monkeypatch):
    """El router reintenta durante 3 s y la lista espera 2: con un 401 al instante, cada
    visita se rendía antes de saberlo y Explorar decía «Finnhub está tardando en contestar»."""
    monkeypatch.setattr(calendario, "ESPERA_AL_SERVIR", 0.02)
    monkeypatch.setattr(calendario, "REPETIR_TRAS_UN_FALLO", 0)
    fh = _Finnhub()
    fh.fallo = "finnhub: API key inválida o sin permiso"
    router = DataRouter({"finnhub": fh}, RateLimiter(session_factory, {"finnhub": (1000, 60)}), sleep=lambda s: time.sleep(0.1))
    sv, dia = MarketDataService(router, CacheStore(session_factory)), date(2026, 12, 24)
    # Recién arrancada la app no se sabe nada: vale el motivo con que se guardó la lista.
    assert calendario.volver_a_consultar(sv, dia, 7, "Finnhub: HTTP 502.").motivo == "Finnhub: HTTP 502."
    time.sleep(0.5)
    for _ in range(2):
        cal = calendario.volver_a_consultar(sv, dia, 7, "Finnhub: HTTP 502.")
        assert cal.falta == CALENDARIO_CAIDO and cal.motivo == "Finnhub: API key inválida o sin permiso."


def test_lo_que_consigue_otra_pantalla_vale_para_la_lista(session_factory):
    fh = _Finnhub()
    fh.fallo = "finnhub: HTTP 502"
    sv, dia = _servicio_real(session_factory, fh), date(2026, 12, 24)
    assert calendario.volver_a_consultar(sv, dia, 7).falta == CALENDARIO_CAIDO
    fh.fallo = None
    calendario.consultar(sv, dia, 7)  # la ficha, antes de que pase el minuto
    assert calendario.volver_a_consultar(sv, dia, 7).falta is None


def test_dos_ventanas_de_dias_no_se_pisan_la_memoria(session_factory):
    """En América, por la tarde, la ficha ya cuenta desde mañana (UTC) y la lista desde hoy."""
    fh = _Finnhub()
    fh.fallo = "finnhub: HTTP 502"
    sv, hoy = _servicio_real(session_factory, fh), date(2026, 12, 24)
    for dia in (hoy, hoy + timedelta(days=1)):
        assert calendario.volver_a_consultar(sv, dia, 7).falta == CALENDARIO_CAIDO
    antes = fh.llamadas
    for dia in (hoy, hoy + timedelta(days=1), hoy):
        calendario.volver_a_consultar(sv, dia, 7)
    assert fh.llamadas == antes


def test_sin_hilos_libres_no_se_queda_atascada(monkeypatch):
    """Guardaba la consulta antes de arrancar el hilo: si no arrancaba, nadie la contestaba
    nunca y las compras seguían aplazadas con Finnhub ya sano."""
    sv = ServicioFalso(AHORA)

    def sin_hilos(self):
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as m:
        m.setattr(threading.Thread, "start", sin_hilos)
        assert calendario.volver_a_consultar(sv, AHORA.date(), 7).falta == CALENDARIO_CAIDO
    assert calendario.volver_a_consultar(sv, AHORA.date(), 7).falta is None


def test_una_lista_guardada_no_espera_a_un_finnhub_colgado(monkeypatch):
    monkeypatch.setattr(calendario, "ESPERA_AL_SERVIR", 0.05)
    suelta = threading.Event()

    class Colgado(ServicioFalso):
        def get(self, tipo, **kw):
            suelta.wait(5)
            return super().get(tipo, **kw)

    sv = Colgado(AHORA)
    t0 = time.perf_counter()
    cal = calendario.volver_a_consultar(sv, AHORA.date(), 7)
    assert time.perf_counter() - t0 < 2 and cal.falta == CALENDARIO_CAIDO and "tardando" in cal.motivo
    suelta.set()  # contesta: la visita siguiente recoge esa misma consulta, sin lanzar otra
    monkeypatch.setattr(calendario, "ESPERA_AL_SERVIR", 5)
    assert calendario.volver_a_consultar(sv, AHORA.date(), 7).falta is None and len(sv.llamadas) <= 2


# --- La lista ---------------------------------------------------------------------------


@pytest.fixture
def sin_memoria(monkeypatch):
    """Cada visita vuelve a preguntar, como pasado el minuto."""
    monkeypatch.setattr(calendario, "REPETIR_TRAS_UN_FALLO", 0)


class Lista(ServicioLista):
    """La lista entera, con el calendario como se diga: un motivo de fallo o sus eventos."""

    fallo: str | None = None
    eventos: list = []

    def get(self, tipo, **kw):
        if tipo == "earnings_calendar":
            self.pedidos = getattr(self, "pedidos", 0) + 1
            if self.fallo:
                raise AllProvidersFailedError(tipo, {"finnhub": self.fallo})
            return {"events": self.eventos, "as_of": datetime.now(timezone.utc).isoformat()}
        return super().get(tipo, **kw)


def _acciones(d: dict, cual: str) -> set[str]:
    return {x["symbol"] for x in d["signals"] if x["decision"]["action"] == cual}


def _puntuar(s, sv, **kw) -> dict:
    from app.routers.signals import _today

    for k, v in kw.items():
        setattr(sv, k, v)
    return _today("us_sp500", False, 600, sv, s)


def _servir(s, sv, d, **kw) -> dict:
    from app.routers.signals import con_la_cartera_de_ahora

    for k, v in kw.items():
        setattr(sv, k, v)
    return con_la_cartera_de_ahora(json.loads(json.dumps(d)), s, sv)


def test_las_compras_de_la_lista_llevan_el_aviso_tambien_sin_traza(session_factory):
    """La traza solo viaja en la lista corta: la marca, en todas las compras."""
    with session_factory() as s:
        d = _puntuar(s, Lista(), fallo=SIN_CLAVE)
    compras = [x["decision"] for x in d["signals"] if x["decision"]["action"] == "comprar"]
    assert any("reglas" not in c for c in compras) and all(c["sin_calendario"] for c in compras)


def test_con_finnhub_caido_la_lista_no_compra_nada_y_dice_por_que(session_factory):
    with session_factory() as s:
        sano, d = _puntuar(s, Lista()), _puntuar(s, Lista(), fallo="finnhub: HTTP 502")
    compras = _acciones(sano, "comprar")
    aplazadas = {x["symbol"] for x in d["signals"] if x["decision"].get("aplazada_por_calendario")}
    assert compras and _acciones(d, "comprar") == set() and aplazadas == compras
    assert d["shortlist"]["ideas"] == [] and "no se ha podido consultar el calendario" in d["shortlist"]["nota"]
    assert "HTTP 502" in d["calendario_sin_consultar"] and "calendario_sin_consultar" not in sano


def test_un_dia_con_las_compras_aplazadas_no_consta_como_registrado(session_factory):
    """Se guardaba solo lo de «Evitar», con `sin_congelar` en None: el registro del día
    decía que la app no compraba nada y a los cinco minutos enseñaba sus ideas."""
    with session_factory() as s:
        d = _puntuar(s, Lista(), fallo="finnhub: HTTP 502")
        assert d["complete"] and "calendario de resultados" in d["instantaneas"]["sin_congelar"]
        assert s.query(DecisionSnapshot).count() == 0
        sano = _puntuar(s, Lista())
        assert sano["instantaneas"]["sin_congelar"] is None
        assert {x.accion for x in s.query(DecisionSnapshot)} == {"comprar", "evitar"}


def test_con_el_dia_ya_registrado_una_caida_por_la_tarde_no_lo_niega(session_factory):
    """Decía «aún no se registra» con las diez decisiones de la mañana guardadas, y una
    venta que aparecía por la tarde no entraba."""
    with session_factory() as s:
        manana = _puntuar(s, Lista())
        tarde = _puntuar(s, Lista(), fallo="finnhub: HTTP 502")
    assert manana["instantaneas"]["guardadas"] > 0
    assert tarde["instantaneas"]["sin_congelar"] is None and tarde["instantaneas"]["ya_existian"] > 0


def test_puntuar_y_servir_en_la_misma_peticion_pregunta_una_vez(session_factory):
    with session_factory() as s:
        sv = Lista()
        servida = _servir(s, sv, _puntuar(s, sv, fallo="finnhub: API key inválida o sin permiso"))
    assert sv.pedidos == 1 and servida["calendario_sin_consultar"] == "Finnhub: API key inválida o sin permiso."


def test_sin_clave_no_se_vuelve_a_decidir_lo_que_no_puede_cambiar(session_factory, sin_memoria, monkeypatch):
    """Es como se instala la app: eran las 500 filas en cada visita, para decir lo mismo."""
    from app.routers import signals

    with session_factory() as s:
        sv, d = Lista(), {f: _puntuar(s, Lista(), fallo=f) for f in (SIN_CLAVE, "finnhub: HTTP 502")}
        assert _acciones(d[SIN_CLAVE], "comprar") and not _acciones(d["finnhub: HTTP 502"], "comprar")
        monkeypatch.setattr(signals, "_decision_segura", lambda *a, **kw: pytest.fail("no hacía falta"))
        for fallo, lista in d.items():
            assert _servir(s, sv, lista, fallo=fallo)["signals"]


def test_la_que_vendes_con_el_calendario_caido_dice_por_que_espera(session_factory, sin_memoria):
    with session_factory() as s:
        sv = Lista()
        d = _puntuar(s, sv)
        compras = _acciones(d, "comprar")
        una = next(x for x in d["signals"] if x["symbol"] in compras)
        una["decision"] = {**una["decision"], "owned": True, "action": "mantener"}
        servida = _servir(s, sv, d, fallo="finnhub: HTTP 502")
    assert _acciones(servida, "comprar") == compras - {una["symbol"]}
    assert servida["calendario_sin_consultar"] == "Finnhub: HTTP 502."


def test_cuando_el_calendario_vuelve_la_lista_guardada_ya_no_aplaza(session_factory, sin_memoria):
    """La lista vive 6 h: un fallo de un minuto al puntuar la dejaba sin compras toda la tarde."""
    with session_factory() as s:
        sv = Lista()
        sano = _puntuar(s, Lista())
        caida = _puntuar(s, sv, fallo="finnhub: HTTP 502")
        sigue = _servir(s, sv, caida)
        assert _acciones(sigue, "comprar") == set() and "HTTP 502" in sigue["calendario_sin_consultar"]
        una = sorted(_acciones(sano, "comprar"))[0]
        vuelve = _servir(s, sv, caida, fallo=None,
                         eventos=[{"symbol": una, "date": datetime.now(timezone.utc).date().isoformat()}])
    # Todas menos la que sí presenta, que se aplaza con su fecha.
    assert _acciones(vuelve, "comprar") == _acciones(sano, "comprar") - {una}
    assert "calendario_sin_consultar" not in vuelve and vuelve["shortlist"]["ideas"]
    fila = next(x for x in vuelve["signals"] if x["symbol"] == una)["decision"]
    assert fila["action"] == "vigilar" and "Presenta resultados el" in fila["reasons"][0]
    # Ninguna fila sigue diciendo que falta consultarlo: las de «Evitar» lo pedían en «¿Qué la cambiaría?».
    assert "sin_calendario" not in json.dumps(vuelve["signals"]) and "aplazada" not in json.dumps(vuelve["signals"])
    assert "poder consultar" not in json.dumps([vuelve["signals"], vuelve["shortlist"]], ensure_ascii=False)
    # La traza, solo donde se actúa: con ella en todas, la respuesta pesaba el doble.
    cortas = {i["symbol"] for i in vuelve["shortlist"]["ideas"] + vuelve["shortlist"]["evitar"]}
    assert all("reglas" in i["decision"] for i in vuelve["shortlist"]["ideas"])
    assert {x["symbol"] for x in vuelve["signals"] if "reglas" in x["decision"]} <= cortas


def test_poner_o_quitar_la_clave_cambia_la_lista_guardada(session_factory, sin_memoria):
    with session_factory() as s:
        sv = Lista()
        avisa = _puntuar(s, sv, fallo=SIN_CLAVE)
        una = sorted(_acciones(avisa, "comprar"))[0]
        con = _servir(s, sv, avisa, fallo=None,
                      eventos=[{"symbol": una, "date": datetime.now(timezone.utc).date().isoformat()}])
        assert _acciones(con, "comprar") == _acciones(avisa, "comprar") - {una}
        caida = _puntuar(s, Lista(), fallo="finnhub: HTTP 502")  # otra: `sv` devolvería la guardada
        assert _acciones(caida, "comprar") == set()
        assert _acciones(_servir(s, sv, caida, fallo=SIN_CLAVE), "comprar") == _acciones(avisa, "comprar")


def test_una_lista_de_antes_del_cambio_tambien_se_aplaza(session_factory, sin_memoria):
    """Guardada con «Comprar» y solo el aviso; el calendario sigue caído al servirla."""
    with session_factory() as s:
        sv = Lista()
        vieja = _puntuar(s, sv, fallo=SIN_CLAVE)
        assert _acciones(_servir(s, sv, vieja), "comprar") == _acciones(vieja, "comprar")  # sin clave, igual
        assert _acciones(_servir(s, sv, vieja, fallo="finnhub: HTTP 502"), "comprar") == set()


def test_una_lista_decidida_con_calendario_no_lo_vuelve_a_pedir(session_factory):
    with session_factory() as s:
        sv = Lista()
        d = _puntuar(s, sv)
        antes = sv.pedidos
        assert _acciones(_servir(s, sv, d, fallo="finnhub: HTTP 502"), "comprar") == _acciones(d, "comprar")
    assert sv.pedidos == antes


def test_la_ia_no_cambia_la_lista_por_no_tener_el_calendario_guardado(session_factory):
    """Solo lee lo guardado: que no haya copia no dice nada de Finnhub."""
    from app.pregunta_ia import _bloque_lista

    with session_factory() as s:
        d = _puntuar(s, Lista(), fallo=SIN_CLAVE)
        assert _acciones(_servir(s, SoloLoGuardado(Lista()), d), "comprar") == _acciones(d, "comprar")
        # Y la aplazada sigue aplazada, también la que has vendido después de puntuarla.
        caida = _puntuar(s, Lista(), fallo="finnhub: HTTP 502")
        compras = _acciones(d, "comprar")
        vendida = next(x for x in caida["signals"] if x["symbol"] in compras)
        vendida["decision"] = {**vendida["decision"], "owned": True, "action": "mantener"}
        servida = _servir(s, SoloLoGuardado(Lista()), caida)
        assert _acciones(servida, "comprar") == set() and _acciones(servida, "vigilar") >= compras
        # Puntuada sin clave y, con una clave puesta que falla, aplazada en Explorar: la IA,
        # que no puede preguntar, sabe lo mismo que supo Explorar.
        sv = Lista()
        assert _acciones(_servir(s, sv, d, fallo="finnhub: HTTP 502"), "comprar") == set()
        assert _acciones(_servir(s, SoloLoGuardado(sv), d), "comprar") == set()
    texto = _bloque_lista(caida, "valido", "us_sp500")["texto"]
    assert "ninguna empresa pasa las reglas" not in texto and "no se pudo consultar el calendario" in texto


# --- La ficha ---------------------------------------------------------------------------


def _analisis(session_factory, sv) -> dict:
    sv.empresa("ACME", score=0.8, periodos=[
        periodo(a, f"{a + 1}-02-10", revenue=1000e6 * (a - 2020), operating_income=200e6, net_income=150e6,
                eps_diluted=1.5, equity=900e6, total_assets=2000e6, cfo=220e6, capex=50e6, shares_outstanding=100e6)
        for a in (2022, 2023, 2024, 2025)])
    with session_factory() as s:
        return analizar("ACME", sv, s, ahora=AHORA, con_pares=False)


def test_la_ficha_y_su_confianza_no_dan_por_bueno_lo_que_no_se_consulto(session_factory):
    sabido = _analisis(session_factory, ServicioFalso(AHORA))
    a = _analisis(session_factory, SinCalendario(AHORA))  # sin clave: avisa y no aplaza
    assert a["decision"]["action"] == sabido["decision"]["action"] == "comprar"
    assert "calendario_sin_consultar" not in sabido and "sin clave" in a["calendario_sin_consultar"]
    factores = {f["id"]: f for f in a["confianza"]["factores"]}
    assert factores["resultados_proximos"]["estado"] == "desconocido"
    assert "no se sabe si presenta resultados" in factores["resultados_proximos"]["detalle"]
    # Una sola causa, un solo punto débil: ni en `faltan` ni entre las reglas sin evaluar.
    assert factores["reglas_desconocidas"]["estado"] == "ok"
    assert a["confianza"]["debiles"] == sabido["confianza"]["debiles"] + 1
    assert a["faltan"] == sabido["faltan"]


def test_la_ficha_aplaza_igual_que_la_lista_y_lo_explica_al_dia_siguiente(session_factory):
    caido = SinCalendario(AHORA)
    caido.motivos = MOTIVOS[1]
    hoy, manana = _analisis(session_factory, caido), _analisis(session_factory, ServicioFalso(AHORA))
    assert hoy["decision"]["action"] == "vigilar" and "HTTP 502" in hoy["calendario_sin_consultar"]
    vuelta = cambios.comparar_decisiones(hoy["decision"], manana["decision"])
    assert vuelta["ahora"] == "comprar" and "desconocido → no cumple" in " ".join(vuelta["explicacion"])
    # De una instantánea de antes de la regla (compraba con el aviso) a una de ahora: la
    # regla sale igual, y se achacaba a «una instantánea sin traza».
    ayer = decide({"score": 0.8}, SANO, sin_calendario=SIN_CLAVE_DEL_CALENDARIO)
    texto = " ".join(cambios.comparar_decisiones(ayer, hoy["decision"])["explicacion"])
    assert "ahora aplaza la compra" in texto and "sin traza" not in texto
    libre = " ".join(cambios.comparar_decisiones(hoy["decision"], ayer)["explicacion"])
    assert "ya no aplaza la compra" in libre
    # De «Vigilar» a «Evitar» no la ha liberado nadie: ha bajado la puntuación.
    for kw in ({"sin_calendario": CALENDARIO_CAIDO}, {"resultados_en": "2026-09-15"}):
        baja = [decide({"score": s}, SANO, **kw) for s in (0.8, -0.8)]
        assert "aplaza la compra" not in " ".join(cambios.comparar_decisiones(*baja)["explicacion"])


def test_con_fecha_conocida_manda_la_fecha():
    d = decide({"score": 0.8}, SANO, resultados_en="2026-09-15", sin_calendario=CALENDARIO_CAIDO)
    assert d["action"] == "vigilar" and _regla(d)["resultado"] == "cumple"
    con_fecha = confianza.evaluar({"resultados_proximos": "2026-09-15", "calendario_sin_consultar": "x"}, AHORA)
    assert next(f for f in con_fecha["factores"] if f["id"] == "resultados_proximos")["estado"] == "debil"


def test_la_misma_empresa_escrita_de_otra_forma_en_el_calendario(session_factory):
    from app.analisis_empresa import _resultados_proximos

    sv = ServicioFalso(AHORA)
    pasado = (AHORA + timedelta(days=2)).date().isoformat()
    sv.calendario = [{"symbol": "BRK.B", "date": pasado}, {"symbol": None, "date": pasado}]
    assert _resultados_proximos(sv, "BRK-B", AHORA).fecha("BRK-B") == pasado
    assert _resultados_proximos(sv, "BTC-USD", AHORA) == Calendario()
    assert len(sv.llamadas) == 1  # por Bitcoin no se pregunta
