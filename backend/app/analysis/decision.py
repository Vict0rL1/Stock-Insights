"""De puntuación a decisión: qué hacer, a qué precio y cuándo salir.

Este módulo es el que convierte "esta empresa puntúa bien" en "compra aquí,
sal por aquí". Tres principios que lo gobiernan:

1. **Reglas mecánicas y escritas.** Cada decisión sale de condiciones que se
   pueden leer, discutir y probar. No hay criterio discrecional escondido:
   si una regla es mala, se ve y se cambia.

2. **La salida se define antes de entrar.** Toda propuesta de compra viene con
   stop y objetivo calculados desde su propia volatilidad. Un stop igual para
   una utility y para una biotech no protege de nada.

3. **El tamaño lo fija el riesgo, no la corazonada.** Se arriesga un % fijo del
   capital por operación; cuanto más lejos queda el stop, más pequeña es la
   posición. Así una idea equivocada cuesta lo mismo que cualquier otra.

Lo que esto NO es: una predicción. Las reglas son razonables y están probadas
en el backtest cuando hay muestra suficiente, pero que hayan funcionado antes
no garantiza nada. `confidence` dice explícitamente si están validadas.
"""

from __future__ import annotations

import math
from decimal import Decimal

from app import datos
from app.formato import (
    ZONA_MERCADO,
    decimales_frente,
    decimales_precio,
    fmt_fecha,
    fmt_frente,
    fmt_num,
    fmt_pct,
    fmt_precio,
)

# --- Parámetros del sistema. Están aquí, juntos y con nombre, para que se
# puedan discutir y ajustar sin bucear por el código. ---

RIESGO_POR_OPERACION = 0.01  # 1 % del capital en riesgo si salta el stop
STOP_MIN_PCT = 8.0           # por debajo, el ruido normal te saca sin motivo
STOP_MAX_PCT = 25.0          # por encima, la pérdida deja de ser asumible
STOP_VOLATILIDADES = 2.0     # el stop va a 2 desviaciones mensuales

# Los topes del stop dependen de la clase de activo, y no es un detalle. Con el
# rango de las acciones aplicado a cripto, Bitcoin (27 %), Ethereum (37 %) y
# cualquier altcoin (60 %) se pegan TODAS al tope de 25 %: el stop deja de
# dimensionarse por volatilidad y pasa a ser una constante demasiado ceñida que
# el ruido normal perfora una y otra vez. Un stop que salta por ruido no
# protege, solo materializa pérdidas.
#
# La contrapartida se paga donde toca: con un stop del 60 %, arriesgar el mismo
# 1 % obliga a una posición de 1,7 % de la cartera. El riesgo por idea sigue
# siendo el mismo; lo que cambia es cuánto dinero hace falta para asumirlo.
TOPES_STOP: dict[str, tuple[float, float]] = {
    "accion": (STOP_MIN_PCT, STOP_MAX_PCT),
    "cripto": (15.0, 60.0),
    "etf": (6.0, 20.0),  # un índice diversificado se mueve menos que sus partes
}
RATIO_OBJETIVO = 2.0         # se busca ganar el doble de lo que se arriesga
BANDA_ENTRADA_PCT = 2.0      # zona de compra alrededor del último cierre

# Banda muerta alrededor de la media de 200 sesiones. Sin ella, un precio que
# oscila un 1 % en torno a su media cruza la línea varias veces por semana y la
# señal salta de "comprar" a "vigilar" y de "mantener" a "reducir" un día sí y
# otro también. Cada ida y vuelta cuesta ~3,3 % en comisiones y cambio de
# divisa, así que el vaivén no es un detalle estético: se paga.
#
# Es asimétrica a propósito: hace falta superar la media por 2 % para entrar,
# pero solo perderla por 1 % para salir. Cuesta más entrar que salir, que es
# como debe ser cuando la penalización por equivocarse es asimétrica.
BANDA_TENDENCIA_ENTRAR_PCT = 2.0
BANDA_TENDENCIA_SALIR_PCT = 1.0
# También en cripto, que cotiza todos los días: con 30, el stop de Bitcoin pasaba del −32,6 %
# al −39 % y su tamaño del 3,1 % al 2,6 %. Se queda en 21 (decisión de Victor, 25 dic).
SESIONES_MES = 21

ACCIONES = {
    "comprar": "Comprar",
    "vigilar": "Vigilar",
    "mantener": "Mantener",
    "reducir": "Reducir",
    "vender": "Vender",
    "evitar": "Evitar",
    "ninguna": "Sin acción",
    "sin_datos": "Sin datos",
}


# Cierres de la volatilidad del stop (~3 meses de sesiones).
CIERRES_VOL = 63


def vol_diaria_pct(cierres: list[float]) -> float | None:
    """Volatilidad diaria (%) de los últimos ~3 meses: es lo que dimensiona el
    stop. Una sola versión para Hoy, la ficha y la cartera: con 63 cierres
    redondeada en un sitio y 64 sin redondear en el otro, el stop recalculado de
    una posición salía 54,54 en la ficha y 54,60 en la cartera, y un cierre entre
    los dos «reducía» en una y había perforado el stop en la otra (revisión 7)."""
    ventana = [c for c in cierres if c][-CIERRES_VOL:]
    retornos = [ventana[i] / ventana[i - 1] - 1 for i in range(1, len(ventana))]
    if len(retornos) < 20:
        return None
    medio = sum(retornos) / len(retornos)
    varianza = sum((r - medio) ** 2 for r in retornos) / (len(retornos) - 1)
    return round(math.sqrt(varianza) * 100, 3)


def stop_perforado(precio, stop) -> bool | None:
    """La regla `stop_perforado`, sola: el precio EN o por debajo del stop.

    None si falta el precio o el stop: no se sabe, que no es «intacto». Una sola
    versión para el motor, el riesgo abierto y el repaso de toda la cartera que
    hace Hoy: las posiciones fuera del mercado barrido no pasaban por el motor y
    su stop no lo miraba nadie (STOP a 104 con el stop en 110 y Hoy diciendo
    «nada urgente»; revisión 12, visual)."""
    precio, stop = datos.precio(precio), datos.precio(stop)
    if precio is None or stop is None:
        return None
    return precio <= stop


def _stop_pct(vol_diaria_pct: float | None, clase: str = "accion") -> float:
    """Distancia del stop, dimensionada por la volatilidad y la clase de activo."""
    minimo, maximo = TOPES_STOP.get(clase, TOPES_STOP["accion"])
    # Saneado: una volatilidad NaN se colaba hasta aquí y salía por `min(max(...))`
    # intacta —las comparaciones con NaN son todas False, así que `min` y `max`
    # devuelven el NaN— produciendo un stop NaN con toda la pinta de un número.
    vol_diaria_pct = datos.porcentaje(vol_diaria_pct)
    if not vol_diaria_pct:
        # Sin volatilidad medible, el punto medio del rango de su clase: es
        # explícito y no finge una precisión que no hay.
        return round((minimo + maximo) / 2, 1)
    mensual = vol_diaria_pct * math.sqrt(SESIONES_MES)
    return round(min(max(STOP_VOLATILIDADES * mensual, minimo), maximo), 1)


def clase_del_simbolo(symbol: str) -> str:
    """La clase de activo de una posición, para los topes de su stop."""
    return "cripto" if symbol.endswith("-USD") else "accion"


def stop_en_rejilla(stop, coste=None) -> float | None:
    """Un stop tecleado o guardado, en la rejilla de precios y HACIA ARRIBA: el
    lado que protege, el que hace saltar antes el stop (nunca más lejos de lo
    que se escribió). Si al subirlo un stop por debajo del coste llegara al
    coste, se queda como está: un stop bajo el coste no se convierte en uno en
    el coste.

    Al abrir, un stop tecleado fuera de la rejilla (51.000,109) se servía
    51.000,10 y un cierre de 51.000,105 «perforaba» un stop escrito por debajo
    (revisión 6). Y los guardados antes de eso, con más decimales de los que la
    rejilla admite (los lotes abiertos entre el 30 sep y el 20 oct, con
    `round(…, 4)`: 92,3456), se comparaban con un valor y se escribían con otro.
    Se leen con esta misma regla, en la comparación y en pantalla, sin migración
    que reescriba lo guardado (decisión de Victor, 30 nov)."""
    s = datos.precio(stop)
    if s is None:
        return None
    arriba = datos.redondear_precio(s, hacia="arriba")
    coste = datos.precio(coste)
    return s if coste is not None and s < coste <= arriba else arriba


def _es_el_de_su_clase(stop: float, coste, clase: str) -> bool:
    """¿Es `stop` exactamente el punto medio de su clase desde `coste`, con
    alguno de los redondeos con que se ha guardado al abrir? `round(…, 4)` hasta
    el 20 oct (auditoría A1); la rejilla de precios con `round()` desde entonces,
    y la rejilla con el redondeo del formateador desde que lo servido se
    redondea como lo escrito (decisión de Victor, 30 nov). En un empate de medio
    céntimo los dos últimos difieren (0,86005: 0,86 y 0,8601), y sin el de
    `round()` un provisional guardado antes se leería como fijado."""
    coste = datos.precio(coste)
    if coste is None:
        return False
    medio = coste * (1 - _stop_pct(None, clase) / 100)
    return stop in (datos.redondear_precio(medio), round(medio, decimales_precio(medio)), round(medio, 4))


def stop_guardado(stop, coste, clase: str = "accion", provisional: bool | None = None) -> dict:
    """Cómo se lee el stop guardado de un lote: `{"stop", "provisional"}`.

    Una sola lectura para el Portafolio, el repaso, el motor, el riesgo y «Fijar
    stop»: cada uno leía `position.stop` a su manera.

    - En la rejilla, hacia arriba (`stop_en_rejilla`, decisión de Victor, 30 nov).
    - **Provisional** (decisión de Victor, 30 nov): un lote abierto sin histórico
      con que medir su volatilidad recibía el punto medio de su clase y quedaba
      congelado como «fijado al abrir»; con el histórico ya no se podía bajar al
      medido (revisión 9). Ahora ese stop no se congela: se lee como un lote sin
      stop guardado (`stop: None`), que se recalcula desde su coste con la regla
      de siempre (`portfolio.stop_del_lote`; sin histórico, otra vez el punto
      medio de su clase), y se marca `provisional`.

    `provisional`: lo que dice la columna (`positions.stop_provisional`, migración
    0011). None en los lotes guardados antes de ella: se deduce, y es provisional
    si el stop es exactamente el punto medio de su clase desde su coste
    (`_es_el_de_su_clase`). La deducción no basta a partir de ahora —un stop
    medido o fijado a mano que caiga justo ahí (16,5 % en acciones, la distancia
    de una acción de volatilidad media) se leería como provisional—, por eso los
    nuevos lo guardan."""
    s = datos.precio(stop)
    if s is None:
        return {"stop": None, "provisional": False}
    if provisional is None:
        provisional = _es_el_de_su_clase(s, coste, clase)
    if provisional:
        return {"stop": None, "provisional": True}
    return {"stop": stop_en_rejilla(s, coste), "provisional": False}


def _niveles(precio: float, vol_diaria_pct: float | None, clase: str = "accion") -> dict:
    stop_pct = _stop_pct(vol_diaria_pct, clase)
    objetivo_pct = round(stop_pct * RATIO_OBJETIVO, 1)
    # Con `round(x, 2)`, una acción de 0,003 salía con entrada 0,00–0,00, stop
    # 0,00 y objetivo 0,00 (auditoría del 19 oct): niveles a cero y sin orden.
    # `redondear_precio` conserva cuatro cifras significativas bajo 1 y da lo
    # mismo que antes desde 1.
    return {
        "entrada_desde": datos.redondear_precio(precio * (1 - BANDA_ENTRADA_PCT / 100)),
        "entrada_hasta": datos.redondear_precio(precio * (1 + BANDA_ENTRADA_PCT / 100)),
        "stop": datos.redondear_precio(precio * (1 - stop_pct / 100)),
        "stop_pct": stop_pct,
        "objetivo": datos.redondear_precio(precio * (1 + objetivo_pct / 100)),
        "objetivo_pct": objetivo_pct,
        "ratio": RATIO_OBJETIVO,
        # Peso BRUTO: lo que este stop permitiría arriesgando el 1 % del
        # capital, mirando esta empresa y nada más. NO es el peso final.
        #
        # El tamaño real depende de toda la cartera —qué más tienes, cuánto se
        # parecen entre sí tus posiciones, qué volatilidad soporta el conjunto—
        # y eso no se puede saber desde aquí. Lo decide `analysis/sizing.py`.
        # Cuando este número se usaba directamente, aceptar ocho ideas al 12,5 %
        # daba el 100 % de la cartera en ocho apuestas sin que nada lo impidiera.
        "peso_bruto_pct": round(RIESGO_POR_OPERACION * 100 / (stop_pct / 100), 1),
    }


def decide(
    signal: dict,
    price: dict | None,
    position: dict | None = None,
    favorable_min: float = 0.35,
    desfavorable_max: float = -0.35,
    reglas: dict | None = None,
    clase: str = "accion",
    resultados_en: str | None = None,
    sin_calendario: str | None = None,
) -> dict:
    """Decide qué hacer con una empresa, con sus niveles y sus motivos.

    `position`: {"cost_basis": float, "quantity": float} si ya se tiene, o None.
    `sin_calendario`: por qué no se sabe si presenta resultados (`calendario.falta`), o
    None si se consultó. Con él, `resultados_en` None no quiere decir que no presente, y
    si la fuente ha FALLADO (`CALENDARIO_CAIDO`) la compra se aplaza.
    """
    # Saneado ANTES de cualquier comparación. La guarda anterior era
    # `not price.get("last")`, que no para ni un NaN (es *truthy*) ni un precio
    # negativo. Lo que entraba corrupto salía por el otro lado convertido en
    # «comprar», con un stop NaN y —esto era lo grave— un `peso_bruto_pct`
    # numérico que el dimensionador aceptaba como bueno: una cotización rota
    # producía una orden de compra dimensionada. Toda comparación con NaN
    # devuelve False, así que los `elif` encadenados caen en la rama final sin
    # que nada lo señale.
    # `reglas` (el parámetro) es el resumen del backtest de reglas, que decide
    # la validación; aquí dentro `reglas` pasa a ser la TRAZA de esta decisión.
    reglas_ext = reglas
    ultimo = datos.precio((price or {}).get("last"))
    score = datos.numero(signal.get("score"))
    faltan = datos.faltantes({"precio": ultimo, "puntuación": score})
    if faltan:
        return {
            "action": "sin_datos",
            "label": ACCIONES["sin_datos"],
            "reasons": [datos.indeterminado(faltan, "sobre esta empresa")["motivo"]],
            "faltan": faltan,
            "levels": None,
            "triggers": [],
            "confidence": "ninguna",
            "owned": position is not None,
            # Kenvue, comprada en octubre: decía que le faltaba la puntuación, como si fuera
            # a llegar.
            **({"ya_no_cotiza_desde": price.get("as_of")} if (price or {}).get("ya_no_cotiza") is True else {}),
            "reglas": [
                {**_regla("datos_minimos", "Precio y puntuación válidos", NO_CUMPLE,
                          efecto="sin_datos", faltan=faltan), "papel": "decide"}
            ],
            "cambiaria": [
                {
                    "hacia": "cualquier acción",
                    "requiere": "todas",
                    "condiciones": [
                        {"regla": "datos_minimos", "condicion": f"que haya {_VALIDO.get(f, f + ' válido')}",
                         "actual": None, "umbral": None}
                        for f in faltan
                    ],
                }
            ],
        }

    sma200 = datos.numero(price.get("sma200"))
    # Un precio VIEJO (todas las fuentes fallaron y se sirve la última copia)
    # no es inválido: la tendencia y la puntuación no cambian en veinte
    # minutos. Pero no basta para COMPRAR —la zona de entrada se mediría contra
    # un precio que quizá ya no existe— y cualquier decisión tomada con él lo
    # dice en sus razones.
    precio_viejo = price.get("estado") == "viejo"
    minutos_viejo = round((datos.numero(price.get("antiguedad_segundos")) or 0) / 60)
    # O no falló nadie y es el último cruce de algo que ya no cotiza (`cache.con_estado`):
    # entonces no va a volver a haber un precio actual, y nada de lo que se diga puede
    # esperar a que lo haya.
    ya_no_cotiza = precio_viejo and price.get("ya_no_cotiza") is True
    desde = {"desde": price.get("as_of")} if ya_no_cotiza else {}
    ultimo_dia = fmt_fecha(price.get("as_of"), zona=ZONA_MERCADO) if ya_no_cotiza else None
    # `above_sma200` es un booleano crudo que cambia con cualquier roce de la
    # línea. Aquí se aplica la banda muerta: hay tres estados, no dos.
    # Tres estados: True (claramente encima), False (claramente debajo) y None
    # (dentro de la banda). None se propaga a propósito — volver al booleano
    # crudo aquí anularía la banda entera. Aguas abajo, None no basta para
    # entrar (se va a "vigilar") ni basta para salir (se queda en "mantener"),
    # que es exactamente la asimetría que corta el vaivén.
    corrupta = price.get("sma200") is not None and sma200 is None
    sobre_media = _tendencia(ultimo, sma200, price.get("above_sma200"), corrupta=corrupta)
    # Distinguir «dentro de la banda» (se sabe: ni encima ni debajo) de «no se
    # sabe» (sin media utilizable). Para la decisión dan lo mismo; para la
    # traza no: una regla desconocida no es una regla que no se cumple.
    tendencia_desconocida = sobre_media is None and (
        sma200 is None and (price.get("above_sma200") is None or corrupta)
    )
    niveles = _niveles(ultimo, price.get("daily_vol_pct"), clase)
    razones: list[str] = []
    disparadores: list[str] = []
    tendencia = {"sma200": sma200, "precio": ultimo, "desconocida": tendencia_desconocida}

    # --- Ya se tiene la empresa: la pregunta es si sostenerla o soltarla ---
    if position:
        # Un coste corrupto daba un stop de posición NaN, y con él un
        # disparador «vender si cierra por debajo de nan». Sin coste utilizable
        # se sigue pudiendo decidir —la puntuación y la tendencia no dependen de
        # él— pero los niveles anclados a tu compra quedan en None, que es la
        # respuesta honesta: no se sabe a qué precio entraste.
        coste = datos.precio(position.get("cost_basis"))
        pnl_pct = round((ultimo / coste - 1) * 100, 2) if coste else None
        # El stop que manda es el FIJADO AL ABRIR. Recalcularlo cada día con la
        # volatilidad actual lo alejaba justo en las caídas —la caída dispara
        # la volatilidad, la volatilidad ensancha el stop— y un precio que ya
        # lo había perforado seguía «por encima». Solo si la posición es
        # anterior a este cambio (no guarda stop) se recalcula, y se dice.
        #
        # Un stop fijado POR ENCIMA del coste también manda: es el que se sube
        # desde la cartera para asegurar beneficio («Fijar stop» deja subirlo,
        # nunca bajarlo), o el del lote más caro cuando hay varios. Antes se
        # ignoraba («no protege») y se recalculaba uno bajo el coste: el precio
        # perforaba el stop que el usuario veía en la cartera y aquí salía
        # «mantener». Abrir con un stop sobre el coste sí se rechaza, en la
        # entrada: el día de la compra no protege de nada.
        #
        # El stop guardado se compara tal cual llega, ya leído en la rejilla
        # (`stop_guardado`, en `contexto_cartera.posiciones_para_decidir`); el
        # recalculado, en la rejilla de `redondear_precio`, como en la cartera
        # (revisión 6). Nunca a dos decimales fijos: así el stop de 0,004 de una
        # acción de céntimos era 0,0, la regla preguntaba «0,003 ≤ 0» y la venta
        # no salía nunca (auditoría del 19 oct). Lo que se sirve va hacia abajo,
        # al final.
        #
        # Un stop provisional (abierta sin histórico: el punto medio de su clase)
        # llega sin fijar y se recalcula aquí como el de una posición sin stop
        # guardado; la traza y las razones lo dicen (decisión de Victor, 30 nov).
        stop_fijado = datos.precio(position.get("stop"))
        provisional = bool(position.get("stop_provisional"))
        # No se pudo comprobar si se ha desdoblado desde que se anotó: perforado sigue
        # mandando, y «no perforado» no se puede afirmar.
        sin_escala = bool(position.get("desdoblamientos_sin_comprobar"))
        if stop_fijado is not None:
            stop_posicion = stop_fijado
        else:
            # En la rejilla de precios, como lo calcula la cartera (portfolio.py) y lo
            # guardaría «Fijar stop»: sin ella, 60 × 0,835 era 50,099999999999994,
            # se escribía 50,09 hacia abajo y la cartera decía 50,10 (revisión 6).
            stop_posicion = datos.redondear_precio(coste * (1 - niveles["stop_pct"] / 100)) if coste else None

        # Las reglas, en su orden de prioridad. La acción SALE de esta lista:
        # la primera que se cumple decide. Antes la traza no existía y el «por
        # qué» había que deducirlo leyendo frases.
        reglas = _reglas_con_posicion(
            score, ultimo, stop_posicion, sobre_media, tendencia, desfavorable_max, provisional=provisional,
            otra_escala=sin_escala,
        )
        decisiva = next((r for r in reglas if r["resultado"] == CUMPLE), None)
        accion = decisiva["efecto"] if decisiva else "mantener"
        for r in reglas:
            r["papel"] = "decide" if r is decisiva else "evaluada"

        if decisiva and decisiva["id"] == "puntuacion_desfavorable":
            razones.append(
                f"La puntuación cayó a {_puntuacion(score, desfavorable_max)}: la razón por la que se "
                "compró ya no se sostiene frente a sus comparables."
            )
        elif decisiva and decisiva["id"] == "stop_perforado":
            if coste and stop_posicion >= coste:
                respecto_coste = "por encima de tu coste: protegía beneficio"
            elif coste:
                # Sin escribirse como cero: con el coste medio en 100,03 y el stop
                # en 100 decía «un 0,0 % bajo tu coste» (revisión 10).
                respecto_coste = f"un {fmt_frente(1 - stop_posicion / coste, 0, pct=True)} bajo tu coste"
            else:
                respecto_coste = "sin coste utilizable con el que compararlo"
            razones.append(
                f"El precio ({fmt_precio(ultimo)}) perforó el stop de la posición "
                f"({fmt_precio(datos.redondear_precio(stop_posicion, hacia='abajo'))}), {respecto_coste}."
            )
        elif decisiva and decisiva["id"] == "tendencia_perdida":
            razones.append(
                f"Cotiza por debajo de su media de 200 sesiones ({fmt_precio(sma200)}): la "
                "tendencia se giró en contra aunque los fundamentales aguanten."
            )
        else:
            razones.append(
                f"Puntuación {_puntuacion(score, desfavorable_max)} y {_frase_tendencia(sobre_media, tendencia)}: "
                "no hay motivo para tocar la posición."
            )

        if sin_escala:
            razones.append(
                "No se pudo comprobar si se ha desdoblado desde que la anotaste: tu coste y tu stop podrían ir en "
                "otra escala que el precio. Mira en tu broker cuántas acciones tienes.")
        if pnl_pct is not None:
            razones.append(f"Llevas un {fmt_pct(pnl_pct, 2, signo=True, en_puntos=True)} sobre tu precio de compra.")
        if precio_viejo:
            # Sobre lo que ya tienes se decide igual: callar un stop perforado
            # por no tener un precio fresco sería el error caro.
            razones.append(
                f"No ha vuelto a cotizar desde el {ultimo_dia}: mira en tu broker qué ha sido de tus acciones."
                if ya_no_cotiza else
                f"Precio viejo (de hace {minutos_viejo} min: las fuentes fallaron). "
                "Compruébalo en tu broker antes de actuar."
            )
            reglas.append({**_regla("precio_viejo", "Precio rescatado de caché" if not ya_no_cotiza else YA_NO_COTIZA, CUMPLE,
                                    minutos=minutos_viejo, **desde), "papel": "informa"})
        lotes = position.get("lotes") or 1
        # El stop de un lote sin stop guardado, recalculado desde su coste, es el
        # más protector (`contexto_cartera.agregar_lotes`): no es uno fijado.
        recalculado = bool(position.get("stop_recalculado"))
        if lotes > 1:
            sin_stop = position.get("lotes_sin_stop") or 0
            razones.append(
                f"La posición son {lotes} lotes: coste medio ponderado y, de stop, "
                + ("el más protector de sus lotes, el de uno sin stop "
                   + ("fijado (provisional: al abrirlo no había histórico)" if provisional else "guardado")
                   + ", recalculado desde su coste"
                   if recalculado else
                   "el más protector de los fijados"
                   + (f"; {sin_stop} sin stop guardado" if sin_stop and stop_fijado is not None else ""))
                + ". Revisa en tu broker qué lote cruza el stop."
            )
        if stop_fijado is None and stop_posicion is not None and provisional:
            razones.append(
                f"El stop de esta posición es provisional: al abrirla no había histórico con que medir su "
                f"volatilidad, y sigue sin haberlo. Es el punto medio de su clase "
                f"({fmt_pct(niveles['stop_pct'], 1, en_puntos=True)} bajo tu coste), no uno medido; se "
                "recalculará desde tu coste en cuanto haya histórico. No está fijado."
                if not datos.porcentaje(price.get("daily_vol_pct")) else
                "El stop de esta posición era provisional (al abrirla no había histórico con que medir su "
                "volatilidad) y ahora se recalcula desde tu coste con la volatilidad de hoy. No está fijado: "
                "en una caída se aleja. Fíjalo desde la cartera («Fijar stop»)."
            )
        elif stop_fijado is None and stop_posicion is not None:
            razones.append(
                "El stop de esta posición se recalcula con la volatilidad de hoy "
                "porque se abrió antes de que el stop se fijara al comprar. En una "
                "caída eso lo aleja. Fíjalo desde la cartera («Fijar stop»)."
            )

        # Sobre algo que ya tienes, una "zona de compra" y un objetivo medidos
        # desde el precio de hoy no significan nada: los niveles que importan
        # se anclan a TU coste. Y el porcentaje del stop se expresa desde el
        # precio actual, que es la distancia que de verdad te queda.
        niveles_posicion = None
        if stop_posicion is not None:
            # Sin coste utilizable (coste 0 es legal: acciones recibidas en un
            # spin-off) no hay objetivo anclado a él. Antes esto multiplicaba
            # None, la decisión reventaba y la lista la daba por «sin datos»:
            # un stop perforado dejaba de avisarse.
            objetivo = coste * (1 + niveles["objetivo_pct"] / 100) if coste else None
            niveles_posicion = {
                "entrada_desde": None,
                "entrada_hasta": None,
                # Hacia abajo, como el umbral de reducir: la regla vende en o por
                # debajo del stop exacto, y al más cercano un stop de 92,006 se
                # servía 92,01 y un cierre de 92,01 no vendía (revisión 5).
                "stop": datos.redondear_precio(stop_posicion, hacia="abajo"),
                # A un decimal salvo que el redondeo lo deje en cero: con el stop en
                # 100 y el precio en 100,04 (o en 99,96, ya perforado) la tarjeta
                # decía «0,0 %» (revisión 9).
                "stop_pct": _pct_no_cero((stop_posicion / ultimo - 1) * 100, 1),
                "objetivo": datos.redondear_precio(objetivo),
                "objetivo_pct": _pct_no_cero((objetivo / ultimo - 1) * 100, 1) if objetivo else None,
                "ratio": niveles["ratio"],
                "peso_bruto_pct": None,
                "stop_fijado_al_abrir": stop_fijado is not None and not recalculado,
                # Solo si lo es: sin la clave, los niveles son los de antes (golden).
                **({"stop_provisional": True} if provisional else {}),
            }
        disparadores = [
            # «En o por debajo», como la regla (≤): con «por debajo de 95,00» un
            # cierre de 95,00 vendía sin que el texto lo dijera (revisión 5). Y el
            # stop hacia abajo, el mismo que `levels.stop`: al más cercano, el de
            # 92,006 se escribía 92,01 y un cierre de 92,01 no vendía. (Escribir
            # el servido ya no hace falta por el redondeo: lo servido se redondea
            # como lo escrito; decisión de Victor, 30 nov.)
            f"Vender si cierra en o por debajo de {fmt_precio(datos.redondear_precio(stop_posicion, hacia='abajo'))}"
            if stop_posicion is not None else
            "Vender si el precio perfora tu stop",
            f"Vender si la puntuación baja de {fmt_num(desfavorable_max, signo=True)}",
            # El umbral de la regla, con su banda: «Revisar si pierde la media»
            # avisaba de algo que con el precio dentro de la banda ya había pasado
            # y con otro umbral y otro verbo que los que deciden (revisión 4).
            # Por el umbral, no por la bandera: sin media pero con el booleano del
            # proveedor, la tendencia no es «desconocida» y salía «… de — (media
            # 200 − 1 %)» (revisión 5).
            f"Reducir si cierra en o por debajo de "
            f"{fmt_precio(datos.redondear_precio(_umbral_salir(sma200), hacia='abajo'))} ({_media_salir()})"
            if _umbral_salir(sma200) else
            "Revisar la tendencia cuando haya una media de 200 sesiones con que medirla",
        ]
        return {
            "action": accion,
            "label": ACCIONES[accion],
            "reasons": razones,
            "levels": niveles_posicion,
            # Ningún nivel puede saltar ya en algo que no se negocia.
            "triggers": [] if ya_no_cotiza else disparadores,
            "confidence": _confianza(reglas_ext),
            "escenarios": _escenarios(reglas_ext),
            "owned": True,
            "pnl_pct": pnl_pct,
            **({"ya_no_cotiza_desde": price.get("as_of")} if ya_no_cotiza else {}),
            "reglas": reglas,
            "cambiaria": [] if ya_no_cotiza else _cambiaria_con_posicion(
                accion, score, ultimo, stop_posicion, tendencia, desfavorable_max
            ),
        }

    # --- No se tiene: la pregunta es si entrar, esperar o descartar ---
    reglas = _reglas_sin_posicion(score, sobre_media, tendencia, favorable_min, desfavorable_max)
    por_id = {r["id"]: r for r in reglas}
    if por_id["puntuacion_desfavorable"]["resultado"] == CUMPLE:
        accion = "evitar"
        por_id["puntuacion_desfavorable"]["papel"] = "decide"
        razones.append(
            f"Puntuación {_puntuacion(score, desfavorable_max)}: queda por detrás de sus comparables de "
            "sector en valor, calidad y momentum."
        )
    elif por_id["puntuacion_favorable"]["resultado"] == CUMPLE and por_id["tendencia_a_favor"]["resultado"] == CUMPLE:
        accion = "comprar"
        por_id["puntuacion_favorable"]["papel"] = "decide"
        por_id["tendencia_a_favor"]["papel"] = "decide"
        razones.append(
            f"Puntuación {_puntuacion(score, favorable_min)} — mejor que sus comparables de sector."
        )
        razones.append(
            f"Cotiza sobre su media de 200 sesiones ({fmt_precio(sma200)}): la tendencia "
            "acompaña, no estás comprando algo que sigue cayendo."
        )
        # Sin «Tomar beneficios en X»: el objetivo (`levels.objetivo`) se queda
        # para el backtest de reglas, que sale por él, pero en pantalla se leía
        # como un precio objetivo, que la app no da (decisión de Victor, 30 nov).
        disparadores = [
            f"Comprar entre {fmt_precio(niveles['entrada_desde'])} y {fmt_precio(niveles['entrada_hasta'])}",
            f"Salir si cierra en o por debajo de {fmt_precio(niveles['stop'])} "
            f"({fmt_pct(-niveles['stop_pct'], en_puntos=True)})",
        ]
    elif por_id["puntuacion_favorable"]["resultado"] == CUMPLE:
        accion = "vigilar"
        # «Decide» solo la regla cuyo efecto ES la acción. Aquí la puntuación
        # empuja a comprar y la tendencia lo impide: vigilar es ese empate.
        por_id["puntuacion_favorable"]["papel"] = "a_favor"
        por_id["tendencia_a_favor"]["papel"] = "bloquea"
        # El texto dice lo que dice la regla: la media MÁS la banda, y en cuál
        # de los tres estados está. Decía «cotiza bajo su media» con el precio
        # dentro de la banda, encima de ella, y pedía «cierre por encima de
        # 100» cuando la regla exige 102 (revisión 3).
        razones.append(f"Puntuación {_puntuacion(score, favorable_min)}, pero {_frase_tendencia(sobre_media, tendencia)}.")
        razones.append(
            "Comprar aquí es apostar a que el suelo ya pasó. La regla espera a "
            f"que el precio supere la {_media_entrar()} antes de entrar."
            if not tendencia["desconocida"] else
            "Sin tendencia medible, la regla no compra: espera a tener una media de 200 sesiones."
        )
        entrar = _umbral_entrar(sma200)
        disparadores = [
            # Hacia arriba: al más cercano, un cierre en la cifra escrita podía
            # no cumplir la regla (revisión 4).
            f"Comprar cuando cierre en o por encima de {fmt_precio(datos.redondear_precio(entrar, hacia='arriba'))} "
            f"({_media_entrar()})"
            if entrar else
            "Comprar cuando haya una media de 200 sesiones con que medir la tendencia",
        ]
    else:
        # Ni destaca ni preocupa. Meterla en "vigilar" diluiría la lista de
        # espera hasta volverla inútil: vigilar es para empresas buenas
        # esperando que la tendencia gire, no para el montón.
        accion = "ninguna"
        por_id["puntuacion_favorable"]["papel"] = "bloquea"
        razones.append(
            f"Puntuación {_puntuacion(score, favorable_min, desfavorable_max)}: ni destaca ni preocupa frente a sus "
            "comparables. No hay motivo para actuar."
        )
        disparadores = [f"Revisar si supera {fmt_num(favorable_min, signo=True)}"]

    # Entrar dos días antes de una presentación de resultados convierte una
    # apuesta de factores en cara o cruz: el precio se moverá por una noticia
    # que el modelo no conoce y que no está en ningún múltiplo. La idea no se
    # descarta, se aplaza — que es justo lo que hace "vigilar".
    #
    # Sin calendario, la regla queda DESCONOCIDA. Con Finnhub caído, o sin clave
    # (es la única fuente), la traza decía «no cumple» y salía «Comprar» una
    # empresa que presentaba al día siguiente, sin una palabra (24 dic). Si la
    # fuente ha fallado, la compra se aplaza: dura horas y esperar no cuesta casi
    # nada. Sin clave solo se avisa: esperar no la trae, y la app no recomendaría
    # comprar nunca (decisión de Victor, 24 dic). En cripto no hay resultados que
    # presentar: ahí «no cumple» es cierto.
    desconocidos = sin_calendario is not None and not resultados_en and clase != "cripto"
    calendario_caido = desconocidos and sin_calendario == CALENDARIO_CAIDO
    # Con un precio viejo, o de algo que ya no cotiza, decide eso: aplazarla antes por el
    # calendario callaba que la zona de compra sale de un precio que quizá ya no existe.
    aplazada = calendario_caido and accion == "comprar" and not precio_viejo
    r_resultados = _regla(
        "resultados_proximos", "Presenta resultados en los próximos 7 días",
        DESCONOCIDO if desconocidos else CUMPLE if resultados_en else NO_CUMPLE,
        efecto="vigilar", fecha=resultados_en,
    )
    if resultados_en and accion == "comprar":
        accion = "vigilar"
        r_resultados["papel"] = "modifica"
        razones.insert(
            0,
            f"Presenta resultados el {fmt_fecha(resultados_en)}. La idea es buena, pero "
            "entrar justo antes es apostar a una noticia que el modelo no puede "
            "ver; el movimiento del día lo decide la sorpresa, no los factores.",
        )
        disparadores = [
            f"Comprar cuando hayan publicado ({fmt_fecha(resultados_en)}) y la puntuación aguante",
            *disparadores[1:],
        ]
    elif resultados_en:
        r_resultados["papel"] = "informa"
        razones.append(f"Presenta resultados el {fmt_fecha(resultados_en)}: espera volatilidad.")
    elif aplazada:
        accion = "vigilar"
        r_resultados["papel"] = "modifica"
        razones.insert(
            0,
            "No se ha podido consultar el calendario de resultados: no se sabe si los presenta en los "
            "próximos 7 días. La idea es buena, pero entrar justo antes es apostar a una noticia que el "
            "modelo no puede ver, así que se aplaza hasta poder mirarlo.",
        )
        disparadores = [
            "Comprar cuando se pueda consultar el calendario de resultados, si no los presenta en los "
            "próximos 7 días y la puntuación aguanta",
            *disparadores[1:],
        ]
    elif desconocidos and accion == "comprar" and not ya_no_cotiza:
        r_resultados["papel"] = "informa"
        razones.append(
            "No se sabe si presenta resultados en los próximos 7 días (no se pudo consultar el "
            "calendario): compruébalo antes de entrar."
        )
    reglas.append(r_resultados)

    r_viejo = _regla(
        "precio_viejo", "Precio rescatado de caché (todas las fuentes fallaron)" if not ya_no_cotiza else YA_NO_COTIZA,
        CUMPLE if precio_viejo else NO_CUMPLE, efecto="vigilar", minutos=minutos_viejo if precio_viejo else None,
        **desde,
    )
    if precio_viejo and accion == "comprar":
        accion = "vigilar"
        r_viejo["papel"] = "modifica"
        if not ya_no_cotiza:
            razones.insert(
                0,
                f"El precio es viejo (de hace {minutos_viejo} min: todas las fuentes "
                "fallaron). La idea puede ser buena, pero no se fija una zona de "
                "compra contra un precio que quizá ya no existe.",
            )
            disparadores = ["Reevaluar cuando vuelva a haber precio actual", *disparadores[1:]]
    if ya_no_cotiza:
        # Diga lo que diga la puntuación: de Kenvue (KVUE), comprada en octubre, la app
        # prometía «sugerirá comprar cuando vuelva a haber un precio actual».
        razones.insert(0, f"No ha vuelto a cotizar desde el {ultimo_dia}: hoy no se puede comprar.")
        disparadores, niveles = [], None
    reglas.append(r_viejo)
    for r in reglas:
        r.setdefault("papel", "evaluada")

    if price.get("drawdown_pct") is not None and price["drawdown_pct"] < -25:
        razones.append(
            f"Está un {fmt_pct(abs(price['drawdown_pct']), 0, en_puntos=True)} por debajo de su "
            "máximo del año: comprueba qué pasó antes de entrar."
        )

    return {
        "action": accion,
        "label": ACCIONES[accion],
        "reasons": razones,
        "levels": niveles if accion in {"comprar", "vigilar"} else None,
        "triggers": disparadores,
        "confidence": _confianza(reglas_ext),
        "escenarios": _escenarios(reglas_ext),
        "owned": False,
        # También aquí, y solo si pasa: la lista aligera la traza de las filas que no
        # son ideas (`signals._aligerar_trazas`) y su «Comprar» se quedaba sin el aviso.
        **({"sin_calendario": True} if desconocidos else {}),
        **({"aplazada_por_calendario": True} if aplazada else {}),
        **({"ya_no_cotiza_desde": price.get("as_of")} if ya_no_cotiza else {}),
        "reglas": reglas,
        # De lo que ya no se negocia no se ofrece una compra futura.
        "cambiaria": [] if ya_no_cotiza else _cambiaria_sin_posicion(
            accion, score, tendencia, favorable_min, desfavorable_max,
            resultados_en, precio_viejo, calendario_caido,
        ),
    }


# --- Traza de reglas y «qué la cambiaría» ------------------------------------
#
# La atribución sale de AQUÍ, del mismo motor que decide, no de un sistema
# aparte. Este motor no suma puntos: es una lista de reglas con prioridad —la
# primera que se cumple decide— y así se enseña. Inventar «+2 por valoración,
# +1 por riesgo» sería un segundo motor con aspecto de explicación del primero.

CUMPLE = "cumple"
NO_CUMPLE = "no_cumple"
DESCONOCIDO = "desconocido"

# Por qué no se sabe si presenta resultados, cuando es que la fuente ha fallado: el
# único motivo que aplaza la compra. Los demás, en `app/calendario.py`.
CALENDARIO_CAIDO = "caido"


# La regla `precio_viejo` cuando el precio es viejo porque ya no cotiza.
YA_NO_COTIZA = "Último precio de algo que ya no cotiza"


# Las reglas cuyo valor y umbral son precios: se escriben con `fmt_precio`, no con
# los dos decimales de la puntuación (el frontend tiene su copia en DecisionExplicada).
REGLAS_DE_PRECIO = frozenset({"stop_perforado", "tendencia_perdida", "tendencia_a_favor"})


def _regla(id_: str, texto: str, resultado: str, efecto: str | None = None, **datos_) -> dict:
    return {"id": id_, "regla": texto, "resultado": resultado, "efecto": efecto, "datos": datos_}


# Sin redondear: se compara y se mide la distancia con el umbral exacto, y solo
# el que se sirve va redondeado. Redondeado aquí, con la media en 1,0054 el
# umbral era 1,03 en vez de 1,0255: la traza daba la tendencia por cumplida con
# 1,0256 y «Qué la cambiaría» pedía además «precio ≥ 1,03» (revisión de A1).
#
# Y exacto: en decimal, desde la representación más corta de la media y del
# cierre (`_exacto`), sin multiplicar en coma flotante. 14 × 1,02 es
# 14,280000000000001 y un cierre de 14,28, justo en la media + 2 %, no compraba;
# 12 × 0,99 es 11,879999999999999 y un cierre de 11,88 no reducía (revisión 5).
# Podar ese ruido a nueve decimales lo arreglaba por encima del céntimo y movía
# el umbral por debajo: con la media en 0,0000123452 el umbral exacto es
# 0,000012592104, la poda daba 0,000012592 y un cierre de 0,000012592, por
# debajo de la media + 2 %, compraba (decisión de Victor, 30 nov). La regla, lo
# que se escribe y el backtest usan el mismo.
def _exacto(valor) -> Decimal | None:
    """El número tal como se escribe (su representación decimal más corta), o
    None si no es finito: un NaN no está ni encima ni debajo de nada."""
    if isinstance(valor, Decimal):
        return valor if valor.is_finite() else None
    f = datos.numero(valor)
    return Decimal(repr(f)) if f is not None else None


def _umbral_entrar(sma200: float | None) -> Decimal | None:
    media = _exacto(sma200)
    return media * (1 + _exacto(BANDA_TENDENCIA_ENTRAR_PCT) / 100) if media is not None else None


def _umbral_salir(sma200: float | None) -> Decimal | None:
    media = _exacto(sma200)
    return media * (1 - _exacto(BANDA_TENDENCIA_SALIR_PCT) / 100) if media is not None else None


# Los rótulos salen de las constantes: antes «media 200 + 2 %» estaba escrito a
# mano en cuatro sitios y, si la banda cambiaba, el texto seguía diciendo 2 %.
# «que haya puntuación válido» no concordaba: cada dato con su artículo y su género.
_VALIDO = {"precio": "un precio válido", "puntuación": "una puntuación válida"}


def _frase_tendencia(sobre_media: bool | None, tendencia: dict) -> str:
    """Dónde está el precio frente a la media de 200 sesiones, en los tres estados
    de `_tendencia` más el desconocido. «Precio sobre su media» se decía también
    dentro de la banda y sin media: un dato desconocido convertido en aprobado
    (revisión 3)."""
    sma200 = tendencia.get("sma200")
    if tendencia.get("desconocida"):
        return "la tendencia es desconocida (no hay una media de 200 sesiones utilizable)"
    if sobre_media is True:
        return "el precio está claramente sobre su media de 200 sesiones" + (
            f" ({fmt_precio(sma200)})" if sma200 else "")
    if sobre_media is False:
        return "cotiza bajo su media de 200 sesiones" + (
            f" ({fmt_precio(sma200)}): buena empresa en tendencia bajista" if sma200 else "")
    return (f"cotiza cerca de su media de 200 sesiones ({fmt_precio(sma200)}), dentro de la banda en la que "
            "la tendencia no está clara")


def _banda(pct: float) -> str:
    return fmt_pct(pct, 2, en_puntos=True, ceros=False)


def _media_entrar() -> str:
    return f"media 200 + {_banda(BANDA_TENDENCIA_ENTRAR_PCT)}"


def _media_salir() -> str:
    return f"media 200 − {_banda(BANDA_TENDENCIA_SALIR_PCT)}"


def _reglas_con_posicion(score, ultimo, stop, sobre_media, tendencia, desfavorable_max, *,
                         provisional: bool = False, otra_escala: bool = False) -> list[dict]:
    perforado = stop_perforado(ultimo, stop)
    if otra_escala and not perforado:
        perforado = None
    return [
        _regla(
            "puntuacion_desfavorable", f"Puntuación ≤ {fmt_num(desfavorable_max, signo=True)}",
            CUMPLE if score <= desfavorable_max else NO_CUMPLE, efecto="vender",
            valor=score, umbral=desfavorable_max,
        ),
        _regla(
            # El provisional se dice en la propia regla: la traza ES la explicación.
            "stop_perforado",
            "Precio en o bajo el stop provisional de la posición (sin fijar: al abrirla no había histórico)"
            if provisional else "Precio en o bajo el stop de la posición",
            {None: DESCONOCIDO, True: CUMPLE, False: NO_CUMPLE}[perforado],
            efecto="vender", valor=ultimo, umbral=datos.redondear_precio(stop, hacia="abajo"),
            **({"provisional": True} if provisional else {}),
            **({"desdoblamientos_sin_comprobar": True} if otra_escala else {}),
        ),
        _regla(
            "tendencia_perdida",
            f"Precio ≤ media de 200 sesiones − {_banda(BANDA_TENDENCIA_SALIR_PCT)}",
            DESCONOCIDO if tendencia["desconocida"] else CUMPLE if sobre_media is False else NO_CUMPLE,
            efecto="reducir", valor=ultimo,
            umbral=datos.redondear_precio(_umbral_salir(tendencia["sma200"]), hacia="abajo"),
        ),
    ]


def _reglas_sin_posicion(score, sobre_media, tendencia, favorable_min, desfavorable_max) -> list[dict]:
    return [
        _regla(
            "puntuacion_desfavorable", f"Puntuación ≤ {fmt_num(desfavorable_max, signo=True)}",
            CUMPLE if score <= desfavorable_max else NO_CUMPLE, efecto="evitar",
            valor=score, umbral=desfavorable_max,
        ),
        _regla(
            "puntuacion_favorable", f"Puntuación ≥ {fmt_num(favorable_min, signo=True)}",
            CUMPLE if score >= favorable_min else NO_CUMPLE, efecto="comprar",
            valor=score, umbral=favorable_min,
        ),
        _regla(
            "tendencia_a_favor",
            f"Precio ≥ media de 200 sesiones + {_banda(BANDA_TENDENCIA_ENTRAR_PCT)}",
            DESCONOCIDO if tendencia["desconocida"] else CUMPLE if sobre_media else NO_CUMPLE,
            efecto="comprar", valor=tendencia["precio"],
            umbral=datos.redondear_precio(_umbral_entrar(tendencia["sma200"]), hacia="arriba"),
        ),
    ]


def _pct_no_cero(valor: float, decimales: int) -> float:
    """Redondeado, salvo que el redondeo lo deje en cero sin serlo."""
    redondeado = round(valor, decimales)
    return redondeado if redondeado != 0 or valor == 0 else valor


def _puntuacion(score: float, *umbrales: float) -> str:
    """La puntuación de su lado de los umbrales: con dos decimales, 0,3496 frente
    a «≥ +0,35» se escribía «+0,35» y la traza decía «0,35 frente a 0,35 ✗»
    (revisión 7). Lejos de ellos, con los dos de siempre."""
    return fmt_num(score, decimales_frente(score, umbrales), signo=True)


def _c_score(op: str, umbral: float, score: float, id_: str) -> dict:
    """La cifra entera: el formateador la escribe frente a todos los umbrales."""
    # Sin redondear: a tres decimales salía «ahora 0,35; falta 0,00 puntos» con
    # una condición pendiente (revisión 7), -0,35 junto a -0,3496 (revisión 8),
    # y 0,1247 se servía 0,125 y se pintaba «ahora 0,13» con la traza diciendo
    # 0,12; con 0,3004 la distancia 0,05 ocultaba el 0,0496 que la confianza
    # mide contra 0,05 (revisión 9). Solo se quita el ruido de coma flotante.
    actual, distancia = score, round(umbral - score, 12)
    return {
        "regla": id_,
        "condicion": f"puntuación {op} {fmt_num(umbral, signo=True)}",
        "actual": actual,
        "umbral": umbral,
        "distancia": distancia,
        "unidad": "puntos",
    }


def _c_precio(op: str, umbral: float | None, ultimo: float, id_: str, que: str, hacia: str | None = None) -> dict:
    """`hacia`: el lado al que se redondea el umbral que se escribe, el de la
    media con su banda, para que «precio ≥ 102,01» sea cierto con 102,01."""
    if umbral is None:
        return {"regla": id_, "condicion": f"precio {op} {que}", "actual": ultimo,
                "umbral": None, "distancia": None, "unidad": "%",
                "nota": "desconocido: no hay media de 200 sesiones utilizable"}
    escrito = datos.redondear_precio(umbral, hacia=hacia)
    # Contra lo escrito: medida contra el exacto, «precio ≥ 102,01 (ahora
    # 102,00)» decía «falta 0,00 %» (revisión 5). Cumplida o pendiente lo sigue
    # diciendo la comparación exacta. Y a dos decimales salvo que el redondeo la
    # deje en cero: en una acción de más de 200, un céntimo es menos de 0,005 %
    # y «precio ≥ 510,00 (ahora 509,99)» seguía con «falta 0,00 %» (revisión 8).
    distancia = (escrito / ultimo - 1) * 100
    if round(distancia, 2) != 0:
        distancia = round(distancia, 2)
    return {
        "regla": id_,
        "condicion": f"precio {op} {fmt_precio(escrito)} ({que})",
        "actual": ultimo,
        "umbral": escrito,
        "distancia": distancia,
        "unidad": "%",
    }


def _cambiaria_con_posicion(accion, score, ultimo, stop, tendencia, desfavorable_max) -> list[dict]:
    """Qué tendría que pasar para que la acción sobre tu posición fuera otra."""
    sma = tendencia["sma200"]
    salir = _umbral_salir(sma)
    vender = {
        "hacia": "vender",
        "requiere": "alguna",
        "condiciones": [_c_score("≤", desfavorable_max, score, "puntuacion_desfavorable")]
        + ([_c_precio("≤", stop, ultimo, "stop_perforado", "stop", "abajo")] if stop is not None else []),
    }
    if accion == "mantener":
        return [
            vender,
            {"hacia": "reducir", "requiere": "alguna",
             "condiciones": [_c_precio("≤", salir, ultimo, "tendencia_perdida", _media_salir(), "abajo")]},
        ]
    mantener = {
        "hacia": "mantener",
        "requiere": "todas",
        "condiciones": [_c_score(">", desfavorable_max, score, "puntuacion_desfavorable")]
        + ([_c_precio(">", stop, ultimo, "stop_perforado", "stop", "abajo")] if stop is not None else [])
        + [_c_precio(">", salir, ultimo, "tendencia_perdida", _media_salir(), "abajo")],
    }
    if accion == "reducir":
        return [mantener, vender]
    return [mantener]  # vender


def _cambiaria_sin_posicion(
    accion, score, tendencia, favorable_min, desfavorable_max, resultados_en, precio_viejo, calendario_caido
) -> list[dict]:
    """Qué tendría que pasar para pasar a cada una de las otras acciones."""
    ultimo, entrar = tendencia["precio"], _umbral_entrar(tendencia["sma200"])
    comprar = [_c_score("≥", favorable_min, score, "puntuacion_favorable"),
               _c_precio("≥", entrar, ultimo, "tendencia_a_favor", _media_entrar(), "arriba")]
    extra = []
    if resultados_en:
        extra.append({"regla": "resultados_proximos", "condicion": f"que pasen los resultados del {fmt_fecha(resultados_en)}",
                      "actual": resultados_en, "umbral": None, "distancia": None, "unidad": None})
    if calendario_caido:
        extra.append({"regla": "resultados_proximos", "condicion": "poder consultar el calendario de resultados",
                      "actual": DESCONOCIDO, "umbral": None, "distancia": None, "unidad": None})
    if precio_viejo:
        extra.append({"regla": "precio_viejo", "condicion": "volver a tener precio actual",
                      "actual": "viejo", "umbral": None, "distancia": None, "unidad": None})
    evitar = {"hacia": "evitar", "requiere": "todas",
              "condiciones": [_c_score("≤", desfavorable_max, score, "puntuacion_desfavorable")]}
    salida = []
    if accion != "comprar":
        # Cumplida o pendiente, con la MISMA comparación que la regla y no con la
        # distancia redondeada: a menos de 0,005 % del umbral salía 0,0, la
        # condición se daba por cumplida y «→ Comprar si:» quedaba vacío
        # (revisión 3).
        pendientes = [
            c for c in comprar
            if not (c["regla"] == "puntuacion_favorable" and score >= favorable_min)
            and not (c["regla"] == "tendencia_a_favor" and entrar is not None and _exacto(ultimo) >= entrar)
        ]
        salida.append({"hacia": "comprar", "requiere": "todas", "condiciones": pendientes + extra})
    if accion == "comprar":
        salida.append({"hacia": "vigilar", "requiere": "alguna", "condiciones": [
            _c_precio("<", entrar, ultimo, "tendencia_a_favor", _media_entrar(), "arriba"),
            {"regla": "resultados_proximos", "condicion": "anuncio de resultados en los próximos 7 días",
             "actual": None, "umbral": None, "distancia": None, "unidad": None},
        ]})
    if accion in ("comprar", "vigilar"):
        salida.append({"hacia": "ninguna", "requiere": "todas",
                       "condiciones": [_c_score("<", favorable_min, score, "puntuacion_favorable")]})
    if accion != "evitar":
        salida.append(evitar)
    else:
        salida.append({"hacia": "ninguna", "requiere": "todas",
                       "condiciones": [_c_score(">", desfavorable_max, score, "puntuacion_desfavorable")]})
    return salida


def _escenarios(reglas: dict | None) -> dict | None:
    """Qué pasó de verdad con operaciones como esta, en tres escenarios.

    Un stop y un objetivo describen dónde SALDRÍAS, no qué sueles ganar. Son
    dos cosas distintas: casi la mitad de las operaciones no llegan a ninguno
    de los dos y vencen por plazo en algún punto intermedio. Estos percentiles
    salen del histórico simulado, así que describen lo que pasó — no un
    supuesto sobre lo que pasará. Los de un backtest medido con otras reglas
    (`vigente: False`) describen aquellas, no estas.
    """
    if not reglas or not reglas.get("fiable") or reglas.get("vigente") is False:
        return None
    dist = reglas.get("distribucion") or {}
    escenarios = dist.get("escenarios")
    if not escenarios or dist.get("n", 0) < 30:
        return None
    return {
        **escenarios,
        "n": dist["n"],
        "nota": (
            f"De {dist['n']} operaciones simuladas con estas reglas: la mitad "
            f"quedó por encima de {fmt_pct(escenarios['base'], signo=True, en_puntos=True)}, una de cada diez "
            f"por debajo de {fmt_pct(escenarios['bajista'], signo=True, en_puntos=True)} y una de cada diez "
            f"por encima de {fmt_pct(escenarios['alcista'], signo=True, en_puntos=True)}."
        ),
    }


def _confianza(reglas: dict | None = None) -> str:
    """En qué apoyarse: reglas probadas, reglas refutadas o solo razonables.

    `reglas` es el resumen guardado por el backtest de reglas. Tiene tres
    desenlaces posibles y los tres importan:

    - **refutada**: se probaron y perdieron dinero, o ganaron menos que comprar
      a ciegas. Es el caso que ninguna app enseña, y el único que de verdad te
      ahorra dinero.
    - **calibrada**: backtest fiable (≥ 30 operaciones) con esperanza positiva
      Y ventaja positiva sobre comprar a ciegas, las dos medidas.
    - **sin_calibrar**: todo lo demás. Son razonables y nada más.

    Solo cuenta el backtest de REGLAS. Una probabilidad calibrada del modelo de
    factores daba antes «calibrada» sin backtest de reglas, y Hoy decía «Reglas
    validadas contra el histórico» de unas reglas que nadie había probado: el
    modelo puede ordenar bien y las reglas perder igualmente. Y una esperanza o
    una ventaja desconocidas no se dan por buenas: no se pudo comprobar.

    Un backtest medido con otras reglas (`vigente: False`, de
    `rule_backtest.leer_guardado`) no dice nada de estas: «sin calibrar» aunque
    trajera sus cifras (decisión de Victor, 30 nov).
    """
    if not reglas or not reglas.get("fiable") or reglas.get("vigente") is False:
        return "sin_calibrar"
    esperanza = reglas.get("esperanza_pct")
    ventaja = reglas.get("ventaja_pct")
    if (esperanza is not None and esperanza <= 0) or (ventaja is not None and ventaja <= 0):
        return "refutada"
    if esperanza is not None and ventaja is not None:
        return "calibrada"
    return "sin_calibrar"


def _tendencia(
    ultimo: float, sma200: float | None, crudo: bool | None, corrupta: bool = False
) -> bool | None:
    """¿Acompaña la tendencia? Con banda muerta alrededor de la media.

    Devuelve True (claramente encima), False (claramente debajo) o None (dentro
    de la banda: ni una cosa ni la otra). El estado intermedio es la pieza clave
    — sin él, «no está claro» se convierte por defecto en «está debajo», y esa
    conversión silenciosa es la que produce el vaivén.
    """
    if sma200 is None:
        # Sin media no hay banda, así que se acepta el booleano que trae el
        # proveedor... salvo que la media viniera y fuera ilegible. Ese caso
        # NO es «no hay media»: es «la media está corrupta», y el booleano se
        # calculó a partir de esa misma media, así que tampoco vale. Aceptarlo
        # sería creerle a la conclusión después de rechazar la premisa.
        return crudo if not corrupta else None
    # Exactos (`_exacto`): un cierre justo en el umbral cumple, sin depender del
    # ruido de la coma flotante. Sin cierre o sin media finitos, ni encima ni
    # debajo, como hacía la comparación con NaN.
    precio, entrar, salir = _exacto(ultimo), _umbral_entrar(sma200), _umbral_salir(sma200)
    if precio is None or entrar is None:
        return None
    if precio >= entrar:
        return True
    if precio <= salir:
        return False
    return None
