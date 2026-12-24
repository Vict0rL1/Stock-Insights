"""DCF inverso: qué está descontando el precio de hoy.

Un DCF normal responde «¿cuánto vale?», y la respuesta depende por completo de
supuestos que nadie sabe. El DCF inverso le da la vuelta: toma el precio como
dado —el precio sí se conoce— y despeja **qué tendría que pasar para que ese
precio fuera correcto**. La pregunta pasa de «¿cuánto vale?» a «¿me creo esto?»,
que es una pregunta que sí se puede contestar mirando el negocio.

Es, con diferencia, la forma más honesta de usar un DCF, porque no hay que
acertar el número: hay que juzgar si un crecimiento del 19 % anual durante cinco
años es plausible para una empresa que lleva creciendo al 6 %.

**La trampa que este módulo tiene que evitar.** El crecimiento implícito no es
una propiedad de la empresa: es una función de la tasa de descuento que TÚ
elijas. Con un WACC del 8 % el mercado «descuenta» un crecimiento; con uno del
11 %, otro completamente distinto. Publicar «el mercado descuenta un 14 %» como
si fuera un hecho medido sería exactamente la falsa precisión que esta app
existe para evitar. Por eso lo que se devuelve es una **curva sobre el rango de
descuentos razonables**, no un número.

El margen implícito, en cambio, tiene solución cerrada: el valor de empresa es
proporcional al margen de FCF, así que despejarlo es una división, no una
búsqueda. Se aprovecha.
"""

from __future__ import annotations

from app.analysis.valuation import dcf, redondear
from app.formato import fmt_num, fmt_pct

# Rango de búsqueda del crecimiento implícito. Se acota por arriba: si hace
# falta más de un 60 % anual sostenido para justificar el precio, el resultado
# concreto da igual — lo que importa es que el número es absurdo, y decirlo así
# informa más que devolver «73,4 %».
CRECIMIENTO_MIN = -0.50
CRECIMIENTO_MAX = 0.60
ITERACIONES = 60

# Rango de WACC sobre el que se dibuja la curva. Cubre desde una empresa muy
# estable hasta una con riesgo alto; fuera de ahí el ejercicio deja de tener
# sentido para una cotizada grande.
DESCUENTOS_CURVA = (0.07, 0.08, 0.09, 0.10, 0.11, 0.12)


# Lo que se lee de un descuento sin solución. Viaja en el punto (`texto`) para que la
# pantalla lo escriba sin su propia copia del límite: «fuera de rango» a secas no
# decía si el precio pide más del 60 % o descuenta una caída de más del 50 %.
_FUERA = {
    "arriba": f"más del {fmt_pct(CRECIMIENTO_MAX, 0)}",
    "abajo": f"una caída de más del {fmt_pct(abs(CRECIMIENTO_MIN), 0)}",
}


def _valor_equity(
    base_fcf: float,
    growth: float,
    discount_rate: float,
    terminal_growth: float,
    years: int,
    net_debt: float,
) -> float:
    return dcf(
        base_fcf, growth, discount_rate, terminal_growth, years, net_debt
    )["equity_value"]


def crecimiento_implicito(
    *,
    market_cap: float,
    base_fcf: float,
    discount_rate: float,
    terminal_growth: float,
    years: int = 5,
    net_debt: float = 0.0,
) -> dict:
    """El crecimiento del FCF que justifica exactamente el precio de hoy.

    Bisección: el valor es monótono creciente en el crecimiento, así que la
    búsqueda converge siempre y sin depender de un punto de partida.
    """
    if base_fcf <= 0:
        return {
            "disponible": False,
            "motivo": (
                "El flujo de caja de partida no es positivo. Sin FCF no hay nada "
                "que hacer crecer: el DCF inverso no aplica a una empresa que hoy "
                "quema caja, y forzarlo daría un número sin significado."
            ),
        }
    if discount_rate <= terminal_growth:
        return {
            "disponible": False,
            "motivo": "La tasa de descuento no supera al crecimiento terminal.",
        }

    bajo, alto = CRECIMIENTO_MIN, CRECIMIENTO_MAX
    v_bajo = _valor_equity(base_fcf, bajo, discount_rate, terminal_growth, years, net_debt)
    v_alto = _valor_equity(base_fcf, alto, discount_rate, terminal_growth, years, net_debt)

    if market_cap < v_bajo:
        return {
            "disponible": False,
            "fuera_de_rango": "abajo",
            "motivo": (
                f"Ni con una caída del FCF del {fmt_pct(abs(CRECIMIENTO_MIN), 0)} "
                "anual sale un valor tan bajo como el precio. El mercado descuenta "
                "un deterioro mayor que el que este modelo puede representar, o el "
                "FCF de partida no es representativo del negocio."
            ),
        }
    if market_cap > v_alto:
        return {
            "disponible": False,
            "fuera_de_rango": "arriba",
            "motivo": (
                f"Ni creciendo al {fmt_pct(CRECIMIENTO_MAX, 0)} anual durante "
                f"{years} años se justifica el precio con estos supuestos. Que el "
                "número exacto sea 70\u00a0% u 80\u00a0% da igual: lo que dice el resultado "
                "es que el precio no se explica por el flujo de caja actual."
            ),
        }

    for _ in range(ITERACIONES):
        medio = (bajo + alto) / 2
        if _valor_equity(base_fcf, medio, discount_rate, terminal_growth, years, net_debt) < market_cap:
            bajo = medio
        else:
            alto = medio

    return {"disponible": True, "crecimiento": (bajo + alto) / 2}


def curva_de_crecimiento_implicito(
    *,
    market_cap: float,
    base_fcf: float,
    terminal_growth: float,
    years: int = 5,
    net_debt: float = 0.0,
    descuentos: tuple[float, ...] = DESCUENTOS_CURVA,
) -> dict:
    """El crecimiento implícito para cada tasa de descuento razonable.

    Esta es la respuesta honesta a «qué crecimiento descuenta el mercado»: una
    curva, no un número. El crecimiento implícito no es una propiedad de la
    empresa — es una función del WACC que elijas, y cambiarlo dos puntos puede
    duplicar la respuesta. Enseñar la curva convierte una cifra discutible en
    una relación que se ve.
    """
    puntos = []
    for r in descuentos:
        resultado = crecimiento_implicito(
            market_cap=market_cap,
            base_fcf=base_fcf,
            discount_rate=r,
            terminal_growth=terminal_growth,
            years=years,
            net_debt=net_debt,
        )
        puntos.append(
            {
                "discount_rate": r,
                "crecimiento_implicito": (
                    round(resultado["crecimiento"], 4)
                    if resultado.get("disponible")
                    else None
                ),
                "motivo": resultado.get("motivo") if not resultado.get("disponible") else None,
                # Solo si se sale de la búsqueda (`_FUERA`).
                **({"texto": _FUERA[resultado["fuera_de_rango"]]} if resultado.get("fuera_de_rango") else {}),
            }
        )

    medibles = [p for p in puntos if p["crecimiento_implicito"] is not None]
    if not medibles:
        return {
            "disponible": False,
            "puntos": puntos,
            "nota": (
                "El precio no se puede explicar con este flujo de caja en ninguna "
                "tasa de descuento razonable. Suele significar que el FCF del "
                "último ejercicio no representa al negocio (un año malo, una "
                "adquisición, un capex extraordinario)."
            ),
        }

    bajo = min(p["crecimiento_implicito"] for p in medibles)
    alto = max(p["crecimiento_implicito"] for p in medibles)
    fuera = _sin_solucion(puntos)
    return {
        "disponible": True,
        "puntos": puntos,
        "rango": {"bajo": round(bajo, 4), "alto": round(alto, 4)},
        "nota": (
            (
                f"Con una tasa de descuento del {_tasas(medibles)}, el precio de hoy descuenta un "
                f"crecimiento del FCF {_de_cuanto(medibles)} anual durante {years} años; {fuera}."
                if fuera
                else f"Según la tasa de descuento que uses ({fmt_pct(descuentos[0], 0)}–"
                f"{fmt_pct(descuentos[-1], 0)}), el precio de hoy descuenta un "
                f"crecimiento del FCF de entre {fmt_pct(bajo)} y {fmt_pct(alto)} "
                f"anual durante {years} años."
            )
            + " No es un dato de la empresa: es lo que "
            "implica el precio DADA tu tasa de descuento, y por eso viaja como "
            "rango y no como cifra."
        ),
    }


def _tasas(puntos: list[dict]) -> str:
    """«7 %–9 %», o «7 %» si solo hay una."""
    primera, ultima = fmt_pct(puntos[0]["discount_rate"], 0), fmt_pct(puntos[-1]["discount_rate"], 0)
    return primera if len(puntos) == 1 else f"{primera}–{ultima}"


def _de_cuanto(medibles: list[dict]) -> str:
    valores = [p["crecimiento_implicito"] for p in medibles]
    if len(valores) == 1:
        # Con un solo descuento medible salía «de entre 54,5 % y 54,5 %».
        return f"del {fmt_pct(valores[0])}"
    return f"de entre {fmt_pct(min(valores))} y {fmt_pct(max(valores))}"


def _sin_solucion(puntos: list[dict]) -> str:
    """Qué pide el precio en los descuentos que se salen de la búsqueda, o "".

    El rango sale solo de los que tienen solución: a 120 veces el FCF decía «46 %–58 %
    según la tasa que uses» cuando al 10, 11 y 12 % ni el 60 % basta, justo en la
    acción que más exige (revisión del 24 dic)."""
    return " y ".join(f"al {_tasas(lote)}, {lote[0]['texto']}" for lote in _fuera_por_lado(puntos) if lote)


def _fuera_por_lado(puntos: list[dict]) -> tuple[list[dict], list[dict]]:
    """Los descuentos que se salen de la búsqueda: (por abajo, por arriba)."""
    fuera = [p for p in puntos if p.get("texto")]
    return ([p for p in fuera if p["texto"] == _FUERA["abajo"]],
            [p for p in fuera if p["texto"] == _FUERA["arriba"]])


def _tramo(curva: dict) -> str:
    """El rango implícito en una frase: «46 %–58 %», o «46 % o más» si a algún
    descuento el precio pide más de lo que la búsqueda alcanza."""
    bajo, alto = fmt_pct(curva["rango"]["bajo"], 0), fmt_pct(curva["rango"]["alto"], 0)
    abajo, arriba = _fuera_por_lado(curva["puntos"])
    if arriba and abajo:
        return f"de menos del {fmt_pct(CRECIMIENTO_MIN, 0)} a más del {fmt_pct(CRECIMIENTO_MAX, 0)}"
    if arriba:
        return f"{bajo} o más"
    if abajo:
        return f"{alto} o menos"
    return f"{bajo}–{alto}"


def juzgar_contra_el_pasado(curva: dict, historico: dict) -> dict:
    """Compara lo que descuenta el precio con lo que la empresa ha hecho.

    Es la mitad que convierte el DCF inverso en algo accionable. «El mercado
    descuenta un 19 %» no dice nada por sí solo; «descuenta un 19 % en una
    empresa que lleva cinco años creciendo al 6 %» es una tesis que se puede
    aceptar o rechazar mirando el negocio.

    Razona sobre el RANGO entero, nunca sobre su centro. La primera versión de
    esta función resumía el punto medio y con una curva de −0,5 % a 18 % —que es
    lo normal— concluía «descuenta más o menos lo que la empresa ya hace, ni
    exige un cambio»: tranquilizadora, y sin sentido, porque el centro de un
    rango de dieciocho puntos no describe nada. Cuando el rango es ancho, lo
    informativo no es su centro sino **dónde cae el histórico dentro de él**.
    """
    referencias = {
        k: v
        for k, v in {
            "FCF": historico.get("fcf_cagr"),
            "ingresos": historico.get("revenue_cagr"),
            "beneficio por acción": historico.get("eps_cagr"),
        }.items()
        if v is not None
    }
    if not referencias:
        return {
            "disponible": False,
            "nota": (
                "Sin crecimiento histórico calculable no hay con qué contrastar lo "
                "que descuenta el precio."
            ),
        }
    if not curva.get("disponible"):
        return {"disponible": False, "nota": curva.get("nota", "Sin curva implícita.")}

    mejor = max(referencias.values())
    bajo, alto = curva["rango"]["bajo"], curva["rango"]["alto"]
    medibles = [p for p in curva["puntos"] if p["crecimiento_implicito"] is not None]
    abajo, arriba = _fuera_por_lado(curva["puntos"])
    tramo = _tramo(curva)

    # «En todo el rango» solo si no hay un descuento sin solución por el otro lado: con
    # el histórico en el 62 % y el precio a 120 veces el FCF, tranquilizaba («por debajo
    # del histórico») cuando al 10-12 % pide más del 60 % (revisión del 24 dic).
    if (alto < mejor and arriba and mejor > CRECIMIENTO_MAX) or (bajo > mejor and abajo and mejor < CRECIMIENTO_MIN):
        # El histórico está más allá de lo que mide la búsqueda: en esos descuentos no
        # se sabe de qué lado cae, y se dice.
        lado = "por debajo" if alto < mejor else "por encima"
        lectura = (
            f"Con una tasa de descuento del {_tasas(medibles)}, el precio descuenta un crecimiento {lado} "
            f"del histórico ({fmt_pct(mejor, 0)}); {_sin_solucion(curva['puntos'])}, que es hasta donde mide este "
            "cálculo: ahí no se puede decir si pide más o menos de lo que la empresa ya ha hecho."
        )
        cruce = None
    elif bajo > mejor and not abajo:
        # Afirmación fuerte y segura: vale para TODA la curva, no para un punto.
        lectura = (
            f"En todo el rango de descuentos considerado, el precio exige crecer "
            f"más ({tramo}) de lo que la empresa ha "
            f"logrado nunca ({fmt_pct(mejor, 0)}). No depende de qué WACC elijas: "
            "para que el precio sea correcto tiene que pasar algo que no ha pasado "
            "antes. Ese algo es la tesis, y conviene poder nombrarlo."
        )
        cruce = None
    elif alto < mejor and not arriba:
        lectura = (
            f"En todo el rango de descuentos, el precio descuenta un crecimiento "
            f"({tramo}) por debajo del histórico "
            f"({fmt_pct(mejor, 0)}). O el mercado espera un deterioro, o el flujo "
            "de caja del último ejercicio no representa al negocio."
        )
        cruce = None
    else:
        # El histórico cae DENTRO del rango: entonces lo que decide es el WACC, y
        # el dato útil es exactamente dónde está la frontera.
        # Un descuento sin solución por arriba pide más que el histórico: la frontera
        # puede estar en él.
        cruce = next(
            (p["discount_rate"] for p in curva["puntos"]
             if p in arriba or (p["crecimiento_implicito"] is not None and p["crecimiento_implicito"] >= mejor)),
            None,
        )
        lectura = (
            f"El crecimiento histórico ({fmt_pct(mejor, 0)}) cae DENTRO de lo que "
            f"descuenta el precio ({tramo}), así que "
            "aquí no decide la empresa: decide tu tasa de descuento."
            + (
                f" Por debajo de un WACC del {fmt_pct(cruce, 0)} el precio pide "
                "menos de lo que la empresa ya hace; por encima, más."
                if cruce is not None
                else ""
            )
        )

    return {
        "disponible": True,
        "referencias": {k: round(v, 4) for k, v in referencias.items()},
        "mejor_historico": round(mejor, 4),
        "rango_implicito": {"bajo": bajo, "alto": alto},
        "wacc_de_cruce": cruce,
        "nota": lectura,
    }


# --- Márgenes implícitos: aquí hay solución cerrada ---------------------------


def margen_implicito(
    *,
    market_cap: float,
    revenue: float,
    margen_actual: float,
    revenue_growth: float,
    discount_rate: float,
    terminal_growth: float,
    years: int = 5,
    net_debt: float = 0.0,
) -> dict:
    """Qué margen de FCF hace falta para justificar el precio.

    Sin bisección: con el crecimiento de ingresos fijado, el valor de empresa es
    **proporcional** al margen de FCF (cada flujo es ingresos × margen, y el
    descuento es lineal). Así que el margen implícito es una división, exacta,
    en vez de una búsqueda numérica con su tolerancia.

    Es la segunda mitad de la pregunta. Un precio se puede justificar creciendo
    mucho con el margen de hoy, o creciendo poco y expandiendo el margen; separar
    las dos palancas dice qué está comprando el mercado.
    """
    if revenue <= 0 or margen_actual <= 0:
        return {
            "disponible": False,
            "motivo": "Sin ingresos o sin margen de FCF positivo no hay nada que despejar.",
        }
    if discount_rate <= terminal_growth:
        return {"disponible": False, "motivo": "La tasa de descuento no supera al terminal."}

    fcf_actual = revenue * margen_actual
    valor_con_margen_actual = dcf(
        fcf_actual, revenue_growth, discount_rate, terminal_growth, years, net_debt=0.0
    )["enterprise_value"]
    if valor_con_margen_actual <= 0:
        return {"disponible": False, "motivo": "El valor de empresa calculado no es positivo."}

    ev_objetivo = market_cap + net_debt
    factor = ev_objetivo / valor_con_margen_actual
    implicito = margen_actual * factor

    return {
        "disponible": True,
        "margen_actual": round(margen_actual, 4),
        "margen_implicito": round(implicito, 4),
        "expansion_necesaria_pp": round((implicito - margen_actual) * 100, 2),
        "revenue_growth_supuesto": revenue_growth,
        "nota": (
            f"Manteniendo el crecimiento de ingresos en {fmt_pct(revenue_growth)}, "
            f"el precio de hoy exige un margen de FCF del {fmt_pct(implicito)} "
            f"frente al {fmt_pct(margen_actual)} actual"
            + (
                f" — una expansión de {fmt_num((implicito - margen_actual) * 100, 1)} puntos. "
                "Pregúntate de dónde saldría."
                if implicito > margen_actual
                else " — el precio no exige mejorar el margen con ese crecimiento."
            )
        ),
    }


def resumen(curva: dict, margen: dict, contraste: dict) -> str:
    """Lo que hay que leer si solo se lee una línea."""
    partes = []
    if curva.get("disponible"):
        r = curva["rango"]
        medibles = [p for p in curva["puntos"] if p["crecimiento_implicito"] is not None]
        cuanto = (f"de {fmt_pct(r['bajo'], 0)}–{fmt_pct(r['alto'], 0)}" if len(medibles) > 1
                  else f"del {fmt_pct(r['bajo'], 0)}")
        fuera = _sin_solucion(curva["puntos"])
        partes.append(
            f"Al precio de hoy, el mercado descuenta un crecimiento del FCF {cuanto} anual "
            + (f"con una tasa de descuento del {_tasas(medibles)}; {fuera}." if fuera
               else "según la tasa de descuento que uses.")
        )
    if contraste.get("disponible"):
        partes.append(contraste["nota"])
    if margen.get("disponible") and margen["expansion_necesaria_pp"] > 1:
        partes.append(
            f"Por la otra vía, exigiría llevar el margen de FCF del "
            f"{fmt_pct(margen['margen_actual'], 0)} al "
            f"{fmt_pct(margen['margen_implicito'], 0)}."
        )
    if not partes:
        return (
            "No se pudo despejar qué descuenta el precio con los datos "
            "disponibles."
        )
    partes.append(
        "El DCF inverso no dice si está cara o barata: dice qué hay que creerse "
        "para que el precio de hoy sea correcto. Esa parte la decides tú."
    )
    return " ".join(partes)
