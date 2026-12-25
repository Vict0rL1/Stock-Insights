"""Evaluar alertas sin que nadie esté mirando.

Hasta ahora la evaluación vivía DENTRO del handler de `GET /api/portfolio/alerts`:
el precio se comparaba con el umbral en el momento de pintar la pestaña. Eso
significa que una alerta solo salta cuando ya estás mirando — y si estás
mirando, no necesitas la alerta. El caso que importa es el contrario: el precio
cruza el umbral un martes por la mañana y tú te enteras el jueves.

Aquí está la evaluación sola, sin HTTP, para que la pueda llamar igual el
endpoint que un cron. La app no tiene proceso en marcha y no se lo va a
inventar: lo honesto en una app local es un comando que el sistema operativo
programa, no un demonio fingido dentro de un servidor que puede estar apagado.

## Una alerta salta UNA vez

`triggered_at` se escribe la primera vez que se cumple la condición y no se
vuelve a tocar. Si se notificara en cada pasada, una alerta cumplida un lunes
mandaría un aviso cada quince minutos durante toda la semana, y a los dos días
estarían todas silenciadas — que es la única forma segura de no enterarse de la
siguiente. Para volver a armarla hay que rearmarla a mano, que es una decisión,
no un descuido: «Volver a vigilar» en Mi cartera, o crear la misma otra vez
(`app.vigilancia.rearmar`).

Da igual quién la vea saltar. Si es la app abierta, deja el correo apuntado y lo manda la
siguiente pasada (`app.vigilancia.dejar_avisos_pendientes`).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from app.formato import ZONA_MERCADO, fmt_fecha, fmt_precio, plural

OPERADORES = {
    "lt": ("por debajo de", lambda precio, umbral: precio < umbral),
    "gt": ("por encima de", lambda precio, umbral: precio > umbral),
}

# Tres razones distintas para no tener veredicto, y no se pueden mezclar:
#
#   desactivada        — la apagaste tú. No hay nada que arreglar ni que avisar.
#   condicion_invalida — la condición guardada no se entiende. Es un fallo.
#   sin_precio         — no se pudo consultar. También es un fallo, pero de red.
#
# Sin esta distinción, cada alerta que desactivas aparece en el log del cron
# como «no se ha podido comprobar», y a la tercera dejas de leer el log — que es
# justo donde aparecerán las que sí están rotas.
DESACTIVADA = "desactivada"
CONDICION_INVALIDA = "condicion_invalida"
SIN_PRECIO = "sin_precio"
# Se intentó y algo se rompió: proveedores caídos tras reintentar, o una
# excepción inesperada. Distinto de SIN_PRECIO porque exige una acción distinta:
# «sin datos» es que el símbolo no cotiza; «error» es que hay que mirar qué pasa.
ERROR = "error"


def evaluar(
    alerta: dict, precio: float | None, ahora: datetime | None = None, error: str | None = None
) -> dict:
    """¿Se cumple esta alerta con este precio? Sin efectos: solo el veredicto.

    Devuelve siempre el motivo, también cuando NO se puede evaluar. Una alerta
    que no se evalúa porque falta el precio no es una alerta que no salta: es
    una alerta rota, y confundirlas es la forma de creerse cubierto sin estarlo.
    """
    ahora = ahora or datetime.now(timezone.utc)
    condicion = alerta.get("condition") or {}
    umbral = condicion.get("price")
    op = condicion.get("op")

    if not alerta.get("active", True):
        return {
            "evaluable": False,
            "cumple": False,
            "estado": DESACTIVADA,
            "motivo": f"{alerta.get('symbol')}: la alerta está desactivada",
        }
    if umbral is None or op not in OPERADORES:
        conocidos = ", ".join(sorted(OPERADORES))
        return {
            "evaluable": False,
            "cumple": False,
            "estado": CONDICION_INVALIDA,
            "motivo": (
                f"{alerta.get('symbol')}: condición no reconocida ({condicion!r}). "
                f"Hace falta un precio y un operador de: {conocidos}."
            ),
        }
    if error:
        return {
            "evaluable": False,
            "cumple": False,
            "estado": ERROR,
            "motivo": (
                f"error al comprobar {alerta.get('symbol')}: {error}. NO es «no "
                "salta»: no se ha podido mirar."
            ),
        }
    if precio is None:
        return {
            "evaluable": False,
            "cumple": False,
            "estado": SIN_PRECIO,
            "motivo": (
                f"sin precio para {alerta.get('symbol')}: no se pudo comprobar. Esto "
                "NO es «no salta», es «no se sabe»."
            ),
        }

    etiqueta, prueba = OPERADORES[op]
    cumple = prueba(precio, umbral)
    return {
        "evaluable": True,
        "cumple": cumple,
        "estado": "ok",
        "precio": precio,
        "umbral": umbral,
        "motivo": (
            # `fmt_precio`: con dos decimales fijos, una acción de 0,003 con la
            # alerta en 0,004 decía «a 0,00, por debajo de 0,00» (revisión de A1).
            f"{alerta.get('symbol')} a {fmt_precio(precio)}, {etiqueta} {fmt_precio(umbral)}"
            if cumple
            else f"{alerta.get('symbol')} a {fmt_precio(precio)}; el umbral es {fmt_precio(umbral)}"
        ),
        "comprobado_en": ahora.isoformat(),
    }


def es_nueva(alerta: dict, veredicto: dict) -> bool:
    """¿Hay que avisar? Solo en la TRANSICIÓN a cumplida.

    Sin esto, una alerta cumplida el lunes avisaría en cada pasada del cron
    durante toda la semana. A los dos días estarían todas silenciadas, que es la
    única forma segura de no enterarse de la siguiente.
    """
    return bool(veredicto.get("cumple")) and alerta.get("triggered_at") is None


def resumir(resultados: list[dict]) -> dict:
    """Qué hacer con la pasada: a quién avisar y de qué quejarse.

    Las no evaluables van aparte y CONTADAS. Meterlas con las que no saltan
    dejaría una alerta rota indistinguible de una alerta tranquila, que es
    exactamente lo que hace creerse cubierto sin estarlo.
    """
    nuevas = [r for r in resultados if r["nueva"]]
    apagadas = [r for r in resultados if r["veredicto"].get("estado") == DESACTIVADA]
    # Las gastadas: ya saltaron y no vuelven a avisar, se cumpla hoy la condición, no
    # se cumpla o no haya precio. Contar solo las que se cumplen dejaba «KO baja de
    # 110», gastada en octubre y con KO otra vez a 120, entre las que siguen en
    # guardia; y con KO sin cotización, entre las que no se pudieron comprobar.
    ya_estaban = [
        r for r in resultados
        if not r["nueva"] and r["veredicto"].get("estado") != DESACTIVADA
        and (r["veredicto"].get("cumple") or r.get("ya_saltada"))
    ]
    rotas = [
        r
        for r in resultados
        if not r["veredicto"].get("evaluable")
        and r["veredicto"].get("estado") != DESACTIVADA
        and not r.get("ya_saltada")
    ]
    sin_datos = [r for r in rotas if r["veredicto"].get("estado") == SIN_PRECIO]
    errores = [r for r in rotas if r["veredicto"].get("estado") == ERROR]
    tranquilas = sum(
        1 for r in resultados
        if r["veredicto"].get("evaluable") and not r["veredicto"].get("cumple") and not r.get("ya_saltada")
    )
    return {
        # `total` son todas las que existen; `revisadas`, las que de verdad se
        # han mirado. No es lo mismo y no pueden compartir nombre: el JSON decía
        # «revisadas: 4» mientras la frase decía «3 revisadas» en la misma
        # salida, y una de las dos sobraba.
        "total": len(resultados),
        "revisadas": len(resultados) - len(apagadas),
        "nuevas": nuevas,
        "ya_saltadas": len(ya_estaban),
        "desactivadas": len(apagadas),
        # Los tres grupos que NO son «no salta», separados: sin datos (el símbolo
        # no cotiza), errores (algo se rompió) y el total de no evaluables.
        "no_evaluables": rotas,
        "sin_datos": sin_datos,
        "errores": errores,
        "tranquilas": tranquilas,
        "resumen": _frase(nuevas, len(ya_estaban), rotas, len(apagadas), len(resultados)),
    }


def _frase(nuevas: list[dict], ya: int, rotas: list[dict], apagadas: int, total: int) -> str:
    # «Revisadas» cuenta solo las que se han mirado de verdad: sumar las
    # desactivadas daría un número tranquilizador que no corresponde a ninguna
    # comprobación.
    partes = [f"{total - apagadas} {plural(total - apagadas, 'alerta revisada', 'alertas revisadas')}."]
    if nuevas:
        partes.append(
            f"{len(nuevas)} {plural(len(nuevas), 'ha saltado', 'han saltado')} ahora: "
            + "; ".join(n["veredicto"]["motivo"] for n in nuevas[:5])
            + "."
        )
    else:
        partes.append("Ninguna nueva.")
    if ya:
        partes.append(f"{ya} ya habían saltado antes y no se vuelven a avisar.")
    if apagadas:
        partes.append(f"{apagadas} están desactivadas y no se miran.")
    if rotas:
        nombres = ", ".join(str(r.get("symbol")) for r in rotas[:5])
        n_error = sum(1 for r in rotas if r["veredicto"].get("estado") == ERROR)
        detalle = f", {n_error} por error" if n_error else ""
        partes.append(
            f"{len(rotas)} NO se han podido comprobar ({nombres}{detalle}): eso no es "
            "que no salten, es que no se sabe."
        )
    return " ".join(partes)


def texto_de_aviso(nuevas: list[dict]) -> tuple[str, str]:
    """Título y cuerpo del aviso, ya listos para el notificador del sistema.

    Corto a propósito: una notificación de escritorio se lee de reojo y se
    trunca. Lo que no cabe está en la app.
    """
    if not nuevas:
        return ("", "")
    if len(nuevas) == 1:
        v = nuevas[0]["veredicto"]
        return (f"Alerta: {nuevas[0]['symbol']}", v["motivo"])
    simbolos = ", ".join(n["symbol"] for n in nuevas[:4])
    extra = "…" if len(nuevas) > 4 else ""
    return (f"{len(nuevas)} alertas han saltado", f"{simbolos}{extra}")


# --- ¿hay algo vigilando de verdad? --------------------------------------
#
# La pestaña de alertas decía «no hay notificaciones: es una app local». Con el
# comando programado eso ya no es cierto, pero tampoco lo contrario: depende de
# si el usuario llegó a programarlo. La app no puede saberlo preguntando — puede
# saberlo mirando si alguien ha pasado por aquí. Cada pasada deja su marca y la
# pestaña dice lo que encuentre, que es la única versión que no miente en
# ninguno de los dos casos.

NOMBRE_DE_ESTADO = "ultima_revision_alertas.json"

# Margen generoso a propósito: un cron cada quince minutos que se salta una
# pasada (portátil suspendido, red caída) no debería pintarse como averiado.
CADUCA_EN = timedelta(hours=6)


def como_utc(cuando: datetime | None) -> datetime | None:
    """Marca como UTC una fecha que viene sin zona.

    SQLite no guarda la zona horaria: un `datetime` que se escribió consciente
    de estar en UTC vuelve a leerse ingenuo. Sin esto, el mismo instante se
    servía con `+00:00` justo al saltar la alerta y sin nada en cada lectura
    posterior — y un navegador interpreta lo segundo como hora LOCAL, así que
    «cumplida a las 14:30» se convertía en otra hora distinta al recargar.

    No se usa `astimezone` a secas porque sobre un ingenuo supone hora local,
    que es precisamente la suposición equivocada aquí.
    """
    if cuando is None:
        return None
    if cuando.tzinfo is None:
        return cuando.replace(tzinfo=timezone.utc)
    return cuando.astimezone(timezone.utc)


def ruta_de_estado(directorio: Path) -> Path:
    return Path(directorio) / NOMBRE_DE_ESTADO


def _marca_previa(ruta: Path) -> dict:
    try:
        previa = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return previa if isinstance(previa, dict) else {}


# Lo que describe la última revisión COMPLETA. Una pasada fuera de sesión no
# revisa nada: lo hereda de la anterior, en vez de pisarlo con ceros («0 alertas
# revisadas» un sábado diría que no se vigila ninguna).
_DE_LA_REVISION = ("revisadas", "total", "nuevas", "ya_saltadas", "no_evaluables", "error_alertas",
                   "resumen_revision", "ultima_completa", "stops")
# Lo que se arrastra hasta que una pasada traiga uno nuevo: el último correo
# intentado y el último resumen del día.
_ARRASTRADOS = ("ultimo_correo", "resumen_diario")


def anotar_pasada(directorio: Path, salida: dict, ahora: datetime | None = None) -> Path:
    """Deja constancia de que el comando ha corrido. Escritura atómica.

    Se guarda poco a propósito: el detalle de cada alerta ya está en la base de
    datos. Esto solo responde «¿alguien está mirando?», y desde la vigilancia por
    correo también «¿llegan los avisos?»: si el correo está configurado (sin
    secretos: solo qué variables faltan) y qué pasó con el último que se intentó.

    `completa` (por defecto, sí): si la pasada revisó de verdad o solo pasó fuera
    de sesión; la pantalla dice cuál fue la última completa.

    `error_alertas`: por qué no se pudo revisar NINGUNA alerta en esa pasada. Sin
    recuentos entonces: con la base bloqueada por otro programa la marca guardaba 0
    revisadas y 0 sin comprobar, y la pestaña salía en verde («0 alertas revisadas,
    0 nuevas») encima de las alertas de la persona. Tampoco cuenta como completa.
    """
    ahora = ahora or datetime.now(timezone.utc)
    ruta = ruta_de_estado(directorio)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    previa = _marca_previa(ruta)
    completa = salida.get("completa", True)
    marca = {
        "cuando": ahora.isoformat(),
        "completa": completa,
        "resumen": salida.get("resumen", ""),
    }
    if completa:
        error = salida.get("error_alertas")
        marca.update({
            "revisadas": None if error else salida.get("revisadas", 0),
            "total": None if error else salida.get("total", 0),
            "nuevas": None if error else len(salida.get("nuevas") or []),
            "ya_saltadas": None if error else salida.get("ya_saltadas", 0),
            "no_evaluables": None if error else len(salida.get("no_evaluables") or []),
            "error_alertas": error,
            "resumen_revision": salida.get("resumen", ""),
            "ultima_completa": previa.get("ultima_completa") if error else ahora.isoformat(),
            "stops": salida.get("stops"),
        })
    else:
        marca.update({k: previa.get(k) for k in _DE_LA_REVISION})
        if salida.get("stops") is not None:  # repasó los stops para el resumen
            marca["stops"] = salida["stops"]
    if "correo" in salida:
        marca["correo"] = salida["correo"]
    elif "correo" in previa:
        marca["correo"] = previa["correo"]
    for clave in _ARRASTRADOS:
        marca[clave] = salida.get(clave) or previa.get(clave)
    _escribir(ruta, marca)
    return ruta


def _escribir(ruta: Path, marca: dict) -> None:
    parcial = ruta.with_suffix(".parcial")
    parcial.write_text(json.dumps(marca, ensure_ascii=False), encoding="utf-8")
    os.replace(parcial, ruta)


def anotar_correo(directorio: Path, ultimo: dict) -> bool:
    """Apunta como el último intentado un correo mandado fuera de una pasada (el
    de prueba), para que la pestaña diga si llegan. Solo si ya hay marca: sin
    ella, crearla haría creer a la pestaña que la vigilancia ha corrido."""
    ruta = ruta_de_estado(directorio)
    marca = _marca_previa(ruta)
    if not marca.get("cuando"):
        return False
    _escribir(ruta, {**marca, "ultimo_correo": ultimo})
    return True


def ultima_pasada(directorio: Path, ahora: datetime | None = None) -> dict:
    """Qué sabemos de la vigilancia en segundo plano. Nunca lanza.

    Devuelve `activa: False` tanto si nunca ha corrido como si la última pasada
    es vieja, y en el segundo caso lo dice — «corrió hace tres días» no es lo
    mismo que «nunca se configuró», y la solución es distinta.
    """
    ahora = ahora or datetime.now(timezone.utc)
    ruta = ruta_de_estado(directorio)
    try:
        marca = json.loads(ruta.read_text(encoding="utf-8"))
        cuando = datetime.fromisoformat(marca["cuando"])
    except (OSError, ValueError, KeyError, TypeError):
        return {
            "activa": False,
            "nunca": True,
            "nota": (
                "Nadie revisa las alertas ni los stops en segundo plano: solo se evalúan "
                "cuando abres la app. Para que te avisen por correo con la app cerrada, "
                "ejecuta «./start.sh vigilancia instalar» (en macOS la programa con "
                "launchd; en Linux te da la línea de cron)."
            ),
        }

    cuando = como_utc(cuando)
    antiguedad = ahora - cuando
    fresca = antiguedad <= CADUCA_EN
    completa = marca.get("completa", True)
    error = marca.get("error_alertas")
    ultima_completa = cuando if completa and not error else _instante(marca.get("ultima_completa"))
    cuando_fue_la_completa = (
        f"La última revisión completa fue el {fmt_fecha(ultima_completa, hora=True, zona=ZONA_MERCADO)}."
        if ultima_completa else "Aún no ha hecho ninguna revisión completa.")
    if not fresca:
        nota = (
            f"La última revisión en segundo plano fue hace {_hace(antiguedad)}. "
            "La vigilancia está configurada pero no ha corrido: puede que la máquina "
            "estuviera apagada, o que el programador (launchd o cron) haya dejado de "
            "funcionarle. «./start.sh vigilancia estado» dice cuál."
        )
    elif error:
        # También fuera de sesión: hasta la próxima que salga bien, lo último que se
        # sabe de las alertas es que no se pudieron mirar.
        nota = (f"La última revisión en segundo plano{f', hace {_hace(antiguedad)},' if completa else ''} no pudo "
                f"mirar las alertas de precio ({error}). {cuando_fue_la_completa}")
    elif completa:
        nota = f"Última revisión en segundo plano hace {_hace(antiguedad)}."
    else:
        nota = (
            f"Última pasada hace {_hace(antiguedad)}, fuera del horario de mercado (lunes a "
            "viernes de 9:30 a 16:00, hora de Nueva York): fuera de él no se revisa nada. "
            + cuando_fue_la_completa
        )
    return {
        "activa": fresca,
        "nunca": False,
        "cuando": cuando.isoformat(),
        "hace": _hace(antiguedad),
        "completa": completa,
        "ultima_completa": ultima_completa.isoformat() if ultima_completa else None,
        "revisadas": marca.get("revisadas"),
        "nuevas": marca.get("nuevas"),
        "ya_saltadas": marca.get("ya_saltadas"),
        "no_evaluables": marca.get("no_evaluables"),
        "error_alertas": error,
        "stops": marca.get("stops"),
        "correo": estado_del_correo(marca),
        "resumen_diario": marca.get("resumen_diario"),
        "nota": nota,
    }


def _instante(valor) -> datetime | None:
    try:
        return como_utc(datetime.fromisoformat(valor)) if valor else None
    except (TypeError, ValueError):
        return None


_QUE_SE_ENVIO = {"resumen": "el resumen del día", "stops": "un aviso de stop", "alertas": "un aviso de alerta",
                 "atascos": "un aviso de algo que no se puede comprobar", "prueba": "el de prueba"}


def estado_del_correo(marca: dict) -> dict | None:
    """Lo que la pestaña dice del correo: si la última pasada lo tenía
    configurado y si el último que se intentó se pudo enviar. `ok`: True
    (configurado y el último salió), False (sin configurar o el último falló) o
    None (configurado, pero aún no ha hecho falta mandar ninguno: no se sabe).

    Sin secretos: de la configuración solo viaja qué variables faltan. None con
    una marca de antes de que existiera el correo."""
    correo = marca.get("correo")
    if not isinstance(correo, dict):
        return None
    ultimo = marca.get("ultimo_correo") if isinstance(marca.get("ultimo_correo"), dict) else None
    if not correo.get("configurado"):
        return {
            "configurado": False, "falta": correo.get("falta") or [], "ultimo": None, "ok": False,
            "nota": (f"Los avisos no salen por correo: {correo.get('motivo') or 'correo sin configurar'} "
                     "en .env (está en docs/AVISOS.md). Mientras, solo llegan al escritorio de esta máquina, y "
                     "solo si tienes la sesión abierta."),
        }
    if ultimo is None:
        return {"configurado": True, "falta": [], "ultimo": None, "ok": None,
                "nota": ("Correo configurado. Aún no ha hecho falta mandar ninguno: «./start.sh "
                         "vigilancia probar» manda uno de prueba.")}
    que = _QUE_SE_ENVIO.get(ultimo.get("que"), "un aviso")
    fecha = fmt_fecha(ultimo.get("cuando"), hora=True, zona=ZONA_MERCADO)
    if ultimo.get("enviado"):
        nota = f"Correo configurado. El último, {que}, salió el {fecha}."
    else:
        nota = f"El último correo, {que}, NO se pudo enviar ({fecha}): {ultimo.get('motivo') or 'motivo desconocido'}."
    return {"configurado": True, "falta": [], "ultimo": ultimo, "ok": bool(ultimo.get("enviado")), "nota": nota}


def _hace(delta: timedelta) -> str:
    segundos = int(max(delta.total_seconds(), 0))
    if segundos < 90:
        return "menos de un minuto" if segundos < 60 else "un minuto"
    minutos = segundos // 60
    if minutos < 60:
        return f"{minutos} {plural(minutos, 'minuto', 'minutos')}"
    horas = minutos // 60
    if horas < 48:
        return "una hora" if horas == 1 else f"{horas} horas"
    return f"{horas // 24} días"
