"""Encontrar un instrumento guardado, se escriba como se escriba su clase de acción."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Instrument
from app.simbolos import con_guion, con_punto


def buscar_instrumento(session: Session, symbol: str) -> Instrument | None:
    """El instrumento de `symbol`: tal cual o, si no está, «BRK.B» por «BRK-B» y al revés.

    Con BRK.B en cartera, la ficha abierta como BRK-B decía que no la tenías, y podía
    decir «Comprar» (24 dic)."""
    formas = [symbol, con_punto(symbol), con_guion(symbol)]
    guardados = {i.symbol: i for i in session.execute(select(Instrument).where(Instrument.symbol.in_(formas))).scalars()}
    return next((guardados[f] for f in formas if f in guardados), None)
