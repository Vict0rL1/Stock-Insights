"""La decisión 21 de Victor del 30 nov: los sectores en español.

Los sectores de las acciones salían con su nombre GICS en inglés («Health
Care», «Information Technology»). Se traducen al escribirlos, con una sola
tabla (`etiquetas.SECTORES`, la de los ETF) y los términos de
`docs/GLOSARIO.md`. El dato guardado y servido no cambia —es la clave con que
se agrupa y la que congela el golden master—: aquí se mira que los textos que
escribe el backend lo dicen en español y que el dato sigue siendo el de la
fuente. Lo que pinta el frontend lo cubren sus tests.

Cada test falla sin su cambio.
"""

from __future__ import annotations

from app.analysis.multifactor import MIN_POR_SECTOR, rankear
from app.analysis.portfolio_risk import exposicion
from app.analysis.risk_budget import presupuesto_de_riesgo
from app.analysis.sizing import dimensionar
from app.providers.base import DataNotFoundError
from app.routers.market import sector_performance


def test_el_tope_por_sector_escribe_el_sector_en_espanol():
    r = dimensionar([{"symbol": s, "sector": "Information Technology", "peso_bruto_pct": 9.0, "vol_anual_pct": 20.0}
                     for s in ("A", "B", "C", "D")])
    del_sector = [t for t in r["recortes"] if "tope por sector" in t]
    assert del_sector and all(t.startswith("«Tecnología de la información»") for t in del_sector), r["recortes"]
    assert not any("Information Technology" in t for t in r["recortes"])


def test_lo_que_ya_tienes_en_el_sector_se_sigue_contando_por_su_clave():
    """El texto traduce; la cuenta sigue con el nombre de la fuente. Si el tope
    buscara lo ocupado por el nombre traducido, lo que ya tienes no contaría."""
    r = dimensionar([{"symbol": "A", "sector": "Health Care", "peso_bruto_pct": 9.0, "vol_anual_pct": 20.0}],
                    cartera=[{"symbol": "X", "sector": "Health Care", "peso_pct": 20.0, "vol_anual_pct": 22.0}])
    assert r["pesos"]["A"] == 5.0
    assert any(t.startswith("«Salud»") and "Ya tienes" in t for t in r["recortes"]), r["recortes"]


def test_el_riesgo_abierto_por_sector_lo_escribe_en_espanol_y_sirve_la_clave():
    posiciones = [{"symbol": s, "sector": "Health Care", "market_value": 5000.0, "price": 100.0, "stop": 80.0}
                  for s in ("A", "B")]
    r = presupuesto_de_riesgo(posiciones, total_cartera=20000.0)
    assert any(a.startswith("«Salud» concentra") for a in r["avisos"]), r["avisos"]
    assert not any("Health Care" in a for a in r["avisos"])
    assert set(r["por_grupo"]) == {"Health Care"}  # el dato, el de la fuente


def test_la_exposicion_por_sector_lo_escribe_en_espanol_y_no_toca_otras_dimensiones():
    filas = [{"sector": "Utilities", "pais": "United States", "peso_pct": 60.0},
             {"sector": "Energy", "pais": "Canada", "peso_pct": 40.0}]
    sector = exposicion(filas, "sector", "Sin sector")
    assert sector["nota"].startswith("«Servicios públicos» concentra"), sector["nota"]
    assert [f["etiqueta"] for f in sector["filas"]] == ["Utilities", "Energy"]  # el dato, el de la fuente
    assert exposicion(filas, "pais", "Sin país")["nota"].startswith("«United States» concentra")


def test_el_screener_escribe_en_espanol_el_sector_sin_muestra():
    empresas = ([{"symbol": f"T{i}", "sector": "Information Technology", "metrics": {}} for i in range(MIN_POR_SECTOR)]
                + [{"symbol": "R1", "sector": "Real Estate", "metrics": {}}])
    r = rankear(empresas)
    assert "(Inmobiliario)" in r["aviso_sectores"] and "Real Estate" not in r["aviso_sectores"]
    assert r["sectores_sin_muestra"] == ["Real Estate"]  # el dato, el de la fuente
    motivo = next(x["motivo"] for x in r["sin_puntuar"] if x["symbol"] == "R1")
    assert motivo.startswith("Su sector (Inmobiliario)"), motivo


class _SinCotizaciones:
    def get(self, data_type, **kw):
        raise DataNotFoundError(data_type)


def test_los_sectores_del_mercado_salen_de_la_misma_tabla():
    """El tablero de mercado tenía su propia traducción, con «Utilities» en
    inglés y «Industriales» o «Comunicaciones» donde el resto dice otra cosa."""
    rotulos = {s["symbol"]: s["label"] for s in sector_performance(_SinCotizaciones())["sectors"]}
    assert rotulos["XLU"] == "Servicios públicos"
    assert rotulos["XLK"] == "Tecnología de la información"
    assert rotulos["XLV"] == "Salud"
    assert rotulos["XLI"] == "Industria"
    assert rotulos["XLC"] == "Servicios de comunicación"
    assert len(rotulos) == 11
