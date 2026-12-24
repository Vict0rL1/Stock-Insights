"""Lo que entra de fuera se comprueba aquí, antes de que nadie lo crea.

Hasta ahora no había frontera. `providers/base.py` documenta la forma de cada
payload —«-> {symbol, price, change, ..., currency}»— pero era documentación,
no un contrato: `DataRouter.fetch()` devolvía lo que el proveedor hubiera
puesto, y `CacheStore.set()` lo persistía sin mirarlo. Un `{"price": None}` o
un `{"price": NaN}` entraba, se guardaba, y se servía durante todo el TTL.

Eso es lo que convertía un fallo de una API en una decisión de inversión: los
P0-1 a P0-4 de la auditoría son todos el mismo dato corrupto viajando sin que
nadie lo parara, y los saneadores de `datos.py` los cazan uno a uno aguas abajo
— pero cazarlos aguas abajo es parchear cada desembocadura del río.

## Dos decisiones que definen el comportamiento

**Un payload inválido es un fallo del proveedor, no un dato.** Por eso la
validación vive dentro del router, entre `provider.fetch()` y el `return`: si
lo que llega no sirve, se trata como si la llamada hubiera fallado y se pasa a
la siguiente fuente. Antes, el primer proveedor con una respuesta rota ganaba.

**Lo inválido no se cachea.** Guardar un precio corrupto lo convierte en la
respuesta oficial durante horas, y el reintento que lo arreglaría no llega a
hacerse porque la caché contesta antes.

## Lo que NO hace

No comprueba que el precio sea *correcto* — eso no se puede saber desde aquí.
Comprueba que sea *utilizable*: que exista, que sea finito y que esté en un
rango donde un precio puede estar. Detectar un 150,00 que en realidad era
151,20 no es trabajo de esta capa ni de ninguna otra de esta app.
"""

from __future__ import annotations

from app import datos
from app.analysis import fx, options
from app.formato import plural


class PayloadInvalido(Exception):
    """Lo que llegó del proveedor no se puede usar. El motivo va en el mensaje."""


# --- Validadores por tipo de dato ----------------------------------------
#
# Cada uno devuelve el payload (posiblemente saneado) o lanza PayloadInvalido.
# Sanear y rechazar son cosas distintas y la línea está en si lo que falta es
# el dato principal: una barra suelta corrupta se tira y se sigue; un precio
# corrupto en una cotización no deja nada que servir.


def _quote(payload: dict) -> dict:
    precio = datos.precio(payload.get("price"))
    if precio is None:
        raise PayloadInvalido(
            f"cotización sin precio utilizable (llegó {payload.get('price')!r}): "
            "ni None, ni NaN, ni cero, ni negativo sirven como precio"
        )
    saneado = {**payload, "price": precio}

    # Los acompañantes se sanean pero no tumban la respuesta: sin `change` se
    # puede vivir, sin `price` no.
    for campo in ("change", "change_pct", "prev_close"):
        if campo in saneado:
            saneado[campo] = datos.numero(saneado[campo])

    # `fx.codigo` y no `upper()`: el «GBp» (peniques) de Yahoo salía «GBP» (libras).
    if saneado.get("currency") is not None:
        saneado["currency"] = fx.codigo(saneado["currency"])
    return saneado


def _barras(payload: dict) -> dict:
    barras = payload.get("bars")
    if not isinstance(barras, list) or not barras:
        raise PayloadInvalido("histórico sin barras")

    limpias, tiradas = [], 0
    for b in barras:
        if not isinstance(b, dict):
            tiradas += 1
            continue
        cierre = datos.precio(b.get("close"))
        if cierre is None or not b.get("ts"):
            tiradas += 1
            continue
        fila = {**b, "close": cierre}
        for campo in ("open", "high", "low", "close_sin_dividendos"):
            if campo in fila:
                fila[campo] = datos.precio(fila[campo])
        if "volume" in fila:
            # El volumen SÍ puede ser cero: un día sin negociación es un hecho.
            v = datos.numero(fila["volume"])
            fila["volume"] = v if v is not None and v >= 0 else None
        limpias.append(fila)

    if not limpias:
        raise PayloadInvalido(
            f"histórico con {len(barras)} {plural(len(barras), 'barra', 'barras')}, ninguna utilizable"
        )

    salida = {**payload, "bars": limpias}
    if tiradas:
        # Se dice cuántas se cayeron. Un histórico al que le faltan barras sin
        # avisar se lee como «esta acción no cotizó esos días».
        salida["barras_descartadas"] = tiradas
    return salida


def _fundamentales(payload: dict) -> dict:
    """Aquí casi todo puede faltar legítimamente, así que solo se sanea.

    Una empresa sin dividendo no tiene `dividend_yield`, y eso es un hecho, no
    una carencia. Lo que sí se hace es no dejar pasar NaN disfrazado de número:
    un NaN en `pe_ttm` atraviesa un filtro del screener sin que nada lo señale.
    """
    metricas = payload.get("metrics")
    if not isinstance(metricas, dict):
        return payload
    return {**payload, "metrics": {k: datos.numero(v) for k, v in metricas.items()}}


def _macro(payload: dict) -> dict:
    puntos = payload.get("points")
    if not isinstance(puntos, list):
        raise PayloadInvalido("serie macro sin puntos")
    # Los huecos de FRED (`.`) son normales y se dejan pasar como None: quien
    # consume la serie ya sabe saltárselos. Lo que se limpia es el NaN.
    limpios = [{**p, "value": datos.numero(p.get("value"))} for p in puntos if isinstance(p, dict)]
    # Un tipo de cambio fuera de su banda de cordura (casi siempre, la serie
    # leída del revés) es un fallo del proveedor, igual que un NaN: no se
    # cachea y se prueba la siguiente fuente (ítem 1.12).
    try:
        fx.comprobar_serie(payload.get("series_id"), [p["value"] for p in limpios])
    except fx.SinTipo as exc:
        raise PayloadInvalido(str(exc)) from None
    return {**payload, "points": limpios}


# Partidas que por definición no pueden ser negativas. El capex entra aquí
# porque EDGAR lo da como PAGO positivo: con el signo cambiado, `cfo − capex`
# sumaría en vez de restar e inflaría el flujo libre y la valoración.
NO_NEGATIVAS = frozenset({
    "revenue", "total_assets", "total_liabilities", "current_assets",
    "current_liabilities", "cash", "long_term_debt", "short_term_debt",
    "capex", "interest_expense", "depreciation_amortization",
    # Calidad de beneficios: saldos y pagos que no pueden ser negativos.
    "accounts_receivable", "inventory", "accounts_payable", "sbc",
    "impairment", "capitalized_software",
})
# Y las que tienen que ser estrictamente positivas.
POSITIVAS = frozenset({"shares_outstanding"})
_NO_NUMERICAS = frozenset({
    "fiscal_year", "end_date", "filed", "filed_at", "form", "accession_no",
    # Linaje y etiquetas de trimestre: texto o diccionarios, no cifras.
    "fuentes", "fiscal_period", "periodo",
})


def _financieros(payload: dict) -> dict:
    """Estados financieros anuales: se sanean partida a partida.

    Lo que no puede ser verdad —un NaN, un signo imposible, cero acciones— se
    deja en None y se cuenta. No se corrige el signo: un capex negativo puede
    ser un error de signo o una etiqueta XBRL que significa otra cosa, y
    adivinar entre las dos es inventar.
    """
    periodos = payload.get("periods")
    if not isinstance(periodos, list) or not periodos:
        raise PayloadInvalido("estados financieros sin periodos")

    limpios, descartadas = _sanear_periodos(periodos, "fiscal_year")
    if not limpios:
        raise PayloadInvalido("estados financieros sin ningún ejercicio identificable")
    salida = {**payload, "periods": limpios}
    if isinstance(payload.get("quarters"), list):
        # Los trimestres pasan por la MISMA frontera. Se identifican por su
        # fecha de cierre: la etiqueta fiscal puede no deducirse y no por eso
        # el trimestre deja de existir.
        trimestres, en_trimestres = _sanear_periodos(payload["quarters"], "end_date")
        salida["quarters"] = trimestres
        descartadas += en_trimestres
    if descartadas:
        # Se dice cuántas partidas se tiraron: un balance al que le falta la
        # deuda porque venía rota no puede parecer uno de una empresa sin deuda.
        salida["partidas_descartadas"] = descartadas
    return salida


def _sanear_periodos(periodos: list, clave_id: str) -> tuple[list[dict], int]:
    limpios, descartadas = [], 0
    for periodo in periodos:
        if not isinstance(periodo, dict) or not periodo.get(clave_id):
            continue
        fila = {}
        for clave, valor in periodo.items():
            if clave in _NO_NUMERICAS or valor is None or isinstance(valor, str) and clave.endswith(("_date", "_at")):
                fila[clave] = valor
                continue
            numero = datos.numero(valor)
            if numero is not None and clave in NO_NEGATIVAS and numero < 0:
                numero = None
            if numero is not None and clave in POSITIVAS and numero <= 0:
                numero = None
            if numero is None:
                descartadas += 1
            fila[clave] = numero
        limpios.append(fila)
    return limpios, descartadas


def _cadena_opciones(p: dict) -> dict:
    """Una cadena sin precio de la acción no sirve para nada relativo: es un
    fallo, y como fallo no se cachea. Devuelta con `spot: None`, se guardaba una
    hora y «Reintentar» leía la misma cadena rota aunque Yahoo ya diera precio
    (tercera pasada de la revisión del 2.1).

    Con el mercado cerrado, lo mismo: Yahoo manda la cadena con bid y ask a cero, y
    esa cadena, pedida a las 9:25 ET, se servía hasta las 10:25 con el mercado ya
    abierto (revisión del 24 dic). Rechazada, no se guarda, y la caché rescata la
    última buena marcada como vieja."""
    if datos.numero(p.get("spot")) is None:
        raise PayloadInvalido("la cadena de opciones llegó sin precio de la acción")
    contratos = p.get("contratos")
    if isinstance(contratos, list) and options.sin_horquillas(contratos):
        raise PayloadInvalido(f"{options.SIN_HORQUILLAS} en casi ningún contrato")
    return p


def _splits(p: dict) -> dict:
    """Un factor que no es un número positivo no se puede aplicar a nada: se rechaza
    entero, en vez de dejar una lista corta que se lea como «no hubo más»."""
    if not isinstance(p.get("splits"), list):
        raise PayloadInvalido("desdoblamientos sin lista")
    for s in p["splits"]:
        factor = datos.numero(s.get("factor")) if isinstance(s, dict) else None
        if factor is None or factor <= 0 or not s.get("fecha"):
            raise PayloadInvalido(f"desdoblamiento ilegible: {s!r}")
    return p


# Qué parte de un grupo puede faltar en la descarga masiva sin rechazarla. En el
# S&P 500 faltan de verdad unas pocas; con más de una de cada tres, lo que pasó es
# que Yahoo cortó a mitad.
FALTAN_COMO_MUCHO = 1 / 3


def _descarga_masiva(p: dict) -> dict:
    """Una descarga cortada a mitad no es la respuesta. Se guardaba seis horas: la
    lista puntuaba solo a las que habían llegado —y como la nota es relativa al
    grupo, cambiaba también la de ellas— sin volver a preguntar aunque Yahoo se
    recuperase al minuto (revisión del 24 dic)."""
    precios = p.get("prices")
    if not isinstance(precios, dict) or len(precios) < 3:
        return p  # con uno o dos símbolos, que falte uno no dice nada del resto
    faltan = [s for s, v in precios.items() if v is None]
    if len(faltan) > len(precios) * FALTAN_COMO_MUCHO:
        raise PayloadInvalido(f"descarga a medias: sin precio {len(faltan)} de {len(precios)} símbolos")
    return p


VALIDADORES = {
    "splits": _splits,
    "bulk_momentum": _descarga_masiva,
    "financials": _financieros,
    "options_chain": _cadena_opciones,
    "quote": _quote,
    "price_history": _barras,
    "price_history_long": _barras,
    "fundamentals": _fundamentales,
    "macro": _macro,
}


def validar(data_type: str, payload: dict) -> dict:
    """El payload saneado, o `PayloadInvalido` si no hay nada que salvar.

    Un tipo sin validador pasa tal cual: noticias, filings o perfiles no
    alimentan ningún cálculo de riesgo, y validar por validar añade un sitio
    donde equivocarse sin añadir seguridad.
    """
    if not isinstance(payload, dict):
        raise PayloadInvalido(f"el proveedor devolvió {type(payload).__name__}, no un dict")
    validador = VALIDADORES.get(data_type)
    return validador(payload) if validador else payload
