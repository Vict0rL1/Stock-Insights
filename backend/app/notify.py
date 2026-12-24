"""Avisar al escritorio, y no romperse cuando no se pueda.

Cada sistema tiene su propio mecanismo y ninguno está garantizado: en un
servidor sin sesión gráfica no hay a quién avisar, en Linux puede faltar
`notify-send`, y en macOS el usuario puede tener las notificaciones denegadas.

La regla de este módulo es una sola: **un aviso que falla no puede tumbar la
pasada**. El comando de alertas existe para enterarse de que algo cruzó un
umbral; si además el globo del escritorio no aparece, eso es un problema menor
comparado con que la revisión entera se caiga con una traza. Por eso todo está
envuelto y el resultado dice qué pasó, en vez de lanzar.

Y por eso el comando SIEMPRE escribe por salida estándar además de notificar:
con `cron` eso acaba en el correo del sistema o en el log, que es un sitio
donde el aviso sigue existiendo aunque el escritorio no se entere.

Los canales son dos, con el mismo contrato (`{enviado, motivo}`, nunca lanzan):
este, el escritorio, y el correo (`app/correo.py`). `avisar` es la única puerta
de la vigilancia a los dos: un aviso corto para el escritorio, que se lee de
reojo, y el texto entero por correo, que se lee en el teléfono.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path

TIMEOUT = 5
# Donde systemd deja el D-Bus de cada sesión abierta: /run/user/<uid>/bus.
SESIONES = Path("/run/user")


def _mac(titulo: str, cuerpo: str) -> tuple[bool, str]:
    if not shutil.which("osascript"):
        return False, "no hay osascript"
    # Las comillas dobles se escapan: un nombre de empresa con comillas
    # rompería el AppleScript, y el título lo compone la app, no el usuario,
    # pero el símbolo sí puede venir de fuera.
    t = titulo.replace('"', '\\"')
    c = cuerpo.replace('"', '\\"')
    return _correr(
        ["osascript", "-e", f'display notification "{c}" with title "{t}"'],
        "osascript",
    )


def _bus_de_sesion() -> str | None:
    """El D-Bus de tu sesión, que es por donde notify-send pide el globo."""
    if bus := os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return bus
    ruta = SESIONES / str(os.getuid()) / "bus"
    return f"unix:path={ruta}" if ruta.exists() else None


def _linux(titulo: str, cuerpo: str) -> tuple[bool, str]:
    if not shutil.which("notify-send"):
        return False, "no hay notify-send (instala libnotify-bin)"
    # cron arranca sin DISPLAY, sin WAYLAND_DISPLAY y sin la dirección del bus.
    # Mirando solo las dos primeras, la vigilancia programada no avisaba nunca en
    # el escritorio, aunque «vigilancia probar», desde tu terminal, dijera que sí.
    # El bus se busca donde está y se le pasa a notify-send: vale también para la
    # línea de cron que ya tuvieras pegada.
    bus = _bus_de_sesion()
    if not (bus or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        # Sin sesión gráfica no hay escritorio al que avisar. Decirlo es mejor
        # que dejar que notify-send falle con un error críptico.
        return False, "sin sesión gráfica abierta (ni DISPLAY ni WAYLAND_DISPLAY ni el bus de la sesión)"
    entorno = {**os.environ, "DBUS_SESSION_BUS_ADDRESS": bus} if bus else None
    return _correr(["notify-send", titulo, cuerpo], "notify-send", entorno)


def _windows(titulo: str, cuerpo: str) -> tuple[bool, str]:
    if not shutil.which("powershell"):
        return False, "no hay powershell"
    guion = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications,"
        " ContentType=WindowsRuntime] | Out-Null; "
        f"Write-Output '{titulo}: {cuerpo}'"
    )
    return _correr(["powershell", "-NoProfile", "-Command", guion], "powershell")


def _correr(cmd: list[str], nombre: str, entorno: dict | None = None) -> tuple[bool, str]:
    try:
        completado = subprocess.run(
            cmd, capture_output=True, timeout=TIMEOUT, check=False, env=entorno
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{nombre} falló: {exc}"
    if completado.returncode != 0:
        detalle = (completado.stderr or b"").decode(errors="replace").strip()[:160]
        return False, f"{nombre} salió con código {completado.returncode}: {detalle}"
    return True, nombre


def notificar(titulo: str, cuerpo: str) -> dict:
    """Manda un aviso al escritorio. NUNCA lanza.

    Devuelve qué pasó para que quien llame pueda decirlo en voz alta: un aviso
    que se cree enviado y no lo está es peor que uno que no se intentó.
    """
    if not titulo:
        return {"enviado": False, "motivo": "no hay nada que notificar"}

    sistema = platform.system()
    manejador = {"Darwin": _mac, "Linux": _linux, "Windows": _windows}.get(sistema)
    if manejador is None:
        return {"enviado": False, "motivo": f"sistema no soportado: {sistema}"}

    ok, detalle = manejador(titulo, cuerpo)
    return {
        "enviado": ok,
        "via": detalle if ok else None,
        "motivo": None if ok else detalle,
        "sistema": sistema,
    }


def avisar(titulo: str, cuerpo: str, *, asunto: str | None = None, texto: str | None = None,
           escritorio: bool = True) -> dict:
    """Avisa por los dos canales. NUNCA lanza.

    `titulo`/`cuerpo`: la notificación del escritorio, corta. `asunto`/`texto`:
    el correo (por defecto, los mismos). `escritorio=False` para lo que solo va
    por correo (el resumen del día no es un globo que haya que ver al momento).

    Devuelve `{enviado, escritorio, correo, motivo}`: `enviado` si llegó por
    ALGÚN canal, y `motivo`, los de los que fallaron, para decirlo en voz alta.
    """
    from app import correo

    r_escritorio = None
    if escritorio:
        try:
            r_escritorio = notificar(titulo, cuerpo)
        except Exception as exc:  # noqa: BLE001 — `notificar` no lanza; esto es por si acaso
            r_escritorio = {"enviado": False, "via": None, "motivo": f"{type(exc).__name__}: {exc}"}
    try:
        r_correo = correo.enviar(asunto or titulo, texto or cuerpo)
    except Exception as exc:  # noqa: BLE001 — ídem
        r_correo = {"enviado": False, "via": None, "motivo": correo.sin_secretos(f"{type(exc).__name__}: {exc}")}
    canales = {"escritorio": r_escritorio, "correo": r_correo}
    fallos = [f"{nombre}: {r['motivo']}" for nombre, r in canales.items() if r and not r["enviado"]]
    return {
        "enviado": any(r and r["enviado"] for r in canales.values()),
        **canales,
        "motivo": "; ".join(fallos) or None,
    }
