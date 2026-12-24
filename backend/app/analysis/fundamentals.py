"""Ratios fundamentales derivados de estados financieros anuales (EDGAR).

Funciones puras sobre los periodos normalizados que produce
`providers/edgar.parse_companyfacts`. Un dato de entrada ausente produce un
ratio None — nunca un cero inventado. Los supuestos (como la tasa impositiva
del ROIC) viajan en el resultado para que la UI los muestre.
"""

from __future__ import annotations

from datetime import date

from app.etiquetas import etiqueta
from app.formato import fmt_cifras, fmt_pct

ROIC_TAX_RATE = 0.21  # supuesto visible: NOPAT = EBIT × (1 − 21 %)


def aviso_roic() -> str:
    """El aviso que acompaña al ROIC allí donde entra: Multifactor, los puntos de
    tesis y el informe de la ficha (decisión de Victor, 30 nov; M16). El tipo es
    un supuesto, no el efectivo de cada empresa, y antes solo lo decía el rótulo
    de Estados financieros: en Multifactor puntuaba y en un punto de tesis
    saltaba sin que nada lo dijera. Sale de la constante, para que el texto no
    pueda quedarse con otro tipo."""
    return (
        f"ROIC calculado con un impuesto supuesto del {fmt_pct(ROIC_TAX_RATE, 0)} (resultado operativo × "
        f"{fmt_cifras(1 - ROIC_TAX_RATE)}), no con el tipo efectivo de la empresa: con otro tipo, el ROIC sería otro."
    )


def _div(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b == 0:
        return None
    return a / b


def _sobre_positivo(a: float | None, b: float | None) -> float | None:
    """`a / b` solo si `b` es positivo: con un denominador negativo el cociente
    cambia de signo y dice lo contrario. McDonald's, con 40 mil millones de deuda
    y −1,8 mil millones de patrimonio, salía con una deuda/capital de −22 («baja»)
    y Boeing, con pérdidas y patrimonio negativo, con un ROE de +302 % (revisión
    del 24 dic)."""
    return _div(a, b) if b is not None and b > 0 else None


def _sin_lectura(equity: float | None, invested: float | None) -> dict[str, str]:
    """Por qué ROE, deuda/capital o ROIC no tienen lectura aunque los datos estén.

    Un None a secas decía «falta deuda/capital», y no falta: lo que pasa es peor
    que un ratio alto. El motivo va aparte para que la tesis y el informe lo
    digan en vez de callarse (revisión del 24 dic)."""
    motivos = {}
    if equity is not None and equity <= 0:
        cual = "patrimonio neto negativo" if equity < 0 else "patrimonio neto de cero"
        motivos["roe"] = f"{cual}: el ROE no mide la rentabilidad"
        motivos["debt_to_equity"] = f"{cual}: la deuda/capital no mide el apalancamiento"
    if invested is not None and invested <= 0:
        motivos["roic"] = ("el capital invertido (patrimonio más deuda menos efectivo) no es positivo: "
                           "el ROIC no mide la rentabilidad")
    return motivos


def _sub(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return a - b


# Sus nombres salen de etiquetas.py: aquí decían «deuda a largo plazo» y la misma
# pantalla enseñaba «deuda a largo» (revisión de la Fase 1).
PATAS_DE_DEUDA = ("long_term_debt", "short_term_debt")


def deuda_total(period: dict) -> dict:
    """La deuda con lo que le falta dicho.

    Sin ninguna de las dos partidas, desconocida (None). Con una sola, la otra
    cuenta como cero —muchas empresas sin vencimientos a corto no la reportan—
    pero el resultado es PARCIAL y lo dice: si esa deuda existe, la deuda neta
    sale baja y el valor, alto. Antes la suma salía limpia, sin rastro.
    """
    falta = [campo for campo in PATAS_DE_DEUDA if period.get(campo) is None]
    if len(falta) == len(PATAS_DE_DEUDA):
        return {"valor": None, "parcial": False, "falta": falta}
    valor = sum(period.get(c) or 0.0 for c in PATAS_DE_DEUDA)
    return {"valor": valor, "parcial": bool(falta), "falta": falta}


def nota_deuda_parcial(falta: list[str]) -> str:
    nombres = " y ".join(etiqueta(c) for c in falta)
    return (f"El filing no trae {nombres}: cuenta como cero. Si la empresa la tiene, "
            "la deuda neta está subestimada y el valor, sobreestimado.")


def total_debt(period: dict) -> float | None:
    """El número de `deuda_total`; quien decide con él debe leer también `parcial`."""
    return deuda_total(period)["valor"]


def free_cash_flow(period: dict) -> float | None:
    """FCF = flujo de caja operativo − capex (capex llega como pago positivo)."""
    cfo = period.get("cfo")
    capex = period.get("capex")
    # Sin capex NO hay FCF. Antes se tomaba como cero, así que el flujo libre
    # salía igual al operativo entero —el mayor posible— y la valoración subía
    # justo por faltar un dato. Un capex de 0.0 reportado sí es un dato.
    if cfo is None or capex is None:
        return None
    return cfo - capex


def partida(periodo: dict, campo: str, obtenido_en: str | None = None) -> dict:
    """Un número de los estados financieros con su linaje completo.

    Toda métrica derivada se construye con esto: sin etiqueta XBRL, formulario,
    número de acceso y fecha de publicación, «CFO / beneficio = 1,20×» no se
    podría reconstruir hasta el filing.
    """
    from app import datos

    linaje = ((periodo or {}).get("fuentes") or {}).get(campo) or {}
    return {
        "valor": datos.numero((periodo or {}).get(campo)),
        "fuente": "edgar",
        "etiqueta": linaje.get("etiqueta"),
        "formulario": linaje.get("formulario"),
        "accn": linaje.get("accn"),
        "publicado": linaje.get("presentado") or (periodo or {}).get("filed_at"),
        "periodo_fin": linaje.get("fin") or (periodo or {}).get("end_date"),
        "obtenido_en": obtenido_en,
        **({"derivado": linaje["derivado"]} if linaje.get("derivado") else {}),
    }


def derive_ratio_series(periods: list[dict]) -> list[dict]:
    """Serie anual de ratios; cada elemento conserva el año y el fin de periodo.

    Con el patrimonio negativo, ROE y deuda/capital van a None, y `sin_lectura`
    dice por qué (`_sin_lectura`); la clave solo existe cuando pasa."""
    out = []
    for p in periods:
        revenue = p.get("revenue")
        assets = p.get("total_assets")
        equity = p.get("equity")
        ebit = p.get("operating_income")
        debt = total_debt(p)
        fcf = free_cash_flow(p)
        invested = None
        if equity is not None and debt is not None:
            invested = equity + debt - (p.get("cash") or 0.0)
        sin_lectura = _sin_lectura(equity, invested)
        out.append(
            {
                "fiscal_year": p["fiscal_year"],
                "end_date": p.get("end_date"),
                "revenue": revenue,
                "net_income": p.get("net_income"),
                "eps_diluted": p.get("eps_diluted"),
                "fcf": fcf,
                "gross_margin": _div(p.get("gross_profit"), revenue),
                "operating_margin": _div(ebit, revenue),
                "net_margin": _div(p.get("net_income"), revenue),
                "fcf_margin": _div(fcf, revenue),
                "roa": _div(p.get("net_income"), assets),
                "roe": _sobre_positivo(p.get("net_income"), equity),
                "roic": _sobre_positivo(
                    ebit * (1 - ROIC_TAX_RATE) if ebit is not None else None, invested
                ),
                "current_ratio": _div(p.get("current_assets"), p.get("current_liabilities")),
                "debt_to_equity": _sobre_positivo(debt, equity),
                "interest_coverage": _div(ebit, p.get("interest_expense")),
                "asset_turnover": _div(revenue, assets),
                **({"sin_lectura": sin_lectura} if sin_lectura else {}),
            }
        )
    return out


def cagr(first: float | None, last: float | None, years: float) -> float | None:
    """Tasa de crecimiento anual compuesta. None si no es calculable de forma
    significativa (signos negativos o cero en los extremos)."""
    if first is None or last is None or years <= 0:
        return None
    if first <= 0 or last <= 0:
        return None
    return (last / first) ** (1 / years) - 1


def mismo_trimestre_un_ano_antes(trimestres: list[dict]) -> dict | None:
    """El trimestre de hace un año del último de `trimestres` (cierre entre 350 y
    380 días antes), o None. Lo comparten el análisis de la ficha y el informe a
    fondo, que antes solo lo hacía el primero (decisión de Victor, 30 nov: el
    informe lee el último trimestre)."""
    if not trimestres:
        return None
    try:
        fin = date.fromisoformat(trimestres[-1]["end_date"])
    except (KeyError, TypeError, ValueError):
        return None
    for t in reversed(trimestres[:-1]):
        try:
            dias = (fin - date.fromisoformat(t["end_date"])).days
        except (KeyError, TypeError, ValueError):
            continue
        if 350 <= dias <= 380:
            return t
    return None


def anos_entre(viejo: dict, nuevo: dict) -> float | None:
    """Años entre dos ejercicios, por sus fechas de cierre (o, sin ellas, por su nombre).

    Contar posiciones en la lista daba por seguidos a los que no lo son: con un
    ejercicio que falta en medio, «a 5 años» abarcaba seis y el crecimiento salía de
    más (Johnson & Johnson: 6,3 % donde era 5,2 %)."""
    try:
        anos = (date.fromisoformat(nuevo["end_date"]) - date.fromisoformat(viejo["end_date"])).days / 365.25
    except (KeyError, TypeError, ValueError):
        try:
            return float(int(nuevo["fiscal_year"]) - int(viejo["fiscal_year"]))
        except (KeyError, TypeError, ValueError):
            return None
    # Un ejercicio de 52 o 53 semanas es un año: 5,01 son 5.
    return float(round(anos)) if abs(anos - round(anos)) < 0.1 else anos


def acciones_del_bpa(period: dict) -> float | None:
    """Las acciones con que se calculó el BPA: beneficio / BPA. Con un BPA de pocos
    céntimos, su redondeo ya se lleva más de un 10 %, y no se deducen."""
    beneficio, bpa = period.get("net_income"), period.get("eps_diluted")
    if beneficio is None or bpa is None or abs(bpa) < 0.05 or beneficio * bpa <= 0:
        return None
    return beneficio / bpa


# Cuántas veces puede cambiar el número de acciones entre dos ejercicios sin que haga
# dudar de su escala. Un desdoblamiento y una recompra tiran en sentido contrario: el 3×2
# de W. R. Berkley de 2022 se quedó en ×1,47 y, con el margen en 1,5, su BPA «caía» un
# 3,4 % anual mientras crecía un 10,6 %. Con 1,2 caben también los 5×4; equivocarse
# cuesta un dato que no se da, y no uno falso.
SALTO_DE_ACCIONES = 1.2


def salto_de_acciones(periods: list[dict]) -> bool:
    """¿Cambia de golpe (`SALTO_DE_ACCIONES`) el número de acciones entre dos ejercicios?

    Para quien solo conoce los desdoblamientos del último año (Multifactor): el BPA de
    antes de un 10×1 de hace dos años sigue en la escala vieja, y un crecimiento de punta
    a punta diría que se hundió un 36 % anual. Puede ser una ampliación de verdad; en la
    duda, ese crecimiento no se mide. Las acciones salen del propio BPA, que es lo que se
    va a comparar."""
    acciones = [n for p in periods[-6:] if (n := acciones_del_bpa(p)) is not None]
    return any(not 1 / SALTO_DE_ACCIONES < b / a < SALTO_DE_ACCIONES for a, b in zip(acciones, acciones[1:]))


def growth_summary(periods: list[dict]) -> dict:
    """CAGR de ingresos, EPS y FCF sobre hasta 5 ejercicios, calculado desde
    los estados financieros reales (no desde el TTM de un agregador).

    La ventana ACABA en el último ejercicio. Una partida que ese ejercicio no trae no
    tiene crecimiento, y `motivos` lo dice: antes se medía hasta el último que la
    tuviera, y una empresa cuyos ingresos dejaron de leerse en 2020 «crecía al 26,5 %»
    en 2025, a favor en la lectura, con el tope en el DCF y con su punto de tesis
    «intacta» (revisión del 24 dic)."""
    nada = {"years": 0, "revenue_cagr": None, "eps_cagr": None, "fcf_cagr": None}
    if not periods:
        return nada
    last = periods[-1]
    ventana = [
        (anos, p) for p in periods[:-1] if (anos := anos_entre(p, last)) is not None and 0 < anos <= 5
    ]
    if not ventana:
        return nada
    # Desde el primero con ingresos, si alguno los tiene: que falten todos los de antes no
    # deja sin medir el BPA ni el FCF.
    con_ingresos = [v for v in ventana if last.get("revenue") is not None and v[1].get("revenue") is not None]
    span, first = (con_ingresos or ventana)[0]
    faltan = [nombre for nombre, valor in (("ingresos", last.get("revenue")), ("BPA", last.get("eps_diluted")),
                                           ("flujo de caja libre", free_cash_flow(last))) if valor is None]
    medidos = {
        "revenue_cagr": cagr(first.get("revenue"), last.get("revenue"), span),
        "eps_cagr": cagr(first.get("eps_diluted"), last.get("eps_diluted"), span),
        "fcf_cagr": cagr(free_cash_flow(first), free_cash_flow(last), span),
    }
    return {
        # Sin nada medido no hay ventana de la que hablar.
        "years": round(span) if any(v is not None for v in medidos.values()) else 0,
        **medidos,
        **({"motivos": [last["sin_escala"] if f == "BPA" and last.get("sin_escala")
                        else f"el último ejercicio ({last.get('fiscal_year')}) no trae {f}" for f in faltan]}
           if faltan else {}),
    }
