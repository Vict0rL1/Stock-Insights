"""Una empresa que salió a bolsa en plena crisis no la cubre (revisión del 24 dic).

Con SPY en cartera, 2008 decía −55 %. Al añadir UNA acción de Visa (salió el 19 mar
2008) pasaba a −45 % y «cubre la cartera entera»: el tramo común empezaba en marzo y
se comparaba con el índice medido desde octubre de 2007."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.analysis.portfolio_risk import CRISIS, estres_en_crisis

C2008 = next(c for c in CRISIS if "2008" in c["clave"])


def _serie(desde: date, hasta: date, caida_diaria: float) -> list[tuple[date, float]]:
    dias = [desde + timedelta(days=i) for i in range((hasta - desde).days + 1)]
    return [(d, 100 * (1 - caida_diaria) ** i) for i, d in enumerate(d for d in dias if d.weekday() < 5)]


ENTERA = _serie(date(2005, 1, 3), date(2010, 12, 31), 0.0015)
VISA = [(d, v) for d, v in ENTERA if d >= date(2008, 3, 19)]


def test_quien_salio_a_mitad_de_la_crisis_no_la_acorta_para_los_demas():
    sola = estres_en_crisis([{"symbol": "SPY", "peso_pct": 100.0}], {"SPY": ENTERA}, [C2008])
    con_visa = estres_en_crisis([{"symbol": "SPY", "peso_pct": 97.0}, {"symbol": "V", "peso_pct": 3.0}],
                                {"SPY": ENTERA, "V": VISA}, [C2008])
    a, b = (r["crisis"][0] for r in (sola, con_visa))
    assert b["sin_datos"] == ["V"] and b["cobertura_pct"] == 97.0
    assert b["retorno_pct"] == a["retorno_pct"] and b["sesiones"] == a["sesiones"]


@pytest.mark.parametrize("dias, cubre", [(0, True), (7, True), (10, True), (11, False)])
def test_un_puente_en_el_extremo_no_deja_fuera(dias, cubre):
    corta = [(d, v) for d, v in ENTERA if d >= C2008["desde"] + timedelta(days=dias)]
    # El primer día hábil desde ahí puede caer un poco después.
    hueco = (min(d for d, _ in corta) - C2008["desde"]).days
    r = estres_en_crisis([{"symbol": "X", "peso_pct": 100.0}], {"X": corta}, [C2008])
    fila = r["crisis"][0]
    assert fila["medible"] is (hueco <= 10) and (hueco <= 10) is cubre
