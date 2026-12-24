"""El notificador de escritorio, y sobre todo sus formas de fallar.

No se puede comprobar aquí que aparezca un globo en la pantalla — en un
contenedor sin sesión gráfica no hay pantalla. Lo que sí se puede comprobar, y
es lo que de verdad importa, es lo otro: que cuando NO se pueda avisar el
resultado lo diga en vez de romperse, y que no diga «enviado» sin haberlo
enviado. Un aviso que se cree entregado y no lo está es peor que uno que ni se
intentó, porque el segundo se ve en el log.
"""

from __future__ import annotations

import os
import subprocess

from app import notify


def test_sin_titulo_no_se_notifica_nada():
    r = notify.notificar("", "cuerpo")
    assert not r["enviado"]


def test_sistema_desconocido_lo_dice(monkeypatch):
    monkeypatch.setattr(notify.platform, "system", lambda: "Plan9")
    r = notify.notificar("Alerta", "AAPL a 140")
    assert not r["enviado"]
    assert "Plan9" in r["motivo"]


def test_linux_sin_notify_send_lo_dice(monkeypatch):
    monkeypatch.setattr(notify.platform, "system", lambda: "Linux")
    monkeypatch.setattr(notify.shutil, "which", lambda _: None)
    r = notify.notificar("Alerta", "AAPL a 140")
    assert not r["enviado"]
    assert "notify-send" in r["motivo"]


def _entorno_de_cron(monkeypatch, sesiones):
    """Lo que tiene cron: ni pantalla ni bus en el entorno. Las sesiones abiertas,
    en un directorio de la prueba y no en el /run/user de esta máquina."""
    for variable in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(notify, "SESIONES", sesiones)


def test_linux_sin_sesion_grafica_lo_dice(monkeypatch, tmp_path):
    monkeypatch.setattr(notify.platform, "system", lambda: "Linux")
    monkeypatch.setattr(notify.shutil, "which", lambda _: "/usr/bin/notify-send")
    _entorno_de_cron(monkeypatch, tmp_path)
    r = notify.notificar("Alerta", "AAPL a 140")
    assert not r["enviado"]
    # Este es el caso de este contenedor, y el de un servidor: hay que decirlo,
    # no dejar que notify-send falle con un error críptico.
    assert "gráfica" in r["motivo"]


def test_linux_con_sesion_grafica_llama_a_notify_send(monkeypatch):
    llamadas = []
    monkeypatch.setattr(notify.platform, "system", lambda: "Linux")
    monkeypatch.setattr(notify.shutil, "which", lambda _: "/usr/bin/notify-send")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(
        notify.subprocess,
        "run",
        lambda cmd, **kw: llamadas.append(cmd)
        or subprocess.CompletedProcess(cmd, 0, b"", b""),
    )
    r = notify.notificar("Alerta: AAPL", "AAPL a 140,00, por debajo de 150,00")
    assert r["enviado"] and r["via"] == "notify-send"
    assert llamadas[0][0] == "notify-send"
    assert "AAPL a 140,00, por debajo de 150,00" in llamadas[0]


def test_desde_cron_llega_al_escritorio_por_el_bus_de_tu_sesion(monkeypatch, tmp_path):
    """La vigilancia programada corre sin DISPLAY: con la guardia de antes, cada stop
    perforado acababa solo en el log, y «vigilancia probar» (desde tu terminal) decía
    que la notificación salía."""
    llamadas = []
    monkeypatch.setattr(notify.platform, "system", lambda: "Linux")
    monkeypatch.setattr(notify.shutil, "which", lambda _: "/usr/bin/notify-send")
    monkeypatch.setattr(notify.subprocess, "run",
                        lambda cmd, **kw: llamadas.append(kw["env"]) or subprocess.CompletedProcess(cmd, 0, b"", b""))
    _entorno_de_cron(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    bus = tmp_path / str(os.getuid()) / "bus"
    bus.parent.mkdir()
    bus.touch()
    assert notify.notificar("Stop perforado: KO", "KO cotiza a 112,00")["enviado"]
    # notify-send necesita la dirección (cron no la pone) y el resto de tu entorno.
    assert llamadas[0]["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={bus}" and llamadas[0]["PATH"] == "/usr/bin:/bin"
    # Si el entorno ya la trae, esa.
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/otro/bus")
    assert notify.notificar("Alerta", "AAPL a 140")["enviado"]
    assert llamadas[1]["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/otro/bus"


def test_un_codigo_de_salida_malo_no_se_cuenta_como_enviado(monkeypatch):
    monkeypatch.setattr(notify.platform, "system", lambda: "Linux")
    monkeypatch.setattr(notify.shutil, "which", lambda _: "/usr/bin/notify-send")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(
        notify.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, b"", b"no such bus"),
    )
    r = notify.notificar("Alerta", "AAPL a 140")
    assert not r["enviado"]
    assert "no such bus" in r["motivo"]


def test_un_cuelgue_no_tumba_la_pasada(monkeypatch):
    """Lo más importante del módulo: nunca lanza."""
    monkeypatch.setattr(notify.platform, "system", lambda: "Linux")
    monkeypatch.setattr(notify.shutil, "which", lambda _: "/usr/bin/notify-send")
    monkeypatch.setenv("DISPLAY", ":0")

    def cuelga(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, notify.TIMEOUT)

    monkeypatch.setattr(notify.subprocess, "run", cuelga)
    r = notify.notificar("Alerta", "AAPL a 140")
    assert not r["enviado"] and r["motivo"]


def test_un_error_del_sistema_operativo_tampoco(monkeypatch):
    monkeypatch.setattr(notify.platform, "system", lambda: "Linux")
    monkeypatch.setattr(notify.shutil, "which", lambda _: "/usr/bin/notify-send")
    monkeypatch.setenv("DISPLAY", ":0")

    def revienta(cmd, **kw):
        raise OSError("Permission denied")

    monkeypatch.setattr(notify.subprocess, "run", revienta)
    r = notify.notificar("Alerta", "AAPL a 140")
    assert not r["enviado"]
    assert "Permission denied" in r["motivo"]


def test_las_comillas_del_texto_no_rompen_el_applescript(monkeypatch):
    """En macOS el aviso se compone dentro de una cadena de AppleScript."""
    guiones = []
    monkeypatch.setattr(notify.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(notify.shutil, "which", lambda _: "/usr/bin/osascript")
    monkeypatch.setattr(
        notify.subprocess,
        "run",
        lambda cmd, **kw: guiones.append(cmd[-1])
        or subprocess.CompletedProcess(cmd, 0, b"", b""),
    )
    r = notify.notificar('Alerta: "BRK.B"', 'a 340 "aprox"')
    assert r["enviado"]
    # Las comillas del texto van escapadas; las que delimitan, no.
    assert '\\"BRK.B\\"' in guiones[0]
    assert guiones[0].count('"') - guiones[0].count('\\"') == 4


def test_hay_un_timeout(monkeypatch):
    """Sin timeout, un notificador colgado deja el cron colgado con él."""
    vistos = {}
    monkeypatch.setattr(notify.platform, "system", lambda: "Linux")
    monkeypatch.setattr(notify.shutil, "which", lambda _: "/usr/bin/notify-send")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(
        notify.subprocess,
        "run",
        lambda cmd, **kw: vistos.update(kw)
        or subprocess.CompletedProcess(cmd, 0, b"", b""),
    )
    notify.notificar("Alerta", "AAPL a 140")
    assert vistos["timeout"] == notify.TIMEOUT
