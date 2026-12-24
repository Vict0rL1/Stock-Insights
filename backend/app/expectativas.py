"""Seguimiento de expectativas: capturar ANTES, registrar lo real DESPUÉS, comparar.

La parte pura (comparar, clasificar, calibrar) está en
`app/analysis/expectativas.py`. Aquí vive lo que toca la base y las fuentes:

- **Capturar** las expectativas de un evento antes de que ocurra, de cada
  fuente por separado: el consenso del calendario de Finnhub, el guidance de la
  dirección ya extraído de un filing (IA, con cita verificada), el modelo
  interno de la app y los umbrales de la tesis. Capturar cuando el resultado ya
  se conoce se NIEGA: sería registrar como expectativa lo que ya se sabe.
- **Registrar** los resultados reales desde EDGAR, con su documento y fecha.
- **Evaluar** y **calibrar**, sin mezclar fuentes.
"""

from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import datos, desdoblamientos
from app import punto_en_el_tiempo as pit
from app.analisis_empresa import puntos_de_la_tesis
from app.analysis import expectativas as ev
from app.etiquetas import etiqueta
from app.formato import fmt_fecha
from app.db.models import (
    TIPOS_DE_EVENTO,
    TIPOS_DE_FUENTE,
    CatalystEvent,
    EarningsAnalysis,
    EventActual,
    Expectation,
    Instrument,
    Thesis,
    ThesisTrigger,
)
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.registro import log
from app.simbolos import misma_empresa

# Métricas de la tesis que se pueden contrastar con un trimestre. El resto de
# disparadores (crecimiento plurianual, noticias) queda «sin resolver».
METRICAS_TESIS_TRIMESTRALES = {"gross_margin", "operating_margin", "net_margin"}
INVERSO = {"lt": "gte", "lte": "gt", "gt": "lte", "gte": "lt"}

# El método del modelo interno va en el nombre de la fuente. La v1 estimaba «el
# siguiente trimestre al último conocido» aunque el evento fuera otro; desde la
# revisión 12 estima el del evento (`_fin_objetivo`). Una fila v1 de otro
# trimestre es inmutable y, con la restricción única (evento, métrica, tipo,
# fuente), bloqueaba la corregida al recapturar: la respuesta daba el trimestre
# nuevo y solo «ya_existian: 1», y la misma fuente quedaba con dos trimestres en
# el evento (revisión 13). El método corregido es otra fuente: fila nueva y
# legal, nada se actualiza. La calibración agrupa por `fuente_tipo`, así que v1
# y v2 siguen siendo «modelo interno»; la fila v1 de otro trimestre queda fuera
# de la lectura y de la calibración por `periodo_distinto`.
FUENTE_MODELO_INTERNO = "app: modelo interno v2"


# Quién puso la fecha de un evento: lo dice su descripción. No es una columna porque los
# eventos que ya hay solo tienen esto, y es lo que siempre escribió «Preparar».
DEL_CALENDARIO = "calendario de Finnhub"
DESCRIPCION_DEL_CALENDARIO = f"Resultados trimestrales ({DEL_CALENDARIO})"


class EventoConocido(Exception):
    """El resultado del evento ya se conoce, o puede conocerse: capturar ahora sería hacer trampa."""


def _iso(d) -> str | None:
    if d is None:
        return None
    if isinstance(d, datetime):
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()
    return str(d)


def _a_instante(valor) -> datetime:
    """Una marca de la fuente a datetime UTC. Un día solo, a su comienzo.

    Lo que no se puede fechar es un error, no «ahora»: «31/12/2026» se guardaba
    como el momento del registro en una fila inmutable (revisión 5)."""
    m = pit.marca(valor)
    if m is None:
        raise ValueError(f"fecha de la información ilegible: {valor!r} (usa AAAA-MM-DD o ISO con hora)")
    momento, instante = m
    # En UTC antes de guardar: SQLite pierde la zona, y «14:04+02:00» se releía
    # como las 14:04 UTC, dos horas después de su registro (revisión 6).
    return momento.astimezone(timezone.utc) if instante else datetime(momento.year, momento.month, momento.day,
                                                                       tzinfo=timezone.utc)


def serializar_evento(e: CatalystEvent) -> dict:
    return {"id": e.id, "symbol": e.symbol, "tipo": e.tipo, "periodo": e.periodo,
            "periodo_fin": e.periodo_fin, "fecha_prevista": e.fecha_prevista,
            "descripcion": e.descripcion, "creado_en": _iso(e.creado_en)}


def serializar_expectativa(x: Expectation) -> dict:
    return {"id": x.id, "metrica": x.metrica, "fuente_tipo": x.fuente_tipo, "fuente": x.fuente,
            "valor": x.valor, "bajo": x.bajo, "alto": x.alto, "operador": x.operador,
            "unidad": x.unidad, "informacion_hasta": _iso(x.informacion_hasta),
            "registrado_en": _iso(x.registrado_en), "detalle": x.detalle}


def serializar_real(r: EventActual) -> dict:
    return {"id": r.id, "metrica": r.metrica, "valor": r.valor, "unidad": r.unidad,
            "fuente": r.fuente, "publicado": r.publicado, "registrado_en": _iso(r.registrado_en),
            "detalle": r.detalle}


# --- Eventos -------------------------------------------------------------------


def crear_evento(session: Session, symbol: str, tipo: str, *, periodo: str | None = None,
                 periodo_fin: str | None = None, fecha_prevista: str | None = None,
                 descripcion: str | None = None, ahora: datetime | None = None) -> CatalystEvent:
    if tipo not in TIPOS_DE_EVENTO:
        raise ValueError(f"tipo de evento desconocido: {tipo}")
    for f in (periodo_fin, fecha_prevista):
        if f is not None:
            date.fromisoformat(f)  # ValueError si no es AAAA-MM-DD
    e = CatalystEvent(symbol=symbol.upper(), tipo=tipo, periodo=periodo, periodo_fin=periodo_fin,
                      fecha_prevista=fecha_prevista, descripcion=descripcion,
                      creado_en=ahora or datetime.now(timezone.utc))
    session.add(e)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ValueError(f"ya existe un evento {tipo} de {symbol} para {periodo}") from None
    return e


def _expectativas(session: Session, evento_id: int) -> list[Expectation]:
    return session.execute(select(Expectation).where(Expectation.event_id == evento_id)
                           .order_by(Expectation.id)).scalars().all()


def _reales(session: Session, evento_id: int) -> list[EventActual]:
    """Todas las filas guardadas. Para leer el evento, `reales_del_evento`."""
    return session.execute(select(EventActual).where(EventActual.event_id == evento_id)
                           .order_by(EventActual.id)).scalars().all()


def reales_del_evento(session: Session, evento: CatalystEvent) -> list[dict]:
    """Los resultados que de verdad son de su trimestre (`analysis/expectativas`)."""
    return ev.reales_del_evento(serializar_evento(evento),
                                [serializar_real(r) for r in _reales(session, evento.id)])[0]


def evento_de_resultados(session: Session, symbol: str, periodo: str | None, fecha: str | None) -> CatalystEvent | None:
    """El evento de resultados que ya existe para ese periodo. Sin periodo, el que esté
    a menos de medio trimestre: «sin periodo» casaba con el de cualquier trimestre."""
    eventos = session.execute(select(CatalystEvent).where(
        CatalystEvent.symbol == symbol, CatalystEvent.tipo == "earnings", CatalystEvent.periodo == periodo)
        .order_by(CatalystEvent.id.desc())).scalars().all()
    if periodo is not None:
        return eventos[0] if eventos else None
    return next((e for e in eventos if e.fecha_prevista and fecha
                 and abs((date.fromisoformat(e.fecha_prevista) - date.fromisoformat(fecha)).days)
                 <= ev.MEDIO_TRIMESTRE_DIAS), None)


def fecha_del_calendario(evento: CatalystEvent) -> bool:
    """¿Es la fecha una estimación del calendario (o no hay), y no la que escribió alguien?"""
    return evento.fecha_prevista is None or DEL_CALENDARIO in (evento.descripcion or "")


def actualizar_fecha(session: Session, evento: CatalystEvent, nueva: str | None, ahora: datetime) -> str | None:
    """Lleva el evento a la fecha que da hoy el calendario. Devuelve la anterior si cambió.

    Las fechas del calendario son estimadas y se mueven. Con la primera congelada, si
    la empresa se retrasaba una semana la app se negaba a capturar diciendo que el
    resultado «ya se conoce», y era falso; si se adelantaba, seguía aceptando como
    previsiones cosas anotadas con el resultado ya publicado (24 dic). La anterior
    queda escrita en `descripcion`. Con resultados registrados no se toca: la fecha
    es parte de lo que decide qué expectativas eran anteriores. La que escribió una
    persona tampoco: con «22 oct, confirmada por la empresa» y el calendario todavía en
    el 29, el evento pasaba al 29 y el 23 se volvían a aceptar expectativas, con los
    resultados publicados la víspera."""
    anterior = evento.fecha_prevista
    if (not nueva or nueva == anterior or not fecha_del_calendario(evento)
            or reales_del_evento(session, evento)):
        return None
    date.fromisoformat(nueva)  # ValueError si no es AAAA-MM-DD
    evento.fecha_prevista = nueva
    nota = (f"la fecha prevista era el {fmt_fecha(anterior)} hasta el {fmt_fecha(ahora)}" if anterior
            else f"fecha del {DEL_CALENDARIO}")
    evento.descripcion = f"{evento.descripcion or 'Resultados trimestrales'}; {nota}"
    session.commit()
    log("dato").info("%s: el evento %s pasa del %s al %s", evento.symbol, evento.id, anterior, nueva)
    return anterior


def resultado_conocido(session: Session, evento: CatalystEvent, ahora: datetime) -> str | None:
    """None si en `ahora` el resultado aún no se conoce; si no, el motivo.

    Solo se afirma que se conoce si consta. Una fecha que pasó no lo prueba: con la
    empresa retrasada del 22 oct al 5 nov, el día 23 se decía que el resultado «ya se
    sabe» con trece días por delante. Se niega igual, y se dice por qué."""
    reales = reales_del_evento(session, evento)
    corte = ev.corte_del_evento(serializar_evento(evento), reales)
    v = ev.validez_temporal({"registrado_en": ahora}, corte)
    if v["valida"]:
        return None
    if reales or pit.disponible_en(evento.fecha_prevista, ahora) is not True:
        return v["motivo"]
    motivo = f"la fecha prevista ({fmt_fecha(evento.fecha_prevista)}) ya pasó, así que el resultado puede conocerse ya"
    if fecha_del_calendario(evento):
        motivo += ". Si la empresa la ha retrasado, pulsa «Preparar próximos resultados», que busca la nueva"
    return motivo


def _guardar(session: Session, evento: CatalystEvent, x: dict, fuente_tipo: str, ahora: datetime,
             *, descargado: bool = False) -> bool:
    """Una expectativa nueva. False si ya estaba (misma métrica, fuente y tipo).

    `descargado`: la fuente se pidió durante la propia captura (el calendario)."""
    if fuente_tipo not in TIPOS_DE_FUENTE:
        raise ValueError(f"fuente desconocida: {fuente_tipo}")
    info = _a_instante(x.get("informacion_hasta") or ahora)
    # El consenso se descarga durante la propia captura y Finnhub lo fecha con la
    # hora de la descarga, después de `ahora`: comparar sin el margen común de lo
    # descargado durante el cálculo daba un 500 al pulsar «Capturar expectativas»
    # con la caché fría (revisión 4). Dentro del margen se guarda como conocido en
    # `ahora`: una expectativa nunca lleva información posterior a su registro.
    # Solo para lo descargado: una anotación a mano unos minutos en el futuro
    # sigue siendo un error (revisión 5).
    a_tiempo = pit.descargado_a_tiempo(info, ahora) if descargado else pit.disponible_en(info, ahora)
    if a_tiempo is False:
        raise ValueError("la información de la fuente no puede ser posterior a su registro")
    if pit.disponible_en(info, ahora) is False:
        info = _a_instante(ahora)
    fila = Expectation(
        event_id=evento.id, metrica=x["metrica"], fuente_tipo=fuente_tipo, fuente=x["fuente"][:96],
        valor=datos.numero(x.get("valor")), bajo=datos.numero(x.get("bajo")), alto=datos.numero(x.get("alto")),
        operador=x.get("operador"), unidad=x.get("unidad"), informacion_hasta=info,
        registrado_en=ahora, detalle=x.get("detalle"),
    )
    if fila.valor is None and fila.bajo is None and fila.alto is None:
        return False
    # Se comprueba antes de insertar: un rollback por la restricción única
    # deshacería también las expectativas ya añadidas en esta captura.
    existe = session.execute(select(Expectation.id).where(
        Expectation.event_id == evento.id, Expectation.metrica == fila.metrica,
        Expectation.fuente_tipo == fuente_tipo, Expectation.fuente == fila.fuente,
    )).first()
    if existe:
        return False
    session.add(fila)
    session.flush()
    return True


# --- Capturar antes ---------------------------------------------------------------


SIN_SABER_LA_ESCALA = "porque no se pudo comprobar si la acción se ha desdoblado"


def _trimestres(service, symbol: str, ahora: datetime, splits: list[dict] | None) -> list[dict]:
    """Los trimestres publicados, con el BPA en la escala de hoy: el del año anterior
    como se presentó daba, tras un 10×1, una estimación interna diez veces mayor.

    Sin las escisiones, como lo que se esperaba (`ev.en_la_escala_del_real`): dividido por
    la de FedEx, un BPA publicado de 5,00 se guardaba como 4,03 en una fila que no se
    corrige (revisión de las costuras, 24 dic)."""
    try:
        fin = desdoblamientos.ajustar_cuentas(
            service.get("financials", symbol=symbol), desdoblamientos.solo_desdoblamientos(splits))
    except (DataNotFoundError, AllProvidersFailedError):
        return []
    obtenido = fin.get("as_of")
    return [q for q in fin.get("quarters") or []
            if pit.disponible_en(q.get("filed_at"), ahora, obtenido) is not False]


def _indice_trimestral(periodo: str | None) -> int | None:
    """«2026-Q2» → un entero que sube de uno en uno por trimestre fiscal. Otra forma, None."""
    m = re.fullmatch(r"(\d{4})-Q([1-4])", (periodo or "").strip())
    return int(m.group(1)) * 4 + int(m.group(2)) - 1 if m else None


def _mas_trimestres(fin: date, n: int) -> date:
    """El cierre `n` trimestres después (o antes, con `n` negativo). Un cierre a fin
    de mes sigue a fin de mes: del 30 sept, tres meses después es el 31 dic, no el 30."""
    mes = fin.month + 3 * n
    ano = fin.year + (mes - 1) // 12
    mes = (mes - 1) % 12 + 1
    ultimo_dia = monthrange(ano, mes)[1]
    a_fin_de_mes = fin.day == monthrange(fin.year, fin.month)[1]
    return date(ano, mes, ultimo_dia if a_fin_de_mes else min(fin.day, ultimo_dia))


def _sale_en_la_fecha(evento: CatalystEvent, fin: str) -> bool:
    """¿Puede publicarse en la fecha prevista el trimestre que cierra en `fin`? Unos
    resultados salen dentro de los 120 días siguientes al cierre: uno que se llama igual y
    cerró un año antes es otro. El calendario puede nombrar el ejercicio por otro año que
    EDGAR (Home Depot, que lo llama por el año en que empieza). Sin fecha, no se sabe."""
    if not evento.fecha_prevista:
        return True
    return 0 <= (date.fromisoformat(evento.fecha_prevista) - date.fromisoformat(fin)).days <= ev.MAXIMO_DESDE_EL_CIERRE_DIAS


def _fin_objetivo(evento: CatalystEvent, trimestres: list[dict]) -> str | None:
    """El cierre del trimestre que publica el evento: el que el modelo interno estima.

    Antes era siempre «el siguiente al último conocido», sin mirar el periodo del
    evento. Con el último publicado en 2025-Q4 (el 2026-Q1 sin publicar todavía) y
    el evento de 2026-Q2, el modelo estimó el trimestre que cierra el 31 mar y la
    pantalla lo comparó con el real de junio (revisión 12, visual). Ahora se
    cuentan los trimestres fiscales que separan el último conocido del periodo del
    evento; sin un periodo legible, el último cierre anterior a la fecha prevista.
    Sin ninguna de las dos cosas no se sabe qué trimestre es, y no se supone."""
    return _objetivo(evento, trimestres)[0]


def _objetivo(evento: CatalystEvent, trimestres: list[dict]) -> tuple[str | None, str | None]:
    """(`_fin_objetivo`, y si no lo hay, por qué). Con fecha prevista pero sin que
    cierre otro trimestre antes, `sin_fuente` decía «sin periodo legible ni fecha
    prevista», que era falso: la fecha estaba (revisión 13). Sin trimestres, el
    motivo es de quien llama («no hay trimestres suficientes»)."""
    if evento.periodo_fin:
        return evento.periodo_fin, None
    conocido = next((q for q in trimestres if q.get("periodo") == evento.periodo), None)
    if conocido and _sale_en_la_fecha(evento, conocido["end_date"]):
        return conocido["end_date"], None
    if not trimestres:
        return None, None
    ultimo = trimestres[-1]
    fin = date.fromisoformat(ultimo["end_date"])
    desde, hasta = _indice_trimestral(ultimo.get("periodo")), _indice_trimestral(evento.periodo)
    if desde is not None and hasta is not None:
        contado = _mas_trimestres(fin, hasta - desde).isoformat()
        if _sale_en_la_fecha(evento, contado):
            return contado, None
    if evento.fecha_prevista:
        limite = date.fromisoformat(evento.fecha_prevista)
        n = 0
        while _mas_trimestres(fin, n + 1) <= limite:
            n += 1
        if n:
            return _mas_trimestres(fin, n).isoformat(), None
        # Con n = 0 el evento llega antes de que cierre otro trimestre: publicaría
        # uno ya conocido, y eso no se estima.
        cual = f"{ultimo['periodo']}, que cierra el" if ultimo.get("periodo") else "el que cierra el"
        return None, (
            f"no se estima: la fecha prevista ({fmt_fecha(limite)}) es anterior al cierre del trimestre "
            f"siguiente al último publicado ({cual} {fmt_fecha(fin)}), así que el evento publicaría uno ya conocido"
        )
    if hasta is not None:
        return None, (
            "no se sabe qué trimestre publica el evento (el último trimestre publicado no trae un periodo "
            "legible con que contar hasta el del evento, y el evento no tiene fecha prevista)"
        )
    return None, "no se sabe qué trimestre publica el evento (sin periodo legible ni fecha prevista)"


def _objetivo_guardado(x: Expectation) -> date | None:
    """El cierre del trimestre que estimó una fila del modelo interno, si lo dice."""
    try:
        return date.fromisoformat(str((x.detalle or {}).get("trimestre_objetivo_fin"))[:10])
    except ValueError:
        return None


# Cuánto se busca alrededor de la fecha prevista. Primero cerca, que es lo normal; si
# la empresa no está, más lejos: movió la fecha. (Finnhub recorta las respuestas largas
# en plena temporada: pedir siempre la ventana ancha perdería filas que hoy llegan.)
VENTANAS_DEL_CALENDARIO = (3, 10)


# Cuántos días hacia delante se buscan los próximos resultados: un trimestre.
DIAS_HACIA_DELANTE = 90


def periodo_del_calendario(fila: dict) -> str | None:
    return f"{fila['year']}-Q{fila['quarter']}" if fila.get("year") and fila.get("quarter") else None


def _suyas(cal: dict, symbol: str) -> list[dict]:
    """Las filas de la empresa, esté escrita «BRK-B» o «BRK.B» (Finnhub)."""
    return [f for f in cal.get("events") or [] if f.get("date") and misma_empresa(f.get("symbol"), symbol)]


def proximos_del_calendario(service, symbol: str, hoy: date, dias: int = DIAS_HACIA_DELANTE) -> tuple[list[dict], dict]:
    """(las presentaciones de la empresa de hoy en adelante, la respuesta del calendario)."""
    cal = service.get("earnings_calendar", start=hoy.isoformat(), end=(hoy + timedelta(days=dias)).isoformat())
    return _suyas(cal, symbol), cal


def _en_el_calendario(service, evento: CatalystEvent, ahora: datetime) -> tuple[dict | None, dict | None, str | None]:
    """(fila del evento, respuesta del calendario, por qué no hay fila)."""
    prevista = date.fromisoformat(evento.fecha_prevista)

    def lejos(fila: dict) -> int:
        return abs((date.fromisoformat(fila["date"]) - prevista).days)

    try:
        for dias in VENTANAS_DEL_CALENDARIO:
            desde, hasta = ev.ventana(evento.fecha_prevista, dias)
            cal = service.get("earnings_calendar", start=desde, end=hasta)
            filas = _suyas(cal, evento.symbol)
            if filas:
                return min(filas, key=lejos), cal, None
        # Más de diez días movida: se busca hacia delante, como «Preparar» (con sus mismos
        # parámetros, para aprovechar su copia). Tan lejos cabe ya el trimestre siguiente:
        # solo vale la del mismo periodo o, sin periodo, la de este trimestre.
        filas, cal = proximos_del_calendario(service, evento.symbol, ahora.date())
        filas = [f for f in filas if (periodo_del_calendario(f) == evento.periodo if evento.periodo
                                      else lejos(f) <= ev.MEDIO_TRIMESTRE_DIAS)]
        if filas:
            return min(filas, key=lejos), cal, None
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        return None, None, f"consenso: {exc}"[:200]
    return None, cal, "consenso: la empresa no aparece en el calendario para esas fechas"


def _comprobar_que_no_se_conoce(session: Session, evento: CatalystEvent, fila: dict | None, ahora: datetime,
                                sobre_la_fecha: str | None) -> None:
    """`EventoConocido` si el resultado ya se conoce o puede conocerse. Ante la duda no se
    captura: la fila no se podría corregir."""
    consta = bool(reales_del_evento(session, evento))
    if fila and (fila.get("eps_actual") is not None or fila.get("revenue_actual") is not None):
        motivo, consta = f"el calendario ya trae el resultado real ({fmt_fecha(fila['date'])})", True
    else:
        motivo = resultado_conocido(session, evento, ahora)
        if motivo is None and fila and pit.disponible_en(fila["date"], ahora) is not False:
            motivo = f"según el calendario, los resultados son del {fmt_fecha(fila['date'])} y pueden conocerse ya"
    if motivo:
        raise EventoConocido(" ".join(filter(None, [
            f"No se capturan expectativas: {motivo}.",
            f"Registrarlas ahora {'sería' if consta else 'podría ser'} anotar como expectativa algo que ya se sabe.",
            sobre_la_fecha])))


def capturar(session: Session, service, evento: CatalystEvent, ahora: datetime | None = None, *,
             del_calendario: tuple[dict, dict] | None = None) -> dict:
    """Registra lo que cada fuente espera del evento, si todavía no ha ocurrido.

    `del_calendario`: (fila, respuesta) si quien llama ya la ha buscado."""
    ahora = ahora or datetime.now(timezone.utc)
    fila = cal = sin_calendario = fecha_anterior = aviso_fecha = None
    if evento.tipo == "earnings" and not reales_del_evento(session, evento):
        # Antes de decidir si ya se conoce: la fecha de hoy del calendario, no la del
        # día en que se creó el evento.
        if del_calendario:
            fila, cal = del_calendario
        elif evento.fecha_prevista:
            fila, cal, sin_calendario = _en_el_calendario(service, evento, ahora)
        if fila:
            fecha_anterior = actualizar_fecha(session, evento, fila["date"], ahora)
            if evento.fecha_prevista != fila["date"]:
                aviso_fecha = (f"La fecha de este evento, el {fmt_fecha(evento.fecha_prevista)}, la escribiste tú y no se "
                               f"cambia; el calendario de resultados dice el {fmt_fecha(fila['date'])}.")
    movida = (f"La fecha prevista ha pasado del {fmt_fecha(fecha_anterior)} al {fmt_fecha(evento.fecha_prevista)}, "
              "la que da hoy el calendario." if fecha_anterior else None)
    _comprobar_que_no_se_conoce(session, evento, fila, ahora, movida or aviso_fecha)
    registradas, ya, sin = [], 0, []
    escala = desdoblamientos.consultar(service, evento.symbol)
    trimestres = _trimestres(service, evento.symbol, ahora, escala.splits)

    def anotar(x: dict, tipo: str):
        nonlocal ya
        if tipo in ("consenso", "guidance"):
            # Las fuentes de fuera pasan por la comprobación de escala: un
            # consenso en miles se leería como una sorpresa del 99 %.
            cifra = ev.comprobar_escala(x, trimestres)
            if cifra["estado"] == "dudosa":
                # Con su etiqueta: «eps_diluted» salía en crudo en «Sin fuente» (revisión 5).
                sin.append(f"{etiqueta(tipo)}: {etiqueta(x['metrica'])} con escala dudosa, no se registra: "
                           f"{cifra['motivo']}")
                return
            x = {**x, "detalle": {**(x.get("detalle") or {}), "escala": cifra}}
        if _guardar(session, evento, x, tipo, ahora, descargado=True):
            registradas.append({"metrica": x["metrica"], "fuente_tipo": tipo, "fuente": x["fuente"]})
        else:
            ya += 1

    # 1) Consenso (Finnhub, calendario de resultados).
    if sin_calendario:
        sin.append(sin_calendario)
    elif fila:
        for metrica, campo in (("eps_diluted", "eps_estimate"), ("revenue", "revenue_estimate")):
            if datos.numero(fila.get(campo)) is not None:
                anotar({"metrica": metrica, "valor": fila[campo], "unidad": ev.METRICAS[metrica]["unidad"],
                        "fuente": "finnhub: calendario de resultados", "informacion_hasta": cal.get("as_of"),
                        "detalle": {"campo": campo, "fecha_evento": fila.get("date")}}, "consenso")

    # 2) Guidance de la dirección (extraído por IA de un filing, cita verificada).
    if evento.periodo:
        extracciones = [
            {"datos": r.datos, "form_type": r.form_type, "accession_no": r.accession_no,
             "filed_at": r.filed_at, "model": r.model, "source_url": r.source_url}
            for r in session.execute(
                select(EarningsAnalysis).where(EarningsAnalysis.symbol == evento.symbol,
                                               EarningsAnalysis.kind == "extraccion")
                .order_by(EarningsAnalysis.filed_at.desc())
            ).scalars()
            if pit.disponible_en(r.filed_at, ahora) is not False
        ]
        g = ev.guidance_como_expectativas(extracciones, evento.periodo)
        for x in g["expectativas"]:
            anotar(x, "guidance")
        if not g["expectativas"]:
            sin.append("guidance: ninguna previsión verificada para este periodo en los reportes ya analizados")

    # 3) Modelo interno (determinista).
    fin, sin_objetivo = _objetivo(evento, trimestres)
    internas = ev.estimacion_interna(trimestres, fin) if fin else []
    previas = [x for x in _expectativas(session, evento.id) if x.fuente_tipo == "modelo_interno"]
    if not escala.al_dia and any(x["metrica"] == "eps_diluted" for x in internas):
        # Sale del BPA de hace un año: tras un 10×1 que no se sabe, diez veces mayor.
        internas = [x for x in internas if x["metrica"] != "eps_diluted"]
        sin.append(f"modelo interno: el {etiqueta('eps_diluted')} no se estima, {SIN_SABER_LA_ESCALA}")
    for x in internas:
        if not _anotar_modelo(x, fin, [p for p in previas if p.metrica == x["metrica"]], sin):
            ya += 1
            continue
        anotar({**x, "fuente": FUENTE_MODELO_INTERNO,
                "informacion_hasta": trimestres[-1].get("filed_at") if trimestres else ahora,
                "detalle": {**x["detalle"], "trimestre_objetivo_fin": fin}}, "modelo_interno")
    if trimestres and fin is None:
        sin.append(f"modelo interno: {sin_objetivo}")
    elif not internas:
        sin.append("modelo interno: no hay trimestres suficientes para estimar")

    # 4) Reglas de la tesis: lo que la tesis exige del trimestre.
    for x in _reglas_de_tesis(session, evento.symbol, trimestres, ahora):
        anotar(x, "reglas")

    session.commit()
    log("calculo").info("%s: %d expectativas capturadas para el evento %s", evento.symbol, len(registradas), evento.id)
    return {"registradas": registradas, "ya_existian": ya, "sin_fuente": sin, "trimestre_objetivo_fin": fin,
            "fecha_prevista": evento.fecha_prevista, "fecha_anterior": fecha_anterior, "aviso_fecha": aviso_fecha}


def _anotar_modelo(x: dict, fin: str, previas: list[Expectation], sin: list[str]) -> bool:
    """¿Se registra esta estimación del modelo interno? Una por métrica y trimestre:
    si ya hay una del mismo trimestre (de esta versión o de la v1, que con el
    trimestre bien elegido calculaba lo mismo), no se duplica, o el evento
    contaría dos veces en la calibración del modelo. Si la que hay es de otro
    trimestre, se registra aparte con `FUENTE_MODELO_INTERNO` y se dice: antes la
    respuesta solo contaba «ya_existian: 1» (revisión 13)."""
    objetivo = date.fromisoformat(fin)
    nombre = etiqueta(x["metrica"])
    otras = []
    for p in previas:
        guardado = _objetivo_guardado(p)
        if guardado is None:
            # No dice qué trimestre estimó: no se puede comprobar si es este.
            sin.append(f"modelo interno: {nombre} ya tiene una estimación guardada («{p.fuente}») que no dice "
                       "qué trimestre estimó; no se registra otra")
            return False
        if abs((guardado - objetivo).days) <= ev.MEDIO_TRIMESTRE_DIAS:
            return False
        otras.append((p, guardado))
    for p, guardado in otras:
        if p.fuente == FUENTE_MODELO_INTERNO:
            sin.append(f"modelo interno: {nombre} ya tiene una estimación «{p.fuente}» del trimestre que cierra el "
                       f"{fmt_fecha(guardado)}, no del que publica el evento ({fmt_fecha(objetivo)}); con la misma "
                       "fuente no cabe otra, no se registra")
            return False
    for p, guardado in otras:
        sin.append(f"modelo interno: la estimación de {nombre} guardada con «{p.fuente}» es del trimestre que cierra "
                   f"el {fmt_fecha(guardado)}, no del que publica el evento ({fmt_fecha(objetivo)}): se conserva "
                   f"(la lectura la deja fuera) y la de este trimestre se registra aparte, con «{FUENTE_MODELO_INTERNO}»")
    return True


def _reglas_de_tesis(session: Session, symbol: str, trimestres: list[dict], ahora: datetime) -> list[dict]:
    inst = session.execute(select(Instrument).where(Instrument.symbol == symbol)).scalar_one_or_none()
    if inst is None:
        return []
    salida = []
    ultimo = trimestres[-1] if trimestres else {}
    for tesis in session.execute(select(Thesis).where(Thesis.instrument_id == inst.id)).scalars():
        if pit.disponible_en(tesis.created_at, ahora) is False:
            continue
        # Los que existían en `ahora`: creados ya y sin quitar (un punto quitado
        # después seguía siendo la regla de entonces; decisión de Victor, 30 nov).
        for t in puntos_de_la_tesis(session, tesis.id, ahora):
            if not t.activo:
                continue
            cfg = t.config or {}
            if t.kind != "metrica" or cfg.get("metrica") not in METRICAS_TESIS_TRIMESTRALES or cfg.get("op") not in INVERSO:
                continue
            metrica = cfg["metrica"]
            num = {"gross_margin": "gross_profit", "operating_margin": "operating_income", "net_margin": "net_income"}[metrica]
            previo = (datos.numero(ultimo.get(num)) / datos.numero(ultimo.get("revenue"))
                      if datos.numero(ultimo.get(num)) is not None and datos.numero(ultimo.get("revenue")) else None)
            salida.append({
                "metrica": metrica, "operador": INVERSO[cfg["op"]], "valor": cfg.get("umbral"),
                "unidad": "fracción", "fuente": f"tesis #{tesis.id}, punto #{t.id}",
                "informacion_hasta": ahora,
                "detalle": {"descripcion": t.descripcion, "trigger_id": t.id, "tesis_id": tesis.id,
                            "valor_previo": previo, "periodo_previo": ultimo.get("periodo"),
                            "nota": "la tesis se invalida si la métrica cruza el umbral; esto es lo que exige"},
            })
    return salida


def registrar_manual(session: Session, evento: CatalystEvent, x: dict, ahora: datetime | None = None) -> bool:
    """Una expectativa del usuario (KPI sectoriales, variables de la tesis...)."""
    ahora = ahora or datetime.now(timezone.utc)
    motivo = resultado_conocido(session, evento, ahora)
    if motivo:
        raise EventoConocido(f"No se registra: {motivo}.")
    nueva = _guardar(session, evento, {**x, "detalle": {**(x.get("detalle") or {}), "generado_por": "usuario"}},
                     x.get("fuente_tipo") or "usuario", ahora)
    session.commit()
    return nueva


# --- Registrar después ----------------------------------------------------------------


def _trimestre_del_evento(evento: CatalystEvent, trimestres: list[dict]) -> dict | None:
    """El trimestre publicado que corresponde al evento, o None si aún no lo está
    (`ev.es_el_trimestre_del_evento`). Entre los que encajan por fechas, el que lleve
    su periodo; si ninguno, el último: la etiqueta de Finnhub y la de EDGAR no
    siempre coinciden (el Q4 de HD), y exigirla dejaría el evento sin registrar."""
    e = serializar_evento(evento)
    suyos = [q for q in trimestres if ev.es_el_trimestre_del_evento(
        e, periodo=q.get("periodo"), cierre=q.get("end_date"), publicado=q.get("filed_at"))]
    return next((q for q in suyos if q.get("periodo") == evento.periodo), suyos[-1] if suyos else None)


def registrar_reales(session: Session, service, evento: CatalystEvent, ahora: datetime | None = None) -> dict:
    """Los resultados del trimestre desde EDGAR, cada uno con su documento."""
    ahora = ahora or datetime.now(timezone.utc)
    escala = desdoblamientos.consultar(service, evento.symbol)
    trimestres = _trimestres(service, evento.symbol, ahora, escala.splits)
    q = _trimestre_del_evento(evento, trimestres)
    if q is None:
        return {"registrados": [], "motivo": (
            "Todavía no hay nada que registrar: el trimestre del evento aún no está publicado en EDGAR. El 10-Q o el "
            "10-K puede llegar días o semanas después de la nota de resultados.")}
    fuentes = q.get("fuentes") or {}

    def linaje(*campos):
        return {c: fuentes.get(c) for c in campos if fuentes.get(c)}

    rev, gp, oi, ni = (datos.numero(q.get(c)) for c in ("revenue", "gross_profit", "operating_income", "net_income"))
    cfo, capex = datos.numero(q.get("cfo")), datos.numero(q.get("capex"))
    eps = datos.numero(q.get("eps_diluted"))
    valores = {
        "revenue": (rev, linaje("revenue")),
        "eps_diluted": (eps, linaje("eps_diluted")),
        "gross_margin": (gp / rev if gp is not None and rev else None, linaje("gross_profit", "revenue")),
        "operating_margin": (oi / rev if oi is not None and rev else None, linaje("operating_income", "revenue")),
        "net_income": (ni, linaje("net_income")),
        "fcf": (cfo - capex if cfo is not None and capex is not None else None, linaje("cfo", "capex")),
    }
    accn = (fuentes.get("revenue") or {}).get("accn") or "?"
    ya = {(m, f) for m, f in session.execute(
        select(EventActual.metrica, EventActual.fuente).where(EventActual.event_id == evento.id)).all()}
    # Con el BPA, los desdoblamientos del último año y medio: lo que haga falta para
    # llevar a su escala lo que se esperaba (`ev.en_la_escala_del_real`). Sin saberlos (o con
    # una copia vieja, que puede ser de antes), el BPA no se guarda todavía: la fila es
    # inmutable, y un consenso de 4,90 frente a un 0,50 publicado tras un 10×1 se quedaba en
    # «−90 %, por debajo», también en la calibración. Sin fila, la próxima vez se guarda bien.
    recientes = [s for s in escala.splits or [] if str(s.get("fecha")) > (ahora - timedelta(days=540)).date().isoformat()]
    registrados, pendiente = [], None
    for metrica, (valor, lin) in valores.items():
        if valor is None or (metrica, f"edgar {accn}") in ya:
            continue
        if metrica == "eps_diluted" and not escala.al_dia:
            pendiente = (f"El {etiqueta(metrica)} no se ha registrado todavía, {SIN_SABER_LA_ESCALA} desde que se "
                         "anotaron las expectativas: vuelve a pulsar «Registrar resultados» dentro de un cuarto de hora.")
            continue
        fila = EventActual(event_id=evento.id, metrica=metrica, valor=valor,
                           unidad=ev.METRICAS[metrica]["unidad"], fuente=f"edgar {accn}",
                           publicado=str(q.get("filed_at") or "")[:10] or ahora.date().isoformat(),
                           registrado_en=ahora,
                           detalle={"periodo": q.get("periodo"), "periodo_fin": q.get("end_date"), "linaje": lin,
                                    "metodo": "cociente de partidas del trimestre" if "margin" in metrica else None,
                                    **({"desdoblamientos": recientes} if metrica == "eps_diluted" else {})})
        session.add(fila)
        registrados.append(metrica)

    guia = _direccion_del_guidance(session, evento, ahora)
    if guia is not None and ("guidance", guia["fuente"]) not in ya:
        session.add(EventActual(event_id=evento.id, metrica="guidance", valor=None, unidad=None,
                                fuente=guia["fuente"], publicado=guia["publicado"], registrado_en=ahora,
                                detalle=guia["detalle"]))
        registrados.append("guidance")
    session.commit()
    return {"registrados": registrados, "trimestre": q.get("periodo"), "publicado": q.get("filed_at"),
            "pendiente": pendiente}


DIAS_DE_LOS_REPORTES = 60


def _direccion_del_guidance(session: Session, evento: CatalystEvent, ahora: datetime) -> dict | None:
    """¿Subió, bajó o se mantuvo el guidance? De la comparación entre trimestres
    ya hecha: cifras extraídas por IA con cita, variación calculada por código."""
    if not evento.fecha_prevista:
        return None
    prevista = date.fromisoformat(evento.fecha_prevista)
    desde = (prevista - timedelta(days=ev.ANTICIPO_DIAS)).isoformat()
    # Hasta antes de los resultados siguientes: el 10-K de enero llega a primeros de
    # marzo, y la nota del trimestre siguiente, a mediados de abril.
    hasta = (prevista + timedelta(days=DIAS_DE_LOS_REPORTES)).isoformat()
    comparaciones = session.execute(
        select(EarningsAnalysis).where(EarningsAnalysis.symbol == evento.symbol,
                                       EarningsAnalysis.kind == "comparacion",
                                       EarningsAnalysis.filed_at >= desde, EarningsAnalysis.filed_at <= hasta)
        .order_by(EarningsAnalysis.filed_at)
    ).scalars().all()
    # La primera que diga algo del guidance: la del 8-K puede no traer variaciones y la
    # del 10-Q sí; antes se miraba solo la primera y se daba por «sin guidance».
    comp, variaciones = None, []
    for c in comparaciones:
        variaciones = [v for v in (c.datos or {}).get("variaciones_calculadas") or [] if v.get("direccion")]
        if variaciones and pit.disponible_en(c.filed_at, ahora) is not False:
            comp = c
            break
    if comp is None:
        return None
    dirs = {v["direccion"] for v in variaciones}
    direccion = "mixta" if {"sube", "baja"} <= dirs else "baja" if "baja" in dirs else "sube" if "sube" in dirs else "se_mantiene"
    return {
        "fuente": f"{comp.form_type} {comp.accession_no}",
        "publicado": comp.filed_at,
        "detalle": {"direccion": direccion, "variaciones": variaciones,
                    "generado_por": "ia (cifras extraídas con cita verificada) + variación calculada por código"},
    }


# --- Evaluar y calibrar -------------------------------------------------------------------


def _sabido(fila_en, ahora: datetime | None) -> bool:
    """¿Estaba registrado en `ahora`? Sin `ahora` (la lectura de hoy), todo.
    Lo que no se puede probar no cuenta, como el efectivo (auditoría, A4)."""
    return ahora is None or pit.disponible_en(fila_en, ahora) is True


def _regla_vigente(session: Session, x: Expectation, disparadores: list[dict], ahora: datetime | None) -> bool:
    """¿Sigue en pie el punto de tesis del que salió esta regla?

    Las reglas se capturan en filas que no se borran, así que un punto quitado, o el
    de una tesis borrada, seguía saliendo «invalidado» y la ficha lo contaba como
    «punto de invalidación cruzado» de la tesis de hoy (24 dic); con SQLite reutilizando
    el id, de una tesis que nunca lo tuvo. Con `ahora` manda la fila del punto y no la
    de su tesis: en la reconstrucción de cuando existía, sigue.

    Hasta la migración 0013 quitar un punto borraba la fila, y borrar la tesis lo dejaba
    huérfano: que no está hoy se sabe, y desde cuándo, no. La ficha de hoy pregunta con
    su `ahora` y los daba por vigentes. De un día pasado se siguen enseñando: ante la
    duda, avisar."""
    punto = (x.detalle or {}).get("trigger_id")
    if x.fuente_tipo != "reglas" or punto is None or punto in {d["id"] for d in disparadores}:
        return True
    if ahora is None:
        return False
    fila = session.get(ThesisTrigger, punto)
    if fila is not None and not pit.existia_en(fila.created_at, fila.borrado_en, ahora):
        return False
    if fila is not None and fila.borrado_en is not None:
        return True
    return pit.dia_utc(ahora) < datetime.now(timezone.utc).date()


def evaluar(session: Session, evento: CatalystEvent, ahora: datetime | None = None) -> dict:
    """El evento frente a sus expectativas. Con `ahora`, solo lo registrado
    entonces: el resumen de un análisis del 1 de noviembre leía el guidance
    anotado el 5 y contaba expectativas del 10 (revisión de A4)."""
    inst = session.execute(select(Instrument).where(Instrument.symbol == evento.symbol)).scalar_one_or_none()
    disparadores = []
    if inst is not None:
        for tesis in session.execute(select(Thesis).where(Thesis.instrument_id == inst.id)).scalars():
            if not _sabido(tesis.created_at, ahora):
                continue
            # Los de entonces, incluidos los que se quitaron después; hoy, los no quitados.
            disparadores += [{"id": t.id, "descripcion": t.descripcion, "tesis_id": tesis.id}
                             for t in puntos_de_la_tesis(session, tesis.id, ahora)]
    return ev.evaluar_evento(
        serializar_evento(evento),
        [serializar_expectativa(x) for x in _expectativas(session, evento.id)
         if _sabido(x.registrado_en, ahora) and _regla_vigente(session, x, disparadores, ahora)],
        [serializar_real(r) for r in _reales(session, evento.id) if _sabido(r.registrado_en, ahora)],
        disparadores,
    )


def calibracion(session: Session, symbol: str | None = None) -> dict:
    """Calibración de cada fuente con TODOS los eventos ya resueltos."""
    q = select(CatalystEvent)
    if symbol:
        q = q.where(CatalystEvent.symbol == symbol.upper())
    pares, otro_trimestre = [], 0
    for e in session.execute(q).scalars():
        reales = reales_del_evento(session, e)
        if not reales:
            continue
        corte = ev.corte_del_evento(serializar_evento(e), reales)
        por_metrica = {}
        for r in sorted(reales, key=lambda r: str(r["publicado"])):
            por_metrica.setdefault(r["metrica"], r)
        for x in _expectativas(session, e.id):
            sx = serializar_expectativa(x)
            if x.fuente_tipo == "reglas" or not ev.validez_temporal(sx, corte)["valida"]:
                continue
            # Una estimación de otro trimestre no dice nada de quien la hizo: el
            # modelo interno «fallaba» un 25 % comparando su Q1 con el real del Q2
            # (revisión 12, visual). Las filas viejas no se corrigen (son
            # inmutables); se dejan fuera y se cuentan.
            if ev.periodo_distinto(sx, por_metrica.get(x.metrica)) is not None:
                otro_trimestre += 1
                continue
            real = (por_metrica.get(x.metrica) or {}).get("valor")
            sx = ev.en_la_escala_del_real(sx, por_metrica.get(x.metrica))
            valor, bajo, alto = sx["valor"], sx["bajo"], sx["alto"]
            esperado = valor if valor is not None else (
                (bajo + alto) / 2 if bajo is not None and alto is not None else (bajo if bajo is not None else alto))
            pares.append({"symbol": e.symbol, "metrica": x.metrica, "fuente_tipo": x.fuente_tipo,
                          "esperado": esperado, "real": real})
    return {**ev.calibrar(pares), "excluidos_otro_trimestre": otro_trimestre}


def resumen_para_analisis(session: Session, symbol: str, ahora: datetime) -> dict:
    """El último evento resuelto y el próximo pendiente, para el análisis de empresa.
    Solo lo conocido en `ahora`."""
    eventos = session.execute(select(CatalystEvent).where(CatalystEvent.symbol == symbol)
                              .order_by(CatalystEvent.fecha_prevista.desc(), CatalystEvent.id.desc())).scalars().all()
    ultimo, proximo = None, None
    for e in eventos:
        if pit.disponible_en(e.creado_en, ahora) is False:
            continue
        reales = [r for r in reales_del_evento(session, e) if _sabido(r["registrado_en"], ahora)]
        if reales and ultimo is None:
            lectura = evaluar(session, e, ahora)
            consenso = next((c for c in lectura["por_fuente"].get("consenso") or [] if c["metrica"] == "revenue"), None)
            ultimo = {
                "evento": serializar_evento(e),
                "clasificacion": lectura["clasificacion"],
                "impacto_en_tesis": lectura["impacto_en_tesis"],
                "a_favor": lectura["a_favor"], "en_contra": lectura["en_contra"],
                "guidance": lectura["guidance"],
                "sorpresa_ingresos": (consenso or {}).get("sorpresa"),
            }
        elif not reales and proximo is None:
            proximo = {"evento": serializar_evento(e),
                       "expectativas": sum(1 for x in _expectativas(session, e.id) if _sabido(x.registrado_en, ahora))}
    if ultimo is None and proximo is None:
        return {"estado": "sin_eventos", "huella": None}
    return {"estado": "valido", "ultimo": ultimo, "proximo": proximo,
            "huella": ((ultimo or {}).get("evento") or {}).get("id")}
