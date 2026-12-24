"""Señales del mercado de opciones, al lado del fundamental y NO mezcladas.

El mercado de opciones cotiza algo que el fundamental no cotiza: cuánto se
espera que se mueva la acción, en qué dirección duele más, y cuánto está
dispuesta a pagar la gente por cubrirse. Son preguntas distintas de «¿vale lo
que cuesta?», y por eso van en su propio panel.

**Estas señales no se suman al score fundamental.** Fundirlas en un número
único destruiría justo lo que las hace útiles: que pueden contradecirse. Una
empresa barata con la volatilidad implícita por las nubes está diciendo dos
cosas a la vez, y esa contradicción es la información — promediarla la borra.

Cuatro límites del dato gratuito, dichos aquí y repetidos en cada salida:

1. **La cadena no trae delta.** Se calcula con Black-Scholes a partir de la IV
   que sí viene, para poder dar un skew de 25 delta de verdad y no un «skew»
   por moneyness disfrazado.
2. **No hay histórico de IV ni de open interest.** «Inusual respecto a su
   media» necesita una media, y el día uno no existe: se construye guardando
   instantáneas. Hasta entonces se dice que no hay base, no se inventa. Y cada
   lectura cubre unos vencimientos distintos, así que solo se comparan los que
   están en las dos (ver `_comunes`).
3. **Muchos contratos cotizan basura.** Strikes ilíquidos con IV de 300 %,
   precios de hace tres días, horquillas del 80 %. Se filtran antes de calcular
   y se informa de cuántos se tiraron.
4. **IV es a futuro y la volatilidad realizada es del pasado.** Compararlas es
   lo estándar y sigue siendo una comparación sesgada. Ver `prima_de_riesgo`.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from app.formato import fmt_fecha, fmt_num, fmt_pct, plural

# Un contrato cuyo último cruce es de hace días no cotiza: su IV describe otro
# mundo. Dos sesiones es generoso y aun así tira mucha morralla. SESIONES, no días
# naturales: con dos días naturales, un lunes por la mañana se tiraba todo lo que
# había cruzado el viernes (revisión del 24 dic).
MAX_SESIONES_SIN_CRUZAR = 2
# Horquilla relativa por encima de la cual el punto medio no significa nada.
MAX_HORQUILLA = 0.35
# IV fuera de esto es error de la fuente, no una opinión del mercado.
IV_MIN, IV_MAX = 0.01, 3.0
# Con menos contratos limpios que esto, ninguna curva es una curva.
MIN_CONTRATOS = 6
# Días objetivo del tenor de referencia. 30 es la convención (VIX, etc.).
TENOR_REFERENCIA = 30
# Hasta dónde se miran los vencimientos. Más allá, lo que cotiza es otra pregunta
# (LEAPS), y ninguna de las señales de aquí la hace.
HORIZONTE = 120
# Instantáneas mínimas para que una «media» sea una media y no un punto.
MIN_BASE_HISTORICA = 10
# Con más contratos que esto sin bid NI ask, lo que falta es el mercado, no la
# liquidez. Un strike muerto en plena sesión tiene al menos quien venda (ask); con
# el mercado cerrado, el 24 dic a las 3:54 ET, les faltaban los dos al 99 % de AAPL y
# al 85 % de una empresa con 27 contratos.
PARTE_SIN_HORQUILLA = 0.75
# La causa, igual a cualquier hora: la da la frontera (`validacion`) y la reconoce la
# ruta. Lo que se le dice a una persona depende de la hora (`motivo_sin_horquillas`).
SIN_HORQUILLAS = "Yahoo no da horquillas (bid y ask)"


# --- Black-Scholes: solo lo que hace falta ------------------------------------


def _norm_cdf(x: float) -> float:
    """N(x) sin scipy. `math.erf` está en la librería estándar desde 3.2."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def delta_call(spot: float, strike: float, iv: float, años: float, tasa: float) -> float | None:
    """Delta de una call: N(d1).

    Se calcula aquí porque la cadena gratuita no lo trae, y sin delta el
    «skew de 25 delta» del que habla todo el mundo no se puede construir. La
    alternativa —comparar IV a un 10 % por encima y por debajo del spot— cambia
    de significado según la volatilidad de cada empresa: en una acción tranquila
    ese 10 % está lejísimos y en una volátil está al lado, así que compara cosas
    distintas y las llama iguales.

    La tasa libre de riesgo influye poco a 30 días (mover r un punto entero
    cambia el delta en la tercera cifra), así que un valor razonable basta y no
    se gasta una llamada a FRED por esto.
    """
    if spot <= 0 or strike <= 0 or iv <= 0 or años <= 0:
        return None
    d1 = (math.log(spot / strike) + (tasa + iv * iv / 2) * años) / (iv * math.sqrt(años))
    return _norm_cdf(d1)


# --- Qué vencimientos se leen --------------------------------------------------


def elegir_vencimientos(
    listados: list[date], hoy: date, tope: int, resultados: date | None = None
) -> list[date]:
    """Los que contestan a las preguntas de este módulo, por PLAZO y no por orden.

    Cada vencimiento es una petición a Yahoo, así que hay que elegir. Se leían los
    seis primeros, suponiendo que cubrían tres meses; las empresas líquidas cotizan
    varios por semana, y el sexto de AAPL estaba a 22 días y el de SPY a 15 (Yahoo,
    24 dic). La «implícita a 30 días» era de 15, y el panel decía que no cotizaba
    ningún vencimiento tras los resultados de enero cuando había catorce.

    Por orden, hasta `tope`: los dos que abrazan 30 días, el primero tras los
    resultados (si se sabe la fecha), el más cercano —el susto de ahora—, el último
    antes de `HORIZONTE` y, si queda sitio, los de alrededor de 60 y 90 días y los
    siguientes más cercanos. Los lejanos son además los que siguen ahí mañana, y sin
    vencimientos en común no hay variación de open interest que medir.

    El que caduca hoy no se pide: no tiene plazo que medir y mañana no existe.
    """
    vivos = sorted({v for v in listados if v > hoy})
    if not vivos:
        return sorted(listados)[:tope]
    if len(vivos) <= tope:
        return vivos

    def dias(v: date) -> int:
        return (v - hoy).days

    elegidos: list[date] = []

    def elegir(v: date | None) -> None:
        if v is not None and v not in elegidos and len(elegidos) < tope:
            elegidos.append(v)

    elegir(max((v for v in vivos if dias(v) <= TENOR_REFERENCIA), default=None))
    elegir(min((v for v in vivos if dias(v) >= TENOR_REFERENCIA), default=None))
    elegir(primero_tras(vivos, resultados))
    elegir(vivos[0])
    elegir(max((v for v in vivos if dias(v) <= HORIZONTE), default=None))
    for objetivo in (60, 90):
        libres = [v for v in vivos if v not in elegidos and dias(v) <= HORIZONTE]
        elegir(min(libres, key=lambda v: abs(dias(v) - objetivo), default=None))
    for v in vivos:
        elegir(v)
    return sorted(elegidos)


def primero_tras(vencimientos, resultados: date | None) -> date | None:
    """El primer vencimiento DESPUÉS de los resultados; nunca el del mismo día. Casi
    todas las grandes publican tras el cierre, y con vencimientos los lunes, miércoles
    y viernes el de ese miércoles caduca horas antes del anuncio: no lo cubre."""
    if resultados is None:
        return None
    return min((v for v in vencimientos if v > resultados), default=None)


def falta_el_de_resultados(cadena: dict, resultados: date | None) -> bool:
    """¿Es una copia leída sin saber la fecha de los resultados, y le falta su vencimiento?

    La fecha no forma parte de la clave de la copia (la mañana después de publicar, o con
    el calendario caído, no se encontraba la última buena), así que una de hace media hora
    puede haberse leído sin ella. Si ya se leyó con esta misma fecha, no hay nada que
    volver a pedir: el vencimiento falló, o no cabía."""
    if resultados is None or cadena.get("resultados") == resultados.isoformat():
        return False
    listados = [date.fromisoformat(v) for v in cadena.get("expiraciones_listadas") or []]
    primero = primero_tras(listados, resultados)
    return primero is not None and primero.isoformat() not in (cadena.get("expiraciones") or [])


# --- Limpieza de la cadena ----------------------------------------------------


def _dias_hasta(vencimiento: date, hoy: date | None = None) -> int:
    return (vencimiento - (hoy or date.today())).days


def _sesiones_desde(dia: date, hoy: date) -> int:
    """Días de lunes a viernes entre `dia` (sin contar) y `hoy`. Sin calendario de
    festivos: un festivo cuenta como sesión, que solo puede tirar un contrato de más."""
    semanas, resto = divmod(max((hoy - dia).days, 0), 7)
    return semanas * 5 + sum((hoy - timedelta(days=i)).weekday() < 5 for i in range(resto))


def _cruzo_hace_poco(contrato: dict, hoy: date) -> bool:
    """Sin fecha de último cruce no se descarta: no saberla no es que no cruce."""
    ultimo = contrato.get("ultimo_cruce")
    return ultimo is None or _sesiones_desde(ultimo, hoy) <= MAX_SESIONES_SIN_CRUZAR


def _sin_valor(precio) -> bool:
    return precio is None or precio <= 0


def sin_horquillas(contratos: list[dict]) -> bool:
    """¿Llega la cadena sin bid ni ask en casi todos los contratos?

    Es como sirve Yahoo la cadena con el mercado cerrado. De madrugada, el panel
    leía 650 contratos de AAPL, no pasaba ninguno, y lo atribuía a strikes ilíquidos:
    AAPL casi no tenía mercado de opciones (24 dic). La frontera (`validacion`) usa
    esto mismo para no guardar esa cadena como buena.

    Con menos de `MIN_CONTRATOS` no se juzga: esa cadena es corta a cualquier hora, y
    lo que hay que decir es que la empresa casi no tiene mercado de opciones.
    """
    vacios = sum(_sin_valor(c.get("bid")) and _sin_valor(c.get("ask")) for c in contratos)
    return len(contratos) >= MIN_CONTRATOS and vacios > len(contratos) * PARTE_SIN_HORQUILLA


def motivo_sin_horquillas(en_sesion: bool | None = None) -> str:
    """Por qué no hay horquillas, para una persona. `en_sesion`, por el reloj de quien
    llama (`avisos.horario`); None si no se sabe.

    Solo fuera de sesión se afirma que el mercado está cerrado. Un martes a las 11:00 ET
    se decía «vuelve entre las 9:30 y las 16:00», y que aquello no tenía que ver con la
    liquidez de la empresa: ni una cosa ni la otra se sabían."""
    if en_sesion is False:
        return (
            f"{SIN_HORQUILLAS} con el mercado cerrado, y ahora casi ningún contrato las trae. "
            "Sin ellas no hay volatilidad implícita que calcular; no dice nada de la liquidez "
            "de esta empresa. Vuelve con el mercado abierto: de lunes a viernes, entre las 9:30 "
            "y las 16:00 ET."
        )
    return (
        f"{SIN_HORQUILLAS} ahora mismo en casi ningún contrato, y sin ellas no hay volatilidad "
        "implícita que calcular. Puede ser un fallo suyo, un festivo o un cierre adelantado, o "
        "que nadie esté cotizando las opciones de esta empresa: con esto no se distingue. Prueba "
        "otra vez dentro de unos minutos."
    )


def limpiar(contratos: list[dict], hoy: date | None = None) -> tuple[list[dict], dict]:
    """Se queda con los contratos que de verdad cotizan, y cuenta lo que tira.

    El filtrado no es cosmética: una sola IV de 300 % de un strike que no cruza
    desde el martes arrastra cualquier media y convierte el panel en ruido con
    aspecto de señal. Y como filtrar es tirar datos, se informa de cuántos y por
    qué — un panel construido sobre el 8 % de la cadena no es un panel de la
    cadena.
    """
    hoy = hoy or date.today()
    limpios, motivos = [], {"sin_cruce_reciente": 0, "horquilla": 0, "iv_absurda": 0, "sin_precio": 0}

    for c in contratos:
        iv = c.get("iv")
        bid, ask = c.get("bid"), c.get("ask")
        # El precio, antes que la IV: Yahoo la despeja de la horquilla, y sin ella
        # manda un 0,001 % de relleno. Con el orden inverso, 299 contratos sin precio
        # se contaban como «IV absurda».
        if _sin_valor(bid) or _sin_valor(ask):
            motivos["sin_precio"] += 1
            continue
        if iv is None or not (IV_MIN <= iv <= IV_MAX):
            motivos["iv_absurda"] += 1
            continue
        medio = (bid + ask) / 2
        if medio <= 0 or (ask - bid) / medio > MAX_HORQUILLA:
            motivos["horquilla"] += 1
            continue
        if not _cruzo_hace_poco(c, hoy):
            motivos["sin_cruce_reciente"] += 1
            continue
        limpios.append({**c, "medio": medio})

    total = len(contratos)
    return limpios, {
        "recibidos": total,
        "usados": len(limpios),
        "descartados": total - len(limpios),
        "motivos": {k: v for k, v in motivos.items() if v},
        "nota": (
            f"De {total} contratos se usan {len(limpios)}. Se descartan los que no tienen "
            f"bid o ask, los que no cruzan desde hace más de {MAX_SESIONES_SIN_CRUZAR} sesiones, los de horquilla "
            f"mayor del {fmt_pct(MAX_HORQUILLA, 0)} y los de IV fuera de "
            f"[{fmt_pct(IV_MIN, 0)}, {fmt_pct(IV_MAX, 0)}]: un strike ilíquido con IV de 300\u00a0% "
            "arrastra cualquier media y parece señal."
        ),
    }


# --- Volatilidad implícita ATM y estructura temporal ---------------------------


def iv_atm(contratos: list[dict], spot: float) -> float | None:
    """IV en el dinero: media de los dos strikes que abrazan el spot.

    Se promedian call y put del mismo strike cuando ambas están: por paridad
    deberían dar la misma IV, y que no la den es señal de que una de las dos
    está mal cotizada. Promediar es más robusto que elegir.
    """
    if not contratos or spot <= 0:
        return None
    por_strike: dict[float, list[float]] = {}
    for c in contratos:
        por_strike.setdefault(c["strike"], []).append(c["iv"])
    strikes = sorted(por_strike)
    if not strikes:
        return None
    # Los dos strikes más cercanos al spot, uno por debajo y otro por encima si
    # los hay; si el spot cae fuera de la cadena, el más cercano a secas.
    abajo = [s for s in strikes if s <= spot]
    arriba = [s for s in strikes if s >= spot]
    elegidos = []
    if abajo:
        elegidos.append(max(abajo))
    if arriba:
        elegidos.append(min(arriba))
    if not elegidos:
        return None
    ivs = [v for s in elegidos for v in por_strike[s]]
    return sum(ivs) / len(ivs)


def estructura_temporal(cadenas: dict[date, list[dict]], spot: float, hoy: date | None = None) -> dict:
    """IV ATM por vencimiento: qué precio tiene el riesgo a cada plazo.

    Lo normal es contango —cuanto más lejos, más IV— porque a más plazo cabe
    más incertidumbre. Cuando se invierte (backwardation) el mercado está
    diciendo que el susto es AHORA: pasa antes de resultados, de una sentencia,
    de una decisión regulatoria. Es de las pocas señales de opciones que se lee
    sin saber de opciones.
    """
    hoy = hoy or date.today()
    puntos = []
    for venc in sorted(cadenas):
        dias = _dias_hasta(venc, hoy)
        if dias <= 0:
            continue
        iv = iv_atm(cadenas[venc], spot)
        if iv is not None:
            puntos.append({"vencimiento": venc.isoformat(), "dias": dias, "iv": round(iv, 4)})

    if len(puntos) < 2:
        return {
            "disponible": False,
            "puntos": puntos,
            "nota": "Hacen falta al menos dos vencimientos con IV utilizable.",
        }

    corto, largo = puntos[0], puntos[-1]
    pendiente = largo["iv"] - corto["iv"]
    forma = "contango" if pendiente > 0.01 else ("backwardation" if pendiente < -0.01 else "plana")
    return {
        "disponible": True,
        "puntos": puntos,
        "pendiente": round(pendiente, 4),
        "forma": forma,
        "nota": (
            {
                "contango": (
                    "Contango: la IV sube con el plazo, que es lo normal — a más "
                    "tiempo, más cosas pueden pasar."
                ),
                "backwardation": (
                    "BACKWARDATION: el corto plazo paga más volatilidad que el largo. "
                    f"El mercado dice que el susto es ahora, no dentro de {largo['dias']} días. "
                    "Suele haber una fecha concreta detrás: resultados, una sentencia, "
                    "un regulador."
                ),
                "plana": "Estructura plana: el mercado no distingue entre plazos.",
            }[forma]
            + f" De {corto['dias']} a {largo['dias']} días la IV ATM va del "
            f"{fmt_pct(corto['iv'])} al {fmt_pct(largo['iv'])}."
        ),
    }


def iv_a_tenor(
    cadenas: dict[date, list[dict]], spot: float, dias: int = TENOR_REFERENCIA, hoy: date | None = None
) -> dict:
    """IV ATM interpolada al tenor pedido (30 días por convención).

    Los vencimientos que cotizan no caen en el día que a uno le viene bien, así
    que se interpola linealmente en varianza —no en volatilidad— porque la
    varianza es lo que escala con el tiempo. Interpolar en vol da un número
    parecido y sistemáticamente sesgado.
    """
    hoy = hoy or date.today()
    puntos = []
    for venc in sorted(cadenas):
        d = _dias_hasta(venc, hoy)
        iv = iv_atm(cadenas[venc], spot) if d > 0 else None
        if iv is not None:
            puntos.append((d, iv))
    if not puntos:
        return {"disponible": False, "nota": "Ningún vencimiento con IV utilizable."}

    exacto = next((iv for d, iv in puntos if d == dias), None)
    if exacto is not None:
        return {"disponible": True, "iv": round(exacto, 4), "dias": dias, "interpolada": False}

    antes = [(d, iv) for d, iv in puntos if d < dias]
    despues = [(d, iv) for d, iv in puntos if d > dias]
    if not antes or not despues:
        # Sin vencimientos a ambos lados no se interpola: se dice cuál se usa.
        d, iv = min(puntos, key=lambda p: abs(p[0] - dias))
        return {
            "disponible": True,
            "iv": round(iv, 4),
            "dias": d,
            "interpolada": False,
            "nota": (
                f"No hay vencimientos utilizables a ambos lados de {dias} días: se usa el de {d} "
                f"{plural(d, 'día', 'días')} sin interpolar, y ese es el plazo que describe."
            ),
        }

    d0, iv0 = max(antes)
    d1, iv1 = min(despues)
    # Interpolación en varianza total: σ²·t
    v0, v1 = iv0 * iv0 * d0, iv1 * iv1 * d1
    v = v0 + (v1 - v0) * (dias - d0) / (d1 - d0)
    iv = math.sqrt(max(v, 0) / dias)
    return {
        "disponible": True,
        "iv": round(iv, 4),
        "dias": dias,
        "interpolada": True,
        "entre": [d0, d1],
        "nota": (
            f"Interpolada entre los vencimientos de {d0} y {d1} días. Se interpola "
            "en varianza, no en volatilidad: la varianza es lo que escala con el "
            "tiempo, y hacerlo en vol da un número parecido y sesgado siempre en la "
            "misma dirección."
        ),
    }


# --- Prima de riesgo: implícita contra realizada -------------------------------


def volatilidad_realizada(cierres: list[float], dias: int = 30) -> float | None:
    """Volatilidad realizada anualizada, cierre a cierre."""
    ventana = cierres[-(dias + 1) :]
    retornos = [
        math.log(ventana[i] / ventana[i - 1])
        for i in range(1, len(ventana))
        if ventana[i - 1] > 0 and ventana[i] > 0
    ]
    if len(retornos) < max(10, dias // 3):
        return None
    media = sum(retornos) / len(retornos)
    var = sum((r - media) ** 2 for r in retornos) / (len(retornos) - 1)
    return math.sqrt(var * 252)


def prima_de_riesgo(
    iv: float | None, rv: float | None, base: list[float] | None = None, dias: int = TENOR_REFERENCIA
) -> dict:
    """IV menos volatilidad realizada: cuánto se paga de más por cubrirse.

    Que la prima sea positiva de media es de los hallazgos más sólidos que hay
    en finanzas: vender volatilidad gana casi siempre y pierde muchísimo de
    golpe. Pero LA COMPARACIÓN ESTÁ SESGADA y hay que decirlo cada vez: la IV
    mira 30 días hacia ADELANTE y la realizada mira 30 días hacia ATRÁS. No son
    el mismo periodo. Cuando la volatilidad sube, la realizada de ayer subestima
    la de mañana y la prima parece más grande de lo que es; cuando baja, al
    revés.

    El número honesto sería IV contra la realizada de los 30 días SIGUIENTES, y
    esa no se sabe todavía. Por eso el juicio («prima alta») solo se emite
    contra la propia historia de la empresa —`base`—, no contra un umbral
    universal: un 5 % de prima es mucho en una eléctrica y poco en una
    biotecnológica.

    `dias` es el plazo que de verdad mide la IV. Casi siempre 30; cuando no hay
    vencimientos a los dos lados es otro, y entonces ni se rotula «30 d» ni se
    compara con las primas guardadas, que sí son a 30.
    """
    if iv is None or rv is None:
        return {
            "disponible": False,
            "nota": "Falta la implícita o la realizada para comparar.",
        }
    prima = iv - rv
    plazo = f"{dias} {plural(dias, 'día', 'días')}"
    salida = {
        "disponible": True,
        "dias": dias,
        "iv": round(iv, 4),
        "rv": round(rv, 4),
        "prima": round(prima, 4),
        "ratio": round(iv / rv, 3) if rv > 0 else None,
        "aviso_sesgo": (
            f"La IV mira {plazo} hacia adelante y la realizada 30 hacia atrás: no son "
            "el mismo periodo. Con la volatilidad subiendo, esta resta exagera la "
            "prima; bajando, la encoge."
        ),
    }

    if dias != TENOR_REFERENCIA:
        salida["percentil"] = None
        salida["nota"] = (
            f"Esta implícita es a {plazo} y las lecturas guardadas son a "
            f"{TENOR_REFERENCIA}: cada plazo tiene su volatilidad, así que ni se compara "
            "con ellas ni se guarda."
        )
        return salida

    if not base or len(base) < MIN_BASE_HISTORICA:
        salida["percentil"] = None
        salida["nota"] = (
            f"Sin base histórica suficiente ({len(base or [])} de "
            f"{MIN_BASE_HISTORICA} instantáneas) no se puede decir si esta prima es "
            "alta PARA ESTA EMPRESA, que es la única comparación que significa algo. "
            "La base se construye sola según se consulte el panel."
        )
        return salida

    menores = sum(1 for p in base if p < prima)
    pct = menores / len(base) * 100
    salida["percentil"] = round(pct, 1)
    salida["base_n"] = len(base)
    salida["nota"] = (
        f"Esta prima está en el percentil {fmt_num(pct, 0)} de las {len(base)} lecturas "
        "guardadas de esta empresa. "
        + (
            "Prima alta para su propia historia: el mercado está pagando caro por "
            "cubrirse."
            if pct >= 80
            else "Prima baja para su propia historia: la cobertura está barata."
            if pct <= 20
            else "En su rango normal."
        )
    )
    return salida


# --- Skew ---------------------------------------------------------------------


def skew_25_delta(
    calls: list[dict],
    puts: list[dict],
    spot: float,
    dias: int,
    tasa: float = 0.04,
) -> dict:
    """IV de la put de 25 delta menos la de la call de 25 delta.

    Es la medida de a qué lado le tiene miedo el mercado. Casi siempre sale
    positiva en acciones —las caídas asustan más que las subidas y la cobertura
    a la baja se paga— así que lo informativo no es el signo sino el tamaño y,
    sobre todo, el cambio.

    Se busca el contrato cuyo delta calculado esté más cerca de 0,25 (call) y de
    −0,25 (put, es decir N(d1)=0,75). Si el más cercano se queda lejos, se dice:
    una cadena con cuatro strikes no tiene un 25 delta y fingir que sí lo tiene
    es inventarse el número.
    """
    if spot <= 0 or dias <= 0:
        return {"disponible": False, "nota": "Sin spot o sin plazo no hay delta que calcular."}
    años = dias / 365.0

    def _mas_cercano(contratos: list[dict], objetivo: float):
        mejor, mejor_dist = None, None
        for c in contratos:
            d = delta_call(spot, c["strike"], c["iv"], años, tasa)
            if d is None:
                continue
            dist = abs(d - objetivo)
            if mejor_dist is None or dist < mejor_dist:
                mejor, mejor_dist = {**c, "delta": d}, dist
        return mejor, mejor_dist

    call, dc = _mas_cercano(calls, 0.25)
    put, dp = _mas_cercano(puts, 0.75)
    if call is None or put is None:
        return {"disponible": False, "nota": "No hay contratos con delta calculable a este plazo."}

    # Tolerancia: más allá de esto no es un 25 delta, es el strike que había.
    TOLERANCIA = 0.10
    if dc > TOLERANCIA or dp > TOLERANCIA:
        return {
            "disponible": False,
            "delta_call_hallado": round(call["delta"], 3),
            "delta_put_hallado": round(put["delta"] - 1, 3),
            "nota": (
                "La cadena no llega al 25 delta a este plazo: lo más cercano está a "
                f"delta {fmt_num(call['delta'])} (call) y {fmt_num(put['delta'] - 1)} (put). "
                "Dar eso por «skew de 25 delta» sería ponerle nombre técnico al "
                "strike que hubiera."
            ),
        }

    valor = put["iv"] - call["iv"]
    return {
        "disponible": True,
        "skew": round(valor, 4),
        "iv_put_25d": round(put["iv"], 4),
        "iv_call_25d": round(call["iv"], 4),
        "strike_put": put["strike"],
        "strike_call": call["strike"],
        "dias": dias,
        "nota": (
            f"La put de 25 delta paga {fmt_pct(abs(valor))} "
            f"{'más' if valor > 0 else 'menos'} de volatilidad que la call. "
            + (
                "Es lo normal en acciones: las caídas asustan más que las subidas, "
                "así que el seguro a la baja siempre cuesta más. Lo que informa es "
                "el tamaño y el cambio, no el signo."
                if valor > 0
                else "Skew INVERTIDO: se paga más por la subida que por la caída. "
                "Es raro en acciones y suele haber una opa, una aprobación o un "
                "corto masivo detrás."
            )
        ),
    }


# --- Movimiento implícito antes de resultados ---------------------------------


def movimiento_implicito(contratos: list[dict], spot: float) -> dict:
    """Cuánto se espera que se mueva, del straddle ATM.

    El straddle en el dinero (call + put del mismo strike) cuesta
    aproximadamente lo que el mercado cree que se va a mover la acción, en
    cualquier dirección, hasta el vencimiento. Dividido por el precio da un
    porcentaje comparable entre empresas.

    La aproximación tiene un límite que hay que decir: el straddle cubre TODO el
    periodo hasta vencimiento, no solo el día de resultados. Si vence una semana
    después, dentro va también la volatilidad de esos días sueltos, así que esto
    sobreestima algo el salto del día. Es la convención y sirve para comparar;
    no es el salto exacto.
    """
    if spot <= 0:
        return {"disponible": False, "nota": "Sin precio de la acción no hay porcentaje."}
    por_strike: dict[float, dict[str, float]] = {}
    for c in contratos:
        tipo = c.get("tipo")
        if tipo not in ("call", "put"):
            continue
        por_strike.setdefault(c["strike"], {})[tipo] = c["medio"]

    completos = {k: v for k, v in por_strike.items() if "call" in v and "put" in v}
    if not completos:
        return {
            "disponible": False,
            "nota": "No hay ningún strike con call y put utilizables a la vez.",
        }

    strike = min(completos, key=lambda k: abs(k - spot))
    par = completos[strike]
    straddle = par["call"] + par["put"]
    pct = straddle / spot * 100
    return {
        "disponible": True,
        "movimiento_pct": round(pct, 2),
        "strike": strike,
        "straddle": round(straddle, 4),
        "distancia_atm_pct": round(abs(strike - spot) / spot * 100, 2),
        "nota": (
            f"El mercado paga por un movimiento de ±{fmt_pct(pct, en_puntos=True)} hasta el "
            "vencimiento. Sale del straddle en el dinero, que cubre TODO el periodo "
            "y no solo el día de resultados: sobreestima algo el salto de ese día."
        ),
    }


def movimientos_historicos(
    cierres: list[tuple[date, float]], fechas: list[date], ventana: int = 1
) -> dict:
    """El movimiento REAL de esta empresa en sus últimos resultados.

    Sirve para lo único que hace útil al movimiento implícito: compararlo con lo
    que de verdad suele pasar. Un ±8 % implícito no dice nada solo; dice mucho si
    esta empresa se mueve un 3 % de mediana.

    Se mide del cierre anterior al anuncio al cierre de después. Si la empresa
    publica antes de abrir, el movimiento cae ese mismo día; si publica al
    cerrar, cae al siguiente. `ventana` cubre ambos casos mirando el cierre
    `ventana` sesiones después del previo.
    """
    if not cierres or not fechas:
        return {"disponible": False, "movimientos": [], "nota": "Faltan cierres o fechas."}

    serie = sorted(cierres)
    fechas_idx = {d: i for i, (d, _) in enumerate(serie)}
    orden = [d for d, _ in serie]

    movimientos = []
    for f in sorted(fechas):
        # Índice de la última sesión ANTERIOR o igual al anuncio.
        i = fechas_idx.get(f)
        if i is None:
            previas = [j for j, d in enumerate(orden) if d < f]
            if not previas:
                continue
            i = previas[-1]
        j = i + ventana
        if i == 0 or j >= len(serie):
            continue
        antes, despues = serie[i - 1][1], serie[j][1]
        if antes <= 0:
            continue
        movimientos.append(
            {"fecha": f.isoformat(), "movimiento_pct": round((despues / antes - 1) * 100, 2)}
        )

    if not movimientos:
        return {
            "disponible": False,
            "movimientos": [],
            "nota": (
                "Ninguna fecha de resultados cae dentro del histórico de precios "
                "disponible."
            ),
        }

    absolutos = sorted(abs(m["movimiento_pct"]) for m in movimientos)
    n = len(absolutos)
    mediana = absolutos[n // 2] if n % 2 else (absolutos[n // 2 - 1] + absolutos[n // 2]) / 2
    return {
        "disponible": True,
        "movimientos": movimientos,
        "n": n,
        "mediana_abs_pct": round(mediana, 2),
        "maximo_abs_pct": round(absolutos[-1], 2),
        "nota": (
            f"{n} resultados con precio alrededor. La mediana del movimiento absoluto "
            f"es {fmt_pct(mediana, en_puntos=True)} y el mayor fue {fmt_pct(absolutos[-1], en_puntos=True)}. Se mide del "
            "cierre anterior al anuncio al cierre siguiente."
        ),
    }


def comparar_movimiento(implicito: dict, historico: dict) -> dict:
    """El implícito contra lo que esta empresa hace de verdad.

    No se emite ninguna recomendación. Que el implícito esté por encima de la
    mediana histórica NO significa «vende volatilidad»: significa que el mercado
    espera más de lo habitual, y puede tener razón — a veces la tiene y por eso
    vender volatilidad antes de resultados arruina a gente todos los trimestres.
    """
    if not implicito.get("disponible") or not historico.get("disponible"):
        return {
            "disponible": False,
            "nota": "Hace falta el implícito y al menos unos resultados pasados con precio.",
        }
    imp = implicito["movimiento_pct"]
    med = historico["mediana_abs_pct"]
    n = historico["n"]
    mayores = sum(1 for m in historico["movimientos"] if abs(m["movimiento_pct"]) > imp)

    return {
        "disponible": True,
        "implicito_pct": imp,
        "mediana_historica_pct": med,
        "razon": round(imp / med, 2) if med > 0 else None,
        "veces_superado": mayores,
        "de": n,
        "nota": (
            f"El mercado paga ±{fmt_pct(imp, en_puntos=True)} y esta empresa se ha movido más que eso en "
            f"{mayores} de sus últimos {n} resultados (mediana histórica: "
            f"{fmt_pct(med, en_puntos=True)}). "
            "Esto NO es una recomendación de vender ni comprar volatilidad: que el "
            "implícito supere a la mediana es lo habitual, y el trimestre en que el "
            "mercado acierta se lleva por delante a quien vendió los otros cuatro."
        ),
    }


# --- Actividad inusual --------------------------------------------------------


def por_vencimiento(contratos: list[dict], hoy: date) -> dict[str, dict]:
    """{vencimiento ISO: {oi, volumen}}: lo que se guarda para comparar mañana.

    De la cadena ENTERA, no de los contratos que pasan el filtro: son recuentos, no
    precios, y una horquilla ancha no quita ni pone contratos cruzados. Contados sobre el
    filtro, subían y bajaban con lo que dejaba pasar cada mañana: un vencimiento con sus
    4.000 contratos de siempre y las horquillas al 60 % se guardaba con volumen 0, y el
    panel decía «está a −35,6 desviaciones: es un salto grande» (revisión del 24 dic).

    El volumen, solo de los que han cruzado hace poco: Yahoo deja en cada strike el del
    último día que cruzó, aunque fuera hace tres semanas. El 0 es entonces un hecho:
    nadie ha cruzado ese vencimiento.
    """
    mapa: dict[str, dict] = {}
    for c in contratos:
        fila = mapa.setdefault(c["vencimiento"].isoformat(), {"oi": 0, "volumen": 0})
        fila["oi"] += c.get("oi") or 0
        if _cruzo_hace_poco(c, hoy):
            fila["volumen"] += c.get("volumen") or 0
    return mapa


def _comunes(mapas: list[dict], campo: str) -> list[str]:
    """Los vencimientos que están en TODAS las lecturas, que son los comparables.

    Cada día se leen otros: uno caduca y entra otro. Sumándolos todos, el 24 dic el
    open interest de AAPL «subía un 461 %: se está montando algo» porque había entrado
    el mensual de enero, con 1,63 millones de contratos frente a los 0,43 de los otros
    cinco juntos. Nadie había abierto una posición.

    Un open interest de cero en el vencimiento entero no es un dato: es que Yahoo no
    lo trae (o que se listó hoy), y como base daría una subida infinita. Un volumen de
    cero sí es un hecho.
    """
    presentes = [
        {v for v, d in m.items() if (d.get(campo) if campo == "oi" else d.get(campo) is not None)} for m in mapas
    ]
    return sorted(set.intersection(*presentes)) if presentes else []


def _suma(mapa: dict, vencimientos: list[str], campo: str) -> float:
    return sum(mapa[v][campo] for v in vencimientos)


def actividad(
    contratos: list[dict], base: dict | None = None, todos: list[dict] | None = None, hoy: date | None = None
) -> dict:
    """Volumen y open interest, y qué tiene de raro lo de hoy.

    `contratos` son los que pasan el filtro; `todos`, la cadena entera (ver
    `por_vencimiento`). `base["lecturas"]` son las anteriores, de la más antigua a la
    última: `{fecha, por_vencimiento}`.

    Cuatro lecturas que suelen confundirse entre sí:

    - **Volumen sobre open interest** se lee HOY, sin histórico: si en un strike
      se cruzan más contratos de los que había abiertos, ahí se está montando
      una posición nueva. Es la señal más limpia que da el dato gratuito.
    - **Volumen contra su media** necesita una media, y el día uno no hay
      ninguna. Se construye guardando instantáneas; hasta que haya suficientes
      se dice que no la hay en vez de comparar contra un número inventado.
    - **Open interest contra su media**, lo mismo. Y es la mitad que más
      informa: el volumen se cruza en las dos direcciones, así que una sesión
      frenética puede cerrar tantas posiciones como abre; el open interest es lo
      que quedó abierto.
    - **Variación del open interest** desde la lectura anterior, que es lo más
      cercano a «hay más gente dentro que ayer» que dan estos datos.

    Ninguna dice quién compra ni por qué. Un volumen enorme en puts puede ser
    miedo, puede ser una cobertura de alguien que acaba de comprar la acción, y
    puede ser el otro lado de una venta. Aquí se cuenta lo que pasó, no lo que
    significa.
    """
    calls = [c for c in contratos if c.get("tipo") == "call"]
    puts = [c for c in contratos if c.get("tipo") == "put"]
    vol_calls = sum(c.get("volumen") or 0 for c in calls)
    vol_puts = sum(c.get("volumen") or 0 for c in puts)
    oi_calls = sum(c.get("oi") or 0 for c in calls)
    oi_puts = sum(c.get("oi") or 0 for c in puts)
    vol_total, oi_total = vol_calls + vol_puts, oi_calls + oi_puts

    # Strikes donde hoy se ha cruzado más de lo que había abierto.
    nuevos = []
    for c in contratos:
        v, oi = c.get("volumen") or 0, c.get("oi") or 0
        if v >= 50 and oi > 0 and v > oi:
            nuevos.append(
                {
                    "tipo": c["tipo"],
                    "strike": c["strike"],
                    # «Call 340» a secas no dice cuál: con vencimientos de una semana
                    # a cuatro meses, el mismo strike sale en varios.
                    "vencimiento": c["vencimiento"].isoformat(),
                    "volumen": v,
                    "oi": oi,
                    "ratio": round(v / oi, 2),
                }
            )
    nuevos.sort(key=lambda x: -x["ratio"])

    salida = {
        "volumen_calls": vol_calls,
        "volumen_puts": vol_puts,
        "oi_calls": oi_calls,
        "oi_puts": oi_puts,
        "put_call_volumen": round(vol_puts / vol_calls, 3) if vol_calls else None,
        "put_call_oi": round(oi_puts / oi_calls, 3) if oi_calls else None,
        "volumen_sobre_oi": round(vol_total / oi_total, 3) if oi_total else None,
        "posiciones_nuevas": nuevos[:10],
        "nota_posiciones": (
            f"{len(nuevos)} {plural(len(nuevos), 'strike', 'strikes')} con más volumen hoy que open interest abierto: "
            "ahí se está montando algo nuevo, no cerrando lo viejo. No dice quién ni "
            "por qué — un volumen enorme en puts puede ser miedo o puede ser la "
            "cobertura de alguien que acaba de comprar la acción."
            if nuevos
            else "Ningún strike cruza hoy más de lo que tenía abierto: actividad "
            "normal, sin posiciones nuevas de tamaño."
        ),
    }

    mapa = por_vencimiento(contratos if todos is None else todos, hoy or date.today())
    lecturas = (base or {}).get("lecturas") or []
    salida["por_vencimiento"] = mapa
    salida["volumen"] = _contra_su_media(mapa, lecturas, "volumen", "volumen")
    salida["open_interest"] = _contra_su_media(mapa, lecturas, "oi", "open interest")
    salida["variacion_oi"] = _variacion_de_oi(mapa, lecturas)

    # `inusual` y `nota_base` se conservan apuntando al volumen: son lo que ya
    # consumía la pantalla, y romperlos para renombrarlos no arregla nada.
    salida["inusual"] = salida["volumen"]["detalle"]
    salida["nota_base"] = salida["volumen"]["nota"]
    return salida


def _contra_su_media(mapa_hoy: dict, lecturas: list[dict], campo: str, etiqueta: str) -> dict:
    """Lo de hoy contra su propia media, o por qué todavía no se puede decir.

    Un solo sitio para el juicio, porque el volumen y el open interest hacen
    exactamente la misma pregunta y tenerlo duplicado era la forma segura de que
    la guarda de dispersión cero se arreglara en uno y no en el otro.

    La media es de los vencimientos comunes a hoy y a las últimas
    `MIN_BASE_HISTORICA` lecturas (y de las anteriores que también los tengan): la
    suma de cada día, con los vencimientos de cada día, mide el calendario.
    """
    if len(lecturas) < MIN_BASE_HISTORICA:
        return {
            "disponible": False,
            "detalle": None,
            "nota": (
                f"«{etiqueta.capitalize()} inusual respecto a su media» necesita una "
                f"media: hay {len(lecturas)} instantáneas de las "
                f"{MIN_BASE_HISTORICA} que hacen falta. Se guarda una cada día que abres "
                "este panel, y solo se comparan los vencimientos que estén en todas: "
                "consultándolo cada dos semanas, casi ninguno llega a estarlo. Hasta "
                "entonces solo se informa del dato de hoy."
            ),
        }

    mapas = [lectura["por_vencimiento"] for lectura in lecturas]
    comunes = _comunes([mapa_hoy, *mapas[-MIN_BASE_HISTORICA:]], campo)
    if not comunes:
        return {
            "disponible": False,
            "detalle": None,
            "nota": (
                f"Ningún vencimiento de los leídos hoy está en las {MIN_BASE_HISTORICA} últimas "
                f"lecturas: no hay {etiqueta} comparable. Sumar vencimientos distintos mediría "
                "el calendario, no a la gente. Con consultas más seguidas sí se repiten."
            ),
        }
    hoy = _suma(mapa_hoy, comunes, campo)
    historico = [_suma(m, comunes, campo) for m in mapas if set(comunes) <= set(_comunes([m], campo))]
    ambito = f"en {len(comunes)} {plural(len(comunes), 'vencimiento común', 'vencimientos comunes')}"

    media = sum(historico) / len(historico)
    var = sum((v - media) ** 2 for v in historico) / (len(historico) - 1)
    sd = math.sqrt(var)

    if sd <= 0:
        # Base sin variación: la z sería una división por cero y devolver 0,0
        # diría «dentro de lo normal» justo cuando el dato de hoy puede estar al
        # doble de la media.
        return {
            "disponible": True,
            "detalle": {
                "hoy": hoy,
                "volumen_hoy": hoy,  # nombre viejo, para no romper la pantalla
                "media": round(media, 1),
                "z": None,
                "base_n": len(historico),
            },
            "nota": (
                f"El {etiqueta} de hoy {ambito} ({fmt_num(hoy, 0)}) contra una media de "
                f"{fmt_num(media, 0)} sobre {len(historico)} lecturas, pero esas lecturas "
                "no varían entre sí: sin dispersión no hay forma de decir si esto es "
                "mucho. Con más instantáneas distintas el juicio aparece solo."
            ),
        }

    z = (hoy - media) / sd
    return {
        "disponible": True,
        "detalle": {
            "hoy": hoy,
            "volumen_hoy": hoy,
            "media": round(media, 1),
            "z": round(z, 2),
            "base_n": len(historico),
        },
        "nota": (
            f"El {etiqueta} de hoy {ambito} ({fmt_num(hoy, 0)}) está a {fmt_num(z, 1, signo=True)} desviaciones de su "
            f"media de {fmt_num(media, 0)} sobre {len(historico)} lecturas. "
            + (
                "Es un salto grande, y merece mirar qué strikes."
                if abs(z) >= 2
                else "Dentro de lo normal para esta empresa."
            )
        ),
    }


def _variacion_de_oi(mapa_hoy: dict, lecturas: list[dict]) -> dict:
    """Cuánto ha cambiado el open interest desde la última lectura.

    Es la señal que el volumen no da. El volumen cuenta lo que se cruzó, y se
    cruza en las dos direcciones: media sesión frenética puede cerrar tantas
    posiciones como abre y dejar el mercado donde estaba. El open interest es lo
    que QUEDÓ abierto al final del día, así que su variación es lo más cercano a
    «hay más gente dentro que ayer» que dan estos datos.

    Solo entre los vencimientos de las dos lecturas (`_comunes`): uno que caduca o
    que entra no es nadie cerrando ni abriendo. Sale de lo que ya se guarda, sin
    ninguna llamada extra.
    """
    if not lecturas:
        return {
            "disponible": False,
            "nota": (
                "Sin una lectura anterior no hay variación que medir. La primera "
                "consulta guarda la referencia; a partir de la segunda aparece."
            ),
        }
    ultima = lecturas[-1]
    desde = fmt_fecha(ultima["fecha"])
    comunes = _comunes([mapa_hoy, ultima["por_vencimiento"]], "oi")
    if not comunes:
        return {
            "disponible": False,
            "nota": (
                f"No se puede medir la variación desde la lectura anterior ({desde}): ningún "
                "vencimiento tiene open interest en las dos."
            ),
        }
    hoy = _suma(mapa_hoy, comunes, "oi")
    anterior = _suma(ultima["por_vencimiento"], comunes, "oi")
    cambio = hoy - anterior
    pct = cambio / anterior * 100
    movimiento = f"{'sube' if cambio > 0 else 'baja'} un {fmt_pct(abs(pct), en_puntos=True)}" if cambio else "queda igual"
    return {
        "disponible": True,
        "desde": ultima["fecha"],
        "vencimientos": len(comunes),
        "anterior": anterior,
        "hoy": hoy,
        "cambio": cambio,
        "cambio_pct": round(pct, 1),
        "nota": (
            f"El open interest {movimiento} desde la lectura anterior, del {desde} "
            f"({fmt_num(anterior, 0)} → {fmt_num(hoy, 0)}), contando solo "
            f"{plural(len(comunes), 'el vencimiento que está', f'los {len(comunes)} vencimientos que están')} en las dos. "
            + (
                "Subir es que quedan más posiciones abiertas que antes: se está "
                "montando algo, no deshaciendo."
                if pct > 5
                else "Bajar es que se están cerrando posiciones, no abriendo."
                if pct < -5
                else "Sin cambio de posicionamiento apreciable."
            )
        ),
    }


# --- Ensamblado ---------------------------------------------------------------


def _implicito_tras_resultados(
    por_venc: dict[date, list[dict]],
    leidos: set[date],
    listados: list[date] | None,
    spot: float,
    resultados: date | None,
) -> dict:
    """El straddle del primer vencimiento DESPUÉS de los próximos resultados.

    Que falte tiene tres causas y no se confunden: no cotiza ninguno, cotiza y no se
    ha leído, o se leyó y no tiene contratos limpios. Se decía siempre la primera, y
    con AAPL era falsa (`elegir_vencimientos`). Sin la lista de los que cotizan no se
    afirma nada de ella.
    """
    if resultados is None:
        return {"disponible": False, "nota": "No hay fecha de próximos resultados."}
    cuando = f"a los resultados del {fmt_fecha(resultados)}"
    primero = primero_tras(leidos if listados is None else listados, resultados)
    venc = primero_tras(por_venc, resultados)
    if venc is None:
        if primero is None and listados is None:
            nota = f"Entre los vencimientos leídos no hay ninguno posterior {cuando}."
        elif primero is None:
            nota = f"No cotiza ningún vencimiento posterior {cuando}."
        elif primero not in leidos:
            nota = f"El primer vencimiento posterior {cuando} es el del {fmt_fecha(primero)}, y no se ha leído."
        else:
            nota = (
                f"El vencimiento del {fmt_fecha(primero)}, el primero posterior {cuando}, no tiene "
                "contratos que pasen el filtro de liquidez."
            )
        return {"disponible": False, "nota": nota}

    imp = movimiento_implicito(por_venc[venc], spot)
    if imp.get("disponible"):
        dias_tras = (venc - resultados).days
        imp["vencimiento"] = venc.isoformat()
        imp["resultados"] = resultados.isoformat()
        imp["dias_tras_resultados"] = dias_tras
        if primero is not None and primero < venc:
            # Con los vencimientos elegidos por plazo, el siguiente puede estar a
            # meses: el exceso ya no es «algo», y hay que decirlo.
            motivo = "no tiene contratos que pasen el filtro" if primero in leidos else "no se ha leído"
            imp["nota"] += (
                f" Aquí, más de lo habitual: el del {fmt_fecha(primero)}, el primero tras los "
                f"resultados, {motivo}, y este vence {dias_tras} días después del anuncio."
            )
    return imp


def panel(
    cadenas: dict[date, list[dict]],
    spot: float,
    cierres: list[tuple[date, float]],
    *,
    cierres_rv: list[tuple[date, float]] | None = None,
    fechas_resultados: list[date] | None = None,
    proxima_resultados: date | None = None,
    listados: list[date] | None = None,
    base: dict | None = None,
    hoy: date | None = None,
    en_sesion: bool | None = None,
    tasa: float = 0.04,
) -> dict:
    """Las cuatro señales, cada una con su cobertura y sus límites.

    `cadenas` son los vencimientos leídos; `listados`, todos los que cotizan (None si
    no se sabe); `en_sesion`, si el mercado está abierto (ver `motivo_sin_horquillas`).

    Devuelve piezas separadas a propósito. No hay un `score_opciones` y no lo va
    a haber: la utilidad de esto es que puede contradecir al fundamental, y un
    número único borra la contradicción justo cuando es lo más informativo que
    hay en la pantalla.
    """
    hoy = hoy or date.today()
    todos = [c for lista in cadenas.values() for c in lista]
    limpios, calidad = limpiar(todos, hoy)

    if len(limpios) < MIN_CONTRATOS and sin_horquillas(todos):
        return {"disponible": False, "calidad": calidad, "nota": motivo_sin_horquillas(en_sesion)}
    if len(limpios) < MIN_CONTRATOS:
        # Dos causas distintas y el usuario necesita saber cuál: una cadena que
        # llegó fina, o una que llegó gorda y se quedó en nada al filtrar. La
        # primera es una empresa sin mercado de opciones; la segunda, un dato
        # malo. «Solo 4 de 4» sugiere un filtrado que no ocurrió.
        filtrado = calidad["recibidos"] >= MIN_CONTRATOS
        return {
            "disponible": False,
            "calidad": calidad,
            "nota": (
                (
                    f"De {calidad['recibidos']} contratos solo {len(limpios)} pasan el "
                    f"filtro de liquidez, por debajo de los {MIN_CONTRATOS} mínimos."
                    if filtrado
                    else f"La cadena entera son {calidad['recibidos']} contratos, por "
                    f"debajo de los {MIN_CONTRATOS} mínimos: esta empresa casi no tiene "
                    "mercado de opciones."
                )
                + " Cualquier IV que se calculara aquí describiría el ruido de dos "
                "strikes, no lo que opina el mercado."
            ),
        }

    # Re-agrupar los limpios por vencimiento.
    por_venc: dict[date, list[dict]] = {}
    for c in limpios:
        por_venc.setdefault(c["vencimiento"], []).append(c)

    iv30 = iv_a_tenor(por_venc, spot, TENOR_REFERENCIA, hoy)
    # `cierres_rv`: los recientes, si quien llama los separa del largo (una copia
    # de días no da la realizada de hoy; revisión 11).
    cierres_ord = [v for _, v in sorted(cierres if cierres_rv is None else cierres_rv)]
    rv30 = volatilidad_realizada(cierres_ord, 30)

    # Skew al vencimiento más cercano a 30 días con contratos a ambos lados.
    venc_skew = min(por_venc, key=lambda v: abs(_dias_hasta(v, hoy) - TENOR_REFERENCIA))
    lista_skew = por_venc[venc_skew]
    sk = skew_25_delta(
        [c for c in lista_skew if c.get("tipo") == "call"],
        [c for c in lista_skew if c.get("tipo") == "put"],
        spot,
        _dias_hasta(venc_skew, hoy),
        tasa,
    )

    mov_imp = _implicito_tras_resultados(por_venc, set(cadenas), listados, spot, proxima_resultados)
    hist = movimientos_historicos(cierres, fechas_resultados or [])

    return {
        "disponible": True,
        "spot": spot,
        "calidad": calidad,
        "prima_de_riesgo": prima_de_riesgo(
            iv30.get("iv") if iv30.get("disponible") else None,
            rv30,
            (base or {}).get("prima"),
            iv30.get("dias", TENOR_REFERENCIA),
        ),
        "iv_30d": iv30,
        "skew": sk,
        "estructura_temporal": estructura_temporal(por_venc, spot, hoy),
        "movimiento_esperado": {
            "implicito": mov_imp,
            "historico": hist,
            "comparacion": comparar_movimiento(mov_imp, hist),
        },
        "actividad": actividad(limpios, base, todos, hoy),
        "aviso": (
            "Estas señales van AL LADO del análisis fundamental, nunca sumadas a él. "
            "No hay un score de opciones porque fundirlas en un número borraría lo "
            "único que las hace útiles: que pueden contradecir al fundamental, y esa "
            "contradicción es la información."
        ),
    }
