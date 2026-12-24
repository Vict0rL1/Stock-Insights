"""La descarga masiva de precios de un grupo, leída UNA vez para todos.

La lista del día y el Multifactor parten del mismo bloque (`bulk_momentum`: un año
de cierres de un sector entero en una sola llamada). Cada uno lo leía por su cuenta
y los dos se tragaban su fallo: con Yahoo limitando justo al pedir Tecnología, la
lista daba 74 empresas por «sin fundamentales en ninguna fuente», salía completa y
congelaba la decisión del día sin ese sector (24 dic).

Aquí se separan las tres cosas que un hueco en el precio puede querer decir:

- `fallidas`: la fuente no pudo darlo. Se reintenta y mientras tanto el grupo no
  está completo.
- `sin_cotizar`: hay un cierre, pero de hace semanas. Yahoo contesta así de las
  empresas compradas o excluidas; no es el precio de hoy.
- ninguna de las dos: la fuente contestó que no lo tiene.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app import punto_en_el_tiempo as pit
from app.datos import Estado
from app.formato import fmt_fecha
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError, fallo_de_las_fuentes

# Se leen detrás de un recuento: «74 sin precio porque la descarga de precios falló».
SIN_PRECIO_POR_UN_FALLO = "sin precio porque la descarga de precios falló"

# Sin esto un bloque no sirve. El que guardó una versión anterior sigue vigente hasta
# 6 h: sin `prices` daba una lista sin precio ni minigráfico, y sin `splits`, un PER de
# 0,9 en Booking. Que falte `fallidos` no estorba: se preguntan las que vienen vacías.
_IMPRESCINDIBLES = frozenset({"prices", "splits"})


def motivo_sin_cotizar(ultimo_cierre) -> str:
    return f"sin cotizar desde el {fmt_fecha(ultimo_cierre)}"


def _es_vieja(bloque: dict) -> bool:
    """Una copia rescatada: las fuentes acaban de fallar, y repreguntar no la arregla."""
    return bloque.get("estado") == Estado.VIEJO.value


def _pedir(service, symbols: list[str]) -> tuple[dict | None, bool]:
    """(bloque, falló). Sin bloque y sin fallo: la fuente contestó que no lo tiene."""
    try:
        bloque = service.get("bulk_momentum", symbols=symbols)
        if bloque.get("cached") and not _es_vieja(bloque) and not _IMPRESCINDIBLES <= bloque.keys():
            # Solo lo CACHEADO: volver a pedir una respuesta recién descargada
            # duplicaría la descarga sin arreglar nada. Y sin borrar la copia antes de
            # saber si Yahoo contesta: tras actualizar con Yahoo en 429, se perdía el
            # único bloque de precios que se podía servir (24 dic). Si falla, vuelve la
            # misma, marcada como vieja: con ella no se compra nada.
            bloque = service.get("bulk_momentum", symbols=symbols, _descargado_desde=datetime.now(timezone.utc))
        if bloque.get("cached") and bloque.get("prices") is None:
            return None, True  # la copia de antes, y sin precios: no hay nada que servir
        return bloque, False
    except DataNotFoundError:
        # Que no exista NINGUNA de un grupo no es creíble: es que no contestó.
        return None, len(symbols) > 1
    except AllProvidersFailedError as exc:
        return None, fallo_de_las_fuentes(exc)


def leer(service, symbols: list[str]) -> dict:
    """{momentum, precios, splits, source, fallidas, sin_cotizar}, por símbolo.

    `precios`: cada uno con su procedencia (`source`, `as_of`: cuándo se descargó;
    `fecha_cierre`: de qué día es; `sesion_cerrada`: si ese día había acabado) y su
    estado. Si el bloque llegó del rescate de caché, TODOS son viejos: el estado
    viaja en cada precio para que el motor no compre sobre él y la instantánea lo
    registre.
    `splits`: la lista de cada símbolo ([] si no tuvo ninguno en el año), y nada
    del símbolo si no se sabe (`desdoblamientos.ajustar_cuentas` lo dice)."""
    salida: dict = {"momentum": {}, "precios": {}, "splits": {}, "source": None,
                    "fallidas": set(), "sin_cotizar": {}}
    piden = list(symbols)
    while piden:
        bloque, fallo = _pedir(service, piden)
        if bloque is None:
            # Sin bloque y sin fallo, la fuente contestó que no la tiene: tampoco queda
            # como fallada la que se repreguntaba sola.
            (salida["fallidas"].update if fallo else salida["fallidas"].difference_update)(piden)
            break
        salida["source"] = salida["source"] or bloque.get("source")
        fallidos = bloque.get("fallidos")
        if fallidos is None and bloque.get("cached"):
            # Guardado antes de que se distinguieran: de una vacía no se sabe si falló
            # o no existe. Se pregunta por ella, no se da por inexistente.
            fallidos = [s for s in piden if bloque["prices"].get(s) is None]
        fallidos = [s for s in fallidos or [] if s in piden]
        _anotar(salida, bloque, [s for s in piden if s not in fallidos])
        salida["fallidas"].difference_update(piden)
        salida["fallidas"].update(fallidos)
        # Un bloque guardado con huecos se sirve seis horas. Se piden solo los que
        # faltan, con su propia entrada, en vez de tirar los que sí llegaron. Recién
        # descargado no: el proveedor ya lo intentó dos veces.
        if not bloque.get("cached") or _es_vieja(bloque) or len(fallidos) == len(piden):
            break
        piden = fallidos
    return salida


def _anotar(salida: dict, bloque: dict, symbols: list[str]) -> None:
    precios, momentum, splits = bloque.get("prices") or {}, bloque.get("momentum") or {}, bloque.get("splits")
    procedencia = {
        "source": bloque.get("source"), "as_of": bloque.get("as_of"),
        "estado": bloque.get("estado", "valido"), "antiguedad_segundos": bloque.get("antiguedad_segundos"),
    }
    for s in symbols:
        precio = precios.get(s)
        if precio and pit.sin_cotizar(precio.get("fecha_cierre"), bloque.get("as_of")):
            salida["sin_cotizar"][s] = precio["fecha_cierre"]
            continue
        salida["momentum"][s] = momentum.get(s)
        salida["precios"][s] = {**precio, **procedencia} if precio else None
        if splits is not None:
            salida["splits"][s] = splits.get(s) or []
