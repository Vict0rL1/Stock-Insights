"""Avisar por correo, y no romperse cuando no se pueda.

El otro canal de la vigilancia, junto a la notificación del escritorio
(`app/notify.py`), con el mismo contrato: **nunca lanza** y devuelve qué pasó,
`{enviado, motivo, via}`. La notificación del escritorio solo se ve si estás
delante del Mac; la vigilancia existe para cuando no lo estás. Un correo llega
al teléfono.

SMTP con la biblioteca estándar (`smtplib`, `email.message`), sin servicios de
terceros: STARTTLS en el 587 (Gmail, iCloud) y SSL directo si el puerto es el
465. La configuración vive en `.env` (`CORREO_*`, ver `.env.example`).

## La contraseña no sale nunca

Es una contraseña de aplicación de tu cuenta de correo: con ella se puede leer y
mandar correo en tu nombre. No aparece en la salida, en el registro, en el motivo
de un fallo ni en la marca de la vigilancia: `motivo` y el propio correo pasan
por `sin_secretos`, que tacha también las claves de los proveedores (un error de
red de un proveedor no debería viajar por correo con su clave dentro). Y en la
configuración es un `SecretStr`, que no se imprime ni con un `repr`.
"""

from __future__ import annotations

import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from app.config import settings
from app.formato import fmt_num

TIMEOUT = 20
PUERTO_POR_DEFECTO = 587
PUERTO_SSL = 465
TACHADO = "•••"

# Lo imprescindible, con el nombre de su variable en .env: el motivo de «sin
# configurar» nombra la variable que falta, que es lo que hay que ir a escribir.
OBLIGATORIAS = (
    ("correo_para", "CORREO_PARA"),
    ("correo_smtp_servidor", "CORREO_SMTP_SERVIDOR"),
    ("correo_smtp_usuario", "CORREO_SMTP_USUARIO"),
    ("correo_smtp_contrasena", "CORREO_SMTP_CONTRASENA"),
)


def _texto(valor) -> str:
    if valor is None:
        return ""
    if hasattr(valor, "get_secret_value"):
        valor = valor.get_secret_value()
    return str(valor).strip()


def _contrasena(ajustes) -> str:
    # Sin `strip`: una contraseña es lo que es, y quitarle algo la cambiaría.
    valor = getattr(ajustes, "correo_smtp_contrasena", None)
    if valor is None:
        return ""
    return valor.get_secret_value() if hasattr(valor, "get_secret_value") else str(valor)


def secretos(ajustes=None) -> list[str]:
    """Lo que no puede salir en ningún texto: la contraseña del correo y las
    claves de los proveedores. Los más largos primero, para tachar entero uno
    que contenga a otro."""
    ajustes = ajustes or settings
    campos = getattr(type(ajustes), "model_fields", None) or vars(ajustes)
    valores = [_contrasena(ajustes)]
    valores += [_texto(getattr(ajustes, campo, "")) for campo in campos if campo.endswith("_api_key")]
    salida = set()
    for v in valores:
        if len(v) >= 4:  # tachar «ab» tacharía media frase
            salida.add(v)
            # Gmail enseña la contraseña de aplicación en grupos de cuatro con
            # espacios; da igual cómo la pegaste.
            sin_espacios = v.replace(" ", "")
            if len(sin_espacios) >= 4:
                salida.add(sin_espacios)
    return sorted(salida, key=len, reverse=True)


def sin_secretos(texto: str, ajustes=None) -> str:
    for s in secretos(ajustes):
        texto = texto.replace(s, TACHADO)
    return texto


def configuracion(ajustes=None) -> dict:
    """Qué hay configurado, SIN la contraseña: {configurado, falta, para,
    servidor, puerto, usuario, remitente, motivo}. Nunca lanza.

    `falta` son los nombres de las variables de .env que faltan; `motivo`, la
    frase para una persona («correo sin configurar: falta CORREO_PARA»)."""
    ajustes = ajustes or settings
    falta = [nombre for campo, nombre in OBLIGATORIAS
             if not (_contrasena(ajustes) if campo == "correo_smtp_contrasena" else _texto(getattr(ajustes, campo, "")))]
    puerto_texto = _texto(getattr(ajustes, "correo_smtp_puerto", ""))
    puerto, motivo_puerto = PUERTO_POR_DEFECTO, None
    if puerto_texto:
        try:
            puerto = int(puerto_texto)
            if not 0 < puerto < 65536:
                raise ValueError
        except ValueError:
            puerto, motivo_puerto = None, f"CORREO_SMTP_PUERTO no es un puerto válido ({puerto_texto!r})"
    motivo = None
    if falta:
        motivo = f"correo sin configurar: falta {', '.join(falta)}"
    elif motivo_puerto:
        motivo = f"correo mal configurado: {motivo_puerto}"
    usuario = _texto(getattr(ajustes, "correo_smtp_usuario", ""))
    return {
        "configurado": motivo is None,
        "falta": falta,
        "motivo": motivo,
        "para": _texto(getattr(ajustes, "correo_para", "")),
        "servidor": _texto(getattr(ajustes, "correo_smtp_servidor", "")),
        "puerto": puerto,
        "usuario": usuario,
        "remitente": _texto(getattr(ajustes, "correo_de", "")) or usuario,
    }


def _mensaje(asunto: str, cuerpo: str, conf: dict, ajustes) -> EmailMessage:
    msg = EmailMessage()
    # Un salto de línea en el asunto es una cabecera inyectada: se aplana.
    msg["Subject"] = " ".join(sin_secretos(asunto, ajustes).split())
    msg["From"] = conf["remitente"]
    msg["To"] = conf["para"]
    msg["Date"] = formatdate(localtime=False)
    # El dominio de la dirección, no del texto: «Vigilancia <avisos@x.com>» daba «x.com>».
    msg["Message-ID"] = make_msgid(domain=(parseaddr(conf["remitente"])[1].rpartition("@")[2] or None))
    msg.set_content(sin_secretos(cuerpo, ajustes))
    return msg


def _fallo(motivo: str, ajustes) -> dict:
    try:
        limpio = sin_secretos(motivo, ajustes)[:300]
    except Exception:  # noqa: BLE001 — sin poder tachar, no se enseña nada del motivo
        limpio = "fallo al enviar (el detalle no se enseña: no se pudo comprobar que no lleve la contraseña)"
    return {"enviado": False, "via": None, "motivo": limpio}


def enviar(asunto: str, cuerpo: str, *, ajustes=None, timeout: float = TIMEOUT) -> dict:
    """Manda un correo de texto. NUNCA lanza.

    Devuelve `{enviado, via, motivo}`: «enviado» quiere decir que el servidor lo
    aceptó, no que haya llegado a la bandeja (eso no se puede saber desde aquí).
    Un aviso que se cree enviado y no lo está es peor que uno que no se intentó:
    por eso cada fallo dice el suyo, y sin la contraseña."""
    ajustes = ajustes or settings
    if not asunto:
        return {"enviado": False, "via": None, "motivo": "no hay nada que enviar"}
    try:
        conf = configuracion(ajustes)
    except Exception as exc:  # noqa: BLE001 — un canal de aviso no tumba la pasada
        return _fallo(f"no se pudo leer la configuración del correo: {type(exc).__name__}: {exc}", ajustes)
    if not conf["configurado"]:
        return {"enviado": False, "via": None, "motivo": conf["motivo"]}
    servidor, puerto, contrasena = conf["servidor"], conf["puerto"], _contrasena(ajustes)
    try:
        msg = _mensaje(asunto, cuerpo, conf, ajustes)
        contexto = ssl.create_default_context()
        if puerto == PUERTO_SSL:
            with smtplib.SMTP_SSL(servidor, puerto, timeout=timeout, context=contexto) as smtp:
                smtp.login(conf["usuario"], contrasena)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(servidor, puerto, timeout=timeout) as smtp:
                smtp.ehlo()
                # Nunca en claro: sin STARTTLS el usuario y la contraseña viajarían
                # legibles por la red. Si el servidor no lo ofrece, no se manda.
                smtp.starttls(context=contexto)
                smtp.ehlo()
                smtp.login(conf["usuario"], contrasena)
                smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        # El texto del servidor no se copia: no aporta y podría traer lo que se le mandó.
        return _fallo(
            f"{servidor} rechazó el usuario o la contraseña. Con Gmail o iCloud hace falta una "
            "contraseña de aplicación, no la de tu cuenta.", ajustes)
    except smtplib.SMTPNotSupportedError:
        return _fallo(f"{servidor}:{puerto} no ofrece STARTTLS: no se manda la contraseña sin cifrar "
                      f"(¿el puerto es {PUERTO_SSL}?)", ajustes)
    except (socket.timeout, TimeoutError):
        return _fallo(f"{servidor}:{puerto} no respondió en {fmt_num(timeout, 0)} s", ajustes)
    except Exception as exc:  # noqa: BLE001 — red, TLS, el servidor: se dice, no se lanza
        return _fallo(f"{type(exc).__name__}: {exc}", ajustes)
    return {"enviado": True, "via": f"{servidor}:{puerto}", "motivo": None}
