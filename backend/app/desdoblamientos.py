"""Desdoblamientos de acciones (splits): llevar una cifra a la escala del precio.

Las fuentes de precios reescriben TODO el histórico con cada desdoblamiento: tras
el 10×1 de NVIDIA (10 jun 2024), el cierre de mayo pasó de 900 a 90. Lo que se
guardó antes sigue en la escala vieja: las acciones y el coste de una posición,
su stop, el precio de una alerta, el BPA y las acciones de un 10-K anterior, el
precio congelado en una instantánea. Comparados tal cual, una posición que ganaba
un 56 % salía con un −84 %, «perforado» y «vende» (datos reales, 24 dic).

Aquí se decide cuánto, y nada más. Es dominio puro: recibe la lista de
desdoblamientos (`splits` del servicio de datos, ver `consultar`) y no la
descarga. No se reescribe lo guardado: se ajusta AL LEER, así que una fuente que
se corrija corrige también lo que se ve.

Las cifras por acción se DIVIDEN por el factor y los números de acciones se
MULTIPLICAN; el importe total no cambia. Un agrupamiento (1×10) es un factor 0,1.
Una escisión viene en la misma columna y solo mueve el precio: por eso son dos
factores (`factor_desde` y `factor_de_acciones_desde`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app import datos
from app import punto_en_el_tiempo as pit
from app.formato import ZONA_MERCADO, fmt_fecha, fmt_num

# Un factor así de cerca de 1 es ruido de la fuente (un dividendo en acciones del
# 0,1 %), no un desdoblamiento que haya que contar.
MINIMO_CAMBIO = 0.01

ET = ZoneInfo(ZONA_MERCADO)
# Un desdoblamiento vale desde que abre la sesión de su día.
APERTURA = pit.APERTURA_DE_SESION


# Las proporciones de un desdoblamiento de verdad, aparte de las enteras (2, 3, 10, 25).
_FRACCIONES = (3 / 2, 4 / 3, 5 / 4, 5 / 2, 5 / 3, 6 / 5)


def es_desdoblamiento(factor: float) -> bool:
    """¿Cambió el número de acciones, o solo la escala del precio?

    Yahoo cuenta en la misma columna las escisiones: al separar una filial, el precio
    baja por lo que se va y las acciones siguen siendo las mismas. De los 18 «splits»
    del S&P 500 en el último año, ocho eran eso (Corteva 6,665; FedEx 1,241) o un canje
    (AvalonBay 2,793), y se notan en que el factor no es una proporción sencilla."""
    veces = factor if factor >= 1 else 1 / factor
    return any(abs(veces - p) < veces * 1e-4 for p in (round(veces), *_FRACCIONES))


def _dia(momento) -> date | None:
    if isinstance(momento, datetime):
        return momento.date()
    if isinstance(momento, date):
        return momento
    try:
        return date.fromisoformat(str(momento)[:10])
    except ValueError:
        return None


def lista(splits) -> list[tuple[date, float]]:
    """[(día, factor)] en orden, sin lo que no se puede usar."""
    limpios = []
    for s in splits or []:
        dia, factor = _dia((s or {}).get("fecha")), datos.numero((s or {}).get("factor"))
        if dia is not None and factor is not None and factor > 0 and abs(factor - 1) >= MINIMO_CAMBIO:
            limpios.append((dia, factor))
    return sorted(limpios)


def abrio_despues(sesion: date, momento) -> bool:
    """¿Abrió la sesión de ese día DESPUÉS de `momento`? Es lo que decide en qué escala
    está una cifra: lo escrito antes de las 9:30 de Nueva York del día del
    desdoblamiento va en la vieja.

    Con hora se compara la hora. Con el día en UTC, diez NVDA anotadas a 1.200 el 9 jun
    2024 a las 20:30 de Nueva York (ya 10 jun en UTC) se daban por escritas en la escala
    nueva y salían «perforado» y −90 % para siempre. Una fecha sin hora («2024-06-10»)
    está en la nueva: la sesión de ese día ya abre en ella."""
    m = pit.marca(momento)
    if m is None:
        return False
    valor, con_hora = m
    return valor < datetime.combine(sesion, APERTURA, tzinfo=ET) if con_hora else valor < sesion


def factor_desde(splits, momento) -> float:
    """Por cuánto se ha dividido el PRECIO de una acción desde `momento`: 10,0 tras un
    10×1, y 6,665 tras la escisión de Corteva. Para un precio, un coste o un stop; las
    acciones que tienes, con `factor_de_acciones_desde`.

    Cuentan los que abrieron después (`abrio_despues`). Sin `momento` no se puede
    saber: 1,0, que deja la cifra como está; quien llama decide si eso merece un
    aviso."""
    return _producto(splits, momento, lambda _: True)


def factor_de_acciones_desde(splits, momento) -> float:
    """Por cuánto se ha multiplicado el NÚMERO de acciones desde `momento`.

    Solo los desdoblamientos de verdad (`es_desdoblamiento`): cien Corteva siguen siendo
    cien tras separar una filial, y con el factor del precio salían 666,5; al vender las
    cien quedaban 566,5 fantasmas en cartera (revisión de las costuras, 24 dic). En un
    canje sí cambian y no se sabe a cuántas: `describir` pide comprobarlo."""
    return _producto(splits, momento, es_desdoblamiento)


def _producto(splits, momento, cuenta) -> float:
    total = 1.0
    for cuando, factor in lista(splits):
        if cuenta(factor) and abrio_despues(cuando, momento):
            total *= factor
    return total


def por_accion(valor: float | None, factor: float) -> float | None:
    """Un precio, un coste, un stop o un BPA en la escala de hoy."""
    return None if valor is None else valor / factor


def acciones(numero: float | None, factor: float) -> float | None:
    """Un número de acciones en la escala de hoy (`factor_de_acciones_desde`)."""
    return None if numero is None else numero * factor


def describir(splits, momento) -> str | None:
    """«se desdobló 10×1 el 10 jun 2024», para decirlo junto a la cifra ajustada.
    None si no hubo ninguno desde `momento`. De una escisión no se dice que se
    desdoblara: el precio cambió de escala y las acciones no."""
    partes = []
    for cuando, factor in lista(splits):
        if not abrio_despues(cuando, momento):
            continue
        veces = fmt_num(factor if factor > 1 else 1 / factor, 2, ceros=False)
        if es_desdoblamiento(factor):
            escrito, aparte = f"se desdobló {veces}×1" if factor > 1 else f"se agrupó 1×{veces}", ""
        else:
            escrito = f"dividió su precio entre {veces}" if factor > 1 else f"multiplicó su precio por {veces}"
            aparte = " (una escisión u otra operación, no un desdoblamiento)"
        partes.append(f"{escrito} el {fmt_fecha(cuando)}{aparte}")
    return " y ".join(partes) or None


# Lo que va por acción en las cuentas de EDGAR, y cómo se lleva a la escala de hoy.
_CAMPOS_DE_CUENTAS = {"eps_diluted": por_accion, "shares_outstanding": acciones}


def _ajustar_periodo(periodo: dict, splits) -> dict:
    fuentes = periodo.get("fuentes") or {}
    ajustado = dict(periodo)
    dichos = set()
    for campo, llevar in _CAMPOS_DE_CUENTAS.items():
        if datos.numero(periodo.get(campo)) is None:
            continue
        # La escala es la del día en que se PRESENTÓ esa cifra, no la del cierre: un
        # 10-K posterior al desdoblamiento ya trae el BPA nuevo.
        presentado = (fuentes.get(campo) or {}).get("presentado") or periodo.get("filed_at") or periodo.get("end_date")
        factor = factor_desde(splits, presentado)
        if factor != 1.0:
            ajustado[campo] = llevar(periodo[campo], factor)
            dichos.add(describir(splits, presentado))
            if campo == "shares_outstanding" and not all(
                es_desdoblamiento(f) for cuando, f in lista(splits) if cuando > _dia(presentado)):
                # Sirven para un PER o un P/B (llevan el precio a la escala de las
                # cuentas), no para contar acciones: Corteva capitalizaba 6,7 veces más.
                ajustado["acciones_solo_de_escala"] = True
                ajustado["acciones_presentadas"] = periodo[campo]
    if dichos:
        ajustado["desdoblamiento"] = " y ".join(sorted(d for d in dichos if d))
    return ajustado


def ajustar_cuentas(financials: dict | None, splits, *, al_dia: bool = True) -> dict | None:
    """Los estados financieros con el BPA y las acciones en la escala del precio.

    El precio viene ajustado por los desdoblamientos y las cuentas, como se
    presentaron. Booking (25×1 en abril de 2026, tras su último 10-K) salía con un
    PER de 0,9 en vez de 23, y el DCF por acción de Netflix, entre 224 y 1.020 en
    vez de entre 23 y 104 (revisión del 24 dic). Los importes totales no cambian.

    `splits`: los de `consultar` (la ficha, `cuentas_de_hoy`) o los de la descarga masiva
    (la lista: un año, sin gastar una llamada por empresa). None, no se sabe: las cuentas
    van como llegaron y lo dicen (`desdoblamientos_sin_comprobar`). Con `al_dia` a False
    se ajusta lo que se conoce y se dice igual. Devuelve una copia."""
    if financials is None:
        return None
    salida = dict(financials)
    if splits is None:
        salida["desdoblamientos_sin_comprobar"] = True
        return salida
    for bloque in ("periods", "quarters"):
        if financials.get(bloque):
            salida[bloque] = [_ajustar_periodo(p, splits) for p in financials[bloque]]
    if not al_dia:
        salida["desdoblamientos_sin_comprobar"] = True
    return salida


def solo_desdoblamientos(splits: list[dict] | None) -> list[dict] | None:
    """La lista sin las escisiones, para lo que va con el número de acciones: el BPA que
    una empresa publica no baja porque se separe una filial."""
    return None if splits is None else [
        s for s in splits if (f := datos.numero((s or {}).get("factor"))) is not None and f > 0 and es_desdoblamiento(f)]


# Sin la lista, pero con la capitalización del perfil a favor (`valuation.base_de_acciones`).
CUADRA_SIN_CONSULTAR = ("No se pudo consultar si la acción se ha desdoblado, pero el precio por las acciones de las cuentas "
                        "cuadra con la capitalización: el BPA del último ejercicio va en la escala del precio.")
SIN_COMPROBAR = ("no se pudo consultar si la acción se ha desdoblado, así que el BPA y las acciones de las cuentas "
                 "podrían ir en otra escala que el precio")


def para_comparar(cuentas: dict) -> list[dict]:
    """Los ejercicios de `ajustar_cuentas`, para compararlos entre sí o con el precio.

    Sin saber los desdoblamientos, sin BPA ni acciones: no se sabe en qué escala van, y
    un crecimiento del BPA, un PER o una dilución salidos de ahí serían «sin comprobar»
    con cara de dato. Las cuentas que se ENSEÑAN son las de `ajustar_cuentas`."""
    periodos = cuentas.get("periods") or []
    if not cuentas.get("desdoblamientos_sin_comprobar"):
        return periodos
    return [{**{k: v for k, v in p.items() if k not in _CAMPOS_DE_CUENTAS}, "sin_escala": SIN_COMPROBAR}
            for p in periodos]


def nota(periodos: list[dict], sin_comprobar: bool | None = False) -> str | None:
    """La frase que acompaña a una cifra por acción que no es la del filing, o que no se
    sabe si va en la escala del precio (`desdoblamientos_sin_comprobar`), o None."""
    if sin_comprobar:
        return f"Sin comprobar: {SIN_COMPROBAR}."
    # El más antiguo ajustado los lleva todos: cada uno dice los posteriores a él.
    dicho = next((p["desdoblamiento"] for p in periodos if p.get("desdoblamiento")), None)
    return f"El BPA y las acciones de las cuentas van en la escala del precio de hoy: la acción {dicho}." if dicho else None


# --- Hasta cuándo se sabe --------------------------------------------------------------


@dataclass(frozen=True)
class Consulta:
    """Los desdoblamientos de un símbolo y si la respuesta llega hasta hoy.

    Con Yahoo caído se sirve la última copia, de hasta siete días, y su «ninguno» no
    dice nada de lo que pasó después: leída como «comprobado», un 10×1 de ayer no se
    avisaba y un stop de 85 se guardaba en la escala vieja, 8,50, que no se perfora
    nunca (24 dic). `splits` a None: no se sabe nada, ni una copia. `hasta`: cuándo se
    obtuvo la copia vieja, si lo es."""

    splits: list[dict] | None = None
    al_dia: bool = False
    hasta: str | None = None


def ultima_apertura(ahora: datetime) -> date:
    """El día de la última sesión que ya ha abierto (`pit.ultima_apertura` da el instante)."""
    return pit.ultima_apertura(ahora).astimezone(ET).date()


def consultar(service, symbol: str) -> Consulta:
    """Los desdoblamientos de un símbolo por el servicio de datos (caché de 24 h), y si lo
    que dice llega hasta hoy.

    `splits` a None si no se pudieron consultar, que no es «no hubo ninguno» (`[]`). Con
    Yahoo caído se sirve la copia de ayer. Para ajustar una cifra vale, y es mejor
    que nada; para escribir una fila que no se corrige, no: puede ser de antes del
    desdoblamiento."""
    from app.datos import Estado
    from app.providers.base import DataNotFoundError
    from app.providers.router import AllProvidersFailedError

    try:
        r = service.get("splits", symbol=symbol)
        viejo = r.get("estado") == Estado.VIEJO.value
        return Consulta(list(r.get("splits") or []), not viejo,
                        (r.get("fetched_at") or r.get("as_of")) if viejo else None)
    except DataNotFoundError:
        return Consulta([], True)
    except (AllProvidersFailedError, KeyError, AttributeError):
        return Consulta()


def cuentas_de_hoy(service, symbol: str, financials: dict | None) -> dict | None:
    """Los estados financieros en la escala del precio, preguntando por los desdoblamientos.

    La puerta de la ficha, Valoración, el informe, Estados financieros y Vigilancia. Cada
    una pedía la lista y tiraba si llegaba hasta hoy: con Yahoo caído y la copia de ayer,
    un 25×1 de esta mañana daba un PER de 0,93 como bueno, mientras el stop de la misma
    pantalla decía «sin comprobar» (revisión de las costuras, 24 dic)."""
    if financials is None:
        return None
    c = consultar(service, symbol)
    return ajustar_cuentas(financials, c.splits, al_dia=c.al_dia)
