"""La vigilancia con la app cerrada avisa por correo: el canal, los stops, el
horario en ET y el resumen del día.

Todo con dobles y sin red: un SMTP falso (`smtplib.SMTP`/`SMTP_SSL` sustituidos),
`session_factory` y `ServicioFalso`. Lo que se fija:

- el correo **nunca lanza** y la contraseña no sale en ningún sitio;
- un stop avisa al ENTRAR en perforado, una vez, y se rearma; `sin_comprobar`
  avisa tras el umbral y respeta el enfriamiento, como las alertas atascadas;
- el aviso y la pestaña dicen el MISMO estado que `/api/portfolio`;
- el horario va en ET, también el día que cambia la hora: fuera de sesión no se
  descarga nada, y el resumen sale una vez al día y solo tras el cierre.
"""

from __future__ import annotations

import io
import json
import logging
import smtplib
import sys
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from app import avisos as av
from app import correo, notify
from app.analysis import alertas as al
from app.config import settings
from app.db.models import Alert, AvisoEnviado, Instrument, Position
from app.main import app
from tests.fakes_empresa import ServicioFalso
from tests.fixtures import extremos as ex
from tests.test_cartera_revision9 import _cliente
from tests.test_revisar_alertas import _cargar

CONTRASENA = "abcd efgh ijkl mnop"  # como la enseña Gmail: cuatro grupos de cuatro
UTC = timezone.utc

# Martes 1 dic 2026 (EST, UTC-5).
EN_SESION = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)          # 10:00 ET
ANTES_DEL_RESUMEN = datetime(2026, 12, 1, 20, 55, tzinfo=UTC)  # 15:55 ET
TRAS_EL_CIERRE = datetime(2026, 12, 1, 21, 12, tzinfo=UTC)     # 16:12 ET, aún en el margen
NOCHE = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)                # 19:00 ET del martes
SABADO = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)              # 10:00 ET


# --- Dobles -------------------------------------------------------------------------


class ServidorFalso:
    """Un servidor SMTP de mentira: apunta cada conexión, y falla si se le pide."""

    def __init__(self):
        self.conexiones: list[dict] = []
        self.enviados = []
        self.fallo: Exception | None = None
        self.fallo_en = "send"
        self.sin_starttls = False

    def smtp(self, host, port, timeout=None):
        return _Conexion(self, host, port, ssl=False)

    def smtp_ssl(self, host, port, timeout=None, context=None):
        return _Conexion(self, host, port, ssl=True)


class _Conexion:
    def __init__(self, servidor, host, port, ssl):
        self.s = servidor
        self.datos = {"host": host, "port": port, "ssl": ssl, "pasos": []}
        servidor.conexiones.append(self.datos)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.datos["pasos"].append("quit")
        return False

    def _quizas_falla(self, paso):
        if self.s.fallo is not None and self.s.fallo_en == paso:
            raise self.s.fallo

    def ehlo(self):
        self.datos["pasos"].append("ehlo")

    def starttls(self, context=None):
        if self.s.sin_starttls:
            raise smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")
        self.datos["pasos"].append("starttls")

    def login(self, usuario, contrasena):
        self._quizas_falla("login")
        self.datos["pasos"].append(("login", usuario, contrasena))

    def send_message(self, msg):
        self._quizas_falla("send")
        self.datos["pasos"].append("send")
        self.s.enviados.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    """El correo configurado como Gmail, contra el servidor falso."""
    servidor = ServidorFalso()
    for campo, valor in {"correo_para": "victor@example.com", "correo_smtp_servidor": "smtp.gmail.com",
                         "correo_smtp_usuario": "victor@example.com", "correo_smtp_puerto": "",
                         "correo_de": ""}.items():
        monkeypatch.setattr(settings, campo, valor)
    monkeypatch.setattr(settings, "correo_smtp_contrasena", SecretStr(CONTRASENA))
    monkeypatch.setattr(correo.smtplib, "SMTP", servidor.smtp)
    monkeypatch.setattr(correo.smtplib, "SMTP_SSL", servidor.smtp_ssl)
    return servidor


def _cuerpo(msg) -> str:
    return msg.get_content()


# --- El canal -----------------------------------------------------------------------


def test_sin_configurar_lo_dice_y_no_conecta(monkeypatch):
    abiertas = []
    monkeypatch.setattr(correo.smtplib, "SMTP", lambda *a, **k: abiertas.append(a))
    r = correo.enviar("Asunto", "Cuerpo")
    assert r == {"enviado": False, "via": None, "motivo": (
        "correo sin configurar: falta CORREO_PARA, CORREO_SMTP_SERVIDOR, CORREO_SMTP_USUARIO, "
        "CORREO_SMTP_CONTRASENA")}
    assert abiertas == []


def test_envia_por_starttls_en_el_587_con_el_texto_entero(smtp):
    r = correo.enviar("Stop perforado: KO", "KO cotiza a 112,00 USD.\nTu regla dice vender.")
    assert r == {"enviado": True, "via": "smtp.gmail.com:587", "motivo": None}
    (conexion,) = smtp.conexiones
    assert (conexion["host"], conexion["port"], conexion["ssl"]) == ("smtp.gmail.com", 587, False)
    # STARTTLS ANTES de entrar: la contraseña nunca viaja en claro.
    assert conexion["pasos"][:3] == ["ehlo", "starttls", "ehlo"]
    assert conexion["pasos"][3] == ("login", "victor@example.com", CONTRASENA)
    (msg,) = smtp.enviados
    assert (msg["Subject"], msg["To"], msg["From"]) == ("Stop perforado: KO", "victor@example.com",
                                                        "victor@example.com")
    assert "Tu regla dice vender." in _cuerpo(msg)


def test_en_el_465_usa_ssl_y_el_remitente_opcional(smtp, monkeypatch):
    monkeypatch.setattr(settings, "correo_smtp_puerto", "465")
    monkeypatch.setattr(settings, "correo_de", "Vigilancia <avisos@example.com>")
    assert correo.enviar("A", "B")["enviado"] is True
    assert smtp.conexiones[0]["ssl"] is True and "starttls" not in smtp.conexiones[0]["pasos"]
    assert smtp.enviados[0]["From"] == "Vigilancia <avisos@example.com>"


def test_sin_starttls_no_manda_la_contrasena_en_claro(smtp):
    smtp.sin_starttls = True
    r = correo.enviar("A", "B")
    assert r["enviado"] is False and "STARTTLS" in r["motivo"]
    assert not any(isinstance(p, tuple) for p in smtp.conexiones[0]["pasos"])  # nunca hubo login


@pytest.mark.parametrize("fallo, en, dice", [
    (smtplib.SMTPAuthenticationError(535, f"5.7.8 bad credentials {CONTRASENA}".encode()), "login",
     "contraseña de aplicación"),
    (smtplib.SMTPException(f"el servidor repite lo que le diste: {CONTRASENA}"), "send", "SMTPException"),
    (OSError(f"Network is unreachable ({CONTRASENA.replace(' ', '')})"), "login", "OSError"),
    (TimeoutError("timed out"), "send", "no respondió"),
])
def test_un_fallo_no_lanza_y_no_dice_la_contrasena(smtp, fallo, en, dice):
    smtp.fallo, smtp.fallo_en = fallo, en
    r = correo.enviar("A", "B")
    assert r["enviado"] is False and dice in r["motivo"]
    assert CONTRASENA not in r["motivo"] and CONTRASENA.replace(" ", "") not in r["motivo"]


def test_un_puerto_que_no_es_un_puerto_lo_dice_sin_tumbar_nada(smtp, monkeypatch):
    monkeypatch.setattr(settings, "correo_smtp_puerto", "abc")
    r = correo.enviar("A", "B")
    assert r["enviado"] is False and r["motivo"].startswith("correo mal configurado: CORREO_SMTP_PUERTO")
    assert smtp.conexiones == []


def test_la_contrasena_no_sale_en_la_configuracion_ni_en_el_correo(smtp, monkeypatch):
    monkeypatch.setattr(settings, "finnhub_api_key", "clave-finnhub-123")
    assert CONTRASENA not in repr(settings) and CONTRASENA not in json.dumps(correo.configuracion())
    # Un error de proveedor con su clave no viaja por correo, ni la contraseña.
    correo.enviar(f"Asunto {CONTRASENA}", f"fallo: token=clave-finnhub-123 y {CONTRASENA}")
    (msg,) = smtp.enviados
    assert "clave-finnhub-123" not in _cuerpo(msg) and CONTRASENA not in _cuerpo(msg) + msg["Subject"]
    assert correo.TACHADO in _cuerpo(msg)


def test_avisar_usa_los_dos_canales_y_dice_cual_fallo(smtp, monkeypatch):
    monkeypatch.setattr(notify, "notificar", lambda t, c: {"enviado": False, "via": None, "motivo": "sin escritorio"})
    r = notify.avisar("Título", "corto", asunto="Asunto largo", texto="Texto largo")
    assert r["enviado"] is True and r["correo"]["enviado"] is True
    assert r["motivo"] == "escritorio: sin escritorio"
    assert smtp.enviados[0]["Subject"] == "Asunto largo"


# --- El horario, en ET ----------------------------------------------------------------


@pytest.mark.parametrize("utc, en_sesion, resumen", [
    # Viernes 30 oct 2026, todavía en horario de verano (EDT, UTC-4).
    (datetime(2026, 10, 30, 13, 35, tzinfo=UTC), True, False),   # 9:35 ET
    (datetime(2026, 10, 30, 20, 12, tzinfo=UTC), True, True),    # 16:12 ET
    # Domingo 1 nov: cambia la hora. Ni sesión ni resumen, sin reventar en la hora repetida.
    (datetime(2026, 11, 1, 5, 30, tzinfo=UTC), False, False),    # 1:30 EDT
    (datetime(2026, 11, 1, 6, 30, tzinfo=UTC), False, False),    # 1:30 EST
    # Lunes 2 nov, ya en invierno (EST, UTC-5): las mismas horas UTC son otra hora en Nueva York.
    (datetime(2026, 11, 2, 13, 35, tzinfo=UTC), False, False),   # 8:35 ET: aún no abre
    (datetime(2026, 11, 2, 14, 35, tzinfo=UTC), True, False),    # 9:35 ET
    (datetime(2026, 11, 2, 20, 12, tzinfo=UTC), True, False),    # 15:12 ET: no es tras el cierre
    (datetime(2026, 11, 2, 21, 12, tzinfo=UTC), True, True),     # 16:12 ET: el margen y el resumen
    (datetime(2026, 11, 2, 21, 25, tzinfo=UTC), False, True),    # 16:25 ET
    # Lunes 9 mar 2026, recién pasado a verano.
    (datetime(2026, 3, 9, 13, 35, tzinfo=UTC), True, False),     # 9:35 EDT
    (datetime(2026, 3, 6, 13, 35, tzinfo=UTC), False, False),    # viernes 8:35 EST
    (SABADO, False, False),
])
def test_el_horario_va_en_et_a_prueba_de_cambio_de_hora(utc, en_sesion, resumen):
    h = av.horario(utc)
    assert (h["en_sesion"], h["resumen_toca"]) == (en_sesion, resumen)


def test_la_proxima_apertura_salta_el_fin_de_semana():
    assert av.proxima_apertura(SABADO) == datetime(2026, 12, 7, 9, 30, tzinfo=av.ET)
    assert "lunes 7 dic 2026, 09:30" in av.frase_fuera_de_sesion(SABADO)


# --- La pasada, con el guion de verdad ------------------------------------------------


@pytest.fixture
def pasada(session_factory, tmp_path, monkeypatch):
    """Corre `revisar()` sobre una base en memoria, un ServicioFalso y un reloj fijo."""
    modulo = _cargar()
    servicio = ServicioFalso(EN_SESION)
    escritorio: list[tuple[str, str]] = []
    reloj = {"ahora": EN_SESION}
    monkeypatch.setattr(modulo, "init_db", lambda: None)
    monkeypatch.setattr(modulo, "SessionLocal", session_factory)
    monkeypatch.setattr(modulo, "get_service", lambda: servicio)
    monkeypatch.setattr(modulo, "_ahora", lambda: reloj["ahora"])
    monkeypatch.setattr(modulo.settings, "database_path", str(tmp_path / "app.db"))
    monkeypatch.setattr(notify, "notificar",
                        lambda t, c: escritorio.append((t, c)) or {"enviado": True, "via": "x", "motivo": None})

    def correr(cuando=None, **kw):
        reloj["ahora"] = cuando or reloj["ahora"]
        servicio.ahora = reloj["ahora"]
        for q in servicio.quotes.values():
            q["as_of"] = reloj["ahora"].isoformat()
        servicio.llamadas.clear()
        return modulo.revisar(**kw)

    class P:
        pass

    p = P()
    p.modulo, p.servicio, p.escritorio, p.correr, p.factory, p.dir = (
        modulo, servicio, escritorio, correr, session_factory, tmp_path)
    return p


def _posicion(factory, symbol, coste, stop, cantidad=10.0):
    with factory() as s:
        inst = s.query(Instrument).filter_by(symbol=symbol).one_or_none() or ex._instrumento(s, symbol, "Tech")
        ex._posicion(s, inst, cantidad, coste, stop)
        s.commit()


def _alerta(factory, symbol, op, umbral):
    with factory() as s:
        inst = s.query(Instrument).filter_by(symbol=symbol).one_or_none() or ex._instrumento(s, symbol, "Tech")
        # Creada antes del día que simula el reloj, no hoy: el resumen mira desde cuándo vigila.
        s.add(Alert(instrument_id=inst.id, kind="price", condition={"op": op, "price": umbral}, active=True,
                    created_at=EN_SESION - timedelta(days=60)))
        s.commit()


def _cotiza(servicio, symbol, precio):
    servicio.empresa(symbol, precio=precio, score=None)


def _estados(factory) -> dict[str, str | None]:
    with factory() as s:
        return {f.clave: f.estado for f in s.query(AvisoEnviado).filter_by(tipo="stop")}


def _de_stops(escritorio):
    return [t for t, _ in escritorio if "stop" in t.lower() or "Stop" in t]


def test_un_stop_avisa_al_entrar_en_perforado_una_vez_y_se_rearma(pasada):
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    _cotiza(pasada.servicio, "KO", 112.0)
    pasada.correr()
    assert pasada.escritorio == [("Stop perforado: KO", pasada.escritorio[0][1])]
    assert "Tu regla dice vender." in pasada.escritorio[0][1]
    # Sigue perforado: no se repite cada quince minutos.
    for i in range(1, 4):
        pasada.correr(EN_SESION + timedelta(minutes=15 * i))
    assert len(pasada.escritorio) == 1
    # Vuelve por encima: se rearma, y la siguiente perforación avisa otra vez.
    pasada.servicio.quotes["KO"]["price"] = 120.0
    pasada.correr(EN_SESION + timedelta(hours=1, minutes=15))
    assert _estados(pasada.factory) == {"KO": "por_encima"} and len(pasada.escritorio) == 1
    pasada.servicio.quotes["KO"]["price"] = 115.0
    pasada.correr(EN_SESION + timedelta(hours=1, minutes=30))
    assert [t for t, _ in pasada.escritorio] == ["Stop perforado: KO", "Stop perforado: KO"]


def test_si_cambia_el_stop_el_aviso_se_rearma(pasada):
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    _cotiza(pasada.servicio, "KO", 112.0)
    pasada.correr()
    with pasada.factory() as s:
        s.query(Position).one().stop = 118.0  # subiste el stop: sigue perforado, pero es otro
        s.commit()
    pasada.correr(EN_SESION + timedelta(minutes=15))
    assert len(_de_stops(pasada.escritorio)) == 2 and "118,00" in pasada.escritorio[1][1]


def test_un_stop_sin_comprobar_avisa_tras_el_umbral_y_respeta_el_enfriamiento(pasada):
    _posicion(pasada.factory, "ZZZ", 100.0, 90.0)  # sin cotización: sin comprobar
    umbral = av.UMBRAL_SIN_COMPROBAR
    for i in range(umbral - 1):
        pasada.correr(EN_SESION + timedelta(minutes=15 * i))
    assert pasada.escritorio == []
    pasada.correr(EN_SESION + timedelta(minutes=15 * umbral))
    (titulo, cuerpo), = pasada.escritorio
    assert titulo == "Stop de ZZZ: no se puede comprobar" and f"{umbral} revisiones seguidas" in cuerpo
    for i in range(1, 6):  # dentro del enfriamiento: silencio
        pasada.correr(EN_SESION + timedelta(hours=1, minutes=15 * i))
    assert len(pasada.escritorio) == 1
    pasada.correr(EN_SESION + av.ENFRIAMIENTO_SIN_COMPROBAR + timedelta(minutes=15 * umbral + 5))
    assert len(pasada.escritorio) == 2


def test_al_recuperarse_el_atasco_se_rearma(pasada):
    _posicion(pasada.factory, "ZZZ", 100.0, 90.0)
    for i in range(av.UMBRAL_SIN_COMPROBAR):
        pasada.correr(EN_SESION + timedelta(minutes=15 * i))
    assert len(pasada.escritorio) == 1
    _cotiza(pasada.servicio, "ZZZ", 95.0)
    pasada.correr(EN_SESION + timedelta(hours=2))
    del pasada.servicio.quotes["ZZZ"]
    for i in range(av.UMBRAL_SIN_COMPROBAR):
        pasada.correr(EN_SESION + timedelta(hours=3, minutes=15 * i))
    assert len(pasada.escritorio) == 2  # sin esperar las 24 h: era otro atasco


def test_un_repaso_que_revienta_no_es_un_por_encima(pasada, monkeypatch):
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    monkeypatch.setattr(pasada.modulo, "repaso_con_la_lista_guardada",
                        lambda s, sv: {"abiertas": None, "posiciones": [], "error": "No se pudo repasar el stop."})
    for i in range(av.UMBRAL_SIN_COMPROBAR):
        salida = pasada.correr(EN_SESION + timedelta(minutes=15 * i))
    assert salida["stops"] == {"posiciones": 1, "perforadas": 0, "sin_comprobar": 1,
                               "error": "No se pudo repasar el stop."}
    assert pasada.escritorio[-1][0] == "Stop de KO: no se puede comprobar"


def test_un_repaso_que_lanza_no_tumba_la_pasada_ni_se_calla(pasada, smtp, monkeypatch):
    """Una excepción en el repaso: las alertas se revisan igual, la marca dice
    que los stops no se repasaron y el resumen nombra la posición sin comprobar."""
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    _alerta(pasada.factory, "MSFT", "lt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 400.0)

    def revienta(session, service):
        raise RuntimeError("la lista guardada está corrupta")

    monkeypatch.setattr(pasada.modulo, "repaso_con_la_lista_guardada", revienta)
    salida = pasada.correr(TRAS_EL_CIERRE)
    assert [n["symbol"] for n in salida["nuevas"]] == ["MSFT"]
    assert salida["stops"]["posiciones"] is None and "RuntimeError" in salida["stops"]["error"]
    assert "RuntimeError" in al.ultima_pasada(pasada.dir, TRAS_EL_CIERRE)["stops"]["error"]
    resumen = _resumenes(smtp)[0]
    assert "stops sin repasar" in resumen["Subject"]
    assert "- KO · SIN COMPROBAR." in _cuerpo(resumen)


def test_el_aviso_y_la_pestana_dicen_lo_mismo_que_api_portfolio(session_factory, pasada):
    """El mismo libro: KO perforado, AAPL por encima, ZZZ sin precio. La pasada
    no tiene regla propia: el estado de cada uno es el del repaso de la API."""
    import time_machine

    for sym, coste, stop in (("KO", 130.0, 116.0), ("AAPL", 90.0, 100.0), ("ZZZ", 100.0, 50.0)):
        _posicion(session_factory, sym, coste, stop)
    _cotiza(pasada.servicio, "KO", 112.0)
    _cotiza(pasada.servicio, "AAPL", 120.0)
    with time_machine.travel(EN_SESION, tick=False):
        c = _cliente(session_factory, pasada.servicio)
        try:
            api = c.get("/api/portfolio").json()["repaso"]
            salida = pasada.correr()
            pestana = c.get("/api/portfolio/alerts").json()["vigilancia"]
        finally:
            app.dependency_overrides.clear()
    de_la_api = {p["symbol"]: p["estado"] for p in api["posiciones"]}
    assert de_la_api == {"KO": "perforado", "AAPL": "por_encima", "ZZZ": "sin_comprobar"}
    assert _estados(session_factory) == de_la_api
    cuenta = {"posiciones": 3, "perforadas": 1, "sin_comprobar": 1, "error": None}
    assert salida["stops"] == cuenta and pestana["stops"] == cuenta
    (titulo, cuerpo), = pasada.escritorio
    ko = next(p for p in api["posiciones"] if p["symbol"] == "KO")
    assert titulo == "Stop perforado: KO" and "112,00" in cuerpo and "116,00" in cuerpo
    assert (ko["precio"], ko["stop"]) == (112.0, 116.0)


def test_fuera_de_sesion_no_se_descarga_nada(pasada):
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    _cotiza(pasada.servicio, "KO", 112.0)
    _alerta(pasada.factory, "MSFT", "lt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 400.0)
    for cuando in (SABADO, datetime(2026, 12, 1, 13, 0, tzinfo=UTC), NOCHE):  # sábado, 8:00 ET, 19:00 ET
        salida = pasada.correr(cuando)
        assert pasada.servicio.llamadas == [], cuando
        assert salida["completa"] is False and "Fuera de sesión" in salida["resumen"]
    assert pasada.escritorio == []
    with pasada.factory() as s:
        assert s.query(Alert).one().last_evaluated_at is None
    # La marca se deja igualmente, y la pestaña dice que fue fuera de sesión.
    marca = al.ultima_pasada(pasada.dir, NOCHE + timedelta(minutes=5))
    assert marca["activa"] is True and marca["completa"] is False
    assert "fuera del horario de mercado" in marca["nota"] and "Aún no ha hecho ninguna revisión completa" in marca["nota"]


def test_siempre_fuerza_la_revision_completa(pasada):
    _alerta(pasada.factory, "MSFT", "lt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 400.0)
    salida = pasada.correr(SABADO, siempre=True)
    assert salida["completa"] is True and [t for t, _ in pasada.escritorio] == ["Alerta: MSFT"]


# --- El resumen del día ---------------------------------------------------------------


def _resumenes(smtp):
    return [m for m in smtp.enviados if m["Subject"].startswith("Resumen del")]


def _dia_entero(pasada, dias=0):
    """Una pasada cada quince minutos de 9:42 a 16:12 ET, como con el portátil abierto."""
    for i in range(27):
        pasada.correr(TRAS_EL_CIERRE + timedelta(days=dias, minutes=15 * (i - 26)))


def test_el_resumen_sale_una_vez_al_dia_y_solo_tras_el_cierre(pasada, smtp):
    _posicion(pasada.factory, "AAPL", 90.0, 100.0)
    _cotiza(pasada.servicio, "AAPL", 120.0)
    _dia_entero(pasada)
    pasada.correr(TRAS_EL_CIERRE + timedelta(minutes=15))
    pasada.correr(NOCHE)
    (resumen,) = _resumenes(smtp)
    assert resumen["Subject"] == "Resumen del 1 dic 2026: tu posición por encima de su stop"
    texto = _cuerpo(resumen)
    assert "AAPL · por encima del stop." in texto
    assert "le falta caer un 16,7 % para tocar el stop" in texto and "valor 1.200,00 USD" in texto
    assert "cotización de Finnhub, 1 dic 2026, 16:12 ET" in texto
    assert "- Nada: todo se pudo comprobar." in texto
    # Y el día siguiente, el suyo.
    pasada.correr(ANTES_DEL_RESUMEN + timedelta(days=1))
    assert len(_resumenes(smtp)) == 1  # a las 15:55 aún no toca
    pasada.correr(TRAS_EL_CIERRE + timedelta(days=1))
    assert [m["Subject"][:23] for m in _resumenes(smtp)] == ["Resumen del 1 dic 2026:", "Resumen del 2 dic 2026:"]


def test_el_resumen_sigue_la_hora_de_nueva_york_el_dia_que_cambia(pasada, smtp):
    """A las 20:12 UTC son las 16:12 del viernes 30 oct (EDT) y las 15:12 del
    lunes 2 nov (EST): el primero tiene resumen y el segundo todavía no."""
    pasada.correr(datetime(2026, 10, 30, 20, 12, tzinfo=UTC))
    assert len(_resumenes(smtp)) == 1
    pasada.correr(datetime(2026, 11, 2, 20, 12, tzinfo=UTC))
    assert len(_resumenes(smtp)) == 1
    pasada.correr(datetime(2026, 11, 2, 21, 12, tzinfo=UTC))
    assert [m["Subject"] for m in _resumenes(smtp)] == [
        "Resumen del 30 oct 2026: sin posiciones ni alertas", "Resumen del 2 nov 2026: sin posiciones ni alertas"]


def test_sin_posiciones_ni_alertas_el_resumen_es_corto_y_lo_dice(pasada, smtp):
    pasada.correr(TRAS_EL_CIERRE)
    texto = _cuerpo(_resumenes(smtp)[0])
    assert "No tienes posiciones abiertas y hoy no ha saltado ninguna alerta de precio." in texto
    assert "POSICIONES" not in texto


def test_el_resumen_pendiente_fuera_de_sesion_solo_descarga_lo_suyo(pasada, smtp):
    """El Mac despierta a las 19:00 ET: el resumen sale, con el stop repasado, y
    solo se descarga lo de la posición: su cotización y si se ha desdoblado desde que
    se anotó (la alerta no se mira)."""
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    _cotiza(pasada.servicio, "KO", 112.0)
    _alerta(pasada.factory, "MSFT", "lt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 400.0)
    salida = pasada.correr(NOCHE)
    assert pasada.servicio.llamadas == [("splits", {"symbol": "KO"}), ("quote", {"symbol": "KO"})]
    assert salida["completa"] is False and salida["resumen_diario"]["enviado"] is True
    texto = _cuerpo(_resumenes(smtp)[0])
    assert "KO · STOP PERFORADO: cotiza a 112,00 USD, por debajo de tu límite de pérdida (stop) de " \
           "116,00 USD. Tu regla dice vender." in texto
    assert "un 3,4 % por debajo del stop" in texto
    # No se miró ninguna alerta hoy: el resumen lo dice en vez de callarlo.
    assert "Hoy no se ha hecho ninguna revisión completa en horario de mercado" in texto
    # Ya enviado: la pasada siguiente no descarga nada.
    pasada.correr(NOCHE + timedelta(minutes=15))
    assert pasada.servicio.llamadas == [] and len(_resumenes(smtp)) == 1


def test_el_resumen_dice_lo_que_fallo_y_lo_que_no_se_pudo_comprobar(pasada, smtp, monkeypatch):
    _posicion(pasada.factory, "ZZZ", 100.0, 90.0)
    _alerta(pasada.factory, "ROTA", "lt", 10.0)
    pasada.correr(EN_SESION)
    original = pasada.modulo.repaso_con_la_lista_guardada
    monkeypatch.setattr(pasada.modulo, "repaso_con_la_lista_guardada",
                        lambda s, sv: {"posiciones": [], "error": "No se pudo repasar el stop de tus posiciones."})
    pasada.correr(EN_SESION + timedelta(minutes=15))
    monkeypatch.setattr(pasada.modulo, "repaso_con_la_lista_guardada", original)
    pasada.correr(TRAS_EL_CIERRE)
    resumen = _resumenes(smtp)[0]
    texto = _cuerpo(resumen)
    assert "1 sin comprobar" in resumen["Subject"] and "1 fallo" in resumen["Subject"]
    assert "- ZZZ (stop): sin precio (ninguna fuente dio su cotización)." in texto
    assert "- ROTA (alerta): " in texto
    assert "1 fallo en las pasadas de hoy. El último, martes 1 dic 2026, 10:15 ET: No se pudo repasar" in texto


def test_un_resumen_que_no_sale_se_reintenta_con_tope(pasada, smtp):
    smtp.fallo, smtp.fallo_en = OSError("Network is unreachable"), "login"
    for i in range(5):
        salida = pasada.correr(TRAS_EL_CIERRE + timedelta(minutes=15 * i))
        if i < av.MAX_INTENTOS_RESUMEN:
            assert salida["resumen_diario"]["enviado"] is False
        else:
            assert "resumen_diario" not in salida
    assert len(smtp.conexiones) == av.MAX_INTENTOS_RESUMEN
    smtp.fallo = None
    pasada.correr(TRAS_EL_CIERRE + timedelta(days=1))
    assert len(_resumenes(smtp)) == 1


def test_sin_correo_no_hay_resumen_ni_descarga_fuera_de_sesion(pasada):
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    _cotiza(pasada.servicio, "KO", 112.0)
    salida = pasada.correr(NOCHE)
    assert pasada.servicio.llamadas == [] and "resumen_diario" not in salida


# --- El resumen no da por mirada una alerta que nadie miró -----------------------------

MANANA = datetime(2026, 12, 1, 14, 45, tzinfo=UTC)  # 9:45 ET


def _resumen(smtp) -> tuple[str, str]:
    (m,) = _resumenes(smtp)
    return m["Subject"], _cuerpo(m).replace("\u00a0", " ")


def test_una_alerta_sin_mirar_desde_la_manana_no_es_un_ninguna(pasada, smtp):
    """El portátil se cierra tras la pasada de las 9:45 (MSFT a 490, alerta en 500) y
    despierta a las 19:00 con MSFT a 510. El resumen no mira alertas, y decía
    «Ninguna» y «Nada: todo se pudo comprobar»."""
    _posicion(pasada.factory, "AAPL", 90.0, 100.0)
    _cotiza(pasada.servicio, "AAPL", 120.0)
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 490.0)
    pasada.correr(MANANA)
    pasada.servicio.quotes["MSFT"]["price"] = 510.0
    pasada.correr(NOCHE)
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: 1 stop sin vigilar parte del día, 1 alerta sin comprobar"
    assert ("- MSFT (alerta): la de «por encima de 500,00» no la mira la vigilancia desde el 1 dic 2026, 09:45 ET, y "
            "el precio pudo cruzarla después.") in texto
    assert "No se sabe: la vigilancia no cubrió toda la sesión (abajo)." in texto
    assert "Ninguna" not in texto and "Nada: todo se pudo comprobar" not in texto


def test_sin_posiciones_tampoco(pasada, smtp):
    """La versión corta del correo: «hoy no ha saltado ninguna (1 activa vigilada)»."""
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 490.0)
    pasada.correr(MANANA)
    pasada.correr(NOCHE)
    asunto, texto = _resumen(smtp)
    assert "1 alerta sin comprobar" in asunto and "sin posiciones ni alertas" not in asunto
    assert "No tienes posiciones abiertas." in texto and "no ha saltado ninguna" not in texto
    assert "no la mira la vigilancia desde el 1 dic 2026, 09:45 ET" in texto and "Nada: todo" not in texto


def _abrir_mi_cartera(pasada, cuando) -> dict:
    """`GET /api/portfolio/alerts` de verdad, a esa hora: también evalúa y apunta."""
    import time_machine

    with time_machine.travel(cuando, tick=False):
        try:
            return _cliente(pasada.factory, pasada.servicio).get("/api/portfolio/alerts").json()["alerts"][0]
        finally:
            app.dependency_overrides.clear()


def test_abrir_la_app_por_la_noche_no_borra_el_hueco_de_la_tarde(pasada, smtp):
    """MSFT a 490 a las 9:45, portátil cerrado, y a 495 al despertar a las 19:00 sin red.
    Un vistazo a Mi cartera a las 19:05 cambiaba el resumen de las 19:15 a «Ninguna» y
    «Nada: todo se pudo comprobar»: lo decidía la fecha que escribe ese mismo GET."""
    correos = []
    for abre in (False, True):
        with pasada.factory() as s:
            s.query(AvisoEnviado).delete()
            s.query(Alert).delete()
            s.commit()
        _alerta(pasada.factory, "MSFT", "gt", 500.0)
        _cotiza(pasada.servicio, "MSFT", 490.0)
        pasada.correr(MANANA)
        smtp.fallo, smtp.fallo_en = OSError("Network is unreachable"), "login"
        pasada.correr(NOCHE)
        smtp.fallo = None
        pasada.servicio.quotes["MSFT"]["price"] = 495.0
        if abre:
            vista = _abrir_mi_cartera(pasada, NOCHE + timedelta(minutes=5))
            assert vista["triggered"] is False and vista["last_evaluated_at"].startswith("2026-12-02T00:05")
        pasada.correr(NOCHE + timedelta(minutes=15))
        correos.append(_resumen(smtp))
        smtp.enviados.clear()
    sin_abrir, abriendo = correos
    assert sin_abrir == abriendo
    asunto, texto = abriendo
    assert "1 alerta sin comprobar" in asunto and "desde el 1 dic 2026, 09:45 ET" in texto
    assert "Ninguna" not in texto and "Nada: todo" not in texto


def test_despertar_justo_tras_el_cierre_no_prueba_lo_de_la_tarde(pasada, smtp):
    """Pasadas a las 9:45 y a las 16:12, las dos completas: se ve cómo cerró MSFT, no si
    cruzó 500 a mediodía y volvió atrás. Decía «Nada: todo se pudo comprobar»."""
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 490.0)
    pasada.correr(MANANA)
    pasada.correr(TRAS_EL_CIERRE)
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: 1 alerta sin vigilar parte del día"
    assert ("- MSFT (alerta): la de «por encima de 500,00» no la miró la vigilancia entre las 09:45 y las 16:00 ET: "
            "si el precio la cruzó y volvió atrás, no se ha visto.") in texto
    assert "2 pasadas, 2 completas" in texto
    assert "Ninguna" not in texto and "Nada: todo" not in texto


def test_un_hueco_es_no_mirarla_aunque_la_pasada_corra(pasada, smtp):
    """La vigilancia corre toda la tarde, pero de MSFT no hay cotización entre las 11:00
    y las 13:00: tampoco se sabe si cruzó, y la de KO, que sí se miró, no se nombra."""
    for symbol, umbral, precio in (("MSFT", 500.0, 490.0), ("KO", 70.0, 60.0)):
        _alerta(pasada.factory, symbol, "gt", umbral)
        _cotiza(pasada.servicio, symbol, precio)
    msft = pasada.servicio.quotes["MSFT"]
    for minutos in range(0, 391, 15):  # 9:42, 9:57… 16:12
        cuando = MANANA - timedelta(minutes=3) + timedelta(minutes=minutos)
        if 11 <= av.en_et(cuando).hour < 13:
            pasada.servicio.quotes.pop("MSFT", None)
        else:
            pasada.servicio.quotes["MSFT"] = msft
        pasada.correr(cuando)
    asunto, texto = _resumen(smtp)
    assert "1 alerta sin vigilar parte del día" in asunto
    assert "no la miró la vigilancia entre las 10:57 y las 13:12 ET" in texto
    assert "en 1 de tus 2 vigiladas" in texto and "- KO" not in texto


def test_un_dia_normal_dice_ninguna_y_que_todo_se_comprobo(pasada, smtp):
    """Una pasada cada quince minutos, y dos perdidas a mediodía (un hueco de 45 minutos,
    que no llega al umbral de los atascos): ni un falso «sin comprobar»."""
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 490.0)
    for minutos in range(0, 391, 15):
        if minutos not in (150, 165):
            pasada.correr(MANANA - timedelta(minutes=3) + timedelta(minutes=minutos, seconds=minutos // 15))
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: sin posiciones; tu alerta no ha saltado"
    assert "Ninguna (tienes 1 vigilada)." in texto and "- Nada: todo se pudo comprobar." in texto


@pytest.mark.parametrize("creada, pasadas, dice", [
    # Creada después del cierre: hoy no tenía que mirarse.
    ("17:00", [], None),
    # Creada (o rearmada) a mediodía: lo de antes no cuenta, y desde ahí se miró.
    ("12:00", ["12:10", "12:40", "13:10", "13:40", "14:10", "14:40", "15:10", "15:40", "16:10"], None),
    # Creada a mediodía y sin nadie mirando hasta las 14:00: el hueco empieza al crearla.
    ("12:00", ["14:00", "14:30", "15:00", "15:30", "16:00"], "entre las 12:00 y las 14:00 ET"),
    # Lo apuntado con el mismo número es de antes de rearmarla (o de otra, ya borrada).
    ("15:58", ["15:15", "15:45"], "no la ha mirado hoy la vigilancia ninguna vez"),
    # Dos ratos: se dicen los dos.
    ("08:00", ["09:40", "11:00", "11:30", "12:00", "14:00", "14:45", "15:30", "16:10"],
     "entre las 09:40 y las 11:00 ni entre las 12:00 y las 14:00 ET"),
    # Un --siempre antes de abrir no cubre la apertura.
    ("07:00", ["08:00", "11:00", "11:45", "12:30", "13:15", "14:00", "14:45", "15:30", "16:10"],
     "entre las 09:30 y las 11:00 ET"),
    # Hasta las 15:50 no es hasta el cierre.
    ("15:00", ["15:20", "15:50"], "desde el 1 dic 2026, 15:50"),
])
def test_que_rato_de_la_sesion_se_vigilo(creada, pasadas, dice):
    dia = av.dia_et(MANANA)
    a_las = lambda h: datetime.combine(dia, datetime.strptime(h, "%H:%M").time(), tzinfo=av.ET).astimezone(UTC)  # noqa: E731
    apuntes = None
    for h in pasadas:
        apuntes = av.mirada(apuntes, None, a_las(h))
    alerta = Alert(id=7, condition={"op": "lt", "price": 10.0}, active=True, created_at=a_las(creada))
    d = av.alertas_del_dia([(alerta, "KO")], dia, {"alertas": {"7": apuntes} if apuntes else {}})
    assert d["vigiladas"] == 1
    if dice is None:
        assert d["sin_comprobar"] == []
    else:
        assert dice in d["sin_comprobar"][0]["motivo"]


# --- Los stops, igual: por encima ahora no es por encima todo el día ---------------------


@pytest.mark.parametrize("despierta", [TRAS_EL_CIERRE, NOCHE])
def test_un_stop_por_encima_al_cierre_no_calla_las_horas_sin_mirar(pasada, smtp, despierta):
    """El portátil se cierra a las 9:45 y despierta a las 16:12 o a las 19:00. AAPL y KO
    están por encima, pero a mediodía pudieron tocar su stop y recuperarse: decía «tus 3
    posiciones por encima de su stop» y «Nada: todo se pudo comprobar»."""
    for symbol, stop, precio in (("AAPL", 100.0, 120.0), ("KO", 50.0, 60.0), ("MSFT", 400.0, 390.0)):
        _posicion(pasada.factory, symbol, precio, stop)
        _cotiza(pasada.servicio, symbol, precio)
    pasada.correr(MANANA)
    pasada.correr(despierta)
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: 1 stop perforado, 2 stops sin vigilar parte del día"
    # Una línea para los dos. MSFT, perforado, ya dice algo peor.
    assert ("- AAPL, KO (stops): no los miró la vigilancia entre las 09:45 y las 16:00 ET: si el precio tocó alguno y "
            "volvió a subir, no se ha visto.") in texto
    assert "- AAPL · por encima del stop ahora; sin vigilar parte del día (abajo)." in texto
    assert "MSFT (stop" not in texto and "Nada: todo se pudo comprobar" not in texto


def test_un_stop_sin_cotizacion_a_ratos_se_dice_una_vez(pasada, smtp):
    """La vigilancia corre todo el día, pero de KO no hay cotización de 11:00 a 13:00. No
    basta «en algún momento no se pudo (ahora sí)», ni hace falta decirlo dos veces."""
    for symbol, stop, precio in (("AAPL", 100.0, 120.0), ("KO", 50.0, 60.0)):
        _posicion(pasada.factory, symbol, precio, stop)
        _cotiza(pasada.servicio, symbol, precio)
    ko = pasada.servicio.quotes["KO"]
    for i in range(27):
        cuando = TRAS_EL_CIERRE + timedelta(minutes=15 * (i - 26))
        if 11 <= av.en_et(cuando).hour < 13:
            pasada.servicio.quotes.pop("KO", None)
        else:
            pasada.servicio.quotes["KO"] = ko
        pasada.correr(cuando)
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: 1 stop sin vigilar parte del día"
    assert ("- KO (stop): no lo miró la vigilancia entre las 10:57 y las 13:12 ET: si el precio tocó el stop y volvió a "
            "subir, no se ha visto.") in texto
    assert "- AAPL · por encima del stop." in texto and "(ahora sí)" not in texto


def test_un_repaso_que_falla_tampoco_es_haberlo_mirado(pasada, smtp, monkeypatch):
    _posicion(pasada.factory, "KO", 60.0, 50.0)
    _cotiza(pasada.servicio, "KO", 60.0)
    original = pasada.modulo.repaso_con_la_lista_guardada
    for i in range(27):
        cuando = TRAS_EL_CIERRE + timedelta(minutes=15 * (i - 26))
        roto = 11 <= av.en_et(cuando).hour < 13
        monkeypatch.setattr(pasada.modulo, "repaso_con_la_lista_guardada",
                            (lambda s, sv: {"posiciones": [], "error": "No se pudo repasar."}) if roto else original)
        pasada.correr(cuando)
    assert "- KO (stop): no lo miró la vigilancia entre las 10:57 y las 13:12 ET" in _resumen(smtp)[1]


@pytest.mark.parametrize("anotada, pasadas, dice", [
    # Anotada tras el cierre, o a mediodía y mirada desde entonces: no falta nada.
    ("17:00", [], None),
    ("12:00", ["12:10", "12:55", "13:40", "14:25", "15:10", "15:55", "16:12"], None),
    # Anotada a mediodía y sin mirar hasta las 14:00: cuenta desde que se anotó.
    ("12:00", ["14:00", "14:45", "15:30", "16:12"], "entre las 12:00 y las 14:00 ET"),
    # Vendida por la mañana y vuelta a comprar a las 13:00: lo de antes era de la otra.
    ("13:00", ["09:45", "10:15"], "entre las 13:00 y las 16:00 ET"),
    # Sin poder guardar el apunte de la última pasada no consta que se mirara: ni nunca, ni
    # desde la última que sí se guardó.
    (None, [], "entre las 09:30 y las 16:00 ET"),
    (None, ["09:45"], "entre las 09:45 y las 16:00 ET"),
])
def test_desde_cuando_hay_un_stop_que_mirar(anotada, pasadas, dice):
    dia = av.dia_et(MANANA)
    a_las = lambda h: datetime.combine(dia, datetime.strptime(h, "%H:%M").time(), tzinfo=av.ET).astimezone(UTC)  # noqa: E731
    apuntes = None
    for h in pasadas:
        apuntes = av.mirada(apuntes, None, a_las(h))
    # Sin zona, como la devuelve SQLite.
    desde = {"KO": a_las(anotada).replace(tzinfo=None)} if anotada else {}
    r = av.stops_a_ratos([{"symbol": "KO", "estado": "por_encima"}], desde, dia, {"stops": {"KO": apuntes}} if apuntes else {})
    assert (r == []) if dice is None else (r[0]["symbols"] == ["KO"] and dice in r[0]["motivo"])


def test_una_compra_antigua_anotada_hoy_cuenta_desde_que_se_anoto(pasada, smtp):
    """Comprada en septiembre y anotada a las 15:50 ET: antes no había stop que mirar."""
    _posicion(pasada.factory, "KO", 60.0, 50.0)
    _cotiza(pasada.servicio, "KO", 60.0)
    with pasada.factory() as s:
        lote = s.query(Position).one()
        lote.opened_at = datetime(2026, 9, 1, 15, 0, tzinfo=UTC)
        lote.registrado_en = ANTES_DEL_RESUMEN - timedelta(minutes=5)
        s.commit()
    pasada.correr(TRAS_EL_CIERRE)
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: tu posición por encima de su stop"
    assert "- Nada: todo se pudo comprobar." in texto


def test_el_dia_que_se_actualiza_no_dice_que_nadie_miro_la_manana(pasada, smtp):
    """Hasta las 13:12 corrió la versión de antes, que miraba los stops pero no lo apuntaba."""
    _posicion(pasada.factory, "KO", 60.0, 50.0)
    _cotiza(pasada.servicio, "KO", 60.0)
    for i in range(27):
        pasada.correr(TRAS_EL_CIERRE + timedelta(minutes=15 * (i - 26)))
        if i == 14:
            with pasada.factory() as s:
                dia = s.query(AvisoEnviado).filter_by(tipo="dia").one()
                dia.detalle = {k: v for k, v in dia.detalle.items() if k != "stops"}
                s.commit()
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: tu posición por encima de su stop"
    assert "- Nada: todo se pudo comprobar." in texto


def test_antes_de_poner_el_stop_no_habia_nada_que_mirar(pasada, smtp):
    """Acciones de una escisión, con coste 0: la app no puede calcularles stop y se lo pones
    tú a las 14:00. La vigilancia corrió toda la mañana."""
    _posicion(pasada.factory, "KO", 0.0, None)
    _cotiza(pasada.servicio, "KO", 60.0)
    for i in range(27):
        if i == 18:
            with pasada.factory() as s:
                s.query(Position).one().stop = 50.0
                s.commit()
        pasada.correr(TRAS_EL_CIERRE + timedelta(minutes=15 * (i - 26)))
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: tu posición por encima de su stop"
    assert "sin vigilar" not in texto and "no se pudo comprobar: KO (stop) (ahora sí)" in texto


# --- Una alerta que salta con la app abierta -------------------------------------------


def _pendientes(factory) -> list:
    with factory() as s:
        return [a.aviso_pendiente for a in s.query(Alert).order_by(Alert.id)]


def _de_alertas(smtp) -> list[tuple[str, str]]:
    return [(m["Subject"], _cuerpo(m).replace("\u00a0", " ")) for m in smtp.enviados
            if "alerta" in m["Subject"].lower() and not m["Subject"].startswith("Resumen")]


def test_si_salta_con_la_app_abierta_el_correo_llega_igual_una_vez(pasada, smtp):
    """Inicio abierto en una pestaña que nadie mira: MSFT cruza 500 a las 10:20 y la
    pantalla gasta la alerta. La pasada de las 10:30 la encontraba ya saltada y no había
    correo (decisión de Victor, 25 dic). Dice el precio de entonces, no el de ahora."""
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 505.0)
    pasada.servicio.quotes["MSFT"]["as_of"] = (EN_SESION + timedelta(minutes=20)).isoformat()
    assert _abrir_mi_cartera(pasada, EN_SESION + timedelta(minutes=20))["triggered"] is True
    assert smtp.enviados == []  # abrir la app no manda correos: los manda la vigilancia
    pasada.servicio.quotes["MSFT"]["price"] = 480.0
    salida = pasada.correr(EN_SESION + timedelta(minutes=30))
    ((asunto, texto),) = _de_alertas(smtp)
    assert asunto == "Alerta de precio: MSFT"
    assert ("- MSFT a 505,00, por encima de 500,00 (saltó el 1 dic 2026, 10:20 ET, con la app abierta).\n"
            "  Cotización de Finnhub, 1 dic 2026, 10:20 ET.") in texto
    assert salida["avisadas_de_la_app"] == ["MSFT"] and pasada.escritorio[0][0] == "Alerta: MSFT"
    assert salida["nuevas"] == []  # no ha saltado en esta pasada
    pasada.correr(EN_SESION + timedelta(minutes=45))
    assert len(_de_alertas(smtp)) == 1 and _pendientes(pasada.factory) == [None]


def test_el_de_la_app_sale_tambien_fuera_de_sesion_y_sin_descargar(pasada, smtp):
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 505.0)
    _abrir_mi_cartera(pasada, SABADO)
    salida = pasada.correr(SABADO + timedelta(minutes=10))
    assert salida["completa"] is False and pasada.servicio.llamadas == []
    assert [a for a, _ in _de_alertas(smtp)] == ["Alerta de precio: MSFT"]


def test_las_de_la_app_y_las_de_la_pasada_van_en_un_correo(pasada, smtp):
    for symbol, precio in (("MSFT", 505.0), ("KO", 60.0)):
        _alerta(pasada.factory, symbol, "gt", 500.0 if symbol == "MSFT" else 70.0)
        _cotiza(pasada.servicio, symbol, precio)
    _abrir_mi_cartera(pasada, EN_SESION)
    pasada.servicio.quotes["KO"]["price"] = 75.0
    pasada.correr(EN_SESION + timedelta(minutes=10))
    ((asunto, texto),) = _de_alertas(smtp)
    assert asunto == "2 alertas de precio han saltado: KO, MSFT"
    assert texto.count("con la app abierta") == 1 and "- KO a 75,00, por encima de 70,00.\n" in texto


def test_sin_aviso_no_da_por_mandado_el_pendiente(pasada, smtp):
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 505.0)
    _abrir_mi_cartera(pasada, EN_SESION)
    pasada.correr(EN_SESION + timedelta(minutes=10), avisar=False)
    assert _de_alertas(smtp) == [] and _pendientes(pasada.factory)[0] is not None
    pasada.correr(EN_SESION + timedelta(minutes=25))
    assert len(_de_alertas(smtp)) == 1


def test_un_correo_que_falla_no_se_repite_y_el_resumen_lo_cuenta(pasada, smtp):
    """Marcar antes de avisar vale también para estas: ni uno cada quince minutos, ni
    callado."""
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 505.0)
    _abrir_mi_cartera(pasada, EN_SESION)
    smtp.fallo, smtp.fallo_en = OSError("Network is unreachable"), "login"
    pasada.correr(EN_SESION + timedelta(minutes=10))
    smtp.fallo = None
    pasada.correr(TRAS_EL_CIERRE)
    assert _de_alertas(smtp) == []
    assert "1 aviso no se pudo enviar por correo. El último («Alerta de precio: MSFT»" in _resumen(smtp)[1]


@pytest.mark.parametrize("primero", ["la_pasada", "la_app"])
def test_la_app_y_la_vigilancia_a_la_vez_no_mandan_dos(pasada, smtp, primero):
    """Al despertar el Mac llegan juntas: las dos leen la alerta en guardia, y la segunda
    en acabar la da también por suya."""
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 505.0)
    pedir, entrado = pasada.servicio.get, []

    def con_la_otra_en_medio(tipo, **kw):
        q = pedir(tipo, **kw)
        if tipo == "quote" and not entrado:
            entrado.append(1)  # la otra empieza y acaba mientras esta espera su cotización
            if primero == "la_pasada":
                pasada.correr(EN_SESION)
            else:
                _abrir_mi_cartera(pasada, EN_SESION)
        return q

    pasada.servicio.get = con_la_otra_en_medio
    if primero == "la_pasada":
        _abrir_mi_cartera(pasada, EN_SESION)
    else:
        pasada.correr(EN_SESION)
    pasada.servicio.get = pedir
    pasada.correr(EN_SESION + timedelta(minutes=15))
    ((asunto, texto),) = _de_alertas(smtp)
    assert entrado and asunto == "Alerta de precio: MSFT" and texto.count("- MSFT a") == 1
    assert _pendientes(pasada.factory) == [None]


def test_volver_a_vigilarla_quita_el_correo_que_faltaba(pasada, smtp):
    """La has visto saltar y la has vuelto a pedir: un correo del salto de antes sobra."""
    from app import vigilancia

    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 505.0)
    _abrir_mi_cartera(pasada, EN_SESION)
    with pasada.factory() as s:
        vigilancia.rearmar(s.query(Alert).one(), {"op": "gt", "price": 500.0}, EN_SESION)
        s.commit()
    pasada.servicio.quotes["MSFT"]["price"] = 490.0
    pasada.correr(EN_SESION + timedelta(minutes=10))
    assert _de_alertas(smtp) == [] and _pendientes(pasada.factory) == [None]


def test_si_no_se_pueden_leer_los_pendientes_se_dice_y_lo_demas_sigue(pasada, smtp, monkeypatch):
    _alerta(pasada.factory, "KO", "gt", 70.0)
    _cotiza(pasada.servicio, "KO", 75.0)

    def rota(*_):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(pasada.modulo.vigilancia, "recoger_avisos_pendientes", rota)
    salida = pasada.correr(EN_SESION)
    assert [a for a, _ in _de_alertas(smtp)] == ["Alerta de precio: KO"]
    assert "no se pudo mirar qué alertas saltaron con la app abierta" in salida["fallos"][0]


def test_la_0015_no_toca_las_alertas_que_hay(tmp_path):
    """La de KO saltó en octubre: ni cambia, ni manda ahora su correo."""
    from sqlalchemy import create_engine, text

    from tests.test_opciones_vencimientos import _alembic

    engine = create_engine(f"sqlite:///{tmp_path / 'x.db'}")
    _alembic(engine, "upgrade", "0014")
    with engine.begin() as c:
        c.execute(text("INSERT INTO instruments (id, symbol, name, type) VALUES (1, 'KO', 'KO', 'stock')"))
        c.execute(text("INSERT INTO alerts (id, instrument_id, kind, condition, active, created_at, triggered_at) VALUES "
                       "(1, 1, 'price', '{\"op\": \"lt\"}', 1, '2026-09-01 10:00:00', '2026-10-06 15:00:00')"))
        antes = dict(c.execute(text("SELECT * FROM alerts")).mappings().one())
    _alembic(engine, "upgrade", "0015")
    with engine.connect() as c:
        assert dict(c.execute(text("SELECT * FROM alerts")).mappings().one()) == {**antes, "aviso_pendiente": None}
    _alembic(engine, "downgrade", "0014")
    with engine.connect() as c:
        assert dict(c.execute(text("SELECT * FROM alerts")).mappings().one()) == antes
    engine.dispose()


def test_una_alerta_gastada_no_se_cuenta_como_vigilada(pasada, smtp):
    """Saltó en octubre y no va a avisar más: el resumen decía «1 activa vigilada»."""
    _alerta(pasada.factory, "KO", "lt", 110.0)
    _cotiza(pasada.servicio, "KO", 120.0)
    with pasada.factory() as s:
        s.query(Alert).one().triggered_at = datetime(2026, 10, 6, 15, 0, tzinfo=UTC)
        s.commit()
    salida = pasada.correr(TRAS_EL_CIERRE)
    assert salida["ya_saltadas"] == 1 and al.ultima_pasada(pasada.dir, TRAS_EL_CIERRE)["ya_saltadas"] == 1
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: sin posiciones ni alertas vigiladas"
    assert "Ninguna (no tienes ninguna vigilada). 1 saltó otro día y no vuelve a avisar" in texto


def test_una_gastada_sin_precio_no_avisa_de_que_no_se_sabe(pasada, smtp):
    """KO saltó en octubre y ahora no hay su cotización: llegaba «No es que no salte: es
    que no se sabe» de una alerta que ya no puede saltar, y el mismo día el resumen decía
    «Nada: todo se pudo comprobar». Los dos correos y la tarjeta, con la misma regla."""
    _alerta(pasada.factory, "KO", "lt", 110.0)
    with pasada.factory() as s:
        s.query(Alert).one().triggered_at = datetime(2026, 10, 6, 15, 0, tzinfo=UTC)
        s.commit()
    for i in (2, 1, 0):
        salida = pasada.correr(TRAS_EL_CIERRE - timedelta(minutes=15 * i))
    assert pasada.escritorio == [] and salida["atascadas"] == []
    v = al.ultima_pasada(pasada.dir, TRAS_EL_CIERRE)
    assert (v["revisadas"], v["ya_saltadas"], v["no_evaluables"]) == (1, 1, 0)
    asunto, texto = _resumen(smtp)
    assert len(smtp.enviados) == 1 and "sin comprobar" not in asunto
    assert "1 saltó otro día" in texto and "Nada: todo se pudo comprobar" in texto


def test_un_precio_viejo_se_explica_en_el_resumen(pasada, smtp):
    """Las fuentes caídas y un precio rescatado de la caché: el motivo era solo su
    antigüedad, «- MSFT (alerta): de hace 11 min.»."""
    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 490.0)
    pasada.servicio.quotes["MSFT"].update(estado="viejo", antiguedad_segundos=660)
    pasada.correr(TRAS_EL_CIERRE)
    asunto, texto = _resumen(smtp)
    assert "1 alerta sin comprobar" in asunto
    assert "- MSFT (alerta): solo hay un precio viejo, de hace 11 min: las fuentes fallaron." in texto


def test_una_alerta_rota_cuenta_en_el_asunto(pasada, smtp):
    """Solo se contaban los stops: con la alerta sin precio, el asunto era tranquilo."""
    _alerta(pasada.factory, "ROTA", "lt", 10.0)
    pasada.correr(TRAS_EL_CIERRE)
    asunto, texto = _resumen(smtp)
    assert asunto == "Resumen del 1 dic 2026: 1 alerta sin comprobar" and "- ROTA (alerta): " in texto


# --- Una revisión de alertas que falla entera ------------------------------------------


def test_si_no_se_pudo_revisar_ninguna_alerta_la_marca_no_dice_cero(pasada, smtp, monkeypatch):
    """La base bloqueada por otro programa: la marca quedaba con 0 revisadas y 0 sin
    comprobar, completa, y Mi cartera la pintaba en verde. Y con el SQL en el correo."""
    from sqlalchemy.exc import OperationalError

    _alerta(pasada.factory, "MSFT", "gt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 490.0)
    pasada.correr(MANANA)

    def bloqueada(*_):
        raise OperationalError("UPDATE alerts SET last_result=? WHERE id = ?", ("x", 1),
                               Exception("database is locked"))

    monkeypatch.setattr(pasada.modulo, "_revisar_alertas", bloqueada)
    salida = pasada.correr(TRAS_EL_CIERRE)
    assert salida["resumen"].startswith("No se pudieron revisar las alertas (OperationalError")
    v = al.ultima_pasada(pasada.dir, TRAS_EL_CIERRE + timedelta(minutes=5))
    assert (v["revisadas"], v["nuevas"], v["no_evaluables"]) == (None, None, None)
    assert v["error_alertas"] == "OperationalError: (builtins.Exception) database is locked"
    assert "hace 5 minutos, no pudo mirar las alertas de precio" in v["nota"]
    # La última completa sigue siendo la de la mañana, no la que falló.
    assert v["ultima_completa"] == MANANA.isoformat() and "1 dic 2026, 09:45" in v["nota"]
    asunto, texto = _resumen(smtp)
    assert "1 fallo" in asunto and "no se pudieron revisar las alertas (OperationalError" in texto
    assert "2 pasadas, 1 completa" in texto and "no la mira la vigilancia desde el 1 dic 2026, 09:45 ET" in texto
    for donde in (texto, v["nota"], salida["resumen"]):
        assert "UPDATE alerts" not in donde and "[SQL" not in donde
    # Fuera de sesión se sigue diciendo, hasta la próxima revisión que salga bien.
    pasada.correr(NOCHE)
    v = al.ultima_pasada(pasada.dir, NOCHE)
    assert v["error_alertas"] and "no pudo mirar las alertas" in v["nota"]
    monkeypatch.undo()


# --- Por correo, y sin la contraseña en ningún sitio --------------------------------------


def test_los_avisos_salen_por_correo_y_la_contrasena_no_sale_en_ningun_sitio(pasada, smtp, monkeypatch, capsys):
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    _cotiza(pasada.servicio, "KO", 112.0)
    _alerta(pasada.factory, "MSFT", "lt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 400.0)
    smtp.fallo, smtp.fallo_en = smtplib.SMTPException(f"550 rechazado; me diste {CONTRASENA}"), "send"
    registros = io.StringIO()
    manejador = logging.StreamHandler(registros)
    logging.getLogger("app").addHandler(manejador)
    monkeypatch.setattr(sys, "argv", ["revisar_alertas.py", "--json"])
    try:
        assert pasada.modulo.main() == 0  # el reloj y los dobles, los del fixture
    finally:
        logging.getLogger("app").removeHandler(manejador)
    salida = capsys.readouterr().out
    marca = al.ruta_de_estado(pasada.dir).read_text(encoding="utf-8")
    for donde in (salida, marca, registros.getvalue()):
        assert CONTRASENA not in donde and CONTRASENA.replace(" ", "") not in donde
    # Se intentaron los dos correos (alerta y stop), y la marca dice que no salieron.
    assert len(smtp.conexiones) == 2
    estado = al.ultima_pasada(pasada.dir, EN_SESION)["correo"]
    assert estado["configurado"] is True and estado["ok"] is False
    assert estado["nota"].startswith("El último correo, un aviso de stop, NO se pudo enviar (1 dic 2026, 10:00 ET)")


def test_los_correos_de_alerta_y_de_stop_llevan_fuente_y_hora_en_et(pasada, smtp):
    _posicion(pasada.factory, "KO", 130.0, 116.0)
    _cotiza(pasada.servicio, "KO", 112.0)
    _alerta(pasada.factory, "MSFT", "lt", 500.0)
    _cotiza(pasada.servicio, "MSFT", 400.0)
    pasada.correr()
    alerta, stop = smtp.enviados
    assert alerta["Subject"] == "Alerta de precio: MSFT"
    assert "MSFT a 400,00, por debajo de 500,00." in _cuerpo(alerta)
    assert "Cotización de Finnhub, 1 dic 2026, 10:00 ET." in _cuerpo(alerta)
    assert stop["Subject"] == "Stop perforado: KO — tu regla dice vender"
    assert "Precio: 112,00 USD (cotización de Finnhub, 1 dic 2026, 10:00 ET)." in _cuerpo(stop)
    assert "Stop: 116,00 USD, fijado al abrir." in _cuerpo(stop)
    estado = al.ultima_pasada(pasada.dir, EN_SESION)["correo"]
    assert estado["ok"] is True and estado["nota"] == (
        "Correo configurado. El último, un aviso de stop, salió el 1 dic 2026, 10:00 ET.")


def test_la_pestana_dice_si_el_correo_esta_configurado(pasada):
    pasada.correr()
    estado = al.ultima_pasada(pasada.dir, EN_SESION)["correo"]
    assert estado["configurado"] is False and estado["ok"] is False
    assert estado["falta"] == ["CORREO_PARA", "CORREO_SMTP_SERVIDOR", "CORREO_SMTP_USUARIO", "CORREO_SMTP_CONTRASENA"]
    assert "solo llegan al escritorio" in estado["nota"]


def test_probar_manda_los_dos_y_dice_si_salieron(pasada, smtp, monkeypatch, capsys):
    pasada.correr()
    monkeypatch.setattr(sys, "argv", ["revisar_alertas.py", "--probar"])
    assert pasada.modulo.main() == 0
    out = capsys.readouterr().out
    assert "Escritorio: notificación enviada." in out and "Correo: enviado a victor@example.com" in out
    assert smtp.enviados[0]["Subject"] == "Prueba de la vigilancia de Análisis Bursátil"
    assert al.ultima_pasada(pasada.dir, EN_SESION)["correo"]["nota"].startswith(
        "Correo configurado. El último, el de prueba, salió")
    smtp.fallo = OSError("sin red")
    assert pasada.modulo.main() == 1
    assert "Correo: NO enviado: OSError: sin red." in capsys.readouterr().out
