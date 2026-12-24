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
    None si no hubo ninguno desde `momento`."""
    dia = _dia(momento)
    partes = []
    for cuando, factor in lista(splits):
        if dia is None or cuando <= dia:
            continue
        escrito = (f"se desdobló {fmt_num(factor, 2, ceros=False)}×1" if factor > 1
                   else f"se agrupó 1×{fmt_num(1 / factor, 2, ceros=False)}")
        partes.append(f"{escrito} el {fmt_fecha(cuando)}")
    return " y ".join(partes) or None


def de_servicio(service, symbol: str) -> list[dict] | None:
    """Los desdoblamientos de un símbolo por el servicio de datos (caché de 24 h).

    None si no se pudieron consultar, que no es «no hubo ninguno» (`[]`). Quien
    juzga un stop con None sigue avisando: un control de riesgo no se calla porque
    falte este dato."""
    from app.providers.base import DataNotFoundError
    from app.providers.router import AllProvidersFailedError

    try:
        return list(service.get("splits", symbol=symbol).get("splits") or [])
    except DataNotFoundError:
        return []
    except (AllProvidersFailedError, KeyError, AttributeError):
        return None
