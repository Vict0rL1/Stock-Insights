"""Una sola regla para todo lo histórico: lo que se sabía, cuando se sabía.

    information_available_at <= decision_timestamp

Antes cada módulo la escribía a su manera —el backtest comparaba fechas de
filing, el replay no comparaba nada, las noticias se filtraban por «últimos 14
días» sin límite superior— y una regla escrita cinco veces acaba con cinco
interpretaciones. Aquí vive una, y todo lo que reconstruye el pasado (replay de
decisiones, expectativas frente a resultados, backtests) pregunta aquí.

## Tres respuestas, no dos

`disponible_en` devuelve True, False o **None**. None significa «no se puede
probar»: un dato sin fecha, o con una fecha que no basta para decidir. Quien
reconstruye el pasado trata None como NO disponible — un dato que no se puede
fechar no entra en una decisión histórica, porque meterlo es exactamente el
sesgo que esto evita — pero lo cuenta aparte: «excluido por fecha futura» y
«excluido por no tener fecha» son cosas distintas que hay que poder leer.

## Granularidad: un día no es un instante

EDGAR fecha los filings por DÍA, sin hora. Una decisión de las 14:35 y un 8-K
«del 12 de septiembre» que la SEC aceptó a las 21:00 caen el mismo día, y el 8-K
NO se conocía a las 14:35. Por eso:

- dato con fecha y decisión con hora, el mismo día → no se puede probar que
  fuera anterior. Solo cuenta si hay prueba de cuándo LO OBTUVO el sistema
  (`obtenido_en`, la hora de la descarga), y esa prueba es anterior.
- dato con fecha y decisión con fecha (un backtest que decide al cierre) → se
  compara por día, con `<=`: es la convención que ya usaba el backtest.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Iterable

DISPONIBLE = "disponible"
FUTURO = "futuro"
DESCONOCIDO = "desconocido"


def marca(valor) -> tuple[datetime | date, bool] | None:
    """(momento, es_instante). None si no hay forma de fecharlo.

    Un `datetime` sin zona se lee como UTC —SQLite la pierde al guardar y toda
    la app escribe en UTC—; una cadena de 10 caracteres es un DÍA, no la
    medianoche de ese día: tratarla como medianoche la adelantaría.
    """
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        return (valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)), True
    if isinstance(valor, date):
        return valor, False
    texto = str(valor).strip()
    try:
        if len(texto) == 10:
            return date.fromisoformat(texto), False
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)), True


def _dia(m: datetime | date) -> date:
    return m.astimezone(timezone.utc).date() if isinstance(m, datetime) else m


def dia_utc(momento) -> date | None:
    """El día UTC de un momento (un instante sin zona se lee como UTC, como en
    `marca`); None si no se puede fechar. Para pedir «los días que acaban en el
    análisis» sin el día de la máquina, que no es el del análisis."""
    m = marca(momento)
    return _dia(m[0]) if m else None


def disponible_en(publicado, decision, obtenido_en=None) -> bool | None:
    """¿Se podía conocer `publicado` en el momento `decision`?

    True / False / None (no se puede probar). `obtenido_en` es la hora a la que
    el sistema tuvo el dato en la mano; solo se usa para deshacer el empate de
    un dato fechado por día en el mismo día de una decisión con hora.
    """
    p, d = marca(publicado), marca(decision)
    if p is None or d is None:
        return None
    (mp, p_instante), (md, d_instante) = p, d
    if p_instante and d_instante:
        return mp <= md
    if not d_instante:
        # Decisión fechada por día (backtest al cierre): se compara por día.
        return _dia(mp) <= md
    # Dato fechado por día, decisión con hora.
    if _dia(mp) < _dia(md):
        return True
    if _dia(mp) > _dia(md):
        return False
    prueba = marca(obtenido_en)
    if prueba is not None and prueba[1]:
        # Con el margen de descarga: la barra o el filing de hoy descargados
        # DURANTE el análisis entraban si venían de la caché y no si se pedían
        # en ese momento (revisión de 2f8d84b). A una reconstrucción del pasado
        # no le cambia nada: su `obtenido_en` es días posterior.
        return prueba[0] <= md + MARGEN_DE_DESCARGA
    return None


# Lo que se descarga DURANTE un cálculo lleva la hora de la descarga, posterior
# al `ahora` con que empezó (milisegundos, o lo que tarde el proveedor): no es
# información futura. Sin margen, una cotización fresca de yfinance se tiraba
# como «posterior al análisis» y se decidía con el cierre de ayer, «viejo»
# (revisión de A5). A una reconstrucción del pasado no le cambia nada: lo
# descargado hoy sigue siendo días posterior.
MARGEN_DE_DESCARGA = timedelta(minutes=5)


def descargado_a_tiempo(publicado, decision) -> bool | None:
    """`disponible_en` para lo que se pide durante el propio cálculo y lleva por
    fecha la de la descarga (la cotización, los fundamentales de los pares): con
    una decisión con hora, cuenta lo fechado hasta `MARGEN_DE_DESCARGA` después.
    Lo que se fecha por día ya lleva el margen en el desempate por `obtenido_en`.
    El análisis, la congelación y el replay usan la misma regla."""
    d = marca(decision)
    if d is not None and d[1]:
        decision = d[0] + MARGEN_DE_DESCARGA
    return disponible_en(publicado, decision)


def en_la_mano(publicado, decision, obtenido_en) -> bool | None:
    """Un elemento de una respuesta descargada (un titular, una observación de
    FRED): ¿se conocía en `decision`?

    Con fecha, `disponible_en`, con la hora de la descarga (`obtenido_en`) para
    el desempate del mismo día. Sin fecha, solo si la respuesta que lo trae se
    descargó a tiempo (`descargado_a_tiempo`): en vivo, lo que está en la mano se
    conocía aunque no diga cuándo se publicó; en una reconstrucción del pasado la
    respuesta es posterior y no hay forma de probarlo. Antes las noticias de una
    tesis revisaban un titular sin fecha también en un análisis a una fecha
    pasada, y el tipo de cambio cogía la última observación de la serie de hoy
    (decisión de Victor, 30 nov)."""
    if marca(publicado) is None:
        return True if descargado_a_tiempo(obtenido_en, decision) is True else None
    return disponible_en(publicado, decision, obtenido_en)


def en_ventana(publicado, decision, ventana: timedelta, obtenido_en=None) -> bool | None:
    """¿`publicado` cae en la `ventana` que ACABA en `decision`, y se conocía entonces?

    Para «los titulares de los últimos 14 días» de una tesis. La ventana se
    recortaba a mano y solo por abajo, contada desde el reloj de la máquina: un
    análisis a una fecha pasada miraba los 14 días anteriores a hoy y no los
    anteriores a la decisión, y lo publicado después de la decisión entraba
    (decisión de Victor, 30 nov). La conocida se decide con `en_la_mano`; lo que
    no trae fecha y estaba en la mano cuenta como dentro: no hay con qué sacarlo
    de la ventana, y para un aviso es mejor mirarlo que saltárselo. El inicio de
    la ventana entra (`>=`); con alguna de las dos fechas por día, se compara
    por día."""
    conocido = en_la_mano(publicado, decision, obtenido_en)
    p, d = marca(publicado), marca(decision)
    if conocido is not True or p is None or d is None:
        return conocido
    (mp, p_instante), (md, d_instante) = p, d
    inicio = md - ventana
    if p_instante and d_instante:
        return mp >= inicio
    return _dia(mp) >= _dia(inicio)


def existia_en(creado, borrado, decision) -> bool:
    """¿Existía en `decision` algo creado en `creado` y quitado en `borrado`
    (None: sigue ahí)? Para lo que se puede quitar, como un punto de tesis.

    Creado, con prueba (`disponible_en(...) is True`), como todo lo que entra en
    una reconstrucción. Quitado, solo si la baja ya había ocurrido: antes se
    borraba la fila y el punto desaparecía también de las reconstrucciones de
    cuando existía (decisión de Victor, 30 nov). Una baja sin fecha legible no
    lo saca: para un aviso es mejor mirarlo que saltárselo."""
    if disponible_en(creado, decision) is not True:
        return False
    return borrado is None or disponible_en(borrado, decision) is not True


def antiguedad_dias(publicado, decision) -> int | None:
    """Días de calendario (UTC) de `publicado` a `decision`; None si no se pueden
    fechar. Para decir «tipo de hace 12 días» sin restar fechas a mano."""
    p, d = marca(publicado), marca(decision)
    if p is None or d is None:
        return None
    return (_dia(d[0]) - _dia(p[0])).days


def barra_disponible(ts, decision, obtenido_en=None) -> bool:
    """¿Se conocía el cierre de esta barra diaria en el momento `decision`?

    Una barra diaria se fecha por DÍA y su cierre llega al final de la sesión:
    a las 14:35 el cierre de ese mismo día no existía. Antes se filtraba con
    `disponible_en(dia, decision.date()) is not False` —comparación por día— y
    un análisis a una fecha pasada metía el cierre de esa tarde. Con la regla
    común, la barra del mismo día solo entra con prueba de que el sistema la
    tenía antes (`obtenido_en`: la descarga en vivo de hoy). Lo que no se puede
    probar, fuera.
    """
    return disponible_en(str(ts)[:10], decision, obtenido_en) is True


def estado(publicado, decision, obtenido_en=None) -> str:
    r = disponible_en(publicado, decision, obtenido_en)
    return DISPONIBLE if r else FUTURO if r is False else DESCONOCIDO


def filtrar(
    items: Iterable,
    fecha: Callable[[object], object],
    decision,
    obtenido_en: Callable[[object], object] | None = None,
) -> dict:
    """Separa lo que se podía conocer de lo que no, sin perder la cuenta.

    `fecha(item)` devuelve la marca de publicación del elemento. Lo futuro y lo
    sin fecha se devuelven aparte: quien reconstruye decide qué enseñar, pero
    nunca los mezcla con lo disponible.
    """
    salida = {"disponibles": [], "futuros": [], "sin_fecha": []}
    for item in items:
        r = disponible_en(fecha(item), decision, obtenido_en(item) if obtenido_en else None)
        clave = "disponibles" if r else "futuros" if r is False else "sin_fecha"
        salida[clave].append(item)
    return salida


def fin_del_dia(d: date) -> datetime:
    """El último instante de un día UTC. Para convertir una fecha de corte en
    una decisión con hora sin adelantarla."""
    return datetime.combine(d, time.max, tzinfo=timezone.utc)
