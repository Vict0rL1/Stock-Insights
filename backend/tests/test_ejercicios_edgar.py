"""Qué ejercicio es cada uno, cómo se llama y con cuántas acciones (`providers/edgar.py`).

De la revisión del 24 dic: Netflix valorada con las acciones de antes de su 10×1, un
ejercicio entero de Johnson & Johnson que desaparecía y un «2026-Q4» de Home Depot que
cerró en febrero de 2025. Con la forma del companyfacts de verdad (`companyfacts.py`)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app import analisis_empresa, coherencia
from app import expectativas as svc
from app.analysis.fundamentals import deuda_total, growth_summary
from app.db.models import CatalystEvent, EventActual
from app.providers.base import DataNotFoundError
from app.providers.edgar import parse_companyfacts, parse_quarters
from tests.companyfacts import HD, JNJ, de_cierres, dias, ejercicio, montar

# --- Las acciones, las de la portada del propio 10-K ------------------------------------

# Netflix, 10×1 en noviembre de 2025: el 10-K de 2025 ya trae las nuevas.
NFLX = [ejercicio("2023-01-01", "2023-12-31", 2023, 432.8e6, Revenues=33.7e9, EarningsPerShareDiluted=12.03),
        ejercicio("2024-01-01", "2024-12-31", 2024, 427.8e6, Revenues=39.0e9, EarningsPerShareDiluted=19.83),
        ejercicio("2025-01-01", "2025-12-31", 2025, 4222.2e6, Revenues=45.2e9, EarningsPerShareDiluted=2.53)]


def test_las_acciones_son_las_de_la_portada_del_propio_10k():
    facts = montar(NFLX, portadas_10q=[("2024-04-15", 431.0e6), ("2025-04-15", 425.6e6), ("2025-10-15", 423.7e6)])
    p = {x["fiscal_year"]: x for x in parse_companyfacts(facts)}
    assert {a: x["shares_outstanding"] for a, x in p.items()} == {"2023": 432.8e6, "2024": 427.8e6, "2025": 4222.2e6}
    assert p["2025"]["fuentes"]["shares_outstanding"]["accn"] == p["2025"]["fuentes"]["revenue"]["accn"] == "10K-2025"


def test_sin_portada_en_el_10k_vale_la_primera_posterior_y_nunca_una_anterior():
    sin_portada = [{**e, "acciones": None} for e in NFLX]
    facts = montar(sin_portada, portadas_10q=[("2024-10-15", 429.0e6), ("2025-04-15", 425.6e6), ("2025-10-15", 423.7e6)])
    p = {x["fiscal_year"]: x for x in parse_companyfacts(facts)}
    assert p["2023"]["shares_outstanding"] == 429.0e6 and p["2024"]["shares_outstanding"] == 425.6e6
    # Esa portada se conoció después que las cuentas: el ejercicio no estuvo completo antes.
    assert p["2024"]["filed_at"] == dias("2025-04-15", 5)
    # Las de octubre de 2025 son de antes del cierre: 2025 se queda sin el dato.
    assert p["2025"].get("shares_outstanding") is None


def test_una_portada_sin_documento_no_se_reparte_a_todos():
    facts = montar(NFLX)
    for hechos in facts["facts"].values():
        for tag in hechos.values():
            for entradas in tag["units"].values():
                for e in entradas:
                    e["accn"] = None
    assert [x["shares_outstanding"] for x in parse_companyfacts(facts)] == [432.8e6, 427.8e6, 4222.2e6]


# --- Los ejercicios de 52 y 53 semanas ----------------------------------------------------


def test_dos_cierres_del_mismo_ano_natural_son_dos_ejercicios():
    periodos = parse_companyfacts(de_cierres(JNJ))
    assert [(p["fiscal_year"], p["end_date"]) for p in periodos] == [(str(fy), fin) for _, fin, fy, _ in JNJ]
    # El balance y las acciones, los de su ejercicio.
    assert [p["total_assets"] for p in periodos] == [2 * v for *_, v in JNJ]
    assert all(p["shares_outstanding"] == 1e9 for p in periodos)


def test_el_10k_nuevo_se_ve_en_cuanto_se_presenta():
    """De febrero de 2024 a febrero de 2025 la app seguía con las cuentas de 2022."""
    ultimo = parse_companyfacts(de_cierres(JNJ[:7]))[-1]
    assert ultimo["end_date"] == "2023-12-31" and ultimo["revenue"] == 85.2e9


def test_el_ajuste_de_apertura_no_pisa_el_balance_del_ejercicio():
    """Un cambio contable deja en el 10-K un saldo fechado el 1 de enero: es del ejercicio
    que acaba de cerrar, no del que empieza."""
    facts = de_cierres(JNJ[6:])
    activos = facts["facts"]["us-gaap"]["Assets"]["units"]["USD"]
    activos.insert(0, {"end": "2024-01-01", "val": 1.0, "fy": 2024, "fp": "FY", "form": "10-K",
                       "filed": activos[-1]["filed"], "accn": "10K-2024"})
    assert [p["total_assets"] for p in parse_companyfacts(facts)] == [2 * 85.2e9, 2 * 88.8e9]


# --- El nombre del ejercicio y de sus trimestres --------------------------------------------


@pytest.mark.parametrize("cierres", [JNJ, HD, HD[3:]])
def test_el_ano_y_sus_cuatro_trimestres_se_llaman_igual(cierres):
    facts = de_cierres(cierres, trimestres=True)
    anual = {p["fiscal_year"]: p["end_date"] for p in parse_companyfacts(facts)}
    assert anual == {str(fy): fin for _, fin, fy, _ in cierres}
    trimestres = parse_quarters(facts, maximo=99)
    assert [q["periodo"] for q in trimestres] == [f"{fy}-Q{k}" for _, _, fy, _ in cierres for k in (1, 2, 3, 4)]
    for q in trimestres:
        if q["fiscal_period"] == "Q4":
            assert q["end_date"] == anual[q["fiscal_year"]]


def test_los_trimestres_de_home_depot_suman_su_ano():
    facts = de_cierres(HD, trimestres=True)
    cuentas = {"periods": parse_companyfacts(facts), "quarters": parse_quarters(facts, maximo=99)}
    ingresos = [f for f in coherencia.trimestres_frente_al_ano("HD", cuentas, ejercicios=5) if f["comprobacion"].endswith(":revenue")]
    assert len(ingresos) == 5 and {f["estado"] for f in ingresos} == {"PASS"}


def test_un_cuarto_trimestre_suelto_en_el_10k_es_el_cuarto():
    """Su `fp` es el del filing, «FY»: salía «2024-FY»."""
    facts = de_cierres(HD[3:4], trimestres=True)
    _, fin, fy, _ = HD[3]
    facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        {"start": dias(fin, -97), "end": fin, "val": 39.7e9, "fy": fy, "fp": "FY", "form": "10-K",
         "filed": dias(fin, 45), "accn": "10K-2024"})
    q = parse_quarters(facts)[-1]
    assert (q["periodo"], q["revenue"]) == ("2024-Q4", 39.7e9)


def test_los_comparativos_del_primer_10k_no_se_llaman_todos_igual():
    """Quien sale a bolsa presenta tres años de una vez, los tres con el `fy` del filing."""
    facts = de_cierres(HD[:3])
    for u in facts["facts"]["us-gaap"].values():
        u["units"]["USD"] = [e for e in u["units"]["USD"] if e["accn"] == "10K-2023"]
    assert [p["fiscal_year"] for p in parse_companyfacts(facts)] == ["2021", "2022", "2023"]


def test_quien_cambio_de_convenio_se_llama_como_ahora():
    """Cierra el 31 de enero: hasta 2022 nombraba el ejercicio por el año en que empieza, y
    desde 2023, por el del cierre. Con los quince años votando ganaba el viejo: «2024-Q3»
    (oct 2023), «2023-Q4» (ene 2024), y la coherencia daba PASS sumando tres trimestres de
    un ejercicio y el cuarto del siguiente."""
    def facts(cambio: int) -> dict:
        return de_cierres([(f"{a - 1}-02-01", f"{a}-01-31", a if a >= cambio else a - 1, 1e9 * a)
                           for a in range(2012, 2027)], trimestres=True)

    anual, trimestres = parse_companyfacts(facts(2023)), parse_quarters(facts(2023))
    assert [(p["fiscal_year"], p["end_date"]) for p in anual][-2:] == [("2025", "2025-01-31"), ("2026", "2026-01-31")]
    assert [q["periodo"] for q in trimestres] == [f"{a}-Q{k}" for a in (2024, 2025, 2026) for k in (1, 2, 3, 4)]
    # El año del cambio todavía manda el convenio de antes, para el año y para sus trimestres.
    anual, trimestres = parse_companyfacts(facts(2026)), parse_quarters(facts(2026), maximo=4)
    assert anual[-1]["fiscal_year"] == "2025"
    assert [q["periodo"] for q in trimestres] == [f"2025-Q{k}" for k in (1, 2, 3, 4)]


def test_un_ano_de_filing_disparatado_no_mueve_el_nombre():
    facts = de_cierres(JNJ[6:])
    for u in facts["facts"]["us-gaap"].values():
        for e in u["units"]["USD"]:
            e["fy"] = 1999
    assert [p["fiscal_year"] for p in parse_companyfacts(facts)] == ["2023", "2024"]


# --- La etiqueta que la empresa dejó de usar ---------------------------------------------


def test_se_lee_la_etiqueta_que_llega_a_hoy():
    """La preferida solo llega a 2020; los ingresos de hoy van con la otra y caen."""
    ventas = {2018: 100.0, 2019: 125.0, 2020: 160.0, 2021: 170.0, 2022: 160.0, 2023: 150.0, 2024: 140.0, 2025: 130.0}
    anos = [ejercicio(f"{a}-01-01", f"{a}-12-31", a, 1e6, SalesRevenueNet=v, Assets=1.0) for a, v in ventas.items()]
    facts = montar(anos)
    viejos = montar([ejercicio(f"{a}-01-01", f"{a}-12-31", a, Revenues=v) for a, v in ventas.items() if a <= 2020])
    facts["facts"]["us-gaap"]["Revenues"] = viejos["facts"]["us-gaap"]["Revenues"]
    periodos = parse_companyfacts(facts)
    assert [p["revenue"] for p in periodos] == list(ventas.values())
    assert {p["fuentes"]["revenue"]["etiqueta"] for p in periodos} == {"SalesRevenueNet"}
    assert growth_summary(periodos)["revenue_cagr"] < 0


def test_en_los_trimestres_tambien():
    facts = de_cierres(JNJ[6:], trimestres=True)
    usd = facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    # Con «ExcludingAssessedTax», que se prueba antes, solo el primer trimestre de 2023.
    facts["facts"]["us-gaap"]["RevenueFromContractWithCustomerExcludingAssessedTax"] = {"units": {"USD": [
        next(e for e in usd if e["fp"] == "Q1")]}}
    assert len([q for q in parse_quarters(facts) if q.get("revenue")]) == 8


def _con_cambio_de_etiqueta(vieja: str, nueva: str, valor_nueva=lambda v: v) -> dict:
    """La empresa estrena `nueva` en el 10-K de 2025, que repite 2023 y 2024 con ella."""
    anos = range(2018, 2026)
    base = [ejercicio(f"{a}-01-01", f"{a}-12-31", a, 10.0, Assets=500.0, EarningsPerShareDiluted=1.3 ** (a - 2018),
                      Revenues=100.0 * 1.2 ** (a - 2018)) for a in anos]
    for e in base:
        e["partidas"][vieja] = e["partidas"].get(vieja, 5.0)
    facts = montar(base)
    entradas = facts["facts"]["us-gaap"][vieja]["units"]["USD"]
    facts["facts"]["us-gaap"][nueva] = {"units": {"USD": [
        {**e, "val": valor_nueva(e["val"])} for e in entradas if e["fy"] == 2025]}}
    facts["facts"]["us-gaap"][vieja]["units"]["USD"] = [e for e in entradas if e["fy"] < 2025]
    return facts


@pytest.mark.parametrize("vieja, nueva", [("GoodwillImpairmentLoss", "AssetImpairmentCharges"),
                                          ("RestructuringCharges", "RestructuringCosts")])
def test_una_partida_que_cambia_de_etiqueta_no_retrasa_el_ejercicio(vieja, nueva):
    """2023 y 2024 salían «publicados» en febrero de 2026: entre medias, la ficha usaba el
    BPA de 2022 y la acción parecía más barata que su historia."""
    periodos = parse_companyfacts(_con_cambio_de_etiqueta(vieja, nueva, lambda v: v - 2))
    assert [p["filed_at"] for p in periodos] == [dias(f"{a}-12-31", 45) for a in range(2018, 2026)]
    campo = "impairment" if "Impairment" in vieja else "restructuring"
    # Con otra cifra es otra medida: los años que la nueva dio tarde se quedan sin dato.
    assert [p.get(campo) for p in periodos] == [None] * 7 + [3.0]
    s = analisis_empresa.seccion_fundamentales({"periods": periodos, "as_of": "2026-12-24T00:00:00+00:00"}, None,
                                               datetime(2025, 9, 1, tzinfo=timezone.utc))
    assert (s["ejercicio"], s["excluidos_por_fecha"]) == ("2024", 1)


def test_la_misma_cifra_con_otro_nombre_es_la_misma_partida():
    """Si la nueva repite 2023 y 2024 con los importes de la vieja, la historia sigue."""
    nueva = "RevenueFromContractWithCustomerExcludingAssessedTax"
    periodos = parse_companyfacts(_con_cambio_de_etiqueta("Revenues", nueva))
    assert [round(p["revenue"], 6) for p in periodos] == [round(100.0 * 1.2 ** i, 6) for i in range(8)]
    assert [p["fuentes"]["revenue"]["etiqueta"] for p in periodos] == ["Revenues"] * 7 + [nueva]
    assert periodos[-2]["filed_at"] == dias("2024-12-31", 45)
    # Con impuestos indirectos y sin ellos no es la misma: no se empalman. Y que falten los
    # ingresos de antes no deja sin medir el BPA, que sí está.
    otra = parse_companyfacts(_con_cambio_de_etiqueta("Revenues", nueva, lambda v: v * 0.9))
    assert [p.get("revenue") for p in otra[:-1]] == [None] * 7 and otra[-1]["revenue"] is not None
    g = growth_summary(otra)
    assert g["revenue_cagr"] is None and g["years"] == 5 and g["eps_cagr"] == pytest.approx(0.30)


def test_dos_ceros_no_prueban_que_sea_la_misma_partida():
    facts = _con_cambio_de_etiqueta("GoodwillImpairmentLoss", "AssetImpairmentCharges")
    for tag in ("GoodwillImpairmentLoss", "AssetImpairmentCharges"):
        for e in facts["facts"]["us-gaap"][tag]["units"]["USD"]:
            if e["end"] >= "2023":
                e["val"] = 0.0
    assert [p.get("impairment") for p in parse_companyfacts(facts)] == [None] * 7 + [0.0]


def test_quien_sale_a_bolsa_conserva_los_anos_de_su_primer_10k():
    """Presenta tres años de una vez: su documento es ese, aunque llegue a los dos años."""
    facts = _con_cambio_de_etiqueta("Revenues", "SalesRevenueNet", lambda v: v * 0.9)
    for u in facts["facts"]["us-gaap"].values():
        for unidad in u["units"]:
            u["units"][unidad] = [e for e in u["units"][unidad] if e["fy"] >= 2024]
    periodos = parse_companyfacts(facts)
    assert [(p["fiscal_year"], p["filed_at"]) for p in periodos] == [
        ("2022", "2025-02-14"), ("2023", "2025-02-14"), ("2024", "2025-02-14"), ("2025", "2026-02-14")]
    assert [p.get("eps_diluted") is None for p in periodos] == [False] * 4


def _hecho(val, inicio, fin, presentado, form="10-Q"):
    return {"val": val, "end": fin, "filed": presentado, "form": form, "fy": int(presentado[:4]), "accn": presentado,
            "fp": "FY" if form == "10-K" else "Q1", **({"start": inicio} if inicio else {})}


def _trimestres_de(**tags) -> dict[str, dict]:
    facts = {"facts": {"us-gaap": {t: {"units": {"USD": v}} for t, v in tags.items()}}}
    return {q["end_date"]: q for q in parse_quarters(facts)}


SIN_IMPUESTOS = "RevenueFromContractWithCustomerExcludingAssessedTax"
FINES = [("2025-01-01", "2025-03-31", "2025-04-25"), ("2025-04-01", "2025-06-30", "2025-07-25"),
         ("2025-07-01", "2025-09-30", "2025-10-25")]


def test_al_presentarse_el_10k_no_desaparecen_los_trimestres():
    """Los 10-Q van con una etiqueta y el 10-K con otra: cada febrero, los ingresos de los
    tres primeros trimestres pasaban a no existir hasta el 10-Q de mayo."""
    del_10q = [_hecho(33.0, *f) for f in FINES]
    ano = _hecho(140.0, "2025-01-01", "2025-12-31", "2026-02-10", "10-K")
    esperado = {fin: 33.0 for _, fin, _ in FINES}
    # La del 10-K se prueba antes, después, o trae además su cuarto trimestre suelto.
    suelto = _hecho(41.0, "2025-10-01", "2025-12-31", "2026-02-10", "10-K")
    for tags in ({SIN_IMPUESTOS: del_10q, "Revenues": [ano]}, {SIN_IMPUESTOS: [ano], "Revenues": del_10q},
                 {SIN_IMPUESTOS: del_10q, "Revenues": [ano, suelto]}):
        assert {fin: q["revenue"] for fin, q in _trimestres_de(**tags).items()} == esperado
    # Si el 10-K repite un año anterior con la misma cifra que la otra, es la misma partida:
    # el cuarto trimestre sale de restarle los nueve meses.
    antes = _hecho(120.0, "2024-01-01", "2024-12-31", "2025-02-10", "10-K")
    nueve = _hecho(99.0, "2025-01-01", "2025-09-30", "2025-10-25")
    q = _trimestres_de(**{SIN_IMPUESTOS: [antes, *del_10q, nueve], "Revenues": [{**antes, "filed": "2026-02-10"}, ano]})
    assert q["2025-12-31"]["revenue"] == 41.0 and q["2025-12-31"]["filed_at"] == "2026-02-10"
    assert q["2025-12-31"]["fuentes"]["revenue"]["restado"]["etiqueta"] == SIN_IMPUESTOS


def test_un_10q_con_etiqueta_nueva_no_retrasa_el_trimestre_de_hace_un_ano():
    beneficio = [_hecho(5.0, *f) for f in FINES] + [_hecho(6.0, "2026-01-01", "2026-03-31", "2026-04-25")]
    viejos = [_hecho(9.0, *f) for f in FINES]
    nuevos = [_hecho(7.0, "2026-01-01", "2026-03-31", "2026-04-25"), _hecho(8.0, "2025-01-01", "2025-03-31", "2026-04-25")]
    q = _trimestres_de(NetIncomeLoss=beneficio, RestructuringCharges=viejos, RestructuringCosts=nuevos)
    assert q["2025-03-31"]["filed_at"] == "2025-04-25" and q["2025-03-31"].get("restructuring") is None
    assert q["2026-03-31"]["restructuring"] == 7.0


def test_los_saldos_del_trimestre_son_los_de_su_documento():
    """El 10-Q repite el saldo de diciembre: con otra etiqueta, el cuarto trimestre salía
    publicado en abril. Y la del 10-K, que solo da diciembre, no borra los demás."""
    beneficio = [_hecho(5.0, *f) for f in FINES] + [
        _hecho(15.0, "2025-01-01", "2025-09-30", "2025-10-25"), _hecho(21.0, "2025-01-01", "2025-12-31", "2026-02-10", "10-K"),
        _hecho(6.0, "2026-01-01", "2026-03-31", "2026-04-25")]
    del_10q = [_hecho(50.0 + i, None, fin, filed) for i, (_, fin, filed) in enumerate(FINES)]
    del_10k = _hecho(60.0, None, "2025-12-31", "2026-02-10", "10-K")
    q = _trimestres_de(NetIncomeLoss=beneficio[:-1], AccountsReceivableNetCurrent=[del_10k], ReceivablesNetCurrent=del_10q)
    assert [q[fin]["accounts_receivable"] for _, fin, _ in FINES] == [50.0, 51.0, 52.0]
    del_10q += [_hecho(70.0, None, "2026-03-31", "2026-04-25"), _hecho(61.0, None, "2025-12-31", "2026-04-25")]
    q = _trimestres_de(NetIncomeLoss=beneficio, AccountsReceivableNetCurrent=[del_10k], ReceivablesNetCurrent=del_10q)
    assert q["2025-12-31"]["filed_at"] == "2026-02-10" and q["2025-12-31"].get("accounts_receivable") is None
    assert q["2026-03-31"]["accounts_receivable"] == 70.0


def test_la_deuda_que_vence_este_ano_no_se_cuenta_dos_veces():
    """`LongTermDebt` incluye la parte corriente. Con toda la deuda a menos de un año, la
    empresa deja de dar `LongTermDebtNoncurrent` y salían 10 mil M donde había 5."""
    def deuda(tags_por_ano: dict) -> list[dict]:
        facts = montar([ejercicio(f"{a}-01-01", f"{a}-12-31", a, 1e9, Revenues=1e11, Assets=5e10, **t)
                        for a, t in tags_por_ano.items()])
        return parse_companyfacts(facts)

    total = {a: {"LongTermDebt": 5e9, "LongTermDebtCurrent": 1e9, "LongTermDebtNoncurrent": 4e9} for a in (2022, 2023, 2024)}
    periodos = deuda({**total, 2025: {"LongTermDebt": 5e9, "LongTermDebtCurrent": 5e9}})
    assert [deuda_total(p) for p in periodos] == [{"valor": 5e9, "parcial": False, "falta": []}] * 4
    assert periodos[-1]["long_term_debt"] == 0.0
    linaje = periodos[-1]["fuentes"]["long_term_debt"]
    assert linaje["etiqueta"] == "LongTermDebt" and linaje["restado"]["etiqueta"] == "LongTermDebtCurrent"
    # Quien solo da el total, igual; sin la parte corriente no hay qué restar, y se dice que falta.
    assert deuda_total(deuda({2025: {"LongTermDebt": 5e9, "LongTermDebtCurrent": 1e9}})[0])["valor"] == 5e9
    assert deuda_total(deuda({2025: {"LongTermDebt": 5e9}})[0]) == {
        "valor": 5e9, "parcial": True, "falta": ["short_term_debt"]}
    # Una «parte» mayor que el total no es parte suya: no hay deuda negativa.
    assert deuda({2025: {"LongTermDebt": 1e9, "LongTermDebtCurrent": 3e9}})[0]["long_term_debt"] == 1e9


# --- El evento de resultados, con su trimestre ---------------------------------------------


class _Edgar:
    def __init__(self, hasta: str):
        self.hasta = hasta

    def get(self, tipo, **_):
        if tipo != "financials":
            raise DataNotFoundError(tipo)
        trimestres = [q for q in parse_quarters(de_cierres(HD, trimestres=True), maximo=99) if q["filed_at"] <= self.hasta]
        return {"quarters": trimestres, "periods": [], "as_of": f"{self.hasta}T20:00:00+00:00"}


def test_los_resultados_de_home_depot_se_guardan_en_su_evento(session_factory):
    """El evento del 25 feb 2025 guardaba, sin poder corregirse, los de un año antes."""
    antes, despues = datetime(2025, 2, 1, tzinfo=timezone.utc), datetime(2025, 3, 25, tzinfo=timezone.utc)
    with session_factory() as s:
        evento = svc.crear_evento(s, "HD", "earnings", periodo="2024-Q4", fecha_prevista="2025-02-25", ahora=antes)
        assert svc._fin_objetivo(evento, _Edgar("2025-01-31").get("financials")["quarters"]) == "2025-01-27"
        r = svc.registrar_reales(s, _Edgar("2025-03-25"), evento, despues)
        assert r["trimestre"] == "2024-Q4"
        assert s.execute(select(EventActual.detalle)).scalars().first()["periodo_fin"] == "2025-02-02"


@pytest.mark.parametrize("periodo", ["2023-Q4", "2025-Q4"])
def test_un_trimestre_con_otro_ano_no_es_el_que_estima_el_modelo(periodo):
    """Si el calendario nombra el ejercicio de otra manera que EDGAR, manda la fecha
    prevista: ni el que cerró un año antes ni el que cerrará un año después."""
    evento = CatalystEvent(symbol="HD", tipo="earnings", periodo=periodo, fecha_prevista="2025-02-25")
    conocidos = _Edgar("2025-01-31").get("financials")["quarters"]
    assert svc._objetivo(evento, conocidos) == ("2025-01-27", None)
