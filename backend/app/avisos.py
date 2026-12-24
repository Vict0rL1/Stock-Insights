"""Qué avisar de la cartera con la app cerrada, cuándo, y con qué palabras.

La vigilancia (`scripts/revisar_alertas.py`) ya revisaba las alertas de precio
(`app/vigilancia.py`). Victor decidió que avise también, por correo, de los stops
de sus posiciones, y que mande un resumen cada día tras el cierre. Aquí está lo
que eso añade, sin HTTP y sin red, para poder probarlo con un reloj fijo:

**El horario, en ET.** El comando se programa cada quince minutos sin pensar en
zonas horarias y decide solo: revisión completa en la sesión de EE. UU. (lunes a
viernes, 9:30–16:00 ET, y un margen tras el cierre para captarlo); fuera de ella
no descarga nada, salvo lo que haga falta para el resumen pendiente. La hora se
pasa a `America/New_York` con `zoneinfo`: el cron de antes («13-21») iba en la hora
de la máquina: en un Mac con la hora de Madrid, por ejemplo, eran las 7:00-15:45 de
Nueva York (sin el cierre), y los dos países no cambian la hora el mismo día.

**El estado de cada stop entre pasadas** (`avisos_enviados`, migración 0010). El
estado lo da el repaso de siempre (`contexto_cartera.repaso_con_la_lista_guardada`,
el de Inicio y Mi cartera); aquí solo se decide si eso es NUEVO:

- `perforado` avisa al ENTRAR, una vez; se rearma si vuelve por encima o si
  cambia el stop. Un stop perforado que avisara cada quince minutos acabaría con
  el correo silenciado, que es la única forma segura de no enterarse del siguiente.
- `sin_comprobar` avisa tras varias revisiones seguidas, con el MISMO criterio que
  las alertas atascadas (`vigilancia.UMBRAL_ERRORES_AVISO` y su enfriamiento de
  24 h): el stop que no se puede comprobar parece tranquilo en pantalla, y no lo es.

**Los textos.** Cada correo dice símbolo, precio con su fuente y su fecha (ET),
stop y «tu regla dice vender»; ninguna cifra que no venga del repaso. Las cifras,
con `app/formato.py`; los códigos, con `etiqueta()`.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import vigilancia
from app.analysis import alertas as al
from app.analysis.decision import stop_perforado
from app.db.models import AvisoEnviado
from app.etiquetas import etiqueta
from app.formato import (
    ESPACIO_DURO,
    ZONA_MERCADO,
    fmt_antiguedad,
    fmt_dinero,
    fmt_fecha,
    fmt_frente,
    fmt_num,
    fmt_precio,
    plural,
)

ET = ZoneInfo(ZONA_MERCADO)

# --- El horario -------------------------------------------------------------------

APERTURA = time(9, 30)
CIERRE = time(16, 0)
# La pasada de las 16:15 todavía revisa: la cotización de las 16:00 es la del
# cierre, y es la que decide si un stop terminó el día perforado.
MARGEN_TRAS_EL_CIERRE = timedelta(minutes=20)
# El resumen, con la primera pasada a partir de aquí: diez minutos para que las
# fuentes publiquen el cierre.
HORA_DEL_RESUMEN = time(16, 10)

DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def en_et(cuando: datetime) -> datetime:
    """Un instante en la hora de Nueva York. Sin zona, es UTC (convención del
    backend; SQLite la pierde al guardar)."""
    return al.como_utc(cuando).astimezone(ET)


def dia_et(cuando: datetime) -> date:
    return en_et(cuando).date()


def cuando_et(cuando) -> str:
    """«lunes 30 nov 2026, 10:15 ET»."""
    if cuando is None:
        return "sin fecha"
    local = en_et(cuando if isinstance(cuando, datetime) else datetime.fromisoformat(str(cuando)))
    return f"{DIAS[local.weekday()]} {fmt_fecha(local, hora=True, zona=ZONA_MERCADO)}"


def proxima_apertura(ahora: datetime) -> datetime:
    local = en_et(ahora)
    dia = local.date()
    if local.weekday() < 5 and local.time() < APERTURA:
        return datetime.combine(dia, APERTURA, tzinfo=ET)
    dia += timedelta(days=1)
    while dia.weekday() >= 5:
        dia += timedelta(days=1)
    return datetime.combine(dia, APERTURA, tzinfo=ET)


def horario(ahora: datetime) -> dict:
    """Qué toca hacer en `ahora`. En ET y a prueba de cambio de hora.

    `en_sesion`: lunes a viernes de 9:30 a 16:20 ET (el cierre y su margen).
    `resumen_toca`: un día laborable, desde las 16:10 ET hasta medianoche; quien
    llama comprueba si el de ese día ya se mandó. Sin calendario de festivos: un
    festivo se revisa como un día más (los precios son los del último cierre, con
    su fecha) y también tiene resumen."""
    local = en_et(ahora)
    laborable = local.weekday() < 5
    fin = (datetime.combine(local.date(), CIERRE) + MARGEN_TRAS_EL_CIERRE).time()
    en_sesion = laborable and APERTURA <= local.time() < fin
    return {
        "dia": local.date(),
        "laborable": laborable,
        "en_sesion": en_sesion,
        "resumen_toca": laborable and local.time() >= HORA_DEL_RESUMEN,
        "texto": cuando_et(ahora),
    }


def frase_fuera_de_sesion(ahora: datetime) -> str:
    return (f"Fuera de sesión ({cuando_et(ahora)}): no se revisa ni se descarga nada. La próxima "
            f"revisión, el {cuando_et(proxima_apertura(ahora))}.")


# --- El estado de cada cosa, entre pasadas ------------------------------------------

STOP, RESUMEN, DIA = "stop", "resumen", "dia"
UMBRAL_SIN_COMPROBAR = vigilancia.UMBRAL_ERRORES_AVISO
ENFRIAMIENTO_SIN_COMPROBAR = vigilancia.ENFRIAMIENTO_AVISO_ERROR
MAX_INTENTOS_RESUMEN = 3
# Lo que se apunta de un día cabe en un correo: más de esto, se cuenta y se corta.
MAX_APUNTES_DEL_DIA = 20


def _fila(session: Session, tipo: str, clave: str) -> AvisoEnviado | None:
    return session.execute(
        select(AvisoEnviado).where(AvisoEnviado.tipo == tipo, AvisoEnviado.clave == clave)
    ).scalar_one_or_none()


def _fila_o_nueva(session: Session, tipo: str, clave: str, ahora: datetime) -> AvisoEnviado:
    fila = _fila(session, tipo, clave)
    if fila is None:
        fila = AvisoEnviado(tipo=tipo, clave=clave, seguidas=0, actualizado_en=ahora)
        session.add(fila)
    return fila


def transicion_del_stop(previo: dict | None, fila: dict, ahora: datetime) -> tuple[dict, list[str]]:
    """El estado nuevo de UN stop y qué avisar, con el estado de la pasada
    anterior (`previo`: {stop, seguidas, atasco_avisado_en}) y la fila del repaso
    (`estado`, `stop`). Puro.

    - `perforado`: aviso si estaba armado (`stop` vacío) o si el stop cambió desde
      el aviso; se guarda el stop avisado. Deja de estar «sin comprobar».
    - `por_encima`: se rearma todo.
    - `sin_comprobar`: una revisión seguida más; aviso al llegar al umbral y,
      pasado el enfriamiento, otra vez. NO rearma el de perforado: no saber si
      volvió por encima no es que haya vuelto (fail-safe en los dos sentidos: ni
      se calla, ni se repite cada quince minutos)."""
    previo = previo or {}
    nuevo = {"stop": previo.get("stop"), "seguidas": previo.get("seguidas") or 0,
             "atasco_avisado_en": previo.get("atasco_avisado_en"), "estado": fila.get("estado")}
    avisos: list[str] = []
    estado = fila.get("estado")
    if estado == "perforado":
        if nuevo["stop"] is None or nuevo["stop"] != fila.get("stop"):
            avisos.append("perforado")
        nuevo.update(stop=fila.get("stop"), seguidas=0, atasco_avisado_en=None)
    elif estado == "por_encima":
        nuevo.update(stop=None, seguidas=0, atasco_avisado_en=None)
    else:
        nuevo["seguidas"] += 1
        ultimo = al.como_utc(nuevo["atasco_avisado_en"])
        if nuevo["seguidas"] >= UMBRAL_SIN_COMPROBAR and (
                ultimo is None or ahora - ultimo >= ENFRIAMIENTO_SIN_COMPROBAR):
            avisos.append("sin_comprobar")
            nuevo["atasco_avisado_en"] = ahora
    return nuevo, avisos


def registrar_stops(session: Session, repaso: dict, abiertas: set[str], ahora: datetime) -> dict:
    """Pasa el repaso por `transicion_del_stop` y lo guarda. No hace commit:
    quien llama lo hace ANTES de avisar (peor que un aviso perdido es uno repetido
    cada quince minutos).

    Con el repaso caído (`error`), cada posición abierta cuenta como `sin_comprobar`
    con ese motivo: un repaso que falla siempre es el atasco más peligroso de
    todos, y sin esto no avisaría nunca. Las filas de lo que ya no está abierto se
    rearman, para que una posición que se vuelve a abrir avise desde cero; con el
    repaso caído no, porque no se sabe qué sigue abierto.

    Devuelve {perforados, sin_comprobar}: las filas del repaso que hay que avisar
    (las segundas, con `seguidas`)."""
    filas = list(repaso.get("posiciones") or [])
    error = repaso.get("error")
    if error:
        filas = [{"symbol": s, "estado": "sin_comprobar", "stop": None, "motivo": error, "precio": None,
                  "precios": []} for s in sorted(abiertas)]
    vistos = set()
    perforados, sin_comprobar = [], []
    for f in filas:
        vistos.add(f["symbol"])
        guardada = _fila_o_nueva(session, STOP, f["symbol"], ahora)
        nuevo, avisos = transicion_del_stop(
            {"stop": guardada.stop, "seguidas": guardada.seguidas, "atasco_avisado_en": guardada.atasco_avisado_en},
            f, ahora)
        guardada.estado, guardada.stop, guardada.seguidas = nuevo["estado"], nuevo["stop"], nuevo["seguidas"]
        guardada.atasco_avisado_en = nuevo["atasco_avisado_en"]
        guardada.actualizado_en = ahora
        if "perforado" in avisos:
            guardada.avisado_en = ahora
            perforados.append(f)
        if "sin_comprobar" in avisos:
            sin_comprobar.append({**f, "seguidas": nuevo["seguidas"]})
    if not error:
        for guardada in session.execute(select(AvisoEnviado).where(AvisoEnviado.tipo == STOP)).scalars():
            if guardada.clave not in vistos and (guardada.estado is not None or guardada.stop is not None):
                guardada.estado, guardada.stop, guardada.seguidas = None, None, 0
                guardada.atasco_avisado_en, guardada.actualizado_en = None, ahora
    return {"perforados": perforados, "sin_comprobar": sin_comprobar}


def anotar_en_el_dia(session: Session, ahora: datetime, *, completa: bool, fallos: list[str],
                     avisos_fallidos: list[dict], sin_comprobar: list[str]) -> dict:
    """Apunta la pasada en el registro del día (ET): cuántas, cuántas completas, y
    lo que falló o no se pudo comprobar, para que el resumen lo diga. No hace commit."""
    fila = _fila_o_nueva(session, DIA, dia_et(ahora).isoformat(), ahora)
    d = dict(fila.detalle or {})
    instante = ahora.isoformat()
    d["pasadas"] = (d.get("pasadas") or 0) + 1
    d["completas"] = (d.get("completas") or 0) + (1 if completa else 0)
    d["primera"] = d.get("primera") or instante
    d["ultima"] = instante
    nuevos = [{"cuando": instante, "motivo": m} for m in fallos]
    d["fallos_total"] = (d.get("fallos_total") or 0) + len(nuevos)
    d["fallos"] = ((d.get("fallos") or []) + nuevos)[-MAX_APUNTES_DEL_DIA:]
    d["avisos_fallidos_total"] = (d.get("avisos_fallidos_total") or 0) + len(avisos_fallidos)
    d["avisos_fallidos"] = ((d.get("avisos_fallidos") or []) + avisos_fallidos)[-MAX_APUNTES_DEL_DIA:]
    d["sin_comprobar"] = sorted(set(d.get("sin_comprobar") or []) | set(sin_comprobar))
    # Un dict nuevo, no el mismo modificado: SQLAlchemy no ve los cambios dentro
    # de un JSON y no lo guardaría.
    fila.detalle, fila.actualizado_en = d, ahora
    return d


def del_dia(session: Session, dia: date) -> dict:
    fila = _fila(session, DIA, dia.isoformat())
    return dict(fila.detalle or {}) if fila else {}


def resumen_pendiente(session: Session, dia: date) -> bool:
    """¿Falta el resumen de `dia`? Sí si no se mandó y quedan intentos: el Mac que
    despierta a las 19:00 ejecuta la pasada antes de tener red, y sin un segundo
    intento ese día no habría resumen. Con un tope, para que un servidor que acepta
    y luego da error no mande el mismo resumen cada quince minutos."""
    fila = _fila(session, RESUMEN, dia.isoformat())
    if fila is None:
        return True
    d = fila.detalle or {}
    return not d.get("enviado") and (d.get("intentos") or 0) < MAX_INTENTOS_RESUMEN


def anotar_intento_de_resumen(session: Session, dia: date, ahora: datetime) -> None:
    """ANTES de mandarlo, como cada aviso: un intento que se cuelga cuenta."""
    fila = _fila_o_nueva(session, RESUMEN, dia.isoformat(), ahora)
    d = dict(fila.detalle or {})
    d.update(intentos=(d.get("intentos") or 0) + 1, enviado=False, motivo="el envío no terminó")
    fila.detalle, fila.avisado_en, fila.actualizado_en = d, ahora, ahora


def anotar_resultado_de_resumen(session: Session, dia: date, resultado: dict, ahora: datetime) -> dict:
    fila = _fila_o_nueva(session, RESUMEN, dia.isoformat(), ahora)
    d = {**(fila.detalle or {}), "enviado": bool(resultado.get("enviado")), "motivo": resultado.get("motivo")}
    fila.detalle, fila.actualizado_en = d, ahora
    return {"dia": dia.isoformat(), "cuando": ahora.isoformat(), "enviado": d["enviado"],
            "motivo": d["motivo"], "intentos": d.get("intentos")}


# --- Las palabras ------------------------------------------------------------------

LIMITE = "límite de pérdida (stop)"
PIE = ("Cifras de la app, con su fuente y su hora (ET, la de Nueva York). No son una recomendación "
       "ni una predicción: compruébalas en tu broker antes de actuar.")


def _frase(texto: str | None) -> str:
    """Un motivo que puede traer ya su punto, terminado en uno solo."""
    return (texto or "motivo desconocido").strip().rstrip(".") + "."


def _aviso(titulo: str, cuerpo: str, asunto: str, texto: str) -> dict:
    """Lo que recibe `notify.avisar`: corto para el escritorio, entero por correo."""
    return {"titulo": titulo, "cuerpo": cuerpo[:240], "asunto": asunto, "texto": texto}


def _precio_frente(precio: float, nivel: float, moneda: str | None) -> str:
    """El precio junto a su stop sin cambiar de lado al escribirlo, como
    `precioFrente` en `avisos.ts`: 115,996 frente a 116 no es «116,00»."""
    if precio == nivel or fmt_precio(precio) != fmt_precio(nivel):
        return fmt_precio(precio, moneda)
    cifra = fmt_frente(precio, nivel)
    return f"{cifra}{ESPACIO_DURO}{moneda}" if moneda else cifra


def _de_donde(p: dict | None, ahora: datetime) -> str:
    """«cotización de Finnhub, 30 nov 2026, 10:14 ET». Sin fecha, se dice."""
    if not p:
        return "sin precio"
    fuente = etiqueta(p.get("fuente")) if p.get("fuente") else "fuente desconocida"
    de = f" de {etiqueta(p['proveedor'])}" if p.get("proveedor") else ""
    fecha = fmt_fecha(p["fecha"], hora=True, zona=ZONA_MERCADO) if p.get("fecha") else "sin fecha"
    viejo = ""
    if p.get("estado") == "viejo":
        edad = fmt_antiguedad(p.get("fecha"), ahora)
        viejo = f"; precio viejo{f' ({edad})' if p.get('fecha') else ''}: las fuentes fallaron"
    return f"{fuente}{de}, {fecha}{viejo}"


def _descripcion_del_stop(f: dict) -> str:
    if f.get("stop") is None:
        return "sin stop"
    if f.get("stop_fijado_al_abrir"):
        que = "fijado al abrir"
    elif f.get("stop_provisional") and f.get("stop_por_clase"):
        # Decisión de Victor (30 nov): ya no se congela, se recalcula con el histórico.
        que = ("provisional: el punto medio de su clase, porque no hay histórico con que medirlo; "
               "se recalcula cuando lo haya")
    elif f.get("stop_provisional"):
        que = "recalculado desde el coste (era provisional: al abrirla no había histórico)"
    elif f.get("stop_por_clase"):
        que = "recalculado desde el coste con el punto medio de su clase (no había histórico)"
    else:
        que = "recalculado desde el coste (no se fijó al abrir)"
    lotes = f.get("lotes") or 1
    if lotes > 1:
        que += f"; el más alto de sus {lotes} lotes"
    return que


def _frase_perforado(f: dict) -> str:
    precio, stop, moneda = f.get("precio"), f.get("stop"), f.get("moneda")
    cierre = " Tu regla dice vender."
    if precio is None or stop is None:
        return f"tu {LIMITE} está perforado.{cierre}"
    if precio < stop:
        return (f"cotiza a {_precio_frente(precio, stop, moneda)}, por debajo de tu {LIMITE} de "
                f"{fmt_precio(stop, moneda)}.{cierre}")
    if precio == stop:
        return f"cotiza a {fmt_precio(precio, moneda)}, justo en tu {LIMITE}.{cierre}"
    return f"tu {LIMITE} de {fmt_precio(stop, moneda)} está perforado.{cierre}"


def distancia_al_stop(precio, stop) -> str:
    """Cuánto falta (o cuánto se pasó), sin escribir como cero lo que no lo es."""
    if precio is None or stop is None:
        return "sin distancia al stop (falta " + ("el precio" if precio is None else "el stop") + ")"
    if precio < stop:
        return f"un {fmt_frente((stop - precio) / stop, 0, pct=True)} por debajo del stop"
    if precio == stop:
        return "justo en el stop"
    return f"le falta caer un {fmt_frente((precio - stop) / precio, 0, pct=True)} para tocar el stop"


def _bloque_de_stop(f: dict, ahora: datetime) -> list[str]:
    moneda = f.get("moneda")
    elegido = next((p for p in f.get("precios") or [] if p.get("precio") == f.get("precio")
                    and p.get("fuente") == f.get("precio_fuente")), None)
    lineas = [f"- {f['symbol']}: {_frase_perforado(f)}",
              f"  Precio: {fmt_precio(f.get('precio'), moneda)} ({_de_donde(elegido, ahora)}).",
              f"  Stop: {fmt_precio(f.get('stop'), moneda)}, {_descripcion_del_stop(f)}."]
    otros = [p for p in f.get("precios") or [] if p is not elegido]
    for p in otros:
        lineas.append(f"  También se miró: {fmt_precio(p.get('precio'), moneda)} ({_de_donde(p, ahora)}).")
    cotizacion = next((p for p in otros if p.get("fuente") == "cotizacion"), None)
    if f.get("precio_fuente") == "cierre_de_la_lista" and cotizacion and cotizacion.get("precio") is not None \
            and f.get("stop") is not None and not stop_perforado(cotizacion["precio"], f["stop"]):
        lineas.append(f"  La cotización de ahora ({fmt_precio(cotizacion['precio'], moneda)}) está por encima: "
                      "lo perfora el último cierre de la lista. Compruébalo en tu broker.")
    if f.get("precio_estado") == "viejo":
        lineas.append("  Es un precio viejo: compruébalo en tu broker antes de actuar.")
    return lineas


def aviso_de_stops_perforados(filas: list[dict], ahora: datetime) -> dict:
    simbolos = [f["symbol"] for f in filas]
    if len(filas) == 1:
        f = filas[0]
        titulo = f"Stop perforado: {f['symbol']}"
        cuerpo = f"{f['symbol']}: {_frase_perforado(f)}"
        asunto = f"Stop perforado: {f['symbol']} — tu regla dice vender"
    else:
        lista = ", ".join(simbolos[:6]) + ("…" if len(simbolos) > 6 else "")
        titulo = f"{len(filas)} stops perforados"
        cuerpo = f"{lista}: tu regla dice vender."
        asunto = f"{len(filas)} stops perforados: {lista} — tu regla dice vender"
    texto = [f"Revisión del {cuando_et(ahora)}.", ""]
    for f in filas:
        texto += _bloque_de_stop(f, ahora) + [""]
    texto += ["Cada stop perforado avisa una vez. Vuelve a avisar si el precio vuelve por encima del stop "
              "y lo perfora otra vez, o si cambias el stop.", "", PIE]
    return _aviso(titulo, cuerpo, asunto, "\n".join(texto))


def aviso_de_stops_sin_comprobar(filas: list[dict], ahora: datetime) -> dict:
    horas = int(ENFRIAMIENTO_SIN_COMPROBAR.total_seconds() // 3600)
    if len(filas) == 1:
        f = filas[0]
        titulo = f"Stop de {f['symbol']}: no se puede comprobar"
        cuerpo = (f"{f['seguidas']} revisiones seguidas sin poder comprobarlo. "
                  f"Motivo: {f.get('motivo') or 'desconocido'}")
        asunto = titulo
    else:
        nombres = ", ".join(f["symbol"] for f in filas[:6]) + ("…" if len(filas) > 6 else "")
        titulo = f"{len(filas)} stops no se pueden comprobar"
        cuerpo = f"{nombres}: llevan varias revisiones sin poder comprobarse."
        asunto = f"{titulo}: {nombres}"
    texto = [f"Revisión del {cuando_et(ahora)}.", ""]
    for f in filas:
        moneda = f.get("moneda")
        texto.append(f"- {f['symbol']}: {f['seguidas']} revisiones seguidas sin poder comprobar tu {LIMITE}. "
                     f"Motivo: {f.get('motivo') or 'desconocido'}.")
        if f.get("stop") is not None:
            texto.append(f"  Stop: {fmt_precio(f['stop'], moneda)}, {_descripcion_del_stop(f)}.")
        if f.get("precio") is not None:
            texto.append(f"  Último precio mirado: {fmt_precio(f['precio'], moneda)} "
                         f"({_de_donde(next(iter(f.get('precios') or []), None), ahora)}).")
        texto.append("")
    texto += ["No es «por encima del stop»: es que no se sabe. Compruébalo en tu broker. Si sigue igual, "
              f"se vuelve a avisar dentro de {horas} h; si se recupera, no hace falta hacer nada.", "", PIE]
    return _aviso(titulo, cuerpo[:240], asunto, "\n".join(texto))


def aviso_de_alertas(nuevas: list[dict], cotizaciones: dict[str, dict | None], ahora: datetime) -> dict:
    """Las alertas de precio que acaban de saltar. El escritorio, como siempre
    (`alertas.texto_de_aviso`); el correo, con la cotización de cada una."""
    titulo, cuerpo = al.texto_de_aviso(nuevas)
    if len(nuevas) == 1:
        asunto = f"Alerta de precio: {nuevas[0]['symbol']}"
    else:
        asunto = f"{len(nuevas)} alertas de precio han saltado: {cuerpo}"
    texto = [f"Revisión del {cuando_et(ahora)}.", ""]
    for n in nuevas:
        texto.append(f"- {n['veredicto']['motivo']}.")
        q = cotizaciones.get(n["symbol"])
        if q:
            de = f" de {etiqueta(q['source'])}" if q.get("source") else ""
            fecha = fmt_fecha(q["as_of"], hora=True, zona=ZONA_MERCADO) if q.get("as_of") else "sin fecha"
            texto.append(f"  Cotización{de}, {fecha}.")
        else:
            texto.append("  Precio guardado en la app (esta pasada no descargó: sin su fecha).")
    texto += ["", "Cada alerta avisa una sola vez. La tienes en Mi cartera › Posiciones.", "", PIE]
    return _aviso(titulo, cuerpo, asunto, "\n".join(texto))


def aviso_de_alertas_atascadas(atascadas: list[tuple[str, int, str | None]], ahora: datetime) -> dict:
    titulo, cuerpo = vigilancia.texto_de_aviso_de_error(atascadas)
    horas = int(vigilancia.ENFRIAMIENTO_AVISO_ERROR.total_seconds() // 3600)
    texto = [f"Revisión del {cuando_et(ahora)}.", ""]
    for sym, n, detalle in atascadas:
        texto.append(f"- {sym}: {n} revisiones seguidas sin poder comprobarla. Última causa: "
                     f"{detalle or 'desconocida'}.")
    texto += ["", "No es que no salte: es que no se sabe. Si sigue igual, se vuelve a avisar dentro de "
              f"{horas} h.", "", PIE]
    return _aviso(titulo, cuerpo, titulo, "\n".join(texto))


def aviso_de_prueba(ahora: datetime, conf: dict) -> dict:
    texto = [
        f"Correo de prueba de la vigilancia de Análisis Bursátil, {cuando_et(ahora)}.",
        "",
        "Si lo estás leyendo, los avisos de la app cerrada te llegarán aquí: stops que se perforan, "
        "alertas de precio que saltan y un resumen cada día laborable tras el cierre (desde las "
        f"{HORA_DEL_RESUMEN.isoformat(timespec='minutes')} ET).",
        "",
        f"Enviado por {conf.get('servidor')}:{conf.get('puerto')} con el usuario {conf.get('usuario')}.",
    ]
    return _aviso("Prueba de la vigilancia",
                  "Si ves esto, las notificaciones del escritorio funcionan.",
                  "Prueba de la vigilancia de Análisis Bursátil", "\n".join(texto))


# --- El resumen del día ---------------------------------------------------------------

def _linea_de_posicion(f: dict, cantidad: float | None, ahora: datetime) -> list[str]:
    moneda = f.get("moneda")
    estado = f.get("estado")
    if estado == "perforado":
        cabeza = f"- {f['symbol']} · STOP PERFORADO: {_frase_perforado(f)}"
    elif estado == "sin_comprobar":
        cabeza = f"- {f['symbol']} · SIN COMPROBAR: {f.get('motivo') or 'no se pudo comprobar'}."
    else:
        cabeza = f"- {f['symbol']} · {etiqueta(estado)} del stop."
    elegido = next((p for p in f.get("precios") or [] if p.get("precio") == f.get("precio")
                    and p.get("fuente") == f.get("precio_fuente")), None)
    precio, stop = f.get("precio"), f.get("stop")
    stop_texto = f"stop {fmt_precio(stop, moneda)}" if stop is not None else "sin stop"
    if precio is None:
        # Sin precio no hay ni distancia ni valor: se dice una vez, no tres guiones.
        return [cabeza, f"  Sin precio, así que tampoco distancia al stop ni valor · {stop_texto}."]
    if cantidad is None:
        valor = "valor: sin cantidad"
    else:
        importe = fmt_dinero(precio * cantidad, moneda)
        valor = f"valor {importe}{'' if moneda else ' (moneda desconocida)'} (cantidad: {fmt_num(cantidad, 6, ceros=False)})"
    detalle = (f"  Precio {fmt_precio(precio, moneda)} ({_de_donde(elegido, ahora)}) · "
               f"{stop_texto} · {distancia_al_stop(precio, stop)} · {valor}.")
    return [cabeza, detalle]


def resumen_del_dia(ahora: datetime, repaso: dict | None, cantidades: dict[str, float],
                    alertas_de_hoy: list[dict], alertas_sin_comprobar: list[dict], dia: dict,
                    alertas_activas: int) -> tuple[str, str]:
    """(asunto, texto) del correo de tras el cierre.

    `repaso`: el de esta pasada (o None si no se pudo hacer); `cantidades`, por
    símbolo (`posiciones_para_decidir`); `alertas_de_hoy`: [{symbol, motivo,
    cuando}]; `alertas_sin_comprobar`: [{symbol, motivo}]; `dia`: el registro del
    día (`del_dia`). Lo que falló o no se pudo comprobar va en su propia sección,
    siempre: «todo en orden» solo se escribe si se comprobó todo."""
    # El día de Nueva York, no el de UTC: a las 21:00 ET ya es mañana en UTC.
    fecha = fmt_fecha(dia_et(ahora))
    filas = list((repaso or {}).get("posiciones") or [])
    error = ((repaso or {}).get("error") if repaso is not None else
             "No se pudo repasar el stop de tus posiciones en esta pasada (el motivo está en el log).")
    perforados = [f for f in filas if f.get("estado") == "perforado"]
    sin_comprobar = [f for f in filas if f.get("estado") == "sin_comprobar"]
    fallos = dia.get("fallos_total") or 0
    avisos_fallidos = dia.get("avisos_fallidos_total") or 0

    partes = []
    if perforados:
        partes.append(f"{len(perforados)} {plural(len(perforados), 'stop perforado', 'stops perforados')}")
    if error:
        partes.append("stops sin repasar")
    elif sin_comprobar:
        partes.append(f"{len(sin_comprobar)} sin comprobar")
    if alertas_de_hoy:
        partes.append(f"{len(alertas_de_hoy)} {plural(len(alertas_de_hoy), 'alerta', 'alertas')}")
    if fallos or avisos_fallidos:
        n = fallos + avisos_fallidos
        partes.append(f"{n} {plural(n, 'fallo', 'fallos')}")
    hay_algo = bool(filas or cantidades or alertas_de_hoy)
    if partes:
        cola = ", ".join(partes)
    elif filas:
        cola = f"tus {len(filas)} posiciones por encima de su stop" if len(filas) > 1 else "tu posición por encima de su stop"
    else:
        cola = "sin posiciones ni alertas"
    asunto = f"Resumen del {fecha}: {cola}"

    texto = [f"Resumen de tu cartera tras el cierre del {fecha} (revisión del {cuando_et(ahora)}).", ""]
    if not hay_algo and not error:
        texto.append("No tienes posiciones abiertas y hoy no ha saltado ninguna alerta de precio"
                     + (f" ({alertas_activas} {plural(alertas_activas, 'activa vigilada', 'activas vigiladas')})."
                        if alertas_activas else "."))
    else:
        n = len(filas) if not error else len(cantidades)
        texto.append(f"POSICIONES ({n})")
        if error:
            texto.append(f"- {error}")
            texto += [f"- {s} · SIN COMPROBAR." for s in sorted(cantidades)]
        elif not filas:
            texto.append("- No tienes posiciones abiertas.")
        for f in filas:
            texto += _linea_de_posicion(f, cantidades.get(f["symbol"]), ahora)
        texto.append("")
        texto.append(f"ALERTAS DE PRECIO QUE SALTARON HOY ({len(alertas_de_hoy)})")
        if not alertas_de_hoy:
            texto.append("- Ninguna"
                         + (f" de tus {alertas_activas} activas." if alertas_activas > 1
                            else " (tienes 1 activa)." if alertas_activas == 1 else " (no tienes ninguna activa)."))
        for a in alertas_de_hoy:
            texto.append(f"- {a['motivo']} (saltó el {cuando_et(a['cuando'])}).")

    texto += ["", "LO QUE FALLÓ O NO SE PUDO COMPROBAR"]
    problemas = []
    if error:
        problemas.append(f"- Los stops: {error}")
    for f in sin_comprobar:
        problemas.append(f"- {f['symbol']} (stop): {f.get('motivo') or 'no se pudo comprobar'}.")
    for a in alertas_sin_comprobar:
        problemas.append(f"- {a['symbol']} (alerta): {a.get('motivo') or 'no se pudo comprobar'}.")
    antes = sorted(set(dia.get("sin_comprobar") or []) - {f"{f['symbol']} (stop)" for f in sin_comprobar}
                   - {f"{a['symbol']} (alerta)" for a in alertas_sin_comprobar})
    if antes:
        problemas.append(f"- En algún momento de hoy no se pudo comprobar: {', '.join(antes)} (ahora sí).")
    if fallos:
        ultimo = (dia.get("fallos") or [{}])[-1]
        problemas.append(f"- {fallos} {plural(fallos, 'fallo', 'fallos')} en las pasadas de hoy. El último, "
                         f"{cuando_et(ultimo.get('cuando'))}: {_frase(ultimo.get('motivo'))}")
    if avisos_fallidos:
        ultimo = (dia.get("avisos_fallidos") or [{}])[-1]
        problemas.append(f"- {avisos_fallidos} {plural(avisos_fallidos, 'aviso no se pudo', 'avisos no se pudieron')} "
                         f"enviar por correo. El último («{ultimo.get('que')}», {cuando_et(ultimo.get('cuando'))}): "
                         f"{_frase(ultimo.get('motivo'))}")
    pasadas, completas = dia.get("pasadas") or 0, dia.get("completas") or 0
    if completas == 0:
        problemas.append("- Hoy no se ha hecho ninguna revisión completa en horario de mercado: las alertas no se han "
                         "mirado (¿estaba el Mac apagado o dormido?).")
    texto += problemas or ["- Nada: todo se pudo comprobar."]
    tramo = ""
    if dia.get("primera") and dia.get("ultima"):
        tramo = (f" (la primera, {fmt_fecha(dia['primera'], hora=True, zona=ZONA_MERCADO)}; la última, "
                 f"{fmt_fecha(dia['ultima'], hora=True, zona=ZONA_MERCADO)})")
    texto += ["", f"Revisiones de hoy: {pasadas} {plural(pasadas, 'pasada', 'pasadas')}, {completas} "
              f"{plural(completas, 'completa', 'completas')}{tramo}.",
              "Este resumen se manda una vez cada día laborable, tras el cierre.", "", PIE]
    return asunto, "\n".join(texto)


def alertas_del_dia(filas, dia: date) -> tuple[list[dict], list[dict], int]:
    """De las filas (Alert, símbolo): las que saltaron `dia` (ET), las activas que
    no se pudieron comprobar en su última revisión, y cuántas hay activas."""
    from app.analysis import alertas as modulo_alertas

    hoy, rotas, activas = [], [], 0
    for alerta, symbol in filas:
        if alerta.active:
            activas += 1
        saltada = al.como_utc(alerta.triggered_at)
        if saltada is not None and dia_et(saltada) == dia:
            # El precio con que saltó no se guarda (solo cuándo): se dice la condición.
            condicion = alerta.condition or {}
            verbo = modulo_alertas.OPERADORES.get(condicion.get("op"), ("con una condición no reconocida",))[0]
            umbral = condicion.get("price")
            motivo = f"{symbol}: alerta «{verbo} {fmt_precio(umbral)}»" if umbral is not None else f"{symbol}: alerta"
            hoy.append({"symbol": symbol, "motivo": motivo, "cuando": saltada})
        if alerta.active and alerta.last_result in (modulo_alertas.SIN_PRECIO, modulo_alertas.ERROR):
            rotas.append({"symbol": symbol, "motivo": alerta.last_error})
    hoy.sort(key=lambda a: a["cuando"])
    return hoy, rotas, activas
