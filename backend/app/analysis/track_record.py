"""Registro de aciertos: evalúa cómo envejecieron escenarios y tesis.

Este es el módulo que le pone honestidad a la app. Cada escenario se guardó
con su precio de creación; aquí se compara contra el precio actual y se
clasifica el resultado sin adornos. Si el modelo (o el usuario) falla
seguido, el resumen lo enseña.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app import desdoblamientos
from app.formato import fmt_fecha, fmt_precio

# Lo que un escenario guardó por acción, todo en la escala del día en que se creó.
PRECIOS_DE_UN_ESCENARIO = ("price_at_creation", "value_low", "value_mid", "value_high")


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def days_elapsed(created_at: datetime, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    return max((now - _as_utc(created_at)).days, 0)


def en_la_escala_de_hoy(fila: dict, campos: tuple[str, ...], desde, splits: list[dict] | None, *,
                        al_dia: bool = True, hasta=None) -> dict:
    """`fila` con sus precios de `desde` (`campos`; el primero, la cotización de
    entonces) en la escala del precio de hoy, y `aviso_escala` si hay algo que decir.

    El precio de hoy viene ya desdoblado y el guardado no: un escenario alcista de
    NFLX a 1.120 salía «fallido, −90 %» tras su 10×1, y el diario enseñaba la misma
    caída (24 dic). Se llevan TODOS los campos: con el ancla ajustada y el valor
    estimado no, un bajista pasaba a alcista. `splits` None es «no se pudo
    consultar»: las cifras van como están y se dice. Con una copia vieja (`al_dia`
    False, obtenida en `hasta`) se ajusta lo que se sabe, y también se dice."""
    factor = desdoblamientos.factor_desde(splits, desde)
    entonces = fila.get(campos[0])
    avisos = []
    if factor != 1.0:
        fila = {**fila, **{c: desdoblamientos.por_accion(fila.get(c), factor) for c in campos}}
        avisos.append(
            f"Lo guardado entonces va en la escala de hoy: {desdoblamientos.describir(splits, desde)}"
            + (f" (aquel día cotizaba a {fmt_precio(entonces)})." if entonces is not None else "."))
    if splits is None or not al_dia:
        cuando = f"después del {fmt_fecha(hasta)}" if splits is not None and hasta else "desde entonces"
        avisos.append(f"No se pudo comprobar si la acción se ha desdoblado {cuando}: si lo hizo, este cambio de precio "
                      "no es real.")
    return {**fila, **({"aviso_escala": " ".join(avisos)} if avisos else {})}


def classify_scenario(scenario: dict, current_price: float | None) -> dict:
    """Clasifica un escenario contra el precio actual.

    - `direction`: qué implicaba el escenario respecto al precio de creación
      (alcista si el valor estimado estaba por encima, bajista si por debajo).
    - `outcome`: si el precio se movió en esa dirección (`acertado`),
      en contra (`fallido`), o None si no hay suficiente información o el precio
      no se ha movido: no moverse no es fallar.

    Sin precio actual o sin valor estimado, `outcome` es None — la app no
    inventa un veredicto.
    """
    anchor = scenario.get("price_at_creation")
    estimate = scenario.get("value_mid")
    if anchor is None or estimate is None or current_price is None:
        return {
            "direction": None,
            "outcome": None,
            "price_change_pct": (
                (current_price / anchor - 1) if anchor and current_price is not None else None
            ),
            "implied_upside_pct": (estimate / anchor - 1) if anchor and estimate is not None else None,
            "reason": "Faltan datos para evaluar (precio ancla, valor estimado o precio actual)",
        }

    implied = estimate / anchor - 1
    actual = current_price / anchor - 1
    direction = "alcista" if implied > 0 else "bajista" if implied < 0 else "neutral"

    if round(actual, 9) == 0:
        # Recién guardado, o en fin de semana: el ancla y el precio de hoy son la
        # misma cotización. `actual > 0` era falso y todo escenario nacía «fallido»,
        # con un «0 % de aciertos» a los 0 días (24 dic). El error de estimación
        # tampoco dice nada: sería la distancia al objetivo recién escrito.
        return {
            "direction": direction,
            "outcome": None,
            "price_change_pct": 0.0,
            "implied_upside_pct": implied,
            "estimate_error_pct": None,
            "reason": "El precio no se ha movido desde que se guardó",
        }
    if direction == "neutral":
        outcome = None
    elif direction == "alcista":
        outcome = "acertado" if actual > 0 else "fallido"
    else:
        outcome = "acertado" if actual < 0 else "fallido"

    return {
        "direction": direction,
        "outcome": outcome,
        "price_change_pct": actual,
        "implied_upside_pct": implied,
        # Error absoluto entre lo estimado y lo que hizo el precio: la magnitud
        # importa tanto como la dirección.
        "estimate_error_pct": abs(estimate - current_price) / current_price,
        "reason": None,
    }


def track_record_summary(evaluated: list[dict]) -> dict:
    """Resumen agregado del registro. Cuenta solo lo evaluable.

    `hit_rate` es None cuando no hay escenarios evaluables — un registro
    vacío no es un 0 % ni un 100 %.
    """
    scored = [e for e in evaluated if e.get("outcome") in {"acertado", "fallido"}]
    hits = sum(1 for e in scored if e["outcome"] == "acertado")
    errors = [
        e["estimate_error_pct"] for e in evaluated if e.get("estimate_error_pct") is not None
    ]
    return {
        "total": len(evaluated),
        "evaluable": len(scored),
        "hits": hits,
        "misses": len(scored) - hits,
        "hit_rate": (hits / len(scored)) if scored else None,
        "median_estimate_error_pct": _median(errors),
        "note": (
            "Acertar la dirección no valida el razonamiento: con pocas "
            "observaciones, el azar explica buena parte del resultado."
        ),
    }


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2
