"""Ensamblado del informe de analista: todas las piezas en una estructura.

Función pura sobre datos ya descargados — sin llamadas a red, así que es
testeable de principio a fin. El router se encarga de traer los datos; este
módulo decide qué significan.

Cada sección incluye su propia lectura en texto derivada de los números, no
del LLM. La capa de IA (opcional) escribe encima la narrativa, pero el
informe es completo y honesto sin ella.
"""

from __future__ import annotations

from app.analysis.calidad_beneficios import FCF_NI_DEBIL, FCF_NI_FUERTE
from app.analysis.fundamentals import (
    _div,
    anos_entre,
    cagr,
    derive_ratio_series,
    free_cash_flow,
    growth_summary,
    mismo_trimestre_un_ano_antes,
    nota_deuda_parcial,
    total_debt,
)
from app.analysis.health import es_financiera, health_snapshot
from app.formato import fmt_frente, fmt_pct, fmt_precio, plural

# Una sola lista de fronteras por cifra, con TODAS las que la clasifican en el
# informe: la lectura, los riesgos, el veredicto, el prompt de la IA y la
# pantalla escriben la cifra frente a la lista entera. Con una lista por sitio,
# una deuda/capital de 2,996 era «3,00 (apalancamiento alto)» en la lectura y
# «2,996» en los riesgos, y una cobertura de 4,996 salía «4,996× — ajustada» en
# la lectura y «5,0×» en la casilla de al lado (revisión 11). Se sirve en el
# informe (`umbrales`) para que la pantalla no tenga que copiarla.
UMBRALES = {
    "revenue_cagr": [0, 0.05, 0.08, 0.15],
    "operating_margin": [0.05, 0.15, 0.25],
    "debt_to_equity": [1, 2, 3],
    "interest_coverage": [1.5, 2, 3, 5, 8],
    "fcf_conversion": [FCF_NI_DEBIL, FCF_NI_FUERTE],
    "max_drawdown": [-0.35],
}


# El margen operativo anual que la lectura conjunta cuenta a favor (por encima).
# El del último trimestre se mira contra el mismo número.
MARGEN_SOLIDO = 0.15


def frente(clave: str, valor) -> str:
    """La cifra `clave` del informe escrita frente a sus fronteras (`UMBRALES`).
    Ratios con «×» y conversión sin ceros a la derecha, como en la lectura."""
    pct = clave in ("revenue_cagr", "operating_margin", "fcf_conversion", "max_drawdown")
    ceros = clave not in ("interest_coverage", "fcf_conversion")
    return fmt_frente(valor, UMBRALES[clave], pct=pct, ceros=ceros)


def _trend(values: list[float | None]) -> str | None:
    """Dirección de una serie: compara la media de la primera mitad con la
    de la segunda. Robusto a un solo año raro."""
    clean = [v for v in values if v is not None]
    if len(clean) < 4:
        return None
    half = len(clean) // 2
    first = sum(clean[:half]) / half
    second = sum(clean[half:]) / len(clean[half:])
    if first == 0:
        return None
    change = (second - first) / abs(first)
    if change > 0.10:
        return "mejorando"
    if change < -0.10:
        return "deteriorándose"
    return "estable"


def business_section(periods: list[dict], profile: dict) -> dict:
    """Escala y trayectoria del negocio. No hay desglose por segmento: EDGAR
    no lo expone de forma estructurada en companyfacts."""
    revenues = [p.get("revenue") for p in periods]
    latest = periods[-1] if periods else {}
    years = len([r for r in revenues if r is not None])
    return {
        "name": profile.get("name"),
        "sector": profile.get("sector"),
        "country": profile.get("country"),
        "website": profile.get("website"),
        "market_cap": profile.get("market_cap"),
        "latest_revenue": latest.get("revenue"),
        "latest_fiscal_year": latest.get("fiscal_year"),
        "revenue_by_year": [
            {"year": p.get("fiscal_year"), "revenue": p.get("revenue")} for p in periods
        ],
        "years_of_history": years,
        "note": (
            "El desglose por segmento y la concentración de clientes no salen de "
            "companyfacts de EDGAR: para eso hay que leer el 10-K (enlace en "
            "Novedades › Filings)."
        ),
    }


# La ventana completa del crecimiento: `growth_summary` mira hasta 5 ejercicios.
VENTANA_NOMINAL = 5


def growth_section(periods: list[dict]) -> dict:
    """Crecimiento en la ventana disponible (hasta 5 años) y a 3, y si se acelera.

    La ventana es la que hay, no la nominal: con dos ejercicios el CAGR es de un
    año, y la etiqueta y la lectura lo dicen. Antes ponían «5 años» siempre
    (V18): «Ingresos 5A: 10 %» con dos ejercicios de historia."""
    summary = growth_summary(periods)
    usable = [p for p in periods if p.get("revenue") is not None]

    # Tres años ANTES DEL ÚLTIMO ejercicio, por fechas: contando los que tienen
    # ingresos, el «a 3 años» de hoy podía acabar en 2020.
    hace_tres = next((p for p in usable if anos_entre(p, periods[-1]) == 3), None)
    three_year = cagr(hace_tres.get("revenue"), periods[-1].get("revenue"), 3) if hace_tres else None

    yoy = []
    for prev, curr in zip(usable, usable[1:]):
        prev_rev, curr_rev = prev.get("revenue"), curr.get("revenue")
        seguidos = anos_entre(prev, curr) in (None, 1)
        yoy.append(
            {
                "year": curr.get("fiscal_year"),
                "growth": (curr_rev / prev_rev - 1) if prev_rev and seguidos else None,
            }
        )

    acceleration = None
    # Solo con una ventana MÁS larga que 3 años: con 3 o menos se compararía un
    # tramo consigo mismo y saldría «estable» siempre.
    if three_year is not None and summary.get("revenue_cagr") is not None and summary.get("years", 0) > 3:
        diff = three_year - summary["revenue_cagr"]
        acceleration = "acelerando" if diff > 0.02 else "frenando" if diff < -0.02 else "estable"

    return {
        **summary,
        "revenue_cagr_3y": three_year,
        "yoy": yoy,
        "acceleration": acceleration,
        "ventana_nominal": VENTANA_NOMINAL,
        "reading": _growth_reading(summary.get("revenue_cagr"), acceleration, summary.get("years", 0),
                                   summary.get("motivos")),
    }


def _anos(n: int) -> str:
    return f"{n} {plural(n, 'año', 'años')}"


def _growth_reading(cagr_5y: float | None, acceleration: str | None, years: int = VENTANA_NOMINAL,
                    motivos: list[str] | None = None) -> str:
    if cagr_5y is None:
        # Sin los ingresos del último ejercicio no falta histórico: falta el dato.
        falta = next((m for m in motivos or [] if m.endswith("ingresos")), None)
        return (f"No se puede medir el crecimiento de los ingresos: {falta}." if falta
                else "Sin histórico suficiente para medir el crecimiento.")
    pace = (
        "crecimiento fuerte" if cagr_5y > 0.15
        else "crecimiento moderado" if cagr_5y > 0.05
        else "crecimiento plano" if cagr_5y > 0
        else "ingresos en contracción"
    )
    tail = f", y a 3 años viene {acceleration}" if acceleration else ""
    corta = f"; ventana corta: la completa es de {VENTANA_NOMINAL}" if years < VENTANA_NOMINAL else ""
    return f"Ingresos con {pace} ({frente('revenue_cagr', cagr_5y)} anual a {_anos(years)}{corta}){tail}."


def margins_section(ratios: list[dict]) -> dict:
    """Márgenes por año y su dirección — más informativo que el nivel actual."""
    gross = [r.get("gross_margin") for r in ratios]
    operating = [r.get("operating_margin") for r in ratios]
    net = [r.get("net_margin") for r in ratios]
    latest = ratios[-1] if ratios else {}

    trends = {
        "gross_margin": _trend(gross),
        "operating_margin": _trend(operating),
        "net_margin": _trend(net),
    }
    return {
        # El ejercicio de los márgenes de `current`: el informe lee ejercicios
        # anuales, y «margen operativo del 21,0 %» sin más se leía como el de hoy
        # mientras «Qué cambió» enseñaba un trimestre al 12,0 % (revisión 12, visual).
        "ejercicio": latest.get("fiscal_year"),
        "by_year": [
            {
                "year": r.get("fiscal_year"),
                "gross_margin": r.get("gross_margin"),
                "operating_margin": r.get("operating_margin"),
                "net_margin": r.get("net_margin"),
            }
            for r in ratios
        ],
        "current": {
            "gross_margin": latest.get("gross_margin"),
            "operating_margin": latest.get("operating_margin"),
            "net_margin": latest.get("net_margin"),
        },
        "trends": trends,
        "reading": _margins_reading(
            latest.get("operating_margin"), trends["operating_margin"], latest.get("fiscal_year")
        ),
    }


def _del_ejercicio(ejercicio) -> str:
    """« (ejercicio 2025)», o nada si no se sabe cuál."""
    return f" (ejercicio {ejercicio})" if ejercicio else ""


def _margins_reading(operating: float | None, trend: str | None, ejercicio=None) -> str:
    if operating is None:
        return "Sin datos de márgenes."
    level = (
        "márgenes muy altos" if operating > 0.25
        else "márgenes sólidos" if operating > 0.15
        else "márgenes ajustados" if operating > 0.05
        else "márgenes muy finos o negativos"
    )
    tail = f" y la tendencia va {trend}" if trend else ""
    return f"Margen operativo anual del {frente('operating_margin', operating)}{_del_ejercicio(ejercicio)}: {level}{tail}."


def debt_section(periods: list[dict], ratios: list[dict], market_cap: float | None,
                 financiera: bool | None = None) -> dict:
    """Endeudamiento, cobertura y su evolución. En una financiera (`financiera`,
    del sector del perfil) la Z de Altman no se aplica: ni se cuenta ni se
    lista como dato que falta."""
    health = health_snapshot(periods, market_cap, financiera)
    latest = periods[-1] if periods else {}
    debt_series = [
        {"year": p.get("fiscal_year"), "total_debt": total_debt(p), "cash": p.get("cash")}
        for p in periods
    ]
    latest_ratio = ratios[-1] if ratios else {}
    # Con patrimonio negativo el cociente cambia de signo: MCD (−22,33) salía «(bajo)
    # … el apalancamiento viene bajando» (revisión del 24 dic). Con un solo año así
    # tampoco hay tendencia: los años que quedan se saltan justo el peor.
    sin_lectura = _deuda_capital_sin_lectura(latest_ratio)
    leverage_trend = (
        None if any(_deuda_capital_sin_lectura(r) for r in ratios)
        else _trend([r.get("debt_to_equity") for r in ratios])
    )

    return {
        "net_debt": health.get("net_debt"),
        "total_debt": total_debt(latest),
        "cash": latest.get("cash"),
        "debt_to_equity": latest_ratio.get("debt_to_equity"),
        # Solo cuando pasa: por qué la casilla va sin cifra teniendo los datos.
        **({"deuda_capital_motivo": sin_lectura} if sin_lectura else {}),
        "interest_coverage": health.get("interest_coverage"),
        "altman_z": health.get("altman_z"),
        "piotroski_f": health.get("piotroski_f"),
        # Una pata de deuda ausente cuenta como cero (como en el análisis de la
        # Ronda 2): se dice cuál, y la lectura lo repite.
        "deuda_parcial": health.get("deuda_parcial"),
        "by_year": debt_series,
        "leverage_trend": leverage_trend,
        "reading": _debt_reading(
            latest_ratio.get("debt_to_equity"), health.get("interest_coverage"), leverage_trend,
            net_debt=health.get("net_debt"), altman=(health.get("altman_z") or {}).get("score"),
            deuda_parcial=health.get("deuda_parcial"),
            altman_aplica=(health.get("altman_z") or {}).get("aplica") is not False,
            sin_lectura=sin_lectura,
        ),
    }


def _deuda_capital_sin_lectura(ratio: dict) -> str | None:
    """El motivo por el que la deuda/capital de ese ejercicio no tiene lectura
    (`fundamentals.derive_ratio_series`), o None si la tiene o falta el dato."""
    return (ratio.get("sin_lectura") or {}).get("debt_to_equity")


def _frase(texto: str) -> str:
    return texto[0].upper() + texto[1:]


def _lista(nombres: list[str]) -> str:
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1]


def _debt_reading(d_e: float | None, coverage: float | None, trend: str | None, *,
                  net_debt: float | None = None, altman: float | None = None,
                  deuda_parcial: list[str] | None = None, altman_aplica: bool = True,
                  sin_lectura: str | None = None) -> str:
    """La lectura de «Deuda y solidez».

    Antes decía «Sin datos de endeudamiento» en cuanto faltaban deuda/capital y
    cobertura, aunque la misma sección enseñara la deuda neta al lado (V11): una
    contradicción en dos líneas. Ahora «sin datos» solo si faltan TODOS los datos
    de la sección; si no, dice lo que hay y nombra lo que falta."""
    campos = {"deuda neta": net_debt, "deuda/capital": d_e, "cobertura de intereses": coverage}
    if sin_lectura:
        # No «falta»: los datos están y lo que dicen es peor que un ratio alto.
        del campos["deuda/capital"]
    # En una financiera la Z no «falta»: no se aplica, y se dice al final (M16).
    if altman_aplica:
        campos["Altman Z"] = altman
    faltan = [nombre for nombre, v in campos.items() if v is None]
    if len(faltan) == len(campos) and not sin_lectura:
        return "Sin datos de endeudamiento." + ("" if altman_aplica else " El Altman Z no aplica a financieras.")
    parts = []
    if sin_lectura:
        parts.append(_frase(sin_lectura))
    if d_e is not None:
        parts.append(
            # Cada cifra, de su lado de los umbrales que la clasifican: 2,004 y
            # 1,996 salían los dos «2,00», uno «alto» y otro «moderado»; 1,96 y 2,04,
            # «2,0× — frágil» y «2,0× — ajustada» (revisión 10).
            f"Deuda/capital {frente('debt_to_equity', d_e)}"
            + (
                " (apalancamiento alto)" if d_e > 2
                else " (moderado)" if d_e > 1
                else " (bajo)"
            )
        )
    if coverage is not None:
        parts.append(
            f"cobertura de intereses {frente('interest_coverage', coverage)}×"
            + (" — holgada" if coverage > 5 else " — ajustada" if coverage > 2 else " — frágil")
        )
    if trend:
        # El apalancamiento "mejorando" significa que la ratio sube, o sea peor.
        parts.append(
            "el apalancamiento viene subiendo" if trend == "mejorando"
            else "el apalancamiento viene bajando" if trend == "deteriorándose"
            else "estable en el tiempo"
        )
    if not parts:
        hay = [nombre for nombre, v in campos.items() if v is not None]
        parts.append(_lista(hay).capitalize() + (" disponible" if len(hay) == 1 else " disponibles"))
    lectura = ". ".join(parts)
    if faltan:
        lectura += ("; falta " if len(faltan) == 1 else "; faltan ") + _lista(faltan)
    lectura += "."
    if deuda_parcial:
        lectura += " " + nota_deuda_parcial(deuda_parcial)
    if not altman_aplica:
        lectura += " El Altman Z no aplica a financieras."
    return lectura


def cash_flow_section(periods: list[dict], ratios: list[dict]) -> dict:
    """Caja: generación, intensidad de capital y calidad del beneficio."""
    rows = []
    for period, ratio in zip(periods, ratios):
        cfo = period.get("cfo")
        capex = period.get("capex")
        fcf = free_cash_flow(period)
        net_income = period.get("net_income")
        revenue = period.get("revenue")
        rows.append(
            {
                "year": period.get("fiscal_year"),
                "cfo": cfo,
                "capex": capex,
                "fcf": fcf,
                "fcf_margin": ratio.get("fcf_margin"),
                # Conversión: cuánto del beneficio contable llega a caja.
                "fcf_conversion": (fcf / net_income) if fcf is not None and net_income else None,
                "capex_intensity": (capex / revenue) if capex is not None and revenue else None,
            }
        )
    latest = rows[-1] if rows else {}
    return {
        "by_year": rows,
        "current": latest,
        "fcf_trend": _trend([r["fcf"] for r in rows]),
        "reading": _cash_reading(latest.get("fcf"), latest.get("fcf_conversion")),
    }


def _cash_reading(fcf: float | None, conversion: float | None) -> str:
    if fcf is None:
        return "Sin datos de flujo de caja."
    if fcf < 0:
        return "Flujo de caja libre negativo: el negocio consume caja."
    if conversion is None:
        return "Genera flujo de caja libre positivo."
    # De su lado de los dos umbrales: 0,596 y 0,604 salían «60 %», uno «solo» y el
    # otro «saludable» (revisión 10).
    if conversion > FCF_NI_FUERTE:
        return (
            f"Convierte el {frente('fcf_conversion', conversion)} del beneficio en caja: el "
            "beneficio contable subestima la generación real."
        )
    if conversion < FCF_NI_DEBIL:
        return (
            f"Solo el {frente('fcf_conversion', conversion)} del beneficio llega a caja libre. "
            "Conviene mirar si es capex de crecimiento o deterioro de la calidad "
            "del beneficio."
        )
    return f"Conversión de beneficio a caja del {frente('fcf_conversion', conversion)}: saludable."


# Lo que el riesgo y el veredicto miran y puede faltar, con el mismo nombre en
# los dos sitios.
_TENDENCIA_MARGEN = "tendencia del margen operativo"
_VALORACION_HISTORICA = "valoración frente a su historia"


def risks_section(
    periods: list[dict], ratios: list[dict], risk: dict | None, valuation: dict
) -> list[dict]:
    """Riesgos derivados de los datos, cada uno con su evidencia."""
    return _riesgos(periods, ratios, risk, valuation)[0]


def _riesgos(
    periods: list[dict], ratios: list[dict], risk: dict | None, valuation: dict
) -> tuple[list[dict], list[str]]:
    """Los riesgos y los umbrales que no se pudieron mirar por falta del dato.

    Sin la segunda lista, «Ninguno de los umbrales del modelo se dispara» salía con
    la deuda/capital, la cobertura y la valoración frente a su historia sin
    calcular: un umbral sin dato no se dispara, pero tampoco se ha comprobado
    (revisión 12, visual)."""
    risks = []
    sin_comprobar: list[str] = []
    latest_ratio = ratios[-1] if ratios else {}

    d_e = latest_ratio.get("debt_to_equity")
    sin_lectura = _deuda_capital_sin_lectura(latest_ratio)
    if sin_lectura:
        # Comprobado, y es un riesgo: con el cociente en negativo, MCD salía sin
        # riesgos y sin nada «sin comprobar» (revisión del 24 dic).
        risks.append(
            {
                "type": "Patrimonio negativo",
                "severity": "alto",
                "evidence": _frase(sin_lectura),
                "why": ("No queda colchón contable: lo que debe se apoya solo en la caja que genere. Pasa por "
                        "pérdidas acumuladas o por recompras con deuda; mira cuál de las dos es."),
            }
        )
    elif d_e is None:
        sin_comprobar.append("deuda/capital")
    if d_e is not None and d_e > 2:
        risks.append(
            {
                "type": "Apalancamiento",
                "severity": "alto" if d_e > 3 else "medio",
                "evidence": f"Deuda/capital de {frente('debt_to_equity', d_e)}",
                "why": "Una subida de tipos o una caída de resultados aprieta mucho más rápido.",
            }
        )

    coverage = latest_ratio.get("interest_coverage")
    if coverage is None:
        sin_comprobar.append("cobertura de intereses")
    if coverage is not None and coverage < 3:
        risks.append(
            {
                "type": "Cobertura de intereses",
                "severity": "alto" if coverage < 1.5 else "medio",
                "evidence": f"El EBIT cubre {frente('interest_coverage', coverage)}× los intereses",
                "why": "Poco margen para absorber un año malo sin tensiones financieras.",
            }
        )

    margin_trend = _trend([r.get("operating_margin") for r in ratios])
    if margin_trend is None:
        sin_comprobar.append(_TENDENCIA_MARGEN)
    if margin_trend == "deteriorándose":
        risks.append(
            {
                "type": "Compresión de márgenes",
                "severity": "medio",
                "evidence": "El margen operativo viene cayendo en el periodo analizado",
                "why": "Suele indicar presión competitiva o pérdida de poder de fijación de precios.",
            }
        )

    growth = growth_summary(periods)
    if growth.get("revenue_cagr") is None:
        sin_comprobar.append("crecimiento de los ingresos")
    if growth.get("revenue_cagr") is not None and growth["revenue_cagr"] < 0:
        risks.append(
            {
                "type": "Ingresos en contracción",
                "severity": "alto",
                "evidence": f"CAGR de ingresos {frente('revenue_cagr', growth['revenue_cagr'])} a {growth['years']} años",
                "why": "Un múltiplo bajo sobre un negocio que encoge no es una ganga.",
            }
        )

    cheapness = valuation.get("cheapness_score")
    if cheapness is None:
        sin_comprobar.append(_VALORACION_HISTORICA)
    if cheapness is not None and cheapness < 0.25:
        risks.append(
            {
                "type": "Valoración exigente",
                "severity": "medio",
                "evidence": "Cotiza en la parte alta de su rango histórico de múltiplos",
                "why": "Deja poco margen de error: exige que se cumpla el escenario optimista.",
            }
        )

    drawdown = ((risk or {}).get("max_drawdown") or {}).get("max_drawdown")
    if drawdown is None:
        sin_comprobar.append("máxima caída del último año")
    if drawdown is not None and drawdown < -0.35:
        risks.append(
            {
                "type": "Volatilidad histórica",
                "severity": "medio",
                "evidence": f"Máxima caída del {frente('max_drawdown', drawdown)} en el último año",
                "why": "Dimensiona la posición contando con que puede repetirse.",
            }
        )

    risks.sort(key=lambda r: 0 if r["severity"] == "alto" else 1)
    return risks, sin_comprobar


# El calendario de resultados se pide a estos días vista (`routers/deep_dive.py`)
# y los filings son los últimos PRESENTADOS: la lista no mira a 6-18 meses, que
# es lo que prometía su rótulo encima de unos resultados a 24 días (revisión 12,
# visual). Se sirve con la lista (`catalysts_note`) para que la pantalla diga lo
# que hay en vez de prometer un plazo.
VENTANA_RESULTADOS_DIAS = 120
MAX_RESULTADOS = 4
MAX_FILINGS = 3
CALENDARIO = "calendario de resultados"
FILINGS = "documentos presentados ante la SEC"


def catalysts_sin_comprobar(earnings: list[dict] | None, filings: list[dict] | None) -> list[str]:
    """Las fuentes de la lista que no respondieron (None; una lista vacía es que
    no hay). Sin esto, con el calendario caído el informe decía «Resultados
    previstos en los próximos 120 días…» sobre una lista vacía y el prompt
    «Ninguno identificado»: un fallo convertido en «ninguno» (revisión 13)."""
    return [nombre for nombre, lista in ((CALENDARIO, earnings), (FILINGS, filings)) if lista is None]


def catalysts_note(sin_comprobar: list[str] | None = None) -> str:
    sin = sin_comprobar or []
    if CALENDARIO in sin and FILINGS in sin:
        return (
            "No se pudo consultar ni el calendario de resultados ni los documentos presentados ante la SEC: "
            "no se sabe qué hay por venir, que no es lo mismo que no haya nada."
        )
    if CALENDARIO in sin:
        return (
            f"Los {MAX_FILINGS} últimos documentos presentados ante la SEC. No se pudo consultar el calendario "
            f"de resultados: si hay resultados en los próximos {VENTANA_RESULTADOS_DIAS} días, no están aquí."
        )
    if FILINGS in sin:
        return (
            f"Resultados previstos en los próximos {VENTANA_RESULTADOS_DIAS} días (calendario). No se pudo "
            "consultar la lista de documentos presentados ante la SEC: los últimos no están aquí."
        )
    return (
        f"Resultados previstos en los próximos {VENTANA_RESULTADOS_DIAS} días (calendario) "
        f"y los {MAX_FILINGS} últimos documentos presentados ante la SEC."
    )


def catalysts_section(
    earnings: list[dict] | None, filings: list[dict] | None, events: list[dict]
) -> list[dict]:
    """Fechas a vigilar sacadas de datos, no de opinión: los resultados previstos
    (`earnings`, ya acotados a `VENTANA_RESULTADOS_DIAS`) y los últimos filings.
    None es una fuente que no respondió (`catalysts_sin_comprobar` la nombra)."""
    catalysts = []
    for event in (earnings or [])[:MAX_RESULTADOS]:
        catalysts.append(
            {
                "type": "Resultados",
                "when": event.get("date"),
                "detail": (
                    # El BPA con los decimales de un precio: 0,0042 salía «0,00» (revisión 5).
                    f"Publicación de resultados"
                    + (f" · BPA estimado {fmt_precio(event['eps_estimate'])}" if event.get("eps_estimate") is not None else "")
                ),
                "source": "calendario",
            }
        )
    for filing in (filings or [])[:MAX_FILINGS]:
        catalysts.append(
            {
                "type": filing.get("type"),
                "when": filing.get("filed_at"),
                "detail": "Documento presentado ante la SEC",
                "source": "edgar",
                "url": filing.get("url"),
            }
        )
    for event in events[:5]:
        if event.get("category") == "irrelevante_para_la_tesis":
            continue
        catalysts.append(
            {
                "type": event.get("category", "").replace("_", " "),
                "when": None,
                "detail": event.get("headline"),
                "source": "noticias (clasificado por IA)",
            }
        )
    return catalysts


def trimestre_posterior(periods: list[dict], quarters: list[dict] | None) -> dict:
    """El último trimestre publicado, si cierra después del último ejercicio
    anual: lo que la lectura conjunta lee además del ejercicio (decisión de
    Victor, 30 nov). Antes el recuadro verde convivía sin decirlo con un
    trimestre que invalidaba la tesis en «Qué cambió» (revisión 12, visual).

    `estado`: «posterior» (con sus cifras), «ninguno_posterior» (el último
    trimestre es del ejercicio o anterior) o «sin_trimestres» (la fuente no trae
    trimestres: no se sabe si hay uno después, y se dice)."""
    if not quarters:
        return {"estado": "sin_trimestres"}
    q = quarters[-1]
    fin_anual = (periods[-1] if periods else {}).get("end_date")
    if fin_anual and q.get("end_date") and str(q["end_date"]) <= str(fin_anual):
        return {"estado": "ninguno_posterior"}
    previo = mismo_trimestre_un_ano_antes(quarters)
    ingresos, ingresos_antes = q.get("revenue"), (previo or {}).get("revenue")
    return {
        "estado": "posterior",
        "periodo": q.get("periodo") or q.get("end_date"),
        "periodo_fin": q.get("end_date"),
        "publicado": q.get("filed_at"),
        # Frente al MISMO trimestre del año anterior: frente al anterior sería
        # leer la estacionalidad como tendencia.
        "revenue_yoy": (ingresos / ingresos_antes - 1
                        if ingresos is not None and ingresos_antes is not None and ingresos_antes > 0 else None),
        "operating_margin": _div(q.get("operating_income"), ingresos),
    }


def build_verdict(
    signal: dict | None, valuation: dict, growth: dict, debt: dict, margins: dict,
    trimestre: dict | None = None,
) -> dict:
    """Veredicto sintetizado: qué dicen los datos en conjunto.

    NO es una orden de compra. Es la lectura conjunta con sus condiciones y,
    sobre todo, con lo que la invalidaría — que es la parte que un informe de
    analista suele enterrar y aquí va explícita.

    Reglas de la postura (decisión de Victor, 30 nov):
    - Sale del recuento de lo comprobado: «constructiva» con dos o más a favor
      que en contra; «cautelosa», al revés; si no, «mixta».
    - Con alguna comprobación sin dato (`sin_comprobar`), no puede ser
      «constructiva»: queda en «mixta» y lo dice (`stance_motivo`). Ante la duda,
      no se pinta de verde. «Cautelosa» no se suaviza por lo que falta.
    - El último trimestre publicado después del ejercicio (`trimestre`, de
      `trimestre_posterior`) solo resta: unos ingresos por debajo del mismo
      trimestre del año anterior van en contra, y un margen que ya no llega al
      que la lectura anual cuenta a favor, también. Un trimestre bueno no basta
      para una lectura favorable (puede ser estacional); uno malo sí para avisar.
    - El DCF precargado NO entra: es un rango con supuestos, no un dato.
    - Lo que no se aplica (el Altman Z de una financiera) no cuenta ni falta:
      va en `no_aplica`, con su motivo.
    """
    positives, negatives = [], []
    # Lo que la lectura mira y no pudo comprobar por falta del dato. Sin esto, la
    # lista de «en contra» vacía se escribía «sin señales de alarma en los datos»
    # con la valoración frente a su historia, la cobertura de intereses y el
    # Altman Z sin calcular: «no se pudo comprobar» se leía «nada en contra»
    # (revisión 12, visual).
    sin_comprobar: list[str] = []
    no_aplica: list[dict] = []

    cheapness = valuation.get("cheapness_score")
    if cheapness is None:
        sin_comprobar.append(_VALORACION_HISTORICA)
    else:
        if cheapness >= 0.65:
            positives.append("cotiza por debajo de su valoración histórica habitual")
        elif cheapness <= 0.35:
            negatives.append("cotiza por encima de su valoración histórica habitual")

    revenue_cagr = growth.get("revenue_cagr")
    if revenue_cagr is None:
        sin_comprobar.append("crecimiento de los ingresos")
    else:
        if revenue_cagr > 0.08:
            positives.append(f"ingresos creciendo al {frente('revenue_cagr', revenue_cagr)} anual")
        elif revenue_cagr < 0:
            negatives.append("ingresos en contracción")

    operating = (margins.get("current") or {}).get("operating_margin")
    if operating is None:
        sin_comprobar.append("margen operativo")
    elif operating > MARGEN_SOLIDO:
        # Anual y de qué ejercicio: «margen operativo del 21,0 %» a secas se leía
        # como el de hoy junto a un trimestre al 12,0 % en «Qué cambió».
        positives.append(
            f"margen operativo anual del {frente('operating_margin', operating)}"
            f"{_del_ejercicio(margins.get('ejercicio'))}"
        )
    trend = (margins.get("trends") or {}).get("operating_margin")
    if trend is None and operating is not None:
        sin_comprobar.append(_TENDENCIA_MARGEN)
    if trend == "deteriorándose":
        negatives.append("márgenes en deterioro")

    # El último trimestre, si se publicó después del ejercicio: solo resta.
    if trimestre and trimestre.get("estado") == "posterior":
        cual = f"del trimestre {trimestre.get('periodo')}"
        yoy = trimestre.get("revenue_yoy")
        if yoy is None:
            sin_comprobar.append(f"ingresos {cual} frente al mismo trimestre del año anterior")
        elif yoy < 0 and not (revenue_cagr is not None and revenue_cagr < 0):
            # Con los ingresos anuales ya en contracción, el trimestre lo confirma:
            # no se cuenta dos veces.
            negatives.append(
                f"ingresos {cual} por debajo de los del mismo trimestre del año anterior "
                f"({fmt_pct(yoy, signo=True)})"
            )
        if operating is not None and operating > MARGEN_SOLIDO:
            margen_q = trimestre.get("operating_margin")
            if margen_q is None:
                sin_comprobar.append(f"margen operativo {cual}")
            elif margen_q <= MARGEN_SOLIDO:
                negatives.append(
                    f"margen operativo {cual} del {frente('operating_margin', margen_q)}, que ya no supera el "
                    f"{fmt_pct(MARGEN_SOLIDO, 0)} que la lectura anual cuenta a favor"
                )

    coverage = debt.get("interest_coverage")
    if coverage is None:
        sin_comprobar.append("cobertura de intereses")
    else:
        if coverage > 8:
            positives.append("balance sin tensión por intereses")
        elif coverage < 3:
            negatives.append(f"cobertura de intereses ajustada ({frente('interest_coverage', coverage)}×)")

    altman = debt.get("altman_z") or {}
    if altman.get("aplica") is False:
        # Una financiera: la Z no es ni riesgo ni dato que falta (M16; decisión
        # de Victor, 30 nov). Antes un banco salía «Altman Z en zona de riesgo».
        no_aplica.append({"comprobacion": "Altman Z", "motivo": altman.get("motivo") or "no aplica"})
    elif altman.get("zone") is None:
        sin_comprobar.append("Altman Z")
    elif altman.get("zone") == "riesgo":
        negatives.append("Altman Z en zona de riesgo")

    por_recuento = (
        "constructiva" if len(positives) > len(negatives) + 1
        else "cautelosa" if len(negatives) > len(positives) + 1
        else "mixta"
    )
    stance, stance_motivo = por_recuento, None
    if por_recuento == "constructiva" and sin_comprobar:
        stance = "mixta"
        stance_motivo = (
            f"Lo comprobado apunta en dirección favorable, pero no se pudo comprobar {_lista(sin_comprobar)}: con "
            "una comprobación clave sin dato, la lectura no es constructiva."
        )

    return {
        "stance": stance,
        # La que daría el recuento solo; distinta de `stance` cuando lo que falta
        # la rebaja (ver `stance_motivo`).
        "stance_por_recuento": por_recuento,
        "stance_motivo": stance_motivo,
        "positives": positives,
        "negatives": negatives,
        "sin_comprobar": sin_comprobar,
        "no_aplica": no_aplica,
        "trimestre": trimestre,
        "quant_label": (signal or {}).get("label"),
        "quant_score": (signal or {}).get("score"),
        "summary": _verdict_summary(stance, positives, negatives, sin_comprobar, stance_motivo, no_aplica),
        # De qué sale la lectura y qué no entra en ella: el informe lee ejercicios
        # anuales, y su recuadro verde convivía sin decirlo con un DCF muy por
        # debajo del precio y con un trimestre que invalidaba la tesis (revisión
        # 12, visual).
        "alcance": _alcance(margins.get("ejercicio"), trimestre),
        "what_would_change_it": _invalidators(positives, negatives),
        "disclaimer": (
            "Lectura conjunta de los datos, no una recomendación de compra o "
            "venta. Qué hacer depende de tu cartera, horizonte y tolerancia al "
            "riesgo, que el modelo no conoce. Un informe favorable sobre una "
            "empresa excelente sigue pudiendo ser una mala compra al precio "
            "equivocado."
        ),
    }


def _verdict_summary(
    stance: str, positives: list[str], negatives: list[str], sin_comprobar: list[str] | None = None,
    stance_motivo: str | None = None, no_aplica: list[dict] | None = None,
) -> str:
    sin_comprobar = sin_comprobar or []
    falta = f" Sin comprobar por falta de datos: {_lista(sin_comprobar)}." if sin_comprobar else ""
    no = "".join(f" {x['comprobacion']}: {x['motivo']}." for x in no_aplica or [])
    if not positives and not negatives:
        return "Datos insuficientes para una lectura conjunta." + falta + no
    pos = "; ".join(positives) or "sin factores claramente favorables"
    # «Sin señales de alarma» solo si se pudo mirar todo: con algo sin comprobar,
    # lo que se sabe es que nada de lo comprobado está en contra.
    neg = "; ".join(negatives) or (
        "nada entre lo que se pudo comprobar" if sin_comprobar else "sin señales de alarma en los datos"
    )
    frame = {
        "constructiva": "Los datos apuntan en dirección favorable",
        "cautelosa": "Los datos invitan a la cautela",
        "mixta": "Los datos dan una lectura mixta",
    }[stance]
    if stance_motivo:
        # Rebajada por lo que falta: lo dice antes que nada, no en letra pequeña.
        frame = "Lectura mixta: lo comprobado apunta en dirección favorable, pero faltan comprobaciones clave"
    return f"{frame}. A favor: {pos}. En contra: {neg}.{falta}{no}"


def _alcance(ejercicio, trimestre: dict | None = None) -> str:
    cual = f"ejercicio anual {ejercicio}" if ejercicio else "último ejercicio anual"
    estado = (trimestre or {}).get("estado")
    if estado == "posterior":
        de_que = (f"Lectura del {cual}, del trimestre {trimestre.get('periodo')} (publicado después; solo puede "
                  "restar) y de la valoración frente a su propia historia.")
    elif estado == "ninguno_posterior":
        de_que = (f"Lectura del {cual} y de la valoración frente a su propia historia; no hay ningún trimestre "
                  "publicado después de ese ejercicio.")
    else:
        de_que = (f"Lectura del {cual} y de la valoración frente a su propia historia; la fuente no trae "
                  "trimestres, así que no se sabe si hay alguno publicado después.")
    return f"{de_que} El DCF precargado de más abajo no entra en ella: es un rango con supuestos, no un dato."


def _invalidators(positives: list[str], negatives: list[str]) -> list[str]:
    """Qué observaciones futuras romperían esta lectura."""
    checks = [
        "Dos trimestres seguidos de caída del margen operativo.",
        "Que el crecimiento de ingresos se vuelva negativo de forma sostenida.",
        "Un salto del apalancamiento o una caída de la cobertura de intereses por debajo de 3×.",
        "Que el flujo de caja libre pase a negativo sin una explicación de inversión clara.",
    ]
    if any("valoración histórica habitual" in p for p in positives):
        checks.append(
            "Que el múltiplo bajo se explique por un deterioro estructural del "
            "negocio y no por pesimismo temporal — el clásico value trap."
        )
    return checks


def assemble(
    symbol: str,
    profile: dict,
    financials: dict,
    valuation: dict,
    quote: dict | None,
    risk: dict | None,
    signal: dict | None,
    earnings: list[dict] | None,
    filings: list[dict] | None,
    events: list[dict],
    dcf: dict | None,
) -> dict:
    """Informe completo. Función pura: nada aquí toca la red. `earnings` o
    `filings` a None: esa fuente no respondió (no es que no haya)."""
    periods = financials.get("periods", [])
    ratios = financials.get("ratios") or derive_ratio_series(periods)

    business = business_section(periods, profile)
    growth = growth_section(periods)
    margins = margins_section(ratios)
    # Del sector del perfil: en una financiera la Z de Altman no se aplica (M16).
    financiera = es_financiera(profile.get("sector"), profile.get("industry"))
    debt = debt_section(periods, ratios, profile.get("market_cap"), financiera)
    cash_flow = cash_flow_section(periods, ratios)
    risks, riesgos_sin_comprobar = _riesgos(periods, ratios, risk, valuation)
    catalizadores_sin = catalysts_sin_comprobar(earnings, filings)

    return {
        "symbol": symbol,
        "generated_at": None,  # lo pone el router
        "price": (quote or {}).get("price"),
        "business": business,
        "growth": growth,
        "margins": margins,
        "debt": debt,
        "cash_flow": cash_flow,
        "valuation": valuation,
        "dcf": dcf,
        "quant_signal": signal,
        "risk_metrics": risk,
        "risks": risks,
        "riesgos_sin_comprobar": riesgos_sin_comprobar,
        "catalysts": catalysts_section(earnings, filings, events),
        "catalysts_note": catalysts_note(catalizadores_sin),
        "catalysts_sin_comprobar": catalizadores_sin,
        "verdict": build_verdict(signal, valuation, growth, debt, margins,
                                 trimestre_posterior(periods, financials.get("quarters"))),
        # Las fronteras con que el informe escribe cada cifra (`UMBRALES`).
        "umbrales": {clave: list(lista) for clave, lista in UMBRALES.items()},
        "data_sources": {
            "financials": financials.get("source"),
            "quote": (quote or {}).get("source"),
            "as_of": financials.get("as_of"),
        },
        "computed_by": "app",  # todo lo anterior sale de cálculos, no del LLM
    }
