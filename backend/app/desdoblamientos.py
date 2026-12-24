"""Desdoblamientos de acciones (splits): llevar una cifra a la escala del precio.

Las fuentes de precios reescriben TODO el histórico con cada desdoblamiento: tras
el 10×1 de NVIDIA (10 jun 2024), el cierre de mayo pasó de 900 a 90. Lo que se
guardó antes sigue en la escala vieja: las acciones y el coste de una posición,
su stop, el precio de una alerta, el BPA y las acciones de un 10-K anterior, el
precio congelado en una instantánea. Comparados tal cual, una posición que ganaba
un 56 % salía con un −84 %, «perforado» y «vende» (datos reales, 24 dic).

Aquí se decide cuánto, y nada más. Es dominio puro: recibe la lista de
desdoblamientos (`splits` del servicio de datos, ver `de_servicio`) y no la
descarga. No se reescribe lo guardado: se ajusta AL LEER, así que una fuente que
se corrija corrige también lo que se ve.

Las cifras por acción se DIVIDEN por el factor y los números de acciones se
MULTIPLICAN; el importe total no cambia. Un agrupamiento (1×10) es un factor 0,1.
"""

from __future__ import annotations

from datetime import date, datetime

from app import datos
from app.formato import fmt_fecha, fmt_num

# Un factor así de cerca de 1 es ruido de la fuente (un dividendo en acciones del
# 0,1 %), no un desdoblamiento que haya que contar.
MINIMO_CAMBIO = 0.01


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


def factor_desde(splits, momento) -> float:
    """Por cuánto se ha multiplicado una acción desde `momento`: 10,0 tras un 10×1.

    El del mismo día no cuenta: una cifra fechada ese día (la sesión abre ya en la
    escala nueva) está en la nueva. Sin `momento` no se puede saber: 1,0, que deja
    la cifra como está; quien llama decide si eso merece un aviso."""
    dia = _dia(momento)
    if dia is None:
        return 1.0
    total = 1.0
    for cuando, factor in lista(splits):
        if cuando > dia:
            total *= factor
    return total


def por_accion(valor: float | None, factor: float) -> float | None:
    """Un precio, un coste, un stop o un BPA en la escala de hoy."""
    return None if valor is None else valor / factor


def acciones(numero: float | None, factor: float) -> float | None:
    """Un número de acciones en la escala de hoy."""
    return None if numero is None else numero * factor


def describir(splits, momento) -> str | None:
    """«se desdobló 10×1 el 10 jun 2024», para decirlo junto a la cifra ajustada.
    None si no hubo ninguno desde `momento`. De una escisión no se dice que se
    desdoblara: el precio cambió de escala y las acciones no."""
    dia = _dia(momento)
    partes = []
    for cuando, factor in lista(splits):
        if dia is None or cuando <= dia:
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
    if dichos:
        ajustado["desdoblamiento"] = " y ".join(sorted(d for d in dichos if d))
    return ajustado


def ajustar_cuentas(financials: dict | None, splits) -> dict | None:
    """Los estados financieros con el BPA y las acciones en la escala del precio.

    El precio viene ajustado por los desdoblamientos y las cuentas, como se
    presentaron. Booking (25×1 en abril de 2026, tras su último 10-K) salía con un
    PER de 0,9 en vez de 23, y el DCF por acción de Netflix, entre 224 y 1.020 en
    vez de entre 23 y 104 (revisión del 24 dic). Los importes totales no cambian.

    `splits`: los de `de_servicio` (la ficha) o los de la descarga masiva (la lista:
    un año, sin gastar una llamada por empresa). None, no se sabe: las cuentas van
    como llegaron y lo dicen (`desdoblamientos_sin_comprobar`). Devuelve una copia."""
    if financials is None:
        return None
    salida = dict(financials)
    if splits is None:
        salida["desdoblamientos_sin_comprobar"] = True
        return salida
    for bloque in ("periods", "quarters"):
        if financials.get(bloque):
            salida[bloque] = [_ajustar_periodo(p, splits) for p in financials[bloque]]
    return salida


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


def de_servicio(service, symbol: str) -> list[dict] | None:
    """Los desdoblamientos de un símbolo por el servicio de datos (caché de 24 h).

    None si no se pudieron consultar, que no es «no hubo ninguno» (`[]`). Quien
    juzga un stop con None sigue avisando: un control de riesgo no se calla porque
    falte este dato."""
    return consultar(service, symbol)["splits"]


def consultar(service, symbol: str) -> dict:
    """`de_servicio`, y si lo que dice llega hasta hoy: {splits, al_dia, hasta}.

    Con Yahoo caído se sirve la copia de ayer. Para ajustar una cifra vale, y es mejor
    que nada; para escribir una fila que no se corrige, no: puede ser de antes del
    desdoblamiento. `hasta`: cuándo se obtuvo esa copia vieja."""
    from app.datos import Estado
    from app.providers.base import DataNotFoundError
    from app.providers.router import AllProvidersFailedError

    try:
        r = service.get("splits", symbol=symbol)
        viejo = r.get("estado") == Estado.VIEJO.value
        return {"splits": list(r.get("splits") or []), "al_dia": not viejo,
                "hasta": (r.get("fetched_at") or r.get("as_of")) if viejo else None}
    except DataNotFoundError:
        return {"splits": [], "al_dia": True, "hasta": None}
    except (AllProvidersFailedError, KeyError, AttributeError):
        return {"splits": None, "al_dia": False, "hasta": None}
