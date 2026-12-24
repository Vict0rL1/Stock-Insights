"""La curva de valor de la cartera en el tiempo.

El portafolio decía cuánto vale HOY y cuánto llevas ganado HOY. Faltaba lo
único que contesta «¿cómo ha ido esto de verdad?»: el recorrido. Un +17 % que
subió en línea recta y otro que llegó ahí tras estar un −30 % son la misma
cifra y no la misma experiencia, y la segunda es la que hace vender abajo.

## Tres decisiones que deciden si esta curva miente

**1. Esto es el valor de las posiciones ABIERTAS, no el de tu cuenta.** La app
no lleva la cuenta del efectivo: el que anotas es una foto que escribes tú, no
un saldo que se mueva con cada venta, así que cuando cierras una posición el
dinero sale del modelo. Un cierre hace BAJAR la curva, y eso no es una pérdida —
es una retirada. Sin decirlo, cada venta se leería como un desplome. Se dice en
cada respuesta y se marca cada fecha en que se cerró algo. (Antes el aviso decía
«no lleva saldo en efectivo», falso desde que se puede anotar; revisión de M3.)

**2. El cambio es el de CADA DÍA, no el de hoy.** Convertir todo el histórico
al tipo actual daría «qué valdría hoy lo que tenías entonces», que no es lo que
valía. Peor: convertiría un movimiento de divisa en un movimiento de la acción.
Se usa la observación de FRED vigente en cada fecha.

**3. Al lado va lo invertido.** Una curva de valor sola no dice si vas ganando:
hay que verla contra lo que pusiste. Y como la aportación cambia cuando abres o
cierras, la línea de coste es escalonada — esos escalones son las decisiones. Por
eso cada compra va al tipo del día en que se hizo y no se mueve: con el de cada
día, lo «invertido» en 100 RY.TO oscilaba entre 8.494 y 10.364 dólares sin comprar
ni vender nada, y acababa en 8.715 con la tarjeta diciendo 10.364 (24 dic).

**4. El valor no lleva dividendos; el rendimiento, sí.** El valor de un día es el
cierre de ese día. El rendimiento sale de los cierres ajustados por dividendos,
como si se reinvirtieran, y se dice.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import date
from app.analysis import fx
from app.formato import plural

# Por debajo de esto no hay curva: hay dos puntos y una recta entre ellos.
MIN_PUNTOS = 10
# La respuesta se adelgaza a este tamaño. Cinco años diarios son ~1260 puntos
# para dibujar una línea de 600 píxeles.
MAX_PUNTOS = 260


def _indice(serie: list[tuple[date, float]]) -> tuple[list[date], list[float]]:
    ordenada = sorted(serie)
    return [d for d, _ in ordenada], [v for _, v in ordenada]


def _vigente(fechas: list[date], valores: list[float], cuando: date) -> float | None:
    """El último valor conocido en o antes de `cuando`.

    Ni los precios ni los tipos existen todos los días: hay fines de semana,
    festivos y huecos de publicación. Coger el valor vigente es lo que hace una
    plataforma real; interpolar inventaría movimiento donde no lo hubo.
    """
    if not fechas:
        return None
    i = bisect_right(fechas, cuando)
    return valores[i - 1] if i else None


def historial(
    posiciones: list[dict],
    series: dict[str, list[tuple[date, float]]],
    tipos: dict[str, list[tuple[date, float]]] | None = None,
    *,
    base: str = "USD",
    hoy: date | None = None,
    con_dividendos: dict[str, list[tuple[date, float]]] | None = None,
    solo_ajustadas: list[str] | None = None,
) -> dict:
    """Valor e inversión de la cartera, día a día.

    `posiciones` llevan `symbol`, `quantity`, `cost_basis`, `currency`,
    `opened_at` y `closed_at` (o None). `series` son los cierres por símbolo y
    `tipos` las series de «unidades por dólar» por divisa. `con_dividendos`: los
    cierres ajustados por dividendos, para el rendimiento (sin ellos, los de
    `series`); `solo_ajustadas`: los símbolos de los que no hay otros.
    """
    hoy = hoy or date.today()
    if not posiciones:
        return {"disponible": False, "nota": "No hay posiciones que recorrer."}

    tipos = tipos or {}
    idx_precio = {s: _indice(p) for s, p in series.items() if p}
    idx_total = {**idx_precio, **{s: _indice(p) for s, p in (con_dividendos or {}).items() if p}}
    idx_fx = {m: _indice(t) for m, t in ((m, fx.puntos_en_banda(m, t)) for m, t in tipos.items()) if t}

    usables, excluidas = [], []
    for p in posiciones:
        symbol = p["symbol"]
        try:
            moneda = fx.normalizar(p.get("currency"))
        except fx.SinTipo:
            # Se sabe en qué está; lo que no se puede es convertirla. Antes salía
            # «moneda desconocida», como en la cartera (revisión de A3).
            excluidas.append({"symbol": symbol, "motivo": f"en céntimos ({fx.codigo(p.get('currency'))}), sin conversión"})
            continue
        if moneda is None:
            # Antes: `currency or base`, o sea, la moneda desconocida se suponía
            # dólar y una posición canadiense se dibujaba un 37 % más grande.
            excluidas.append({"symbol": symbol, "motivo": "moneda desconocida"})
            continue
        if symbol not in idx_precio:
            excluidas.append({"symbol": symbol, "motivo": "sin histórico de precios en caché"})
            continue
        if moneda != base and moneda not in idx_fx:
            excluidas.append(
                {"symbol": symbol, "motivo": f"sin histórico de tipo de cambio para {moneda}"}
            )
            continue
        usables.append({**p, "currency": moneda})

    if not usables:
        # Con el motivo de cada una: «pulsa Descargar histórico» se decía también
        # de una cartera toda en peniques, que tiene histórico y no se puede
        # convertir (revisión 3). La descarga solo se sugiere si falta histórico.
        falta_historico = any(e["motivo"] == "sin histórico de precios en caché" for e in excluidas)
        return {
            "disponible": False,
            "excluidas": excluidas,
            "nota": (
                "Ninguna posición se puede dibujar ("
                + "; ".join(f"{e['symbol']}, {e['motivo']}" for e in excluidas[:4]) + ")."
                + (" Abre Cartera y pulsa «Descargar histórico completo» para que haya con qué dibujar."
                   if falta_historico else "")
            ),
        }

    # El calendario sale de los precios, no de un rango inventado: así los
    # puntos caen en sesiones reales y no en domingos.
    desde = min(p["opened_at"] for p in usables)
    calendario = sorted(
        {
            d
            for p in usables
            for d in idx_precio[p["symbol"]][0]
            if desde <= d <= hoy
        }
    )
    if len(calendario) < MIN_PUNTOS:
        return {
            "disponible": False,
            "excluidas": excluidas,
            "nota": (
                f"Solo {len(calendario)} sesiones desde la primera compra: hacen falta "
                f"al menos {MIN_PUNTOS} para que una curva sea una curva."
            ),
        }

    cierres = sorted({p["closed_at"] for p in usables if p.get("closed_at")})
    # Lo que costó cada lote, una vez y al tipo del día de su compra: la regla de la
    # tarjeta «Invertido» (`portfolio._coste_al_tipo_de_compra`), también cuando la
    # serie no llega hasta allí: el de hoy, y se dice.
    costes, al_tipo_de_hoy = [], []
    for p in usables:
        tipo = 1.0
        if p["currency"] != base:
            tipo = _vigente(*idx_fx[p["currency"]], p["opened_at"])
            if not tipo:
                tipo = _vigente(*idx_fx[p["currency"]], hoy)
                al_tipo_de_hoy.append(p["symbol"])
        costes.append(p["quantity"] * p["cost_basis"] / tipo if tipo else None)
    puntos = []
    for d in calendario:
        valor = invertido = 0.0
        abiertas = 0
        for p, coste in zip(usables, costes):
            unitario = _unitario(p, d, idx_precio, idx_fx, base)
            if unitario is None or coste is None:
                continue
            valor += p["quantity"] * unitario
            invertido += coste
            abiertas += 1
        puntos.append(
            {
                "fecha": d.isoformat(),
                "valor": round(valor, 2),
                "invertido": round(invertido, 2),
                "abiertas": abiertas,
            }
        )

    _encadenar_indice(puntos, usables, calendario, idx_precio, idx_total, idx_fx, base)

    return {
        "disponible": True,
        "base": base,
        "puntos": _adelgazar(puntos),
        "desde": calendario[0].isoformat(),
        "hasta": calendario[-1].isoformat(),
        "sesiones": len(calendario),
        "excluidas": excluidas,
        "cierres": [c.isoformat() for c in cierres],
        "resumen": _resumen(puntos),
        "aviso": _aviso(
            base, cierres, excluidas, any(p["currency"] != base for p in usables),
            al_tipo_de_hoy=sorted(set(al_tipo_de_hoy)),
            con_dividendos=con_dividendos is not None,
            solo_ajustadas=sorted({p["symbol"] for p in usables} & set(solo_ajustadas or [])),
        ),
    }


def _unitario(p: dict, d: date, idx: dict, idx_fx: dict, base: str) -> float | None:
    """Lo que valía una acción de este lote el día `d`, en la base. None si el lote
    no estaba abierto, o sin precio o sin tipo vigente: ese día no cuenta."""
    if d < p["opened_at"] or (p.get("closed_at") and d >= p["closed_at"]):
        return None
    precio = _vigente(*idx[p["symbol"]], d)
    if precio is None or p["currency"] == base:
        return precio
    por_usd = _vigente(*idx_fx[p["currency"]], d)
    return precio / por_usd if por_usd else None


def _encadenar_indice(
    puntos: list[dict],
    posiciones: list[dict],
    calendario: list[date],
    idx_precio: dict,
    idx_total: dict,
    idx_fx: dict,
    base: str,
) -> None:
    """Añade a cada punto un índice base 100 inmune a compras y ventas.

    Lo escribe in situ porque el índice no es un dato aparte: es la otra lectura
    del mismo recorrido.

    ## Por qué hace falta

    El drawdown calculado sobre el valor bruto cuenta las VENTAS como caídas. En
    la cartera de prueba, vender una posición hundió la línea un 10,5 % y el
    resumen publicaba «peor caída vivida: −11,8 %» — casi entera, tu propia
    decisión de vender presentada como un golpe del mercado. Exactamente lo
    contrario de lo que sirve para saber si aguantarías otra vez.

    Cada día se encadena el retorno calculado SOLO sobre los lotes que estaban
    abiertos ese día y el anterior. Uno que entra o sale no aporta retorno el día
    del movimiento: aporta a partir del siguiente. Así el índice mide lo que hizo
    el mercado con tu dinero, y el valor bruto mide cuánto dinero había — dos
    preguntas distintas que estaban dando un solo número.

    El peso de cada lote es lo que valía el día ANTERIOR. Con el de ese mismo día,
    que ya lleva dentro la subida, lo que más sube pesaba de más todos los días: KO
    y NVDA compradas a partes iguales y sin tocar subieron un 133,9 % y salía
    «+188,7 %». Y por lote, no por símbolo: el segundo pisaba al primero, y KO en
    lotes de 999 y 1 contaba como una sola acción (24 dic).

    `idx_total`: los cierres ajustados por dividendos, que son los que dan el
    retorno; el peso sale de lo que valía de verdad (`idx_precio`).
    """
    valor = 100.0
    previo: dict[int, tuple[float, float]] = {}

    for i, d in enumerate(calendario):
        actual: dict[int, tuple[float, float]] = {}
        for n, p in enumerate(posiciones):
            precio, total = (_unitario(p, d, idx, idx_fx, base) for idx in (idx_precio, idx_total))
            if precio and total:
                actual[n] = (p["quantity"] * precio, total)
        comunes = [n for n in actual if n in previo]
        peso_total = sum(previo[n][0] for n in comunes)
        if peso_total > 0:
            valor *= sum(previo[n][0] * actual[n][1] / previo[n][1] for n in comunes) / peso_total
        puntos[i]["indice"] = round(valor, 3)
        previo = actual


def _adelgazar(puntos: list[dict], maximo: int = MAX_PUNTOS) -> list[dict]:
    """Recorta la serie conservando primero, último y los extremos del valor.

    Mismo cuidado que en la curva de crisis: un remuestreo que se salta el
    mínimo enseña una caída más suave de la que hubo, y entonces el dibujo
    desmiente al resumen que va justo al lado.
    """
    if len(puntos) <= maximo:
        return puntos
    paso = (len(puntos) - 1) / (maximo - 1)
    indices = {round(i * paso) for i in range(maximo)}
    indices.add(0)
    indices.add(len(puntos) - 1)
    indices.add(min(range(len(puntos)), key=lambda i: puntos[i]["valor"]))
    indices.add(max(range(len(puntos)), key=lambda i: puntos[i]["valor"]))
    return [puntos[i] for i in sorted(indices)]


def _resumen(puntos: list[dict]) -> dict:
    """El pico, el suelo y la peor caída del recorrido REAL de tu dinero.

    Se calcula sobre la serie completa y no sobre la adelgazada: el resumen no
    puede depender de cuántos puntos quepan en el dibujo.

    La caída máxima sale del ÍNDICE encadenado, no del valor bruto. Sobre el
    valor bruto, vender una posición cuenta como una caída — en la cartera de
    prueba publicaba un −11,8 % del que un −10,5 % era la venta. El índice no
    se entera de compras ni de ventas, así que su drawdown es lo que de verdad
    te hizo el mercado, que es lo único que dice si aguantarías otra vez.
    """
    if not puntos:
        return {"disponible": False}
    valores = [p["valor"] for p in puntos if p["valor"] > 0]
    if not valores:
        return {"disponible": False}

    peor, pico_en, valle_en = 0.0, puntos[0]["fecha"], puntos[0]["fecha"]
    pico_idx, pico_idx_en = puntos[0].get("indice", 100.0), puntos[0]["fecha"]
    for p in puntos:
        idx = p.get("indice")
        if idx is None or idx <= 0:
            continue
        if idx > pico_idx:
            pico_idx, pico_idx_en = idx, p["fecha"]
        caida = idx / pico_idx - 1
        if caida < peor:
            peor, pico_en, valle_en = caida, pico_idx_en, p["fecha"]

    pico_valor = max(valores)
    ultimo = puntos[-1]
    indice_final = ultimo.get("indice", 100.0)
    return {
        "disponible": True,
        "maximo": round(pico_valor, 2),
        "actual": ultimo["valor"],
        "invertido_actual": ultimo["invertido"],
        "max_drawdown_pct": round(peor * 100, 1),
        "drawdown_desde": pico_en,
        "drawdown_hasta": valle_en,
        "bajo_maximo_pct": round((ultimo["valor"] / pico_valor - 1) * 100, 1)
        if pico_valor
        else None,
        # El índice encadenado: qué ha hecho el mercado con tu dinero, al margen
        # de cuánto dinero pusiste o sacaste por el camino.
        "indice_final": round(indice_final, 2),
        "rendimiento_pct": round(indice_final - 100, 1),
    }


def _aviso(base: str, cierres: list[date], excluidas: list[dict], hay_divisas: bool, *,
           al_tipo_de_hoy: list[str], con_dividendos: bool, solo_ajustadas: list[str]) -> str:
    partes = [
        f"Es el valor de las posiciones ABIERTAS en {base}, no el de tu cuenta: el "
        "efectivo que anotas no entra en la curva, ni el de cada venta tampoco."
    ]
    if cierres:
        partes.append(
            f"Cerraste algo en {len(cierres)} {plural(len(cierres), 'fecha', 'fechas')} "
            f"({', '.join(c.isoformat() for c in cierres[:3])}"
            f"{'…' if len(cierres) > 3 else ''}), y cada cierre hace BAJAR la línea. "
            "Eso es una retirada, no una pérdida."
        )
    if hay_divisas:
        partes.append(
            "Cada día se convierte con el tipo vigente ESE día, no con el de hoy: "
            "usar el actual convertiría un movimiento de divisa en uno de la acción. "
            "Lo invertido, con el del día de cada compra: no se mueve si no compras ni vendes."
        )
    if al_tipo_de_hoy:
        partes.append(f"El coste de {', '.join(al_tipo_de_hoy[:4])} va al tipo de hoy: la serie no llega a su compra.")
    if con_dividendos:
        partes.append("El rendimiento y la peor caída cuentan los dividendos, como si se reinvirtieran; "
                      "la línea de valor y lo invertido, no.")
    if solo_ajustadas:
        partes.append(
            f"De {', '.join(solo_ajustadas[:4])}{'…' if len(solo_ajustadas) > 4 else ''} solo hay cierres ajustados "
            "por dividendos: su valor de antes sale por debajo del que tuvo.")
    if excluidas:
        # Con el motivo de cada una: «por no tener histórico» se decía también de
        # una moneda desconocida o en céntimos, que lo tienen y no se convierten.
        nombres = "; ".join(f"{e['symbol']}, {e['motivo']}" for e in excluidas[:4])
        partes.append(
            f"{len(excluidas)} {plural(len(excluidas), 'posición queda', 'posiciones quedan')} fuera de la curva ({nombres}): "
            "la línea describe el resto."
        )
    return " ".join(partes)
