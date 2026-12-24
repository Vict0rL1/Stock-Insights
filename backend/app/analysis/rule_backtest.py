"""¿Ganan dinero las reglas? Simulación operación a operación.

El backtest de `backtest.py` responde a una pregunta distinta y más estrecha:
*¿la puntuación ordena las empresas mejor que la mediana?* Es una prueba del
**modelo de factores**, y está bien resuelta.

Pero eso no es lo que ejecuta la app. La app aplica reglas: entra solo si además
el precio está en o por encima de su media de 200 sesiones + 2 % (la banda del
motor, `decision._tendencia`), pone un stop dimensionado por
volatilidad, un objetivo al doble, y sale por lo que llegue antes. Ninguna de
esas piezas aparecía en el backtest anterior, así que **el sistema que de verdad
se usa nunca se había medido**.

Este módulo lo mide de la única forma que sirve: abriendo cada operación en su
fecha, siguiéndola día a día hasta que salta el stop, toca el objetivo o vence
el plazo, y contando el resultado neto de costes.

Tres decisiones que condicionan lo que sale, y que conviene tener presentes al
leer los números:

1. **Costes dentro, no fuera.** Un sistema con stops rota posiciones, y para
   quien compra en EE. UU. desde Canadá la conversión de divisa suele pesar más
   que cualquier ventaja del modelo. Un backtest sin costes no es optimista: es
   falso.

2. **La entrada es al cierre SIGUIENTE a la señal.** La señal se conoce con el
   cierre del día; comprar a ese mismo precio sería comprar con información que
   aún no tenías.

3. **Sesgo de supervivencia: presente y sin arreglar.** El universo son los
   miembros de HOY del índice. Las empresas que quebraron o fueron expulsadas no
   están, así que cualquier resultado aquí está inflado en una cantidad que no
   se puede cuantificar con fuentes gratuitas. Se declara en la salida y la UI
   debe enseñarlo: es la diferencia entre un backtest y un espejismo.

Y la puntuación es la de la lista del día: cada empresa contra las de su sector
(`factors.puntuar_sector`, M10). Lo que se calibra tiene que ser lo que la app
enseña; por eso cada resultado guarda con qué se midió y, al leerlo guardado,
solo calibra si es lo de ahora (`vigencia`, al final del módulo).
"""

from __future__ import annotations

import math
from datetime import date, datetime, timezone

from app import datos
from app import punto_en_el_tiempo as pit
from app.analysis.backtest import (
    _closest_bar,
    _to_date,
    cierre_para_multiplos,
    metrics_from_period,
    momentum_12_1,
    point_in_time_period,
)
from app.analysis.decision import (
    BANDA_TENDENCIA_ENTRAR_PCT,
    CIERRES_VOL,
    RATIO_OBJETIVO,
    SESIONES_MES,
    STOP_VOLATILIDADES,
    TOPES_STOP,
    _confianza,
    _stop_pct,
    _tendencia,
    vol_diaria_pct,
)
from app.analysis.factors import build_raw_factors, puntuar_sector
from app.analysis.markets import MIN_SECTOR_SIZE
from app.analysis.signal import FAVORABLE_MIN, wilson_interval
from app.etiquetas import etiqueta
from app.formato import fmt_fecha, fmt_num, fmt_pct

# --- Costes. Los valores por defecto describen a un inversor particular
# canadiense comprando acciones estadounidenses, que es el caso de esta app. ---

# Los cuatro se cobran por LADO (entrar y salir), así que una operación
# completa paga el doble. Van separados a propósito: son mecanismos distintos y
# quien quiera ajustarlos a su bróker necesita saber cuál toca.
COMISION_PCT = 0.10       # ~10 $ en una posición de 10.000 $
HORQUILLA_PCT = 0.03      # media horquilla compra-venta: se cruza al operar
DESLIZAMIENTO_PCT = 0.02  # el precio se mueve entre que decides y ejecutas
DIVISA_PCT = 1.50         # conversión CAD→USD en un bróker canadiense típico

# La horquilla es la mitad del diferencial porque se cruza una vez por lado, no
# entero: comprar paga la mitad de arriba y vender la mitad de abajo. Los
# valores son de una gran cotizada líquida; en una pequeña la horquilla puede
# ser diez veces mayor y ahí es donde se comen las estrategias que rotan mucho.

MAX_SESIONES = 252    # un año: si no salta stop ni objetivo, se cierra y se cuenta
SESIONES_SMA = 200

# --- Qué mide un backtest guardado ------------------------------------------
#
# Un backtest de reglas guardado convierte «razonable» en «calibrada» (o en
# «refutada»), así que solo puede hacerlo si midió las reglas que la app ejecuta
# HOY. Cada resultado lleva la versión del método con que se midió, y al leerlo
# (`vigencia`) se compara con esta. Se sube cuando cambia CÓMO se simula —la
# puntuación, la forma de medir la volatilidad del stop, la de entrar o salir—,
# y los guardados con la anterior pasan a «sin calibrar» con su motivo, sin
# borrar ninguna fila (decisión de Victor, 30 nov). Los NÚMEROS (la banda, el
# umbral, los del stop y el objetivo) no hace falta: se guardan con su valor y
# se comparan solos (`marca_del_metodo`).
#
#   1  (implícita: los guardados sin `version_metodo`) puntuaba cada empresa con
#      un z-score de TODO el universo; además, los guardados antes de la
#      revisión 4 (27 oct) entraban con «precio > media», sin la banda del motor
#      (no llevan `banda_tendencia_pct`), y los anteriores a la revisión 8
#      (6 nov) medían el stop con su propia volatilidad (`VOLATILIDAD_DEL_MOTOR_DESDE`).
#   2  dentro de cada sector, con la misma función que la lista del día
#      (`factors.puntuar_sector`; M10), la banda del motor y `vol_diaria_pct`.
#   3  las cuentas en la escala del precio (`desdoblamientos.ajustar_cuentas`), los
#      múltiplos con el cierre sin restarle los dividendos posteriores
#      (`backtest.cierre_para_multiplos`) y sin entradas cuyo seguimiento cruce el
#      holdout (`experiments.partir_con_corte`).
#   4  ROE y deuda/capital, solo con patrimonio positivo
#      (`backtest.metrics_from_period`; decisión de Victor, 24 dic).
VERSION_METODO = 4

# Qué hacía mal cada versión anterior, para decirlo donde se dice «sin calibrar», y a
# qué clases afectaba. En cripto solo hay momentum: con un único texto para todas, un
# backtest de Bitcoin idéntico al de ahora caducaba porque «leía el ROE» (24 dic).
_QUE_CAMBIO = (
    (2, ("accion",), (
        "comparaba un precio ya dividido por los desdoblamientos posteriores con el BPA y las acciones de "
        "entonces (NVIDIA salía en 2021 con un PER de 2 cuando era de 80), y le restaba los dividendos "
        "repartidos después (el PER de Verizon en 2019, un 35\u00a0% más barato)")),
    (2, ("accion", "cripto"), "contaba operaciones que acababan dentro del tramo final reservado para comprobarlo"),
    (3, ("accion",), (
        "leía el ROE y la deuda/capital con patrimonio negativo, que cambian de signo: McDonald's puntuaba "
        "entre las de menos deuda de su sector")),
)


def _que_cambio_desde(version, clase: str) -> list[str]:
    """Lo que ha cambiado para `clase` desde `version` (sin versión, todo)."""
    return [texto for v, clases, texto in _QUE_CAMBIO if (version is None or v >= version) and clase in clases]


def _se_media_igual(version, clase: str) -> bool:
    """¿Medía esa versión lo mismo que la de ahora en `clase`? Solo si cada salto hasta
    hoy está anotado y ninguno la toca: subir la versión sin anotarlo invalida."""
    if not isinstance(version, int) or version > VERSION_METODO:
        return False
    anotados = {v for v, _, _ in _QUE_CAMBIO}
    return all(v in anotados for v in range(version, VERSION_METODO)) and not _que_cambio_desde(version, clase)


# Cuándo entró en el backtest la volatilidad del motor (`vol_diaria_pct`, commit
# 79a2f2d de la revisión 8). Lo guardado no dice con qué volatilidad se midió el
# stop —ni un campo ni una versión—, así que la fecha es la única huella, y solo
# en un sentido: un backtest guardado ANTES no pudo usarla; uno guardado después
# pudo ejecutarse con una copia sin actualizar. Por eso la fecha solo explica el
# motivo; lo que invalida es no llevar `version_metodo`.
VOLATILIDAD_DEL_MOTOR_DESDE = datetime(2026, 11, 6, 20, 30, 47, tzinfo=timezone.utc)

# Cómo volver a ejecutarlo, para decirlo donde se dice «sin calibrar»
# (docs/MOTOR.md, «¿Y funcionan? El backtest de reglas»).
COMO_EJECUTAR = {
    "accion": "cd backend && .venv/bin/python scripts/run_rule_backtest.py",
    "cripto": "cd backend && .venv/bin/python scripts/run_rule_backtest.py --cripto",
}


def costes_por_lado(con_divisa: bool = True) -> float:
    """Coste porcentual de UNA operación (entrar o salir)."""
    return (
        COMISION_PCT
        + HORQUILLA_PCT
        + DESLIZAMIENTO_PCT
        + (DIVISA_PCT if con_divisa else 0.0)
    )


def desglose_de_costes(con_divisa: bool = True) -> dict:
    """El coste, desagregado. Un total sin desglose no se puede discutir."""
    partes = {
        "comision": COMISION_PCT,
        "horquilla": HORQUILLA_PCT,
        "deslizamiento": DESLIZAMIENTO_PCT,
    }
    if con_divisa:
        partes["divisa"] = DIVISA_PCT
    return {
        "por_lado": {k: round(v, 3) for k, v in partes.items()},
        "total_por_lado_pct": round(sum(partes.values()), 3),
        "total_ida_y_vuelta_pct": round(2 * sum(partes.values()), 3),
    }


def _serie(bars: list[dict], cierre=lambda b: b["close"]) -> list[tuple[date, float]]:
    salida = [
        (d, cierre(b))
        for b in bars
        if (d := _to_date(b.get("ts"))) is not None and b.get("close")
    ]
    salida.sort(key=lambda par: par[0])
    return salida


def _sma(serie: list[tuple[date, float]], as_of: date, n: int) -> float | None:
    previos = [c for d, c in serie if d <= as_of]
    if len(previos) < n:
        return None
    return sum(previos[-n:]) / n


def _vol_diaria_pct(serie: list[tuple[date, float]], as_of: date) -> float | None:
    """Volatilidad diaria point-in-time: la misma que dimensiona el stop en vivo,
    sobre los cierres hasta `as_of`. Era otra medida (64 cierres sin redondear,
    mínimo 63) y el stop simulado salía distinto del de en vivo en más de la mitad
    de las fechas (revisión 8)."""
    return vol_diaria_pct([c for d, c in serie if d <= as_of])


def simular_operacion(
    serie: list[tuple[date, float]],
    señal_en: date,
    stop_pct: float,
    objetivo_pct: float,
    coste_lado: float,
    max_sesiones: int = MAX_SESIONES,
) -> dict | None:
    """Abre en el cierre siguiente a la señal y sigue el precio hasta salir.

    Salidas posibles, por orden de comprobación en cada sesión: stop, objetivo,
    y vencimiento del plazo. Si en una misma sesión el cierre está por debajo
    del stop se asume stop — el caso desfavorable, porque con datos diarios no
    se puede saber cuál se tocó primero dentro del día.
    """
    futuras = [(d, c) for d, c in serie if d > señal_en]
    if not futuras:
        return None

    entrada_fecha, entrada = futuras[0]
    if not entrada:
        return None
    stop = entrada * (1 - stop_pct / 100)
    objetivo = entrada * (1 + objetivo_pct / 100)

    camino = futuras[1 : max_sesiones + 1]
    if not camino:
        return None

    salida_fecha, salida, motivo = camino[-1][0], camino[-1][1], "plazo"
    for d, cierre in camino:
        if cierre <= stop:
            salida_fecha, salida, motivo = d, cierre, "stop"
            break
        if cierre >= objetivo:
            salida_fecha, salida, motivo = d, cierre, "objetivo"
            break

    # El coste se paga dos veces: al entrar y al salir.
    bruto_pct = (salida / entrada - 1) * 100
    neto_pct = bruto_pct - 2 * coste_lado

    return {
        "entrada_fecha": entrada_fecha.isoformat(),
        "entrada": datos.redondear_precio(entrada),
        "salida_fecha": salida_fecha.isoformat(),
        "salida": datos.redondear_precio(salida),
        "motivo": motivo,
        "sesiones": (salida_fecha - entrada_fecha).days,
        "stop_pct": stop_pct,
        "objetivo_pct": objetivo_pct,
        "bruto_pct": round(bruto_pct, 2),
        "neto_pct": round(neto_pct, 2),
        "ganadora": neto_pct > 0,
    }


def _snapshot(
    universe: dict[str, dict], as_of: date, solo_momentum: bool = False
) -> tuple[dict[str, dict], dict[str, int]]:
    """Puntuación y estado técnico del universo en una fecha, sin mirar ni un
    dato posterior a `as_of`, y lo que quedó sin puntuar por su sector.

    Cada empresa se puntúa **dentro de su sector**, con la misma función que la
    lista del día (`factors.puntuar_sector`): antes con un z-score de todo el
    universo, y el veredicto que se calibraba no era el que enseña la app (M10,
    decisión de Victor, 30 nov). El sector es el del universo (`sector` de cada
    empresa, el del archivo del mercado); sus pares en cada fecha son solo las
    del mismo sector con datos YA publicados en `as_of` (estado financiero
    point-in-time y cierre hasta esa fecha), y un sector con menos de
    `MIN_SECTOR_SIZE` en esa fecha queda fuera entero, como en la lista.

    `solo_momentum` existe para cripto y ETFs: sin estados financieros no hay
    valor ni calidad que puntuar, y exigirlos dejaba esos activos **imposibles
    de validar por construcción** — sus señales se quedarían en «sin calibrar»
    para siempre, no por falta de ejecutar el backtest sino porque nunca podría
    producir una sola operación.
    """
    crudo: dict[str, dict] = {}
    for symbol, data in universe.items():
        period = None
        if not solo_momentum:
            period = point_in_time_period(
                data.get("periods", []), data.get("filings", []), as_of
            )
            if period is None:
                continue
        serie = data["_serie"]
        barra = _closest_bar(
            [(d, {"close": c}) for d, c in serie], as_of
        )
        if barra is None:
            continue
        de_multiplos = data.get("_serie_de_multiplos", serie)
        metrics = (
            {}
            if period is None
            else metrics_from_period(
                period, _closest_bar([(d, {"close": c}) for d, c in de_multiplos], as_of)["close"],
                period.get("shares_outstanding"),
            )
        )
        crudo[symbol] = {
            "raw": build_raw_factors(
                metrics, momentum=momentum_12_1(data.get("bars", []), as_of), sentiment=None
            ),
            "precio": barra["close"],
            "sma200": _sma(serie, as_of, SESIONES_SMA),
            "vol": _vol_diaria_pct(serie, as_of),
        }

    fuera = {"sin_sector": 0, "sector_pequeno": 0}
    por_sector: dict[str, dict[str, dict]] = {}
    for symbol, entrada in crudo.items():
        sector = universe[symbol].get("sector")
        # Sin sector no hay con quién compararla: la lista del día tampoco la
        # puntuaría (solo puntúa las del archivo de su mercado, por sector).
        if not sector:
            fuera["sin_sector"] += 1
            continue
        por_sector.setdefault(sector, {})[symbol] = entrada["raw"]

    puntuadas: dict[str, dict] = {}
    for sector, raws in por_sector.items():
        puntuacion = puntuar_sector(raws)
        if not puntuacion["utilizable"]:
            fuera["sector_pequeno"] += len(raws)
            continue
        for symbol, compuesto in puntuacion["compuestos"].items():
            puntuadas[symbol] = {**crudo[symbol], "sector": sector, "score": compuesto["score"]}
    return puntuadas, fuera


def run_rule_backtest(
    universe: dict[str, dict],
    rebalance_dates: list[date],
    favorable_min: float = FAVORABLE_MIN,
    ratio_objetivo: float = RATIO_OBJETIVO,
    con_divisa: bool = True,
    exigir_tendencia: bool = True,
    solo_momentum: bool = False,
    clase: str = "accion",
) -> dict:
    """Simula las reglas de compra tal y como las ejecuta la app.

    `universe`: {símbolo: {periods, filings, bars, sector}}. El `sector` es el
    de la lista del día en su mercado (`markets.sectores_de`): sin él la empresa
    no se puntúa. Los `periods`, en la escala del precio
    (`desdoblamientos.ajustar_cuentas`): las barras vienen ya divididas por los
    desdoblamientos posteriores, y llevar los dos lados a la misma escala no es
    mirar el futuro; comparar uno dividido con el otro sin dividir, sí.

    `exigir_tendencia=False` desactiva el filtro de la media de 200 sesiones.
    Sirve para responder a una pregunta concreta: ese filtro, ¿aporta algo o es
    superstición? Sin poder contestarla, mantenerlo es un acto de fe.
    """
    for data in universe.values():
        data["_serie"] = _serie(data.get("bars", []))
        # Solo para los múltiplos: la entrada, el stop y la salida van con la de arriba.
        data["_serie_de_multiplos"] = _serie(data.get("bars", []), cierre_para_multiplos)

    coste_lado = costes_por_lado(con_divisa)
    operaciones: list[dict] = []
    descartes = {
        "sin_puntuacion": 0, "sin_tendencia": 0, "sin_volatilidad": 0,
        "sin_sector": 0, "sector_pequeno": 0,
    }
    referencia: list[float] = []

    for as_of in rebalance_dates:
        crudo, fuera = _snapshot(universe, as_of, solo_momentum)
        for motivo, n in fuera.items():
            descartes[motivo] += n

        for symbol, entrada in crudo.items():
            score = entrada.get("score")
            if score is None:
                descartes["sin_puntuacion"] += 1
                continue

            # Referencia: qué habría dado comprar TODO el universo a ciegas en
            # esta misma fecha. Sin ella, un 55 % de aciertos no significa nada.
            base = simular_operacion(
                universe[symbol]["_serie"], as_of, 100.0, 1e9, coste_lado
            )
            if base:
                referencia.append(base["neto_pct"])

            if score < favorable_min:
                continue
            if exigir_tendencia:
                # El umbral del motor, con su banda (media + 2 %): con «precio >
                # media», el backtest abría operaciones que `decide` deja en
                # «vigilar», y «calibrada» salía de compras que la app no hace
                # (revisión 4). La misma comparación exacta que el motor
                # (`decision._tendencia`): un cierre justo en la media + 2 % entra
                # (decisión de Victor, 30 nov).
                if _tendencia(entrada["precio"], entrada["sma200"], None) is not True:
                    descartes["sin_tendencia"] += 1
                    continue

            stop_pct = _stop_pct(entrada["vol"], clase)
            operacion = simular_operacion(
                universe[symbol]["_serie"],
                as_of,
                stop_pct,
                round(stop_pct * ratio_objetivo, 1),
                coste_lado,
            )
            if operacion is None:
                continue
            operaciones.append({**operacion, "symbol": symbol, "sector": entrada["sector"],
                                "score": round(score, 3)})

    resumen = _resumen(operaciones, referencia, descartes, coste_lado)
    # Con qué se midió, también sin operaciones: la configuración describe la
    # ejecución, no el resultado, y al leerlo guardado dice si mide las reglas
    # de ahora (`vigencia`).
    resumen.update(marca_del_metodo(exigir_tendencia, favorable_min, clase, ratio_objetivo))
    resumen["clase"] = clase
    resumen["solo_momentum"] = solo_momentum
    resumen["puntuacion"] = _como_se_puntuo(universe)
    if resumen["n_operaciones"] == 0 and not referencia and (descartes["sector_pequeno"] or descartes["sin_sector"]):
        resumen["nota"] = (
            f"Ningún sector llegó a {MIN_SECTOR_SIZE} empresas con datos en ninguna fecha: "
            "cada empresa se puntúa dentro de su sector, como en la lista del día, y con "
            f"menos de {MIN_SECTOR_SIZE} no hay comparación con sentido. Elige al menos "
            f"{MIN_SECTOR_SIZE} empresas de un mismo sector, o ejecuta "
            "scripts/run_rule_backtest.py sobre un universo amplio."
        )
    return resumen


def _como_se_puntuo(universe: dict[str, dict]) -> dict:
    """La puntuación del backtest, dicha: por sector, con cuántas de cada uno y
    lo que no se pudo puntuar."""
    sectores: dict[str, int] = {}
    sin_sector: list[str] = []
    for symbol, data in universe.items():
        if data.get("sector"):
            sectores[data["sector"]] = sectores.get(data["sector"], 0) + 1
        else:
            sin_sector.append(symbol)
    return {
        "metodo": "por_sector",
        "sectores": dict(sorted(sectores.items())),
        "sin_sector": sin_sector,
        "nota": (
            "Cada empresa se puntúa contra las de su sector que tienen datos en esa fecha, "
            "con la misma función que la lista del día; un sector con menos de "
            f"{MIN_SECTOR_SIZE} se queda fuera esa fecha. Los pares son los del backtest, "
            "no el sector entero del índice: con pocas por sector la puntuación es más "
            "ruidosa que la de la lista. El sector es el de hoy (archivo del universo): "
            "una empresa que cambió de sector cuenta en el de ahora, igual que el universo "
            "son los miembros de hoy."
        ),
    }


def marca_del_metodo(
    exigir_tendencia: bool = True,
    favorable_min: float = FAVORABLE_MIN,
    clase: str = "accion",
    ratio_objetivo: float = RATIO_OBJETIVO,
) -> dict:
    """Con qué se midió, guardado con cada resultado: sin esto, un backtest
    guardado no puede decir si mide las reglas de ahora (`vigencia`). Desde la
    revisión 4 la entrada lleva la banda del motor (los guardados sin
    `banda_tendencia_pct` entraban con «precio > media»), y desde M10 la versión
    del método (los guardados sin ella puntuaban con el z-score global).

    Los números del stop y del objetivo van con sus valores (`stop`): son
    umbrales del motor (`decision`), y si alguien los mueve, lo medido con los
    de antes deja de calibrar solo, sin depender de acordarse de subir
    `VERSION_METODO` (decisión de Victor, 30 nov)."""
    return {
        "version_metodo": VERSION_METODO,
        "filtro_tendencia": exigir_tendencia,
        "banda_tendencia_pct": BANDA_TENDENCIA_ENTRAR_PCT if exigir_tendencia else None,
        "umbral": favorable_min,
        "stop": {
            "topes_pct": list(TOPES_STOP.get(clase, TOPES_STOP["accion"])),
            "volatilidades": STOP_VOLATILIDADES,
            "sesiones_mes": SESIONES_MES,
            "cierres_vol": CIERRES_VOL,
            "ratio_objetivo": ratio_objetivo,
        },
    }


# Cómo se dice cada número del stop cuando cambia.
_PARTES_DEL_STOP = {
    "topes_pct": "los topes del stop",
    "volatilidades": "las desviaciones del stop",
    "sesiones_mes": "las sesiones de un mes",
    "cierres_vol": "los cierres de la volatilidad",
    "ratio_objetivo": "el objetivo (veces el stop)",
}


def _resumen(
    operaciones: list[dict],
    referencia: list[float],
    descartes: dict,
    coste_lado: float,
) -> dict:
    n = len(operaciones)
    if n == 0:
        return {
            "n_operaciones": 0,
            "fiable": False,
            "operaciones": [],
            "descartes": descartes,
            "coste_por_lado_pct": round(coste_lado, 2),
            "coste_total_por_operacion_pct": round(2 * coste_lado, 2),
            "nota": (
                "Ninguna operación cumplió las condiciones en el periodo. Sin "
                "operaciones no hay nada que validar."
            ),
            "sesgo_supervivencia": _AVISO_SUPERVIVENCIA,
        }

    ganadoras = [o for o in operaciones if o["ganadora"]]
    perdedoras = [o for o in operaciones if not o["ganadora"]]
    netos = [o["neto_pct"] for o in operaciones]
    # Sin operaciones de un lado no hay media de ese lado: un 0,0 se pintaba
    # «+0,00 %» en verde como media de unas ganadoras que no existían
    # (revisión de M2). Ausente ≠ cero.
    media_gana = sum(o["neto_pct"] for o in ganadoras) / len(ganadoras) if ganadoras else None
    media_pierde = (
        sum(o["neto_pct"] for o in perdedoras) / len(perdedoras) if perdedoras else None
    )
    tasa = len(ganadoras) / n
    bajo, alto = wilson_interval(len(ganadoras), n)

    ganancia_bruta = sum(o["neto_pct"] for o in ganadoras)
    perdida_bruta = abs(sum(o["neto_pct"] for o in perdedoras))

    media_ref = sum(referencia) / len(referencia) if referencia else None
    esperanza = sum(netos) / n

    # 30 observaciones es el mismo listón que el resto de la app usa para
    # publicar una probabilidad. Por debajo, esto es una anécdota.
    fiable = n >= 30

    return {
        "n_operaciones": n,
        "fiable": fiable,
        "tasa_acierto": round(tasa, 4),
        "tasa_acierto_ic": [round(bajo, 4), round(alto, 4)],
        "esperanza_pct": round(esperanza, 3),
        "media_ganadora_pct": round(media_gana, 2) if media_gana is not None else None,
        "media_perdedora_pct": round(media_pierde, 2) if media_pierde is not None else None,
        "factor_beneficio": (
            round(ganancia_bruta / perdida_bruta, 2) if perdida_bruta else None
        ),
        "peor_operacion_pct": round(min(netos), 2),
        "mejor_operacion_pct": round(max(netos), 2),
        "racha_perdedora": _racha_perdedora(operaciones),
        "salidas": {
            motivo: sum(1 for o in operaciones if o["motivo"] == motivo)
            for motivo in ("stop", "objetivo", "plazo")
        },
        "referencia_pct": round(media_ref, 3) if media_ref is not None else None,
        "ventaja_pct": (
            round(esperanza - media_ref, 3) if media_ref is not None else None
        ),
        "coste_por_lado_pct": round(coste_lado, 2),
        "coste_total_por_operacion_pct": round(2 * coste_lado, 2),
        "desglose_costes": desglose_de_costes(coste_lado > COMISION_PCT + HORQUILLA_PCT + DESLIZAMIENTO_PCT),
        "descartes": descartes,
        # Todas: la curva contra los baselines se reconstruye con ellas. Con las
        # últimas 200 (el recorte que se sirve, `signals.run_rules_backtest`), «TU
        # ESTRATEGIA» pasaba en liquidez los años de las demás.
        "operaciones": operaciones,
        # Una media resume mal: dos sistemas con el mismo +2 % son cosas
        # distintas si uno gana poco casi siempre y el otro pierde nueve veces
        # y acierta una enorme. Y una ventaja que sale entera de un tramo no es
        # una ventaja. Por eso van los percentiles y cada ventana por separado.
        "distribucion": distribucion(operaciones),
        "ventanas": ventanas_rodantes(operaciones),
        "sesgo_supervivencia": _AVISO_SUPERVIVENCIA,
        "metodologia": (
            "Simulación por eventos. En cada fecha de rebalanceo se puntúa el "
            "universo con datos point-in-time (estados financieros ya "
            "publicados, precios hasta esa fecha) y se abre posición al cierre "
            "SIGUIENTE en las que cumplen las reglas. Cada operación se sigue "
            "sesión a sesión hasta que salta el stop, toca el objetivo o vence "
            "el plazo de un año. Todos los porcentajes son netos de costes. "
            "Con datos diarios no se sabe qué se tocó primero dentro de una "
            "sesión: si el cierre está bajo el stop se asume stop, que es el "
            "caso desfavorable."
        ),
    }


def _racha_perdedora(operaciones: list[dict]) -> int:
    """Peor racha consecutiva de pérdidas, por fecha de entrada.

    Es el número que decide si un sistema es ejecutable: una esperanza positiva
    no sirve de nada si por el camino hay ocho pérdidas seguidas y lo abandonas
    en la sexta.
    """
    ordenadas = sorted(operaciones, key=lambda o: o["entrada_fecha"])
    peor = actual = 0
    for operacion in ordenadas:
        actual = 0 if operacion["ganadora"] else actual + 1
        peor = max(peor, actual)
    return peor


_AVISO_SUPERVIVENCIA = (
    "Sesgo de supervivencia: el universo son los miembros de HOY del índice. "
    "Las empresas que quebraron o fueron expulsadas no están, así que estos "
    "resultados están inflados en una cantidad que no se puede medir con "
    "fuentes gratuitas. Trátalos como un techo optimista, nunca como lo que "
    "cabe esperar."
)


def rebalance_dates_mensuales(start: date, end: date, step_months: int = 1) -> list[date]:
    """Fechas de entrada. Mensual por defecto: con trimestral salen tan pocas
    operaciones que el intervalo de confianza no dice nada."""
    fechas, actual = [], start
    while actual <= end:
        fechas.append(actual)
        mes = actual.month + step_months
        año = actual.year + (mes - 1) // 12
        mes = (mes - 1) % 12 + 1
        actual = date(año, mes, min(actual.day, 28))
    return fechas


# --- Validación por ventanas y distribución de resultados --------------------
#
# Una esperanza media resume mal lo que va a pasarte. Dos sistemas con el mismo
# +2 % medio son cosas distintas si uno gana un 2 % casi siempre y el otro
# pierde un 5 % nueve veces y gana un 65 % la décima. Y un +2 % que sale entero
# de un único año alcista no es una ventaja, es una coincidencia con muestra.
#
# Por eso aquí no se publica un número: se publican percentiles y el resultado
# de cada ventana por separado.

MIN_OPERACIONES_VENTANA = 10


def _percentil(valores: list[float], q: float) -> float | None:
    """Percentil por interpolación lineal. Sin numpy: son listas cortas."""
    if not valores:
        return None
    ordenados = sorted(valores)
    if len(ordenados) == 1:
        return round(ordenados[0], 2)
    pos = q * (len(ordenados) - 1)
    bajo = int(pos)
    alto = min(bajo + 1, len(ordenados) - 1)
    peso = pos - bajo
    return round(ordenados[bajo] * (1 - peso) + ordenados[alto] * peso, 2)


MIN_PARA_FORMA = 30
ANCHOS_BONITOS = (1.0, 2.0, 2.5, 5.0, 10.0, 20.0, 25.0, 50.0)


def histograma(netos: list[float], objetivo_barras: int = 14) -> dict:
    """La forma del resultado, que los percentiles no enseñan.

    p10/p50/p90 describen tres puntos y esconden todo lo demás: si el resultado
    es una campana, si tiene dos jorobas, o si la media sale de dos operaciones
    enormes y el resto pierde. Eso solo se ve dibujado.

    El ancho de barra se redondea a un número legible (1, 2, 5, 10…) porque un
    eje de «−3,7 % a −1,2 %» no se lee, y los extremos entran siempre: un
    histograma que recorta las colas niega justo lo que se venía a mirar.
    """
    if not netos:
        return {"disponible": False, "nota": "Sin operaciones no hay distribución."}

    bajo, alto = min(netos), max(netos)
    if bajo == alto:
        return {
            "disponible": False,
            "nota": f"Las {len(netos)} operaciones dan el mismo resultado ({fmt_pct(bajo, en_puntos=True)}).",
        }

    crudo = (alto - bajo) / objetivo_barras
    ancho = next((a for a in ANCHOS_BONITOS if a >= crudo), ANCHOS_BONITOS[-1])
    # Bordes anclados a múltiplos del ancho: así el 0 % cae en una frontera y
    # se ve de un vistazo qué parte de la masa pierde dinero.
    inicio = math.floor(bajo / ancho) * ancho
    fin = math.ceil(alto / ancho) * ancho
    n_barras = max(1, int(round((fin - inicio) / ancho)))

    barras = [
        {"desde": round(inicio + i * ancho, 2), "hasta": round(inicio + (i + 1) * ancho, 2), "n": 0}
        for i in range(n_barras)
    ]
    for v in netos:
        i = int((v - inicio) // ancho)
        barras[min(max(i, 0), n_barras - 1)]["n"] += 1

    perdedoras = sum(b["n"] for b in barras if b["hasta"] <= 0)
    return {
        "disponible": True,
        "barras": barras,
        "ancho": ancho,
        "n": len(netos),
        "perdedoras": perdedoras,
        "suficiente": len(netos) >= MIN_PARA_FORMA,
        "nota": (
            f"{len(netos)} operaciones en barras de {fmt_num(ancho, 2, ceros=False)} puntos. "
            + (
                "La forma es lo que los percentiles no cuentan: dónde está la masa "
                "y de qué tamaño son las colas."
                if len(netos) >= MIN_PARA_FORMA
                else f"Con menos de {MIN_PARA_FORMA} operaciones esto PARECE una "
                "distribución y es un puñado de puntos: la forma cambia entera al "
                "añadir dos operaciones más."
            )
        ),
    }


def distribucion(operaciones: list[dict]) -> dict:
    """La forma completa del resultado, no solo su media.

    `bajista`/`base`/`alcista` son percentiles reales del histórico simulado
    (10, 50 y 90), no supuestos inventados: describen lo que pasó, no lo que
    alguien cree que pasará.
    """
    netos = [o["neto_pct"] for o in operaciones]
    if not netos:
        return {"n": 0}
    return {
        "n": len(netos),
        "histograma": histograma(netos),
        "p10": _percentil(netos, 0.10),
        "p25": _percentil(netos, 0.25),
        "mediana": _percentil(netos, 0.50),
        "p75": _percentil(netos, 0.75),
        "p90": _percentil(netos, 0.90),
        "media": round(sum(netos) / len(netos), 2),
        "escenarios": {
            "bajista": _percentil(netos, 0.10),
            "base": _percentil(netos, 0.50),
            "alcista": _percentil(netos, 0.90),
        },
        "nota": (
            "Percentiles del histórico simulado, no supuestos. La MEDIANA suele "
            "estar por debajo de la media porque unas pocas operaciones muy "
            "buenas tiran del promedio: la mediana describe mejor la operación "
            "corriente, y el p10 lo que hay que poder aguantar."
        ),
    }


def ventanas_rodantes(operaciones: list[dict], n_ventanas: int = 4) -> dict:
    """Parte el periodo en ventanas y mide cada una por separado.

    Es la pregunta que una media agregada no puede contestar: ¿la ventaja es
    estable, o sale entera de un tramo afortunado? Un sistema que gana en tres
    de cuatro ventanas es otra cosa que uno que pierde en tres y compensa con
    un año excepcional — y el promedio los presenta idénticos.
    """
    if len(operaciones) < MIN_OPERACIONES_VENTANA * 2:
        return {
            "ventanas": [],
            "estable": None,
            "nota": (
                f"Hacen falta al menos {MIN_OPERACIONES_VENTANA * 2} operaciones "
                "para partir el periodo en ventanas con sentido."
            ),
        }

    ordenadas = sorted(operaciones, key=lambda o: o["entrada_fecha"])
    tamano = len(ordenadas) // n_ventanas
    ventanas = []
    for i in range(n_ventanas):
        inicio = i * tamano
        fin = len(ordenadas) if i == n_ventanas - 1 else (i + 1) * tamano
        trozo = ordenadas[inicio:fin]
        if len(trozo) < MIN_OPERACIONES_VENTANA:
            continue
        netos = [o["neto_pct"] for o in trozo]
        ventanas.append(
            {
                "desde": trozo[0]["entrada_fecha"],
                "hasta": trozo[-1]["entrada_fecha"],
                "n": len(trozo),
                "esperanza_pct": round(sum(netos) / len(netos), 2),
                "tasa_acierto": round(sum(1 for o in trozo if o["ganadora"]) / len(trozo), 3),
                "mediana_pct": _percentil(netos, 0.50),
            }
        )

    positivas = sum(1 for v in ventanas if v["esperanza_pct"] > 0)
    estable = bool(ventanas) and positivas == len(ventanas)
    return {
        "ventanas": ventanas,
        "ventanas_positivas": positivas,
        "estable": estable,
        "nota": (
            f"{positivas} de {len(ventanas)} ventanas con esperanza positiva. "
            + (
                "La ventaja aparece en todas, que es lo mínimo para creérsela."
                if estable
                else "Una ventaja que solo aparece en algunas ventanas puede ser "
                "suerte de un tramo concreto, no una propiedad del sistema."
            )
        )
        if ventanas
        else "Sin ventanas evaluables.",
    }


# --- ¿Mide un backtest guardado las reglas de ahora? -------------------------
#
# Lo guardado no se borra ni se reescribe (no destructivo): se juzga al leerlo.
# `signals._stored_rule_backtest` pasa cada uno por `leer_guardado`, y uno medido
# con otro método llega a la decisión SIN sus cifras (`fiable`, esperanza,
# ventaja, distribución): no puede dar «calibrada», «refutada» ni escenarios por
# descuido de quien lo lea. Lo que se dijo entonces viaja aparte, en `medido`.


def _pct(puntos: float) -> str:
    return fmt_pct(puntos, 2, en_puntos=True, ceros=False)


def vigencia(guardado: dict, guardado_en=None) -> dict:
    """¿Midió este backtest las reglas que la app ejecuta hoy? Y si no, en qué
    se diferenciaba, en palabras.

    -> {"vigente": bool, "diferencias": [str]}

    Criterio (decisión de Victor, 30 nov): vale solo el que declara la
    `version_metodo` de ahora (o una en la que su clase se medía igual), entra con la banda y el umbral del motor y midió
    el stop y el objetivo con sus números de ahora (`marca_del_metodo`). Los
    guardados antes de este cambio no llevan versión: todos puntuaban con el
    z-score global (M10), los que no llevan `banda_tendencia_pct` entraban con
    «precio > media» (revisión 4), y la volatilidad del stop no dejó huella —solo
    la fecha, y solo para decir que uno anterior al cambio usó la vieja—. Antes
    seguían dando «calibrada».
    """
    diferencias: list[str] = []
    version, clase = guardado.get("version_metodo"), guardado.get("clase", "accion")
    if version is None:
        diferencias.append(
            "puntuaba cada empresa contra todo el universo, no dentro de su sector como la lista del día"
        )
        diferencias.extend(_que_cambio_desde(None, clase))
    elif not _se_media_igual(version, clase):
        cambios = _que_cambio_desde(version, clase) if isinstance(version, int) else []
        diferencias.append(
            f"se midió con la versión {version} del método, y la de ahora es la {VERSION_METODO}"
            + (f" ({'; y '.join(cambios)})" if cambios else "")
        )

    banda = guardado.get("banda_tendencia_pct")
    if guardado.get("filtro_tendencia") is False:
        diferencias.append("entraba sin el filtro de la media de 200 sesiones")
    elif banda is None:
        diferencias.append(
            "entraba con «precio por encima de la media de 200 sesiones», sin la banda del motor, "
            f"la media + {_pct(BANDA_TENDENCIA_ENTRAR_PCT)}"
        )
    elif banda != BANDA_TENDENCIA_ENTRAR_PCT:
        diferencias.append(
            f"entraba con la media + {_pct(banda)}, y la banda del motor es + {_pct(BANDA_TENDENCIA_ENTRAR_PCT)}"
        )

    if version is not None:
        ahora = marca_del_metodo(clase=clase)["stop"]
        antes = guardado.get("stop")
        if not isinstance(antes, dict):
            diferencias.append("no anotó con qué números medía el stop y el objetivo")
        elif antes != ahora:
            cambios = [_PARTES_DEL_STOP.get(k, k) for k in ahora if antes.get(k) != ahora[k]]
            diferencias.append("medía el stop con otros números: " + ", ".join(cambios))

    umbral = guardado.get("umbral")
    if umbral is not None and umbral != FAVORABLE_MIN:
        diferencias.append(
            f"compraba desde una puntuación de {fmt_num(umbral, signo=True)}, y la de ahora es "
            f"{fmt_num(FAVORABLE_MIN, signo=True)}"
        )

    if version is None:
        # Solo la fecha dice algo de la volatilidad, y solo hacia atrás.
        if pit.disponible_en(VOLATILIDAD_DEL_MOTOR_DESDE, guardado_en) is False:
            diferencias.append("medía el stop con su propia volatilidad, no con la del motor")
        else:
            diferencias.append(
                "no anotó con qué volatilidad medía el stop, y la del motor entró el "
                f"{fmt_fecha(VOLATILIDAD_DEL_MOTOR_DESDE.date())}"
            )
    return {"vigente": not diferencias, "diferencias": diferencias}


def leer_guardado(guardado: dict, guardado_en=None) -> dict:
    """Un backtest guardado tal como puede usarlo la decisión.

    Vigente: el resultado entero, con `vigente: True` y su fecha. Medido con
    otro método: SIN las cifras que calibran (ni `fiable`, ni esperanza, ni
    ventaja, ni distribución), con `vigente: False`, las `diferencias` y lo que
    dijo entonces en `medido`. Así `decision._confianza` lo lee «sin calibrar» y
    `_escenarios` no saca percentiles de unas reglas que ya no son estas.
    """
    # Con zona: SQLite la pierde al guardar (un instante sin zona es UTC).
    cuando = pit.marca(guardado_en)
    fecha = cuando[0].isoformat() if cuando is not None else None
    v = vigencia(guardado, guardado_en)
    if v["vigente"]:
        return {**guardado, "vigente": True, "guardado_en": fecha}
    return {
        "vigente": False,
        "clase": guardado.get("clase", "accion"),
        "guardado_en": fecha,
        "particion": guardado.get("particion"),
        "diferencias": v["diferencias"],
        # Lo que dijo con aquellas reglas: no prueba nada de las de ahora, pero
        # una refutación es motivo para volver a ejecutarlo antes de fiarse.
        "medido": {
            "confianza": _confianza(guardado),
            "n_operaciones": guardado.get("n_operaciones"),
            "fiable": guardado.get("fiable"),
            "esperanza_pct": guardado.get("esperanza_pct"),
            "ventaja_pct": guardado.get("ventaja_pct"),
        },
    }


def estado_de_las_reglas(reglas: dict | None, clase: str = "accion") -> dict:
    """Qué se puede decir hoy de las reglas, por qué y cómo cambiarlo.

    `reglas` es lo que devuelve `signals._stored_rule_backtest` (ya pasado por
    `leer_guardado`). Una sola redacción para el pie de la lista del día, el
    panel de Señales y la confianza de la ficha; la etiqueta es la de las filas
    (`decision._confianza`), que es la que manda.
    """
    confianza = _confianza(reglas)
    medido = (reglas or {}).get("medido") or {}
    frase: str
    if confianza == "calibrada":
        frase = ("En el backtest de reglas superaron a comprar a ciegas; haber "
                 "funcionado antes no garantiza que funcionen ahora.")
    elif confianza == "refutada":
        frase = ("El backtest de reglas dice que perdían dinero o ganaban menos que "
                 "comprar a ciegas: lo que ves es lo que dictan las reglas, no una "
                 "recomendación.")
    elif reglas and reglas.get("vigente") is False:
        entonces = ""
        if medido.get("confianza") in ("calibrada", "refutada"):
            entonces = (f" Con aquellas reglas salió «{etiqueta(medido['confianza'])}», "
                        "que no dice nada de las de ahora.")
        cuando = f", del {fmt_fecha(reglas['guardado_en'])}," if reglas.get("guardado_en") else ""
        frase = (
            f"Las reglas están sin calibrar. El último backtest guardado{cuando} se midió con "
            "la regla anterior: " + "; ".join(reglas.get("diferencias") or []) + "." + entonces
            + " Vuelve a ejecutar el backtest de reglas (scripts/run_rule_backtest.py)."
        )
    elif reglas and not reglas.get("fiable"):
        frase = ("Las reglas son razonables pero aún no están validadas contra "
                 "histórico: el último backtest tiene muy pocas operaciones para "
                 "concluir nada.")
    elif reglas:
        frase = ("Las reglas son razonables pero aún no están validadas contra "
                 "histórico: el backtest no tiene con qué compararlas (comprar a ciegas).")
    else:
        frase = ("Las reglas son razonables pero aún no están validadas contra "
                 "histórico — ejecuta el backtest en Señales para saber si han funcionado.")
    return {
        "clase": clase,
        "confianza": confianza,
        # None: no hay ningún backtest guardado de esta clase.
        "vigente": None if reglas is None else reglas.get("vigente"),
        "frase": frase,
        "diferencias": (reglas or {}).get("diferencias") or [],
        "guardado_en": (reglas or {}).get("guardado_en"),
        "n_operaciones": (reglas or {}).get("n_operaciones"),
        "medido": medido or None,
        "version_metodo": VERSION_METODO,
        "como_ejecutar": COMO_EJECUTAR.get(clase, COMO_EJECUTAR["accion"]),
    }
