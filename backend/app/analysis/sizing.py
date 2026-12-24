"""Cuánto comprar. Separado de qué comprar, porque son preguntas distintas.

`decision.py` analiza **una empresa**: si la tesis se sostiene, dónde está el
stop, qué la invalidaría. Todo eso se puede contestar mirándola sola.

El tamaño no. Cuánto poner en una idea depende de qué más tienes, de cuánto se
parecen entre sí tus posiciones y de cuánta volatilidad soporta la cartera
entera. La misma empresa, con la misma tesis y el mismo stop, merece un peso
distinto según el resto del libro — y una función que solo mira una empresa no
puede saberlo.

Tenerlas juntas producía un error concreto y silencioso: `decide()` devolvía
«peso sugerido 12,5 %» para cada idea por separado, así que aceptar ocho ideas
daba el 100 % de la cartera en ocho apuestas, varias del mismo sector, sin que
nada lo impidiera. Cada número era correcto; el conjunto, insostenible.

Cuatro límites, en orden de aplicación:

1. **Por posición.** Ninguna idea pasa de un tope, diga lo que diga la
   aritmética del riesgo. Un stop muy ceñido puede justificar un 25 % de la
   cartera en una sola empresa; el modelo puede estar equivocado sobre esa
   empresa, y entonces el tamaño no te salva el stop.
2. **Por sector.** Cinco tecnológicas no son cinco apuestas.
3. **Por correlación.** El sector es una aproximación; lo que de verdad importa
   es qué se mueve junto. Dos empresas de sectores distintos con correlación
   0,85 son una sola posición repartida.
4. **Volatility targeting.** Se escala el libro entero para que la volatilidad
   estimada de la cartera se acerque a un objetivo. Solo hacia ABAJO: escalar
   hacia arriba es apalancarse, y eso es una decisión que no toma un algoritmo.

Los cuatro cuentan **lo que ya tienes**, no solo lo que se propone comprar. Un
tope que ignora la cartera abierta no es un tope: con un 20 % en tecnología ya
en el libro, seguía autorizando otro 25 % del mismo sector y el resultado era un
45 % en una sola apuesta con el límite marcando verde.
"""

from __future__ import annotations

import math

from app import datos
from app.etiquetas import nombre_de_sector
from app.formato import fmt_fecha, fmt_frente, fmt_num, fmt_pct, plural
from app.registro import log

# --- Límites. Todos aquí, con nombre, para poder discutirlos. ---

MAX_POR_POSICION_PCT = 10.0     # ninguna idea pasa de aquí, diga lo que diga el stop
MAX_POR_SECTOR_PCT = 25.0
MAX_POR_CLUSTER_PCT = 25.0      # lo que se mueve junto cuenta como uno
UMBRAL_CORRELACION = 0.70       # a partir de aquí, dos posiciones son una
OBJETIVO_VOL_ANUAL_PCT = 12.0   # volatilidad que se busca para la cartera
# El principio del recorte que deja TODAS las ideas a cero por la volatilidad del
# libro. El coste de oportunidad lo busca para explicar por qué una idea no cabe;
# antes buscaba el texto «0 %» suelto, que se rompía con solo cambiar el espacio.
RECORTE_SIN_HUECO_DE_RIESGO = "Ideas nuevas al 0\u00a0%"
SESIONES_ANO = 252

# Volatilidad que se SUPONE cuando no se pudo medir. Está por encima de la
# típica de una acción grande (20-25 %) a propósito: el error tiene que empujar
# hacia recortar, no hacia comprar.
#
# Antes, una posición sin volatilidad se excluía del cálculo en silencio, y eso
# hacía que faltar un dato ABARATARA el riesgo: dos posiciones al 40 % daban
# 0,3464 con las dos medidas y 0,2000 si a una le faltaba. Menos información
# producía menos riesgo aparente y por tanto más compra autorizada, que es
# exactamente al revés de como debe comportarse.
#
# Es un supuesto, no un dato, y por eso viaja declarado en `controles`.
VOL_SUPUESTA_PCT = 35.0

# Una idea cuya EVIDENCIA es baja (datos que faltan, precio viejo, valoración
# muy sensible, resultados inminentes: `analysis/confianza.py`) entra a la mitad
# de su peso bruto. No es una fórmula escondida: es un recorte con nombre que
# aparece en `controles` y en los recortes de cada idea.
FACTOR_EVIDENCIA_BAJA = 0.5

# Correlación que se supone entre dos posiciones cuyo par no se pudo medir.
# Ni independencia (que subestima) ni movimiento idéntico (que paraliza).
CORRELACION_SUPUESTA = 0.5


# --- Correlación y agrupación ------------------------------------------------


def correlacion(a: list[float], b: list[float]) -> float | None:
    """Correlación de Pearson entre dos series de retornos."""
    n = min(len(a), len(b))
    if n < 20:
        return None
    a, b = a[-n:], b[-n:]
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    return cov / math.sqrt(va * vb)


def matriz_correlacion(retornos: dict[str, list[float]]) -> dict[tuple[str, str], float]:
    simbolos = sorted(retornos)
    salida: dict[tuple[str, str], float] = {}
    for i, a in enumerate(simbolos):
        for b in simbolos[i + 1 :]:
            c = correlacion(retornos[a], retornos[b])
            if c is not None:
                salida[(a, b)] = round(c, 3)
    return salida


def agrupar_por_correlacion(
    simbolos: list[str],
    corr: dict[tuple[str, str], float],
    umbral: float = UMBRAL_CORRELACION,
) -> list[list[str]]:
    """Agrupa lo que se mueve junto. Componentes conexas por encima del umbral.

    Se usa enlace simple (basta con que UNA pareja supere el umbral) a
    propósito: para el riesgo, lo relevante es que exista un camino de
    correlación alta entre dos posiciones. Exigir que todas las parejas del
    grupo estén correlacionadas partiría clusters reales en trozos y daría una
    falsa sensación de diversificación.
    """
    padre = {s: s for s in simbolos}

    def raiz(x):
        while padre[x] != x:
            padre[x] = padre[padre[x]]
            x = padre[x]
        return x

    for (a, b), c in corr.items():
        if a in padre and b in padre and abs(c) >= umbral:
            ra, rb = raiz(a), raiz(b)
            if ra != rb:
                padre[ra] = rb

    grupos: dict[str, list[str]] = {}
    for s in simbolos:
        grupos.setdefault(raiz(s), []).append(s)
    return [sorted(g) for g in grupos.values()]


# --- Volatilidad de la cartera -----------------------------------------------


def volatilidad_cartera(
    pesos: dict[str, float],
    vol_anual: dict[str, float],
    corr: dict[tuple[str, str], float],
) -> float | None:
    """√(wᵀΣw) anualizada. **Pesos y volatilidades, ambos en FRACCIÓN.**

    El contrato de unidades es explícito y no se adivina: 0,10 para un 10 % de
    peso y 0,20 para un 20 % de volatilidad. Devuelve también fracción.

    Sumar volatilidades ponderadas sería el error clásico y siempre exagera:
    ignora que las posiciones no se mueven a la vez. Y usar correlación cero
    sería el error contrario, que subestima justo en las caídas —cuando todo
    se correlaciona— y es el más caro de los dos.
    """
    # `vol_anual.get(s)` excluía en silencio lo no medido Y descartaba una
    # volatilidad legítima de 0.0 por ser *falsy*. Ahora lo que no se puede
    # medir se SUPONE alto (`VOL_SUPUESTA_PCT`) en vez de desaparecer: un dato
    # que falta no puede abaratar el riesgo.
    conocidas = {
        s: v
        for s in pesos
        if (v := datos.numero(vol_anual.get(s))) is not None and v >= 0
    }
    # El sustituto se ancla a la cartera que hay delante, no a una constante.
    # Con un tope fijo del 35 %, un libro de nombres al 40 % seguía abaratándose
    # al faltar un dato: el supuesto era «prudente» en abstracto y optimista en
    # concreto. Suponer al menos lo peor que ya se ha medido cierra esa puerta —
    # faltar un dato no puede salir más barato que el peor nombre conocido.
    supuesto = max([VOL_SUPUESTA_PCT / 100, *conocidas.values()])
    vols = {s: conocidas.get(s, supuesto) for s in pesos}
    simbolos = [s for s in vols]
    if not simbolos:
        return None
    # UNIDADES EXPLÍCITAS. Antes se adivinaban por magnitud («si la volatilidad
    # pasa de 3, estará en porcentaje»), y eso fallaba justo con las carteras
    # tranquilas: dos activos al 2,5 % anual se tomaban por fracciones y daban
    # una volatilidad de cartera del 216 %, con lo que el targeting habría
    # recortado el libro a la nada. Un heurístico de unidades es un bug
    # esperando su caso; el contrato se declara y ya está.
    total = 0.0
    for i, a in enumerate(simbolos):
        for b in simbolos[i:]:
            wa = datos.numero(pesos[a]) or 0.0
            wb = datos.numero(pesos[b]) or 0.0
            va, vb = vols[a], vols[b]
            if a == b:
                total += (wa * va) ** 2
            else:
                c = datos.numero(corr.get((min(a, b), max(a, b))))
                # Sin correlación medida se asume 0,5: ni independencia (que
                # subestimaría) ni movimiento idéntico (que paralizaría la
                # cartera). Es un supuesto, y como tal se declara.
                c = CORRELACION_SUPUESTA if c is None else c
                total += 2 * wa * wb * va * vb * c
    # `total` no puede ser NaN ya —todo viene saneado— pero la comprobación se
    # queda: si alguna vez vuelve a serlo, devolver None aquí apagaría el
    # objetivo de volatilidad entero sin decir nada, que fue el fallo P0-3.
    if not math.isfinite(total) or total < 0:
        return None
    return math.sqrt(total)


# --- El dimensionador ---------------------------------------------------------


def _frase_base(base_cartera: str, detalle_base: str | None, cartera_vacia: bool = False,
                parcial: bool = False, sin_posiciones: bool = False) -> str:
    """La frase de BASE_CARTERA, con el detalle dentro: donde la frase lo marca
    (`{detalle}`) o, si no, antes del punto final.

    Con posiciones abiertas sin valorar (`parcial`) la frase no puede afirmar una
    dirección: sin efectivo anotado decía «tu concentración real es menor y los
    topes aprietan antes de lo debido… Puedes anotarlo» junto al aviso «el
    tamaño es una cota superior», y anotado tampoco se sumaría (revisión 9). Sin
    ninguna valorada, tampoco puede hablar de «las valoradas que pesan de más»
    (revisión 8). Sin efectivo anotado no hay detalle que dar; anotado y sin tipo
    de cambio, el detalle es el motivo del tipo y se queda (revisión 10), junto a
    «no se pudo pasar a dólares»: al final, detrás de «el tamaño puede quedarse
    corto o pasarse», parecía explicar eso (revisión 11).

    Sin ninguna posición abierta (`sin_posiciones`), ni valorada ni sin valorar,
    no hay «lo que ya tienes» que medir: con la cartera vacía y sin efectivo, la
    nota hablaba del «valor de tus posiciones abiertas» y de «si guardas
    liquidez», y el panel ponía «Liquidez 61,1 %» sin decir de qué capital
    (revisión 12, visual)."""
    if sin_posiciones and not parcial and base_cartera in _BASE_SIN_POSICIONES:
        base_cartera = _BASE_SIN_POSICIONES[base_cartera]
    if parcial or base_cartera == "invertido_parcial":
        if cartera_vacia:
            base_cartera, detalle_base = "parcial_sin_valoradas", None
        elif base_cartera == "invertido":
            base_cartera, detalle_base = "parcial_sin_efectivo", None
        elif base_cartera == "invertido_sin_cambio":
            # Anotado pero sin tipo: «aunque lo anotaras» se lo decía a quien ya lo
            # había anotado, y se perdía el motivo del tipo de cambio que la
            # revisión 3 había hecho llegar (revisión 10). El detalle se queda.
            base_cartera = "parcial_sin_cambio"
    frase = BASE_CARTERA.get(base_cartera, BASE_CARTERA["invertido"])
    if "{detalle}" in frase:
        return frase.replace("{detalle}", f" {detalle_base}" if detalle_base else "")
    return f"{frase[:-1]} {detalle_base}." if detalle_base else frase


def efecto_cartera_parcial(n: int, hay_valoradas: bool, con_tamano: bool = True) -> str:
    """Qué hacen al tamaño `n` posiciones abiertas sin valorar. Una sola frase
    para Hoy y la ficha: Hoy seguía con «Tu concentración real es mayor» al lado
    de la nota «puede quedarse corto o pasarse», y la ficha ya no lo decía
    (revisión 8). Con valoradas, las que faltan aflojan los topes de su sector y
    las valoradas, que pesan de más, aprietan los del resto (revisión 7). Sin
    ninguna, los topes no ven nada de lo que ya tienes: solo pueden quedarse
    flojos, y el tamaño es una cota superior. Sin nada que dimensionar
    (`con_tamano` falso), sin hablar de un tamaño: Hoy sin candidatas decía «Hoy
    no hay candidatas que dimensionar» y, al lado, «el tamaño puede quedarse
    corto» (revisión 9)."""
    no_cuenta = "no cuenta" if n == 1 else "no cuentan"
    if not con_tamano:
        return (f"{no_cuenta} en los topes por sector y correlación"
                + (", y no hay ninguna posición valorada." if not hay_valoradas else "."))
    if not hay_valoradas:
        return (f"{no_cuenta} en los topes por sector y correlación, y no hay ninguna posición valorada: "
                "los topes no ven nada de lo que ya tienes, así que el tamaño es una cota superior.")
    return (f"{no_cuenta} en los topes por sector y correlación, y las valoradas pesan de más sobre una "
            "cartera incompleta: el tamaño puede quedarse corto o pasarse.")


def aviso_cartera_parcial(n: int, cuales: str, hay_valoradas: bool, con_tamano: bool = True) -> str:
    """El aviso entero, el mismo en Hoy y en la ficha: cuántas, cuáles (`cuales`,
    ya escrito, con su motivo) y qué hacen al tamaño."""
    cuantas = plural(n, "posición abierta sin valorar", "posiciones abiertas sin valorar")
    return f"{n} {cuantas} ({cuales}) {efecto_cartera_parcial(n, hay_valoradas, con_tamano)}"

# Sobre qué se miden los pesos de lo que ya tienes, dicho en la nota del tamaño.
BASE_CARTERA = {
    "capital": (
        "el peso de lo que ya tienes se mide sobre tu capital total: posiciones "
        "abiertas más el efectivo anotado."
    ),
    "invertido": (
        "el peso de lo que ya tienes se mide sobre el valor de tus posiciones "
        "abiertas, porque no hay efectivo anotado que sumar (o no se pudo pasar a "
        "dólares): si guardas liquidez, tu concentración real es menor y los topes "
        "aprietan antes de lo debido. Puedes anotarlo en Cartera."
    ),
    # Anotado pero sin tipo de cambio: no se le pide que lo anote (revisión 3);
    # el detalle dice qué moneda y por qué.
    "invertido_sin_cambio": (
        "el peso de lo que ya tienes se mide sobre el valor de tus posiciones "
        "abiertas: el efectivo está anotado, pero no se pudo pasar a dólares y no "
        "se supone 1:1. Los topes aprietan antes de lo debido, que es el lado prudente."
    ),
    # Con posiciones que el barrido no valora, sumar todo el efectivo a media
    # cartera inventaría liquidez (revisión de M3): se mide sin él y se dice.
    "invertido_parcial": (
        "el peso de lo que ya tienes se mide sobre el valor de las posiciones que "
        "este barrido puede valorar, sin sumar el efectivo anotado: hay posiciones "
        "fuera del barrido, y sumar todo el efectivo a una parte de la cartera daría "
        "una liquidez que no tienes. Ojo: los topes por sector y correlación no ven "
        "las posiciones que faltan (eso los afloja en su sector) y las valoradas pesan "
        "de más (eso los aprieta en el resto), así que el tamaño puede quedarse corto "
        "o pasarse."
    ),
    # Con posiciones abiertas sin valorar y sin efectivo anotado: ni «aprietan
    # antes de lo debido» ni «anótalo», que tampoco se sumaría (revisión 9).
    # Anotado y sin tipo de cambio es `parcial_sin_cambio` (revisión 10).
    "parcial_sin_efectivo": (
        "el peso de lo que ya tienes se mide sobre el valor de las posiciones que "
        "este barrido puede valorar, sin efectivo que sumar (aunque lo anotaras, no "
        "se sumaría a una parte de la cartera). Ojo: los topes por sector y "
        "correlación no ven las posiciones que faltan (eso los afloja en su sector) "
        "y las valoradas pesan de más (eso los aprieta en el resto), así que el "
        "tamaño puede quedarse corto o pasarse."
    ),
    "parcial_sin_cambio": (
        "el peso de lo que ya tienes se mide sobre el valor de las posiciones que "
        "este barrido puede valorar: el efectivo está anotado, pero no se pudo pasar "
        "a dólares{detalle}, y con posiciones sin valorar tampoco se sumaría. Ojo: los topes "
        "por sector y correlación no ven las posiciones que faltan (eso los afloja en "
        "su sector) y las valoradas pesan de más (eso los aprieta en el resto), así "
        "que el tamaño puede quedarse corto o pasarse."
    ),
    "parcial_sin_valoradas": (
        "el peso de lo que ya tienes no se puede medir: ninguna posición abierta se "
        "pudo valorar, y el efectivo no se suma a una cartera que no se ve. Ojo: los "
        "topes por sector y correlación no ven nada de lo que ya tienes, así que el "
        "tamaño es una cota superior."
    ),
    # Sin ninguna posición abierta (`_BASE_SIN_POSICIONES`): no hay peso de lo
    # que ya tienes, y sin efectivo conocido los pesos y la liquidez son
    # porcentajes de un capital que la app no conoce (revisión 12, visual).
    "vacia_sin_efectivo": (
        "no tienes posiciones abiertas ni efectivo anotado, así que la app no conoce "
        "tu capital: cada peso, y la liquidez que queda, es un porcentaje del dinero "
        "que dediques a la cartera, no un importe. Puedes anotar el efectivo en Cartera."
    ),
    "vacia_sin_cambio": (
        "no tienes posiciones abiertas y el efectivo está anotado, pero no se pudo "
        "pasar a dólares{detalle}, así que la app no conoce tu "
        "capital: cada peso, y la liquidez que queda, es un porcentaje del dinero que "
        "dediques a la cartera, no un importe."
    ),
    "vacia_con_efectivo": (
        "no tienes posiciones abiertas, así que tu capital es solo el efectivo{detalle}: "
        "cada peso, y la liquidez que queda, es un porcentaje de ese efectivo."
    ),
}

# La frase de cada base cuando no hay ninguna posición abierta.
_BASE_SIN_POSICIONES = {
    "invertido": "vacia_sin_efectivo",
    "invertido_sin_cambio": "vacia_sin_cambio",
    "capital": "vacia_con_efectivo",
}


def dimensionar(
    candidatas: list[dict],
    *,
    retornos: dict[str, list[float]] | None = None,
    correlaciones: dict[tuple[str, str], float] | None = None,
    cartera: list[dict] | None = None,
    objetivo_vol_pct: float = OBJETIVO_VOL_ANUAL_PCT,
    max_posicion_pct: float = MAX_POR_POSICION_PCT,
    max_sector_pct: float = MAX_POR_SECTOR_PCT,
    max_cluster_pct: float = MAX_POR_CLUSTER_PCT,
    base_cartera: str = "invertido",
    detalle_base: str | None = None,
    parcial: bool = False,
    sin_posiciones: bool = False,
) -> dict:
    """Convierte ideas en pesos de cartera, aplicando todos los límites.

    `base_cartera` dice sobre qué se midieron los pesos de `cartera`: «capital»
    (posiciones más el efectivo anotado) o «invertido» (solo posiciones, sin
    efectivo conocido), o «invertido_parcial» (había efectivo, pero no se sumó
    porque faltan posiciones por valorar). Solo cambia la nota, que antes
    afirmaba siempre que la app no registra el efectivo, también después de la
    migración 0008. `detalle_base` se añade a esa frase (qué efectivo y de cuándo).
    `parcial`: hay posiciones abiertas que no se pudieron valorar y no están en
    `cartera`; la frase lo tiene en cuenta (revisión 9). `sin_posiciones`: no hay
    ninguna posición abierta, ni valorada ni sin valorar; `cartera` vacía no lo
    dice, porque el coste de oportunidad quita de ella la propia candidata
    (revisión 12, visual).

    `candidatas`: [{symbol, sector, peso_bruto_pct, vol_anual_pct}]. El peso
    bruto es el que sale del riesgo por operación — el que `decision.py` calcula
    mirando solo esa empresa. Aquí se recorta.

    `cartera`: [{symbol, sector, peso_pct, vol_anual_pct}], las posiciones ya
    abiertas. **Ocupan presupuesto pero no se redimensionan**: qué hacer con lo
    que ya tienes es una decisión de mantener o soltar, y esa la toma
    `decision.py` mirando la tesis, no el dimensionador mirando el tamaño. Sin
    este argumento los topes solo veían las ideas nuevas, con lo que un libro
    con un 20 % en tecnología seguía autorizando otro 25 % del mismo sector: el
    tope existía en el código y no existía en la cartera.

    `correlaciones`: la matriz ya medida, {(a, b): correlación} con a < b, para quien
    tiene las fechas de cada serie (`oportunidad.correlaciones_por_fecha`). `retornos`
    las casa por posición: solo vale si todas acaban el mismo día y no les falta ninguno.

    Los pesos devueltos son lo que se AÑADE, no el peso final de la posición.
    """
    cartera = cartera or []
    # Todo saneado en la frontera: un NaN en un peso del libro contaminaba cada
    # «ocupado» y con él todos los topes, que pasaban a comparar contra NaN —o
    # sea, a no comparar nada.
    en_libro = {p["symbol"]: (datos.numero(p.get("peso_pct")) or 0.0) for p in cartera}
    sector_libro = {p["symbol"]: p.get("sector") or "Sin sector" for p in cartera}
    vol_libro = {
        p["symbol"]: v
        for p in cartera
        if (v := datos.porcentaje(p.get("vol_anual_pct"))) is not None
    }

    controles: list[dict] = []

    if not candidatas:
        return {
            "pesos": {},
            "recortes": [],
            "recortes_ideas": [],
            "clusters": [],
            "controles": [],
            "todos_los_limites_aplicados": True,
            "nota": "Sin candidatas que dimensionar.",
        }

    pesos = {c["symbol"]: (datos.numero(c.get("peso_bruto_pct")) or 0.0) for c in candidatas}
    pesos = {s: w if w > 0 else 0.0 for s, w in pesos.items()}
    sectores = {c["symbol"]: c.get("sector") or "Sin sector" for c in candidatas}
    vols = {
        c["symbol"]: v
        for c in candidatas
        if (v := datos.porcentaje(c.get("vol_anual_pct"))) is not None
    }
    recortes: list[str] = []
    # Cada recorte con las ideas a que afecta, en el mismo orden que `recortes`:
    # la tarjeta de cada idea lo deducía del texto, buscando su símbolo en la
    # frase («KO» no es parte de «KOF»), y el que no nombraba a ninguna valía
    # para todas (decisión de Victor, 30 nov). `todas`: el recorte vale para
    # cualquier idea nueva, también las que no se han dimensionado.
    recortes_ideas: list[dict] = []

    def recortar(texto: str, limite: str, ideas: list[str], todas: bool = False) -> None:
        recortes.append(texto)
        recortes_ideas.append({"texto": texto, "limite": limite, "ideas": ideas, "todas": todas})

    # 0) Evidencia baja → la mitad del peso bruto. Solo si la candidata trae su
    #    nivel de confianza; sin él no se recorta ni se infla: se dice.
    con_confianza = [c for c in candidatas if c.get("confianza") is not None]
    for c in con_confianza:
        if c["confianza"] == "baja" and pesos.get(c["symbol"]):
            nuevo = pesos[c["symbol"]] * FACTOR_EVIDENCIA_BAJA
            recortar(
                f"{c['symbol']}: {fmt_pct(pesos[c['symbol']], en_puntos=True)} → {fmt_pct(nuevo, en_puntos=True)} (evidencia BAJA: "
                f"× {fmt_num(FACTOR_EVIDENCIA_BAJA, ceros=False)}). Menos base para la decisión, menos tamaño.",
                "evidencia", [c["symbol"]],
            )
            pesos[c["symbol"]] = nuevo
    if con_confianza:
        controles.append({"limite": "evidencia", "factor_baja": FACTOR_EVIDENCIA_BAJA, "aplicado": True,
                          "motivo": None})

    # 1) Tope por posición. Lo que ya tienes de ese mismo símbolo cuenta contra
    #    el mismo tope: reforzar una posición hasta el 10 % teniendo ya un 8 %
    #    la deja en el 18 %, y el tope diría que todo está en orden.
    for s, w in list(pesos.items()):
        tope = max(0.0, max_posicion_pct - en_libro.get(s, 0.0))
        if w > tope:
            if en_libro.get(s):
                recortar(
                    f"{s}: {fmt_pct(w, en_puntos=True)} → {fmt_pct(tope, en_puntos=True)} (tope por posición). Ya tienes "
                    f"un {fmt_pct(en_libro[s], en_puntos=True)} en {s}, y el tope de "
                    f"{fmt_pct(max_posicion_pct, 0, en_puntos=True)} cuenta lo que tienes más lo que añades.",
                    "posición", [s],
                )
            else:
                recortar(
                    f"{s}: {fmt_pct(w, en_puntos=True)} → {fmt_pct(tope, en_puntos=True)} (tope por posición). "
                    "Un stop ceñido puede justificar aritméticamente mucho más, pero "
                    "el modelo puede estar equivocado sobre esa empresa y entonces el "
                    "tamaño no te salva el stop.",
                    "posición", [s],
                )
            pesos[s] = tope

    controles.append(
        {
            "limite": "posición",
            "tope_pct": max_posicion_pct,
            "aplicado": True,
            "motivo": None,
        }
    )

    # 2) Tope por sector, contando lo que el libro ya ocupa en cada uno.
    ocupado_sector: dict[str, float] = {}
    for s, w in en_libro.items():
        clave = sector_libro[s]
        ocupado_sector[clave] = ocupado_sector.get(clave, 0.0) + w

    pesos, r = _recortar_por_grupo(
        pesos,
        {s: [k for k, v in sectores.items() if v == s] for s in set(sectores.values())},
        max_sector_pct, "sector", ocupado=ocupado_sector,
    )
    for texto, ideas in r:
        recortar(texto, "sector", ideas)
    sin_sector = sorted(s for s, v in sectores.items() if v == "Sin sector")
    controles.append(
        {
            "limite": "sector",
            "tope_pct": max_sector_pct,
            "aplicado": True,
            "sin_sector": sin_sector,
            "motivo": (
                None
                if not sin_sector
                else (
                    f"{len(sin_sector)} {plural(len(sin_sector), 'posición', 'posiciones')} sin sector conocido "
                    f"{plural(len(sin_sector), 'se agrupa', 'se agrupan')} "
                    "en «Sin sector», que se limita como cualquier otro. No se "
                    "reparten por ahí: eso fingiría diversificación."
                )
            ),
        }
    )

    # 3) Tope por correlación. El sector es una aproximación; lo que importa es
    #    qué se mueve junto, y eso cruza sectores. Los clusters se calculan
    #    sobre candidatas Y posiciones abiertas: una idea nueva correlacionada
    #    con algo que ya tienes es la que más falta hace detectar, y mirando
    #    solo las candidatas entre sí era invisible.
    corr = matriz_correlacion(retornos or {}) if correlaciones is None else correlaciones
    clusters = agrupar_por_correlacion(sorted(set(pesos) | set(en_libro)), corr)
    grupos: dict[str, list[str]] = {}
    ocupado_cluster: dict[str, float] = {}
    for g in clusters:
        if len(g) < 2:
            continue
        nombre = f"grupo {'+'.join(g[:3])}{'…' if len(g) > 3 else ''}"
        grupos[nombre] = g
        ya = sum(en_libro.get(s, 0.0) for s in g)
        if ya:
            ocupado_cluster[nombre] = ya
    pesos, r = _recortar_por_grupo(
        pesos, grupos, max_cluster_pct, "correlación", ocupado=ocupado_cluster
    )
    for texto, ideas in r:
        recortar(texto, "correlación", ideas)

    # Y aquí lo que faltaba: DECIR si el tope se ha podido comprobar.
    #
    # Este límite ya se rompió una vez (`37a93cd`): estaba escrito y nunca se
    # ejecutaba porque `dimensionar` recibía `retornos` vacío. Se arregló el
    # sitio que llamaba, no la función — así que seguía bastando con que las
    # series no llegaran para que el tope desapareciera sin dejar rastro.
    # `clusters: []` significaba las dos cosas a la vez: «nada se mueve junto» y
    # «no se pudo mirar». Ahora se distinguen.
    universo = sorted(set(pesos) | set(en_libro))
    posibles = len(universo) * (len(universo) - 1) // 2
    medidas = len(corr)
    completo = posibles > 0 and medidas == posibles
    # Con una sola posición (una idea y nada más en cartera, o reforzar la única
    # que tienes) no hay ninguna pareja que medir: el tope ni se cumple ni se
    # deja sin comprobar, no aplica (decisión de Victor, 30 nov). Salía
    # `aplicado: false` con «Solo se pudieron medir 0 de 0 parejas… NO se ha
    # comprobado», `todos_los_limites_aplicados` en falso, un aviso en el
    # registro a cada compra de un usuario nuevo, y cada pantalla lo filtraba a
    # mano (`parejas_posibles != 0`, revisión 8). `aplicado: None` y no `True`:
    # no se ha comprobado nada, y quien lea solo `aplicado` no debe tomarlo por
    # un tope cumplido.
    no_aplica = posibles == 0
    correlacion = {
        "limite": "correlación",
        "tope_pct": max_cluster_pct,
        "aplicado": None if no_aplica else completo,
        "parejas_medidas": medidas,
        "parejas_posibles": posibles,
        "motivo": (
            None
            if completo
            else "No aplica: una sola posición, sin parejas que medir."
            if no_aplica
            else (
                f"Solo se pudieron medir {medidas} de {posibles} {plural(posibles, 'pareja', 'parejas')}: el tope "
                f"por correlación NO se ha comprobado del todo. «Sin clusters» "
                "aquí no significa que nada se mueva junto, significa que no se "
                "ha podido mirar. Hacen falta al menos 20 retornos comunes por "
                "pareja."
            )
        ),
    }
    if no_aplica:
        correlacion["no_aplica"] = True
    controles.append(correlacion)

    # 4) Volatility targeting sobre el libro entero: el que tienes más el que
    #    propones. Las candidatas traen la volatilidad en PORCENTAJE; aquí se
    #    convierte, que es el único sitio donde se conoce la unidad de origen.
    vols_frac = {s: v / 100 for s, v in vols.items()}
    for s, v in vol_libro.items():
        vols_frac.setdefault(s, v / 100)
    # Lo que no se pudo medir NO se excluye: se supone alto. Excluirlo hacía que
    # faltar un dato abaratara el riesgo, que es el fallo P0-4.
    supuestas = sorted(
        s for s in (set(pesos) | set(en_libro)) if s not in vols_frac
    )

    def vol_con(escala: float) -> float | None:
        combinados = {s: w / 100 for s, w in en_libro.items()}
        for s, w in pesos.items():
            combinados[s] = combinados.get(s, 0.0) + (w * escala) / 100
        return volatilidad_cartera(combinados, vols_frac, corr)

    vol_solo_libro = vol_con(0.0) if en_libro else None
    vol_llena = vol_con(1.0)
    escala = 1.0
    if vol_llena and vol_llena * 100 > objetivo_vol_pct:
        if vol_solo_libro and vol_solo_libro * 100 >= objetivo_vol_pct:
            escala = 0.0
            recortar(
                f"{RECORTE_SIN_HUECO_DE_RIESGO}: la cartera que YA tienes estima un "
                # De su lado del objetivo: con 12,03 decía «un 12,0 % … por encima
                # del objetivo (12 %)» (revisión 10).
                f"{fmt_frente(vol_solo_libro, objetivo_vol_pct / 100, pct=True)} de volatilidad, por encima del "
                f"objetivo ({fmt_pct(objetivo_vol_pct, en_puntos=True, ceros=False)}). No es que las ideas sean malas "
                "— es que no cabe más riesgo. Bajar del objetivo pasa por soltar "
                "algo de lo que ya tienes, y eso no lo decide el dimensionador.",
                "volatilidad", sorted(pesos), todas=True,
            )
        else:
            # Bisección en vez de despejar: con un libro ya abierto la
            # volatilidad combinada no es proporcional a la escala (hay términos
            # cruzados entre lo que tienes y lo que añades), así que la fórmula
            # cerrada «objetivo / vol» solo vale para la cartera vacía.
            bajo, alto = 0.0, 1.0
            for _ in range(40):
                medio = (bajo + alto) / 2
                v = vol_con(medio)
                if v and v * 100 > objetivo_vol_pct:
                    alto = medio
                else:
                    bajo = medio
            escala = bajo
            recortar(
                f"Ideas nuevas escaladas al {fmt_pct(escala, 0)}: la volatilidad "
                f"estimada de la cartera combinada ({fmt_frente(vol_llena, objetivo_vol_pct / 100, pct=True)}) "
                f"superaba el objetivo ({fmt_pct(objetivo_vol_pct, en_puntos=True, ceros=False)}).",
                "volatilidad", sorted(pesos), todas=True,
            )
        pesos = {s: w * escala for s, w in pesos.items()}

    controles.append(
        {
            "limite": "volatilidad",
            "objetivo_pct": objetivo_vol_pct,
            # «Aplicado» exige que exista al menos UNA volatilidad medida de
            # verdad. Si todas son supuestas, esto no es un control: es una
            # comprobación contra un número que nos hemos inventado, y llamarlo
            # límite cumplido sería el mismo autoengaño que se está corrigiendo.
            "aplicado": bool(vols_frac),
            "sin_volatilidad": supuestas,
            "vol_supuesta_pct": VOL_SUPUESTA_PCT if supuestas else None,
            "motivo": (
                None
                if not supuestas and vols_frac
                else (
                    "Ninguna posición tiene volatilidad medida: el objetivo de "
                    f"volatilidad NO se ha comprobado. Se escala igual suponiendo un "
                    f"{fmt_pct(VOL_SUPUESTA_PCT, 0, en_puntos=True)} para todas, que es prudente, pero es un "
                    "supuesto entero."
                    if not vols_frac
                    else (
                        f"{len(supuestas)} sin volatilidad medida ({', '.join(supuestas[:5])}): "
                        f"se les supone un {fmt_pct(VOL_SUPUESTA_PCT, 0, en_puntos=True)} anual. El supuesto es "
                        "alto a propósito — un dato que falta no puede abaratar el riesgo."
                    )
                )
            ),
        }
    )

    # Un límite que no se aplicó deja rastro también fuera de la pantalla: la
    # pantalla no la mira nadie a las tres de la mañana. Uno que no aplica, no:
    # no hay nada que mirar (decisión de Victor, 30 nov).
    for c in controles:
        if not c["aplicado"] and not c.get("no_aplica"):
            log("riesgo").warning("límite por %s NO aplicado: %s", c["limite"], c["motivo"])

    invertido = sum(pesos.values())
    ya_invertido = sum(en_libro.values())
    vol_final = vol_con(1.0)

    return {
        "controles": controles,
        # Todos los que aplican: el de correlación con una sola posición no cuenta
        # como no aplicado (decisión de Victor, 30 nov).
        "todos_los_limites_aplicados": all(c["aplicado"] or c.get("no_aplica") for c in controles),
        "pesos": {s: round(w, 2) for s, w in sorted(pesos.items(), key=lambda kv: -kv[1])},
        "invertido_pct": round(invertido, 2),
        "ya_invertido_pct": round(ya_invertido, 2),
        "invertido_total_pct": round(invertido + ya_invertido, 2),
        "liquidez_pct": round(max(0.0, 100 - invertido - ya_invertido), 2),
        "vol_estimada_pct": round(vol_final * 100, 2) if vol_final else None,
        "vol_cartera_actual_pct": (
            round(vol_solo_libro * 100, 2) if vol_solo_libro else None
        ),
        "objetivo_vol_pct": objetivo_vol_pct,
        "escala_aplicada": round(escala, 3),
        "clusters": [g for g in clusters if len(g) > 1],
        "cartera_actual": {
            s: round(w, 2) for s, w in sorted(en_libro.items(), key=lambda kv: -kv[1])
        },
        "recortes": recortes,
        "recortes_ideas": recortes_ideas,
        "nota": (
            "El tamaño se decide sobre la cartera entera, no idea por idea: la "
            "misma empresa merece un peso distinto según qué más tengas. Los "
            "topes cuentan lo que YA tienes — con un 20\u00a0% en tecnología, una "
            "idea nueva del sector solo puede aspirar al 5\u00a0% que queda — y los "
            "pesos que salen aquí son lo que se AÑADE, no el peso final. La "
            "volatilidad solo se escala hacia ABAJO: escalar hacia arriba es "
            "apalancarse, y esa decisión no la toma un algoritmo. Dos supuestos "
            "que conviene tener presentes: si la correlación entre dos "
            "posiciones no se pudo medir se asume 0,5 —es un supuesto, no un "
            "dato—, y " + _frase_base(base_cartera, detalle_base, cartera_vacia=not cartera, parcial=parcial,
                                     sin_posiciones=sin_posiciones)
        ),
    }


def _recortar_por_grupo(
    pesos: dict[str, float],
    grupos: dict[str, list[str]],
    tope: float,
    etiqueta: str,
    ocupado: dict[str, float] | None = None,
) -> tuple[dict[str, float], list[tuple[str, list[str]]]]:
    """Recorta proporcionalmente los grupos que superan su tope.

    `ocupado` es lo que las posiciones ya abiertas consumen de cada grupo. El
    tope se reparte entre lo que tienes y lo que añades, así que el margen para
    ideas nuevas es `tope − ocupado`, no `tope`.

    Cada aviso va con las ideas del grupo a que afecta (las que nombra).
    """
    salida = dict(pesos)
    avisos = []
    ocupado = ocupado or {}
    for grupo, miembros in grupos.items():
        # El grupo es la clave (el sector como lo trae la fuente: «Health Care»);
        # el texto lo escribe en español (decisión de Victor, 30 nov).
        nombre = nombre_de_sector(grupo) if etiqueta == "sector" else grupo
        presentes = [s for s in miembros if s in salida]
        nuevo = sum(salida[s] for s in presentes)
        if nuevo <= 0:
            continue
        ya = ocupado.get(grupo, 0.0)
        disponible = max(0.0, tope - ya)
        if nuevo <= disponible:
            continue
        factor = disponible / nuevo
        for s in presentes:
            salida[s] *= factor
        if ya and disponible <= 0:
            avisos.append((
                f"«{nombre}»: sin margen para ideas nuevas (tope por {etiqueta}). "
                f"Lo que ya tienes ({fmt_pct(ya, en_puntos=True)}) agota el tope del {fmt_pct(tope, 0, en_puntos=True)}: "
                f"añadir aquí exige soltar antes. Afecta a {', '.join(presentes)}.",
                presentes,
            ))
        elif ya:
            avisos.append((
                f"«{nombre}»: {fmt_pct(nuevo, en_puntos=True)} → {fmt_pct(disponible, en_puntos=True)} (tope por "
                f"{etiqueta}). Ya tienes un {fmt_pct(ya, en_puntos=True)} en el libro y el tope de "
                f"{fmt_pct(tope, 0, en_puntos=True)} cuenta lo que tienes más lo que añades. Afecta a "
                f"{', '.join(presentes)}.",
                presentes,
            ))
        else:
            avisos.append((
                f"«{nombre}»: {fmt_pct(nuevo, en_puntos=True)} → {fmt_pct(tope, en_puntos=True)} (tope por {etiqueta}). "
                f"Afecta a {', '.join(presentes)}, que se mueven juntas y por "
                "tanto cuentan como una sola apuesta.",
                presentes,
            ))
    return salida, avisos


# --- Estrés: qué le habría pasado a ESTA cartera ------------------------------
#
# Un retorno esperado sin su caída esperada al lado no es información, es
# publicidad. «+12 % anual» y «+12 % anual con un −45 % por el camino» son
# propuestas distintas, y la segunda la abandona mucha gente en el peor momento
# — con lo cual nunca cobra el +12 %.

VENTANA_ESTRES_MESES = 12


def peor_ventana(
    pesos: dict[str, float],
    series: dict[str, list[tuple]],
    meses: int = VENTANA_ESTRES_MESES,
) -> dict:
    """La peor racha que ESTA composición habría sufrido en el histórico.

    No es una simulación de escenarios inventados: se aplica la cartera actual
    a cada ventana del pasado disponible y se reporta la peor, con sus fechas.

    Se simula **con mezcla constante**, rebalanceando a los pesos que tienes en
    cada paso. Comprar y no tocar respondería a otra pregunta: los pesos derivan
    hacia lo que más subió y la caída sale más suave que la de tu cartera real.
    """
    if not pesos or not series:
        return {"suficiente": False, "nota": "Sin cartera o sin histórico."}

    # Serie de valor de la cartera con pesos fijos (rebalanceo implícito).
    fechas_comunes = None
    for s in pesos:
        if s not in series:
            continue
        f = {d for d, _ in series[s]}
        fechas_comunes = f if fechas_comunes is None else (fechas_comunes & f)
    if not fechas_comunes or len(fechas_comunes) < 60:
        return {"suficiente": False, "nota": "Histórico común insuficiente."}

    orden = sorted(fechas_comunes)
    precios = {s: dict(series[s]) for s in pesos if s in series}
    total_peso = sum(pesos[s] for s in precios) or 1.0
    normal = {s: pesos[s] / total_peso for s in precios}

    # Mezcla constante: los pesos se mantienen en los que TIENES, rebalanceando
    # en cada paso. Antes se acumulaba `Σ wᵢ·(Pᵢ(t)/Pᵢ(0))`, que es comprar y no
    # tocar, y con eso los pesos derivan solos: una cartera declarada 50/50
    # acababa simulada como 92/8 en favor de lo que más había subido, justo
    # porque había subido. El sesgo no tiene un signo fijo —lo que se desploma al
    # final llega sobreponderado y exagera la caída; lo que baja despacio se
    # diluye y la tapa— y por eso no se puede corregir leyendo el número con
    # cuidado: sencillamente contesta a otra pregunta que la que se hizo.
    valores = [(orden[0], 1.0)]
    for anterior, d in zip(orden, orden[1:]):
        retorno = 0.0
        for s, w in normal.items():
            p0, p1 = precios[s][anterior], precios[s][d]
            if p0:
                retorno += w * (p1 / p0 - 1)
        valores.append((d, valores[-1][1] * (1 + retorno)))

    # Peor caída pico-a-valle de todo el histórico.
    pico, peor, pico_f, valle_f = valores[0][1], 0.0, valores[0][0], valores[0][0]
    p_actual = valores[0][0]
    for d, v in valores:
        if v > pico:
            pico, p_actual = v, d
        caida = v / pico - 1 if pico else 0.0
        if caida < peor:
            peor, pico_f, valle_f = caida, p_actual, d

    # Peor ventana de `meses` consecutivos. Si no cabe ni una ventana entera no
    # se calcula: antes se recortaba al histórico disponible y se seguía
    # rotulando «12 meses», así que un −29 % de diez semanas viajaba con la
    # etiqueta de un año. Un número mal rotulado es peor que ninguno, porque se
    # compara con otros que sí significan lo que dicen.
    ventana = meses * 21
    peor_v, desde_v, hasta_v = None, None, None
    if len(valores) > ventana:
        paso = 21  # se desplaza la ventana mes a mes
        for i in range(0, len(valores) - ventana, paso):
            j = i + ventana
            ret = valores[j][1] / valores[i][1] - 1 if valores[i][1] else 0.0
            if peor_v is None or ret < peor_v:
                peor_v, desde_v, hasta_v = ret, valores[i][0], valores[j][0]

    cobertura_desde, cobertura_hasta = orden[0], orden[-1]
    años = (cobertura_hasta - cobertura_desde).days / 365.25
    return {
        "suficiente": True,
        "max_drawdown_pct": round(peor * 100, 2),
        "drawdown_desde": pico_f.isoformat(),
        "drawdown_hasta": valle_f.isoformat(),
        "peor_ventana_pct": round(peor_v * 100, 2) if peor_v is not None else None,
        "peor_ventana_meses": meses,
        "peor_ventana_desde": desde_v.isoformat() if desde_v else None,
        "peor_ventana_hasta": hasta_v.isoformat() if hasta_v else None,
        # Con la ventana con que mide: «no llega a 12 meses» sin decir de qué
        # sesiones salía no dejaba ver que el Portafolio medía con un año y la
        # Cartera con dos (revisión 12, visual).
        "peor_ventana_nota": (
            None
            if peor_v is not None
            else (
                f"El histórico común no llega a {meses} meses: son {fmt_num(len(valores), 0)} "
                f"{plural(len(valores), 'sesión', 'sesiones')} ({fmt_fecha(orden[0])} → {fmt_fecha(orden[-1])}) "
                f"y una ventana de {meses} meses pide más de {fmt_num(ventana, 0)}, así que no hay "
                "ninguna ventana entera que medir. Se deja vacío en vez de "
                "recortar el periodo y seguir rotulándolo igual."
            )
        ),
        "cobertura": f"{fmt_fecha(cobertura_desde)} → {fmt_fecha(cobertura_hasta)}",
        "años_cubiertos": round(años, 1),
        # La advertencia más importante del módulo, y la que más se olvida.
        "aviso_cobertura": _aviso_cobertura(cobertura_desde.year, años),
    }


_CRISIS = {
    2008: "la crisis financiera de 2008",
    2020: "el desplome de marzo de 2020",
    2022: "el mercado bajista de 2022",
}


def _aviso_cobertura(primer_año: int, años: float) -> str:
    """Lo que el histórico NO vio es tan importante como lo que vio.

    Un «peor caso» calculado sobre cinco años tranquilos no es el peor caso: es
    el peor de lo que dio tiempo a pasar. Nombrar las crisis que quedan fuera
    convierte un número tranquilizador en uno interpretable.
    """
    fuera = [texto for año, texto in sorted(_CRISIS.items()) if año < primer_año]
    if not fuera:
        return (
            f"El histórico cubre {fmt_num(años, 1)} años e incluye las grandes caídas "
            "recientes conocidas."
        )
    return (
        f"ATENCIÓN: el histórico solo cubre {fmt_num(años, 1)} años, desde {primer_año}. "
        f"Esta cartera NO ha vivido {', ni '.join(fuera)}. Su peor caída "
        "histórica es el peor de los escenarios que dio tiempo a ocurrir, que no "
        "es lo mismo que el peor escenario posible."
    )


def con_caida_esperada(proyeccion: dict, estres: dict) -> dict:
    """Empareja cualquier proyección de retorno con su caída esperada.

    Existe para que no se pueda enseñar lo uno sin lo otro. «+12 % anual» y
    «+12 % anual con un −45 % por el camino» son propuestas distintas, y quien
    solo ve la primera abandona en el peor momento — con lo cual nunca cobra
    ese +12 %.
    """
    salida = dict(proyeccion)
    if estres.get("suficiente"):
        salida["max_drawdown_esperado_pct"] = estres["max_drawdown_pct"]
        salida["peor_ventana_pct"] = estres["peor_ventana_pct"]
        salida["aviso_cobertura"] = estres["aviso_cobertura"]
    else:
        salida["max_drawdown_esperado_pct"] = None
        salida["aviso_cobertura"] = (
            "Sin histórico suficiente para estimar la caída máxima. Un retorno "
            "esperado sin su caída al lado no se puede interpretar."
        )
    return salida
