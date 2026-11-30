"""Tests del informe de analista y de la valoración contra su propia historia."""

from datetime import date, timedelta

import pytest

from app.analysis.deep_dive import (
    build_verdict,
    cash_flow_section,
    debt_section,
    growth_section,
    margins_section,
    risks_section,
)
from app.analysis.fundamentals import derive_ratio_series
from app.analysis.valuation_history import (
    historical_multiples,
    percentile_rank,
    valuation_vs_history,
)


def _periods(n=6, revenue0=1000.0, growth=0.10, margin=0.20, eps0=2.0):
    out = []
    for i in range(n):
        revenue = revenue0 * (1 + growth) ** i
        out.append(
            {
                "fiscal_year": str(2018 + i),
                "end_date": f"{2018 + i}-12-31",
                "revenue": revenue,
                "gross_profit": revenue * 0.5,
                "operating_income": revenue * margin,
                "net_income": revenue * margin * 0.75,
                "eps_diluted": eps0 * (1 + growth) ** i,
                "equity": revenue * 0.8,
                "total_assets": revenue * 2,
                "total_liabilities": revenue * 1.2,
                "current_assets": revenue * 0.6,
                "current_liabilities": revenue * 0.3,
                "long_term_debt": revenue * 0.4,
                "short_term_debt": revenue * 0.1,
                "cash": revenue * 0.2,
                "retained_earnings": revenue * 0.5,
                "interest_expense": revenue * 0.02,
                "cfo": revenue * margin * 0.9,
                "capex": revenue * 0.05,
                "shares_outstanding": 100.0,
            }
        )
    return out


def _bars(start: date, days: int, price0: float, drift: float = 0.0):
    return [
        {"ts": (start + timedelta(days=i)).isoformat(), "close": price0 * (1 + drift) ** i}
        for i in range(days)
    ]


# ---------------------------------------------------------------------------
# Valoración contra su propia historia
# ---------------------------------------------------------------------------


def test_percentil_calculado_a_mano():
    valores = [10.0, 20.0, 30.0, 40.0]
    assert percentile_rank(valores, 5.0) == pytest.approx(0.0)
    assert percentile_rank(valores, 35.0) == pytest.approx(0.75)
    assert percentile_rank(valores, 50.0) == pytest.approx(1.0)
    # Empate: cuenta como medio.
    assert percentile_rank(valores, 20.0) == pytest.approx(0.375)


def test_serie_historica_de_multiplos():
    periods = _periods(6)
    filings = [{"type": "10-K", "filed_at": f"{2019 + i}-02-15"} for i in range(6)]
    bars = _bars(date(2019, 1, 1), 1800, 40.0, drift=0.0005)
    series = historical_multiples(periods, filings, bars, years=10)

    assert len(series["pe"]) >= 12  # una muestra por mes
    assert all(p["value"] > 0 for p in series["pe"])
    assert all(p["value"] > 0 for p in series["pb"])


def test_multiplos_omiten_eps_negativo():
    periods = _periods(6)
    for p in periods:
        p["eps_diluted"] = -1.0  # empresa en pérdidas
    filings = [{"type": "10-K", "filed_at": f"{2019 + i}-02-15"} for i in range(6)]
    series = historical_multiples(periods, filings, _bars(date(2019, 1, 1), 1500, 40.0), 10)
    assert series["pe"] == []  # un P/E negativo no es un múltiplo, es ruido


def test_precio_alto_hoy_cae_en_percentil_caro():
    periods = _periods(6)
    filings = [{"type": "10-K", "filed_at": f"{2019 + i}-02-15"} for i in range(6)]
    bars = _bars(date(2019, 1, 1), 1800, 40.0)  # precio plano durante la historia

    # Precio actual muy por encima de su rango → poco "barato".
    caro = valuation_vs_history(periods, filings, bars, current_price=500.0)
    assert caro["multiples"]["pe"]["available"] is True
    assert caro["cheapness_score"] < 0.3
    assert "parte alta" in caro["reading"]

    barato = valuation_vs_history(periods, filings, bars, current_price=5.0)
    assert barato["cheapness_score"] > 0.7
    assert "parte baja" in barato["reading"]


def test_serie_corta_no_publica_rango():
    periods = _periods(2)
    filings = [{"type": "10-K", "filed_at": "2019-02-15"}]
    bars = _bars(date(2019, 1, 1), 120, 40.0)  # ~4 meses
    result = valuation_vs_history(periods, filings, bars, current_price=40.0)
    assert result["multiples"]["pe"]["available"] is False
    assert "mínimo" in result["multiples"]["pe"]["reason"]


def test_advierte_del_value_trap():
    result = valuation_vs_history(_periods(6), [], _bars(date(2019, 1, 1), 1500, 40.0), 40.0)
    texto = " ".join(result["caveats"])
    assert "declive estructural" in texto
    assert "infravalorada" in texto


# ---------------------------------------------------------------------------
# Secciones del informe
# ---------------------------------------------------------------------------


def test_crecimiento_detecta_aceleracion():
    # Crecimiento uniforme del 10 %: 3A y 5A coinciden → estable.
    growth = growth_section(_periods(6, growth=0.10))
    assert growth["revenue_cagr"] == pytest.approx(0.10, abs=1e-6)
    assert growth["revenue_cagr_3y"] == pytest.approx(0.10, abs=1e-6)
    assert growth["acceleration"] == "estable"
    assert "crecimiento moderado" in growth["reading"]


def test_crecimiento_negativo_se_llama_por_su_nombre():
    growth = growth_section(_periods(6, growth=-0.08))
    assert growth["revenue_cagr"] < 0
    assert "contracción" in growth["reading"]


def test_margenes_detectan_deterioro():
    periods = _periods(8)
    # Márgenes que caen a lo largo del tiempo.
    for i, p in enumerate(periods):
        p["operating_income"] = p["revenue"] * (0.30 - i * 0.03)
    ratios = derive_ratio_series(periods)
    margins = margins_section(ratios)
    assert margins["trends"]["operating_margin"] == "deteriorándose"


def test_margenes_estables_no_dan_falsa_alarma():
    ratios = derive_ratio_series(_periods(8, margin=0.20))
    assert margins_section(ratios)["trends"]["operating_margin"] == "estable"


def test_deuda_reporta_cobertura_y_zona():
    periods = _periods(6)
    ratios = derive_ratio_series(periods)
    debt = debt_section(periods, ratios, market_cap=5000.0)
    assert debt["interest_coverage"] is not None
    assert debt["altman_z"]["score"] is not None
    assert "cobertura de intereses" in debt["reading"]


def test_el_crecimiento_dice_su_ventana_real():
    """V18: «Ingresos 5A: 10 %» con dos ejercicios. Con dos, el CAGR es de un año,
    la lectura lo dice y marca que la ventana es corta; sin una ventana más larga
    que 3 años no hay aceleración que medir."""
    corto = growth_section(_periods(2))
    assert corto["years"] == 1 and corto["ventana_nominal"] == 5
    assert "anual a 1 año; ventana corta: la completa es de 5" in corto["reading"]
    assert corto["acceleration"] is None
    cuatro = growth_section(_periods(4))
    assert cuatro["years"] == 3 and cuatro["acceleration"] is None  # 3A contra 3A: nada que comparar
    completo = growth_section(_periods(8))
    assert completo["years"] == 5 and "anual a 5 años)" in completo["reading"]
    assert completo["acceleration"] is not None


def test_deuda_neta_sin_ratios_no_dice_sin_datos():
    """V11: la sección decía «Sin datos de endeudamiento» y, al lado, «Deuda neta
    500 M». Con deuda y caja pero sin patrimonio ni intereses (no hay ratios), se
    dice lo que hay y lo que falta."""
    periodos = [{"fiscal_year": "2025", "end_date": "2025-12-31", "long_term_debt": 600.0,
                 "short_term_debt": 0.0, "cash": 100.0}]
    deuda = debt_section(periodos, derive_ratio_series(periodos), market_cap=None)
    assert deuda["net_debt"] == 500.0
    assert deuda["reading"] == ("Deuda neta disponible; faltan deuda/capital, cobertura de intereses y Altman Z.")


def test_sin_ningun_dato_de_deuda_si_dice_sin_datos():
    periodos = [{"fiscal_year": "2025", "end_date": "2025-12-31", "revenue": 1000.0}]
    deuda = debt_section(periodos, derive_ratio_series(periodos), market_cap=None)
    assert deuda["reading"] == "Sin datos de endeudamiento."


def test_con_ratios_nombra_solo_lo_que_falta():
    periods = _periods(6)
    ratios = derive_ratio_series(periods)
    deuda = debt_section(periods, ratios, market_cap=None)  # sin capitalización no hay Altman Z
    assert deuda["altman_z"]["score"] is None
    assert deuda["reading"].startswith("Deuda/capital") and deuda["reading"].endswith("; falta Altman Z.")


def test_la_deuda_parcial_se_dice_como_en_el_analisis():
    """Ronda 2: una pata de deuda ausente cuenta como cero y se dice cuál."""
    periodos = [{"fiscal_year": "2025", "end_date": "2025-12-31", "long_term_debt": 600.0,
                 "short_term_debt": None, "cash": 100.0}]
    deuda = debt_section(periodos, derive_ratio_series(periodos), market_cap=None)
    assert deuda["deuda_parcial"] == ["short_term_debt"]
    assert "deuda a corto plazo" in deuda["reading"] and "subestimada" in deuda["reading"]


def test_flujo_de_caja_calcula_conversion():
    periods = _periods(6)
    ratios = derive_ratio_series(periods)
    cash = cash_flow_section(periods, ratios)
    latest = cash["current"]
    # CFO = ingresos×0.20×0.9 = 0.18·R; capex = 0.05·R → FCF = 0.13·R
    # Beneficio neto = 0.15·R → conversión = 0.13/0.15 ≈ 0.867
    assert latest["fcf_conversion"] == pytest.approx(0.13 / 0.15, rel=1e-6)
    assert latest["capex_intensity"] == pytest.approx(0.05, rel=1e-6)


def test_fcf_negativo_se_declara():
    periods = _periods(3)
    for p in periods:
        p["capex"] = p["revenue"] * 2  # capex desmedido
    cash = cash_flow_section(periods, derive_ratio_series(periods))
    assert cash["current"]["fcf"] < 0
    assert "consume caja" in cash["reading"]


# ---------------------------------------------------------------------------
# Riesgos y veredicto
# ---------------------------------------------------------------------------


def test_riesgos_detectan_apalancamiento_y_ordenan_por_gravedad():
    periods = _periods(6)
    for p in periods:
        p["long_term_debt"] = p["equity"] * 4  # muy apalancada
        p["interest_expense"] = p["operating_income"] * 0.9  # cobertura ~1.1×
    ratios = derive_ratio_series(periods)
    risks = risks_section(periods, ratios, None, {"cheapness_score": 0.5})

    tipos = {r["type"] for r in risks}
    assert "Apalancamiento" in tipos
    assert "Cobertura de intereses" in tipos
    assert risks[0]["severity"] == "alto"  # los graves van primero
    assert all(r["evidence"] and r["why"] for r in risks)


def test_empresa_sana_no_genera_riesgos_falsos():
    periods = _periods(6)
    for p in periods:
        p["long_term_debt"] = p["equity"] * 0.1
        p["short_term_debt"] = 0.0
        p["interest_expense"] = p["operating_income"] * 0.02
    ratios = derive_ratio_series(periods)
    risks = risks_section(periods, ratios, None, {"cheapness_score": 0.5})
    assert risks == []


def test_valoracion_exigente_es_un_riesgo():
    ratios = derive_ratio_series(_periods(6))
    risks = risks_section(_periods(6), ratios, None, {"cheapness_score": 0.1})
    assert any(r["type"] == "Valoración exigente" for r in risks)


def test_veredicto_constructivo_cuando_los_datos_acompanan():
    verdict = build_verdict(
        signal={"label": "favorable", "score": 1.2},
        valuation={"cheapness_score": 0.8},
        growth={"revenue_cagr": 0.12},
        debt={"interest_coverage": 12.0, "altman_z": {"zone": "segura"}},
        margins={"current": {"operating_margin": 0.25}, "trends": {"operating_margin": "estable"}},
    )
    assert verdict["stance"] == "constructiva"
    assert len(verdict["positives"]) > len(verdict["negatives"])


def test_veredicto_cauteloso_con_datos_malos():
    verdict = build_verdict(
        signal={"label": "desfavorable", "score": -1.1},
        valuation={"cheapness_score": 0.15},
        growth={"revenue_cagr": -0.05},
        debt={"interest_coverage": 1.2, "altman_z": {"zone": "riesgo"}},
        margins={
            "current": {"operating_margin": 0.03},
            "trends": {"operating_margin": "deteriorándose"},
        },
    )
    assert verdict["stance"] == "cautelosa"
    assert "contracción" in " ".join(verdict["negatives"])


def test_veredicto_no_es_una_orden_de_compra():
    verdict = build_verdict(
        None, {"cheapness_score": 0.9}, {"revenue_cagr": 0.2},
        {"interest_coverage": 20.0}, {"current": {"operating_margin": 0.3}, "trends": {}},
    )
    # Ni la postura ni el resumen usan lenguaje de orden.
    assert verdict["stance"] in {"constructiva", "cautelosa", "mixta"}
    texto = (verdict["summary"] + verdict["disclaimer"]).lower()
    assert "no una recomendación de compra o venta" in texto
    # Y advierte del error clásico: buena empresa ≠ buena compra a cualquier precio.
    assert "mala compra al precio equivocado" in texto
    # Y siempre viaja con lo que la invalidaría.
    assert len(verdict["what_would_change_it"]) >= 4


def test_veredicto_incluye_el_value_trap_si_parece_barata():
    verdict = build_verdict(
        None, {"cheapness_score": 0.85}, {"revenue_cagr": 0.05},
        {"interest_coverage": 10.0}, {"current": {"operating_margin": 0.2}, "trends": {}},
    )
    assert any("value trap" in c for c in verdict["what_would_change_it"])


def test_el_prompt_del_informe_da_a_la_ia_la_ventana_real():
    """El modelo recibía «CAGR ingresos 5A» con cualquier historia: redactaba
    sobre una ventana que no existía."""
    from app.routers.deep_dive import _narrative_prompt

    texto = _narrative_prompt("ACME", {"growth": {"years": 2, "revenue_cagr": 0.1, "eps_cagr": 0.1, "fcf_cagr": None}})
    assert "CAGR ingresos 2A" in texto and "CAGR BPA 2A" in texto and "5A" not in texto


# ---------------------------------------------------------------------------
# Revisión 12 (visual): lo que no se pudo comprobar, lo anual y las fechas
# ---------------------------------------------------------------------------


def test_lo_que_no_se_pudo_comprobar_no_se_lee_como_nada_en_contra():
    """El recuadro verde decía «En contra: sin señales de alarma en los datos» sin
    valoración frente a su historia, sin cobertura de intereses y sin Altman Z:
    «no se pudo comprobar» se leía como «nada en contra»."""
    verdict = build_verdict(
        None, {"cheapness_score": None}, {"revenue_cagr": 0.10},
        {"interest_coverage": None, "altman_z": {"score": None, "zone": None}},
        {"current": {"operating_margin": 0.21}, "trends": {"operating_margin": None}, "ejercicio": "2025"},
    )
    # Con algo sin comprobar ya no es «constructiva» (decisión de Victor, 30 nov):
    # ver `test_con_comprobaciones_sin_dato_la_postura_no_es_constructiva`.
    assert verdict["stance"] == "mixta" and verdict["stance_por_recuento"] == "constructiva"
    assert verdict["sin_comprobar"] == [
        "valoración frente a su historia", "tendencia del margen operativo", "cobertura de intereses", "Altman Z",
    ]
    assert "sin señales de alarma" not in verdict["summary"]
    assert "En contra: nada entre lo que se pudo comprobar." in verdict["summary"]
    assert verdict["summary"].endswith(
        "Sin comprobar por falta de datos: valoración frente a su historia, tendencia del margen "
        "operativo, cobertura de intereses y Altman Z."
    )
    # Con todo comprobado y nada en contra, sí se puede decir.
    completo = build_verdict(
        None, {"cheapness_score": 0.5}, {"revenue_cagr": 0.10},
        {"interest_coverage": 12.0, "altman_z": {"zone": "segura"}},
        {"current": {"operating_margin": 0.21}, "trends": {"operating_margin": "estable"}},
    )
    assert completo["sin_comprobar"] == []
    assert "En contra: sin señales de alarma en los datos." in completo["summary"]


def test_el_margen_del_informe_dice_que_es_anual_y_de_que_ejercicio():
    """«Margen operativo del 21,0 %: márgenes sólidos» no decía que era el del
    ejercicio, y «Qué cambió» enseñaba al lado un trimestre al 12,0 %."""
    margenes = margins_section(derive_ratio_series(_periods(6)))
    assert margenes["ejercicio"] == "2023"
    assert margenes["reading"].startswith("Margen operativo anual del 20,0 % (ejercicio 2023): márgenes sólidos")
    verdict = build_verdict(None, {}, {}, {}, margenes)
    assert "margen operativo anual del 20,0 % (ejercicio 2023)" in verdict["positives"]
    # Sin trimestres en los datos no se sabe si hay uno después, y se dice; el DCF
    # no entra (decisión de Victor, 30 nov).
    assert verdict["alcance"] == (
        "Lectura del ejercicio anual 2023 y de la valoración frente a su propia historia; la fuente no trae "
        "trimestres, así que no se sabe si hay alguno publicado después. El DCF precargado de más abajo no "
        "entra en ella: es un rango con supuestos, no un dato."
    )


def test_un_umbral_de_riesgo_sin_dato_no_cuenta_como_comprobado():
    """«Ninguno de los umbrales del modelo se dispara» con la deuda/capital, la
    cobertura y la valoración frente a su historia sin calcular."""
    from app.analysis.deep_dive import assemble

    periods = _periods(2)
    for p in periods:
        for clave in ("long_term_debt", "short_term_debt", "interest_expense", "equity"):
            p.pop(clave)
    informe = assemble("ACME", {}, {"periods": periods}, {"cheapness_score": None},
                       None, None, None, [], [], [], None)
    assert informe["risks"] == []
    assert informe["riesgos_sin_comprobar"] == [
        "deuda/capital", "cobertura de intereses", "tendencia del margen operativo",
        "valoración frente a su historia", "máxima caída del último año",
    ]


def test_los_catalizadores_dicen_su_ventana_y_si_ya_pasaron():
    """«Catalizadores próximos (6-18 meses)» encabezaba unos resultados a 24 días
    y los últimos filings, que ya se habían presentado."""
    from app.analysis.deep_dive import assemble
    from app.routers.deep_dive import NARRATIVE_SYSTEM, _narrative_prompt

    informe = assemble("ACME", {}, {"periods": []}, {}, None, None, None,
                       [{"date": "2026-10-06", "eps_estimate": 0.52}],
                       [{"type": "10-Q", "filed_at": "2026-08-01", "url": "https://example.com/q"}], [], None)
    assert informe["catalysts_note"] == (
        "Resultados previstos en los próximos 120 días (calendario) y los 3 últimos documentos presentados ante la SEC."
    )
    assert "6-18" not in NARRATIVE_SYSTEM
    texto = _narrative_prompt("ACME", informe)
    assert "Resultados (previsto el 6 oct 2026)" in texto
    assert "10-Q (presentado el 1 ago 2026)" in texto
    assert "CATALIZADORES PRÓXIMOS" not in texto


def test_el_prompt_de_la_ia_sabe_lo_que_no_se_comprobo():
    """La IA recibía «En contra: ninguno» con medio informe sin calcular."""
    from app.routers.deep_dive import _narrative_prompt

    verdict = build_verdict(None, {}, {"revenue_cagr": 0.10}, {}, {"current": {"operating_margin": 0.21}})
    texto = _narrative_prompt("ACME", {"verdict": verdict})
    assert "Sin comprobar por falta de datos (no cuentan ni a favor ni en contra): valoración frente a su historia" in texto
    assert "Alcance: Lectura del último ejercicio anual" in texto


def test_una_serie_sin_un_solo_punto_dice_que_dato_falta():
    """«Solo 0 observaciones (mínimo 12)» en el P/B decía que faltaba historia,
    cuando lo que faltaba era el patrimonio: el P/E tenía su serie."""
    periods = _periods(6)
    for p in periods:
        p.pop("equity")
    filings = [{"type": "10-K", "filed_at": f"{2019 + i}-02-15"} for i in range(6)]
    result = valuation_vs_history(periods, filings, _bars(date(2019, 1, 1), 1500, 40.0), 40.0)
    pb = result["multiples"]["pb"]
    assert pb["available"] is False and pb["n"] == 0
    assert pb["reason"] == (
        "Sin observaciones: a los ejercicios publicados en esas fechas les falta el patrimonio "
        "neto (positivo) o el número de acciones."
    )
    assert result["multiples"]["pe"]["available"] is True
    # Sin precios no es que falte un dato del ejercicio.
    sin_precios = valuation_vs_history(periods, filings, [], 40.0)
    assert sin_precios["multiples"]["pe"]["reason"].startswith("Sin observaciones: no hay histórico de precios")
    # Ni con precios de antes de cualquier ejercicio publicado.
    antes = valuation_vs_history(periods, filings, _bars(date(2010, 1, 1), 400, 40.0), 40.0)
    assert "aún no había ningún ejercicio publicado" in antes["multiples"]["pe"]["reason"]


# ---------------------------------------------------------------------------
# Decisiones de Victor (30 nov): la postura con lo que falta, el último
# trimestre, el DCF fuera, y el Altman Z de una financiera
# ---------------------------------------------------------------------------

_TODO_A_FAVOR = dict(
    signal=None, valuation={"cheapness_score": 0.8}, growth={"revenue_cagr": 0.12},
    debt={"interest_coverage": 12.0, "altman_z": {"zone": "segura", "aplica": True}},
    margins={"current": {"operating_margin": 0.25}, "trends": {"operating_margin": "estable"}, "ejercicio": "2023"},
)


def test_con_comprobaciones_sin_dato_la_postura_no_es_constructiva():
    """Antes la postura salía solo de lo comprobado: «constructiva» en verde con
    la valoración frente a su historia y la cobertura sin calcular. Ahora queda en
    «mixta» y dice por qué; «cautelosa» no se suaviza por lo que falta."""
    completo = build_verdict(**_TODO_A_FAVOR)
    assert completo["stance"] == "constructiva" and completo["stance_motivo"] is None

    sin_cobertura = build_verdict(**{**_TODO_A_FAVOR, "debt": {"interest_coverage": None,
                                                              "altman_z": {"zone": "segura", "aplica": True}}})
    assert sin_cobertura["stance_por_recuento"] == "constructiva"
    assert sin_cobertura["stance"] == "mixta"
    assert sin_cobertura["stance_motivo"] == (
        "Lo comprobado apunta en dirección favorable, pero no se pudo comprobar cobertura de intereses: con una "
        "comprobación clave sin dato, la lectura no es constructiva."
    )
    assert sin_cobertura["summary"].startswith(
        "Lectura mixta: lo comprobado apunta en dirección favorable, pero faltan comprobaciones clave. A favor:")

    cautelosa = build_verdict(
        None, {"cheapness_score": 0.1}, {"revenue_cagr": -0.05},
        {"interest_coverage": None, "altman_z": {"zone": "riesgo", "aplica": True}},
        {"current": {"operating_margin": 0.03}, "trends": {"operating_margin": "deteriorándose"}},
    )
    assert cautelosa["sin_comprobar"] == ["cobertura de intereses"]
    assert cautelosa["stance"] == "cautelosa" and cautelosa["stance_motivo"] is None


def _con_trimestres(revenue_q, margen_q, fin="2024-06-30", revenue_hace_un_ano=300.0):
    periods = _periods(6)  # ejercicios 2018–2023, cierre a 31 de diciembre
    trimestres = [
        {"end_date": "2023-06-30", "periodo": "2023-Q2", "revenue": revenue_hace_un_ano,
         "operating_income": revenue_hace_un_ano * 0.2, "filed_at": "2023-08-01"},
        {"end_date": "2023-12-31", "periodo": "2023-Q4", "revenue": 320.0, "operating_income": 64.0,
         "filed_at": "2024-02-15"},
        {"end_date": fin, "periodo": "2024-Q2", "revenue": revenue_q,
         "operating_income": None if margen_q is None else revenue_q * margen_q, "filed_at": "2024-08-01"},
    ]
    return periods, trimestres


def test_el_informe_lee_el_ultimo_trimestre_si_es_posterior_al_ejercicio():
    """El recuadro verde convivía sin decirlo con un trimestre que invalidaba la
    tesis (revisión 12, visual). Ahora el último trimestre publicado después del
    ejercicio entra en la lectura, y solo puede restar."""
    from app.analysis.deep_dive import trimestre_posterior

    periods, trimestres = _con_trimestres(270.0, 0.12)
    t = trimestre_posterior(periods, trimestres)
    assert t["estado"] == "posterior" and t["periodo"] == "2024-Q2"
    assert t["revenue_yoy"] == pytest.approx(-0.1) and t["operating_margin"] == pytest.approx(0.12)

    # Tres a favor (crecimiento, margen anual y cobertura) y nada en contra: constructiva.
    base = {**_TODO_A_FAVOR, "valuation": {"cheapness_score": 0.5}}
    assert build_verdict(**base)["stance"] == "constructiva"
    v = build_verdict(**{**base, "trimestre": t})
    assert v["negatives"] == [
        "ingresos del trimestre 2024-Q2 por debajo de los del mismo trimestre del año anterior (-10,0\u00a0%)",
        "margen operativo del trimestre 2024-Q2 del 12,0\u00a0%, que ya no supera el 15\u00a0% que la lectura "
        "anual cuenta a favor",
    ]
    # Con el trimestre, tres a favor y dos en contra: ya no llega a «constructiva».
    assert v["stance"] == "mixta" and v["stance_por_recuento"] == "mixta" and v["stance_motivo"] is None
    assert "del trimestre 2024-Q2 (publicado después; solo puede restar)" in v["alcance"]
    # Con los ingresos anuales ya en contracción, el trimestre no los cuenta dos veces.
    contraccion = build_verdict(**{**base, "growth": {"revenue_cagr": -0.02}, "trimestre": t})
    assert [n for n in contraccion["negatives"] if "ingresos" in n] == ["ingresos en contracción"]

    # Un trimestre bueno no suma: un trimestre puede ser estacional.
    bueno = build_verdict(**{**_TODO_A_FAVOR, "trimestre": trimestre_posterior(*_con_trimestres(400.0, 0.30))})
    assert bueno["positives"] == build_verdict(**_TODO_A_FAVOR)["positives"] and bueno["negatives"] == []
    # Sin el mismo trimestre de hace un año, sus ingresos quedan sin comprobar.
    huerfano = trimestre_posterior(periods, trimestres[1:])
    assert huerfano["revenue_yoy"] is None
    assert "ingresos del trimestre 2024-Q2 frente al mismo trimestre del año anterior" in build_verdict(
        **{**_TODO_A_FAVOR, "trimestre": huerfano})["sin_comprobar"]
    # Un trimestre del propio ejercicio (o anterior) no se lee dos veces.
    assert trimestre_posterior(periods, trimestres[:2]) == {"estado": "ninguno_posterior"}
    assert "no hay ningún trimestre publicado después de ese ejercicio" in build_verdict(
        **{**_TODO_A_FAVOR, "trimestre": {"estado": "ninguno_posterior"}})["alcance"]
    assert trimestre_posterior(periods, []) == {"estado": "sin_trimestres"}


def test_el_dcf_precargado_no_entra_en_la_postura():
    """Un DCF muy por debajo del precio no cambia la lectura conjunta: es un rango
    con supuestos. Se dice en el alcance."""
    from app.analysis.deep_dive import assemble

    periods = _periods(6)
    sin = assemble("ACME", {}, {"periods": periods}, {"cheapness_score": 0.8}, {"price": 100.0}, None, None,
                   [], [], [], None)
    con = assemble("ACME", {}, {"periods": periods}, {"cheapness_score": 0.8}, {"price": 100.0}, None, None,
                   [], [], [], {"disponible": True, "rango_global": {"min": 10.0, "max": 20.0}})
    assert con["verdict"] == sin["verdict"]
    assert "El DCF precargado de más abajo no entra en ella" in con["verdict"]["alcance"]


def test_el_altman_z_no_se_aplica_a_una_financiera():
    """M16: un banco salía «Altman Z en zona de riesgo» en la lectura conjunta; el
    aviso solo estaba en Salud. Ahora no cuenta ni falta: «no aplica»."""
    from app.analysis.deep_dive import assemble
    from app.analysis.health import es_financiera

    periods = _periods(6)
    for p in periods:  # un balance de banco: muchos activos, casi todo pasivo
        p["total_assets"], p["total_liabilities"] = p["revenue"] * 20, p["revenue"] * 19
    industrial = assemble("JPM", {"sector": "Technology", "market_cap": 1000.0}, {"periods": periods}, {},
                          None, None, None, [], [], [], None)
    assert industrial["debt"]["altman_z"]["zone"] == "riesgo"
    assert "Altman Z en zona de riesgo" in industrial["verdict"]["negatives"]

    banco = assemble("JPM", {"sector": "Financial Services", "market_cap": 1000.0}, {"periods": periods}, {},
                     None, None, None, [], [], [], None)
    z = banco["debt"]["altman_z"]
    assert z["aplica"] is False and z["score"] is None and z["zone"] is None
    assert z["motivo"].startswith("no aplica a financieras")
    v = banco["verdict"]
    assert "Altman Z" not in " ".join(v["negatives"]) and "Altman Z" not in v["sin_comprobar"]
    assert v["no_aplica"] == [{"comprobacion": "Altman Z", "motivo": z["motivo"]}]
    assert "Altman Z: no aplica a financieras" in v["summary"]
    assert "falta" not in banco["debt"]["reading"] and banco["debt"]["reading"].endswith(
        "El Altman Z no aplica a financieras.")

    assert es_financiera("Banking") and es_financiera(None, "Insurance - Life") and es_financiera("Financiero")
    assert es_financiera("Seguros") and es_financiera("Financials")
    assert es_financiera("Technology", "Semiconductors") is False
    assert es_financiera("Industrials", "Security & Protection Services") is False
    assert es_financiera(None, None) is None and es_financiera("", " ") is None


def test_el_prompt_de_la_ia_sabe_la_postura_rebajada_y_lo_que_no_aplica():
    from app.routers.deep_dive import _narrative_prompt

    v = build_verdict(**{**_TODO_A_FAVOR, "debt": {"interest_coverage": None, "altman_z": {
        "aplica": False, "motivo": "no aplica a financieras"}}})
    texto = _narrative_prompt("JPM", {"verdict": v})
    assert "postura mixta" in texto
    assert "Por qué no es constructiva: Lo comprobado apunta en dirección favorable" in texto
    assert "No aplica (ni a favor ni en contra ni sin comprobar): Altman Z (no aplica a financieras)" in texto
