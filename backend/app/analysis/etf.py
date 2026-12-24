"""Análisis de ETFs: solapamiento de carteras.

Limitación honesta y documentada: la fuente gratuita solo expone los ~10
mayores holdings de cada ETF, así que el solapamiento calculado es una COTA
INFERIOR del solapamiento real. La UI debe decirlo.

Un ETF puede llevar otro dentro: de VFV.TO (el S&P 500 en Toronto), Yahoo da una
sola línea, «VOO, 100 %». Comparado así con SPY daba «0,0 % del peso», que se lee
como diversificación, y con AAPL en cartera, «ninguna posición se solapa» teniendo
un 8 % de Apple dentro (24 dic). Se abren un nivel (`abrir_fondos`); el que no se
pudo abrir viaja marcado (`sin_abrir`) y no cuenta como leído.
"""

from __future__ import annotations

import re

from app import datos
from app.simbolos import clave_de_empresa, con_guion

_NOMBRE_DE_FONDO = re.compile(r"\b(ETFs?|Funds?|Index|iShares|SPDR)\b", re.IGNORECASE)
# Los diez mayores de un fondo de acciones casi nunca llegan aquí; los de uno de
# fondos (XEQT.TO, cinco que suman el 99,9 %), siempre.
SUMA_DE_UN_FONDO_DE_FONDOS = 0.9


def se_llama_fondo(holding: dict) -> bool:
    return bool(_NOMBRE_DE_FONDO.search(holding.get("name") or ""))


def posibles_fondos(holdings: list[dict] | None) -> list[str]:
    """Qué hay que mirar si es otro ETF: lo que se llama como uno y, si unos pocos
    suman el fondo entero, todos. Preguntar por los diez de cada fondo costaría diez
    llamadas para que Yahoo contestara diez veces que Apple no es un ETF."""
    con_simbolo = [h for h in holdings or [] if h.get("symbol")]
    todos = sum(datos.numero(h.get("weight")) or 0.0 for h in con_simbolo) >= SUMA_DE_UN_FONDO_DE_FONDOS
    return [h["symbol"] for h in con_simbolo if todos or se_llama_fondo(h)]


def abrir_fondos(holdings: list[dict] | None, dentro: dict[str, list[dict] | None]) -> list[dict]:
    """Los holdings de un fondo con los ETFs que lleva dentro abiertos, un nivel.
    `dentro`: la composición de cada uno; None, no se pudo leer. Uno que quedó cerrado
    va marcado `sin_abrir`.

    La línea del fondo abierto se queda, marcada `abierto`, y no suma con lo que lleva
    dentro: solo dice que lo tienes por esa vía. Sin ella, con VOO y VFV.TO (que es 100 %
    VOO) «ninguna posición se solapa» (24 dic)."""
    juntos: dict[tuple, dict] = {}

    def sumar(h: dict, factor: float | None, **marca) -> None:
        peso = datos.numero(h.get("weight"))
        peso = peso * factor if peso is not None and factor is not None else None
        clave = (clave_de_empresa(h["symbol"]), *marca)
        previo = juntos.get(clave)
        if previo is None:
            juntos[clave] = {"symbol": h["symbol"], "name": h.get("name"), "weight": peso, **marca}
        elif peso is not None:
            previo["weight"] = (previo["weight"] or 0.0) + peso

    for h in holdings or []:
        if not h.get("symbol"):
            continue
        suyos = dentro.get(h["symbol"])
        if suyos:
            sumar(h, 1.0, abierto=True)
            for s in suyos:
                if s.get("symbol"):
                    # Un tercer nivel no se abre: se dice.
                    sumar(s, datos.numero(h.get("weight")), **({"sin_abrir": True} if se_llama_fondo(s) else {}))
        else:
            sumar(h, 1.0, **({"sin_abrir": True} if h["symbol"] in dentro else {}))
    return list(juntos.values())


def _pesos(holdings: list[dict]) -> dict[str, tuple[str, float | None]]:
    """{empresa: (ticker como lo escribe el fondo, peso)}. La misma por dos fondos de
    dentro (Apple, en XTOT.TO y en ITOT), sumada."""
    pesos: dict[str, tuple[str, float | None]] = {}
    for h in holdings:
        clave, peso = clave_de_empresa(h["symbol"]), datos.numero(h.get("weight"))
        escrito, previo = pesos.get(clave, (h["symbol"], None))
        pesos[clave] = (escrito, previo if peso is None else peso + (previo or 0.0))
    return pesos


def overlap_weight(holdings_a: list[dict], holdings_b: list[dict]) -> dict:
    """Solapamiento por peso entre dos listas de holdings [{symbol, weight}].

    Métrica estándar: sum(min(w_a, w_b)) sobre los símbolos comunes.
    Devuelve también los componentes compartidos para que la UI los muestre.

    Si a cualquiera de los dos le falta la composición, el solapamiento es
    DESCONOCIDO, no cero. Antes salía 0 %, y dos ETFs que replican el mismo
    índice pasaban por diversificados justo cuando no se había podido mirar.
    Lo mismo si no comparten nada pero uno lleva dentro un fondo sin abrir.
    """
    # Un fondo abierto ya va por lo que lleva dentro: contarlo además, dos veces lo mismo.
    simbolos_a = [h for h in holdings_a or [] if h.get("symbol") and not h.get("abierto")]
    simbolos_b = [h for h in holdings_b or [] if h.get("symbol") and not h.get("abierto")]
    if not simbolos_a or not simbolos_b:
        return _desconocido(
            "No se ha podido leer la composición de al menos uno de los dos: el "
            "solapamiento no se sabe. No es 0\u00a0%, es desconocido."
        )

    weights_a, weights_b = _pesos(simbolos_a), _pesos(simbolos_b)
    shared = sorted(set(weights_a) & set(weights_b))
    cerrados = sorted({h["symbol"] for h in simbolos_a + simbolos_b if h.get("sin_abrir")})
    if cerrados and not shared:
        return _desconocido(
            f"Uno de los dos lleva dentro {', '.join(cerrados)}, otro fondo que no se ha podido abrir: "
            "el solapamiento no se sabe. No es 0\u00a0%, es desconocido."
        )
    # Un holding compartido sin peso sigue siendo compartido. Se cuenta y se
    # nombra; no se suma como cero en silencio, que rebajaría la cota.
    common = []
    for clave in shared:
        (escrito, peso_a), (_, peso_b) = weights_a[clave], weights_b[clave]
        common.append({"symbol": escrito, "weight_a": peso_a, "weight_b": peso_b,
                       "min_weight": None if peso_a is None or peso_b is None else min(peso_a, peso_b)})
    sin_peso = [c["symbol"] for c in common if c["min_weight"] is None]
    common.sort(key=lambda c: c["min_weight"] or 0.0, reverse=True)
    return {
        "overlap_weight": sum(c["min_weight"] for c in common if c["min_weight"] is not None),
        "desconocido": False,
        "shared_count": len(common),
        "common_holdings": common,
        "pesos_desconocidos": sin_peso,
        "motivo": None,
        "note": NOTA,
    }


def _desconocido(motivo: str) -> dict:
    return {
        "overlap_weight": None,
        "desconocido": True,
        "shared_count": None,
        "common_holdings": [],
        "pesos_desconocidos": [],
        "motivo": motivo,
        "note": NOTA,
    }


def solapamiento(a: dict, b: dict) -> dict:
    """`overlap_weight` de dos ETFs ({symbol, top_holdings, abiertos}). Si uno lleva al
    otro dentro, comparten al menos ese peso: VFV.TO y VOO son el mismo fondo, y con
    los diez mayores de VOO saldría un 36 %."""
    r = overlap_weight(a["abiertos"], b["abiertos"])
    mayor = None
    for x, y in ((a, b), (b, a)):
        peso = next((datos.numero(h.get("weight")) for h in x.get("top_holdings") or []
                     if con_guion(h.get("symbol") or "") == con_guion(y["symbol"])), None)
        if peso is not None and peso > (mayor or (0.0,))[0]:
            mayor = (peso, {"symbol": y["symbol"], "weight_a": peso if x is a else 1.0,
                            "weight_b": 1.0 if x is a else peso, "min_weight": peso})
    if mayor is None or mayor[0] <= (r["overlap_weight"] or 0.0):
        return r
    return {**r, "overlap_weight": mayor[0], "desconocido": False, "motivo": None,
            "shared_count": (r["shared_count"] or 0) + 1, "common_holdings": [mayor[1], *r["common_holdings"]]}


NOTA = (
    "Calculado solo sobre los mayores holdings publicados por la fuente "
    "gratuita: es una cota inferior del solapamiento real."
)
