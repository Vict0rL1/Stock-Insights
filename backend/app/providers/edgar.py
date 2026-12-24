"""Proveedor SEC EDGAR (https://www.sec.gov/search-filings/edgar-application-programming-interfaces).

Gratis, oficial y sin API key — por eso es la fuente PRIORITARIA de estados
financieros: descargar un companyfacts una vez al día (TTL 24 h) alimenta
ratios, DCF, Altman Z y Piotroski F sin gastar créditos de ningún otro API.

La SEC exige identificarse vía User-Agent (EDGAR_USER_AGENT en .env) y pide
mantenerse por debajo de 10 req/s; el rate limiter de la app lo garantiza.
"""

from __future__ import annotations

import time
from collections import Counter
from datetime import date, timedelta
from functools import partial

import httpx

from app.providers.base import (
    DataNotFoundError,
    DataProvider,
    ProviderError,
    iso_utc,
)
from app.simbolos import con_guion

TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

# La moneda de los importes de los estados financieros. El parser solo lee los
# hechos en «USD» (y «USD/shares» para el BPA): una empresa que presenta en otra
# moneda no da cifras, no las da convertidas. Se declara en el payload para que
# el FCF y la deuda se rotulen con su código y no con una moneda supuesta
# (decisión de Victor, 30 nov).
MONEDA_ESTADOS = "USD"

# Etiquetas us-gaap por campo, en orden de preferencia: las empresas no usan
# todas las mismas etiquetas XBRL, así que se prueba cada alternativa.
_FLOW_TAGS: dict[str, list[str]] = {
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ],
    "gross_profit": ["GrossProfit"],
    "operating_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss"],
    "interest_expense": ["InterestExpense", "InterestExpenseDebt"],
    "depreciation_amortization": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
        "DepreciationAndAmortization",
    ],
    "cfo": [
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ],
    "capex": [
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ],
    # --- Calidad de beneficios. Cada partida es evidencia, no un total: se lee UNA
    # etiqueta por ejercicio (`_elegir`), y una empresa que reporta deterioro de fondo
    # de comercio Y de activos a la vez aparece solo con el primero. Por eso
    # el análisis las usa para avisar, nunca para restar del beneficio.
    "sbc": ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
    "pretax_income": [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ],
    "income_tax": ["IncomeTaxExpenseBenefit"],
    "restructuring": ["RestructuringCharges", "RestructuringCosts"],
    "impairment": [
        "GoodwillImpairmentLoss",
        "AssetImpairmentCharges",
        "ImpairmentOfLongLivedAssetsHeldForUse",
    ],
    "gain_on_asset_sales": [
        "GainLossOnSaleOfPropertyPlantEquipment",
        "GainLossOnDispositionOfAssets",
        "GainLossOnSaleOfBusiness",
    ],
    "litigation": ["LitigationSettlementExpense", "LossContingencyLossInPeriod"],
    # Variaciones de circulante tal como las da el estado de flujos. Convenio
    # XBRL: un AUMENTO de cuentas por cobrar o de inventario es positivo y
    # RESTA caja; un aumento de proveedores es positivo y SUMA caja.
    "change_receivables": ["IncreaseDecreaseInAccountsReceivable"],
    "change_inventory": ["IncreaseDecreaseInInventories"],
    "change_payables": ["IncreaseDecreaseInAccountsPayable"],
    "capitalized_software": ["PaymentsToDevelopSoftware", "PaymentsForSoftware"],
}

_BALANCE_TAGS: dict[str, list[str]] = {
    "total_assets": ["Assets"],
    "total_liabilities": ["Liabilities"],
    "equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "current_assets": ["AssetsCurrent"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "cash": [
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    ],
    "retained_earnings": ["RetainedEarningsAccumulatedDeficit"],
    "long_term_debt": ["LongTermDebtNoncurrent", "LongTermDebt"],
    "short_term_debt": ["LongTermDebtCurrent", "DebtCurrent"],
    "accounts_receivable": ["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"],
    "inventory": ["InventoryNet"],
    "accounts_payable": ["AccountsPayableCurrent"],
}

_INSIDER_FORMS = {"3", "4", "5"}
_COMPANY_FORMS = {"10-K", "10-Q", "8-K", "20-F", "DEF 14A", "S-1"}

# Días desde el cierre en los que un documento todavía es el de ESE periodo. El del año
# siguiente, que lo repite como comparativo, llega un año y un mes después.
_HASTA_EL_SIGUIENTE = 330

# Cuántos ejercicios votan cómo llama la empresa al suyo: los que cubren los doce
# trimestres que se sirven.
_EJERCICIOS_QUE_VOTAN = 3

# Mapa ticker→CIK en memoria de proceso (el archivo pesa ~1 MB; no tiene
# sentido bajarlo por símbolo). Se refresca cada 24 h.
_cik_cache: dict = {"fetched_at": 0.0, "map": {}}
_CIK_TTL = 24 * 3600


def _cierre_nominal(fin: str | None) -> date | None:
    """El cierre sin el baile de quien cierra en un día de la semana fijo.

    Johnson & Johnson y Domino's cierran el domingo más cercano al 31 de diciembre:
    el ejercicio 2022 acabó el 1 ene 2023 y el 2023, el 31 dic 2023. Por el año del
    cierre los dos eran «2023», se quedaba el presentado antes y el otro desaparecía
    (de febrero de 2024 a febrero de 2025 la app usó las cuentas viejas sin decirlo).
    Diez días antes, el primero cae en 2022 y el segundo en 2023; y el 2 de febrero de
    Home Depot, en enero, como sus otros cierres."""
    try:
        return date.fromisoformat(fin or "") - timedelta(days=10)
    except ValueError:
        return None


def _annual_entries(units: list[dict], is_flow: bool) -> dict[str, dict]:
    """Filtra los datos anuales (10-K/20-F, fp=FY) y deduplica por ejercicio: el año
    de su cierre nominal, que es único (`_cierre_nominal`)."""
    out: dict[str, dict] = {}
    for entry in units:
        form = entry.get("form", "")
        if not ("10-K" in form or "20-F" in form) or entry.get("fp") != "FY":
            continue
        end = entry.get("end")
        if not end:
            continue
        if is_flow:
            start = entry.get("start")
            if not start:
                continue
            # Solo duraciones ~anuales: descarta trimestres acumulados.
            try:
                days = (
                    time.mktime(time.strptime(end, "%Y-%m-%d"))
                    - time.mktime(time.strptime(start, "%Y-%m-%d"))
                ) / 86400
            except ValueError:
                continue
            if not 300 <= days <= 400:
                continue
        # LOOK-AHEAD BIAS. El mismo ejercicio aparece en varios filings cuando
        # la empresa lo reexpresa, y quedarse con el más reciente mete en un
        # backtest de 2021 una cifra corregida en 2023 — información que nadie
        # tenía entonces. Filtrar por fecha de filing NO basta si el valor ya
        # es el reexpresado: hay que quedarse con el que se publicó primero.
        #
        # Se conserva también `filed`, la fecha real de publicación de ESE
        # dato, que es más precisa que el retardo de 90 días que el backtest
        # tenía que suponer.
        nominal = _cierre_nominal(end)
        if nominal is None:
            continue
        year = str(nominal.year)
        previo = out.get(year)
        if previo is None or (entry.get("filed") or "9999") < (previo.get("filed") or "9999"):
            out[year] = entry
    return out


def procedencia(entry: dict, etiqueta: str) -> dict:
    """De dónde sale un número: etiqueta XBRL, formulario, fecha y documento."""
    return {
        "etiqueta": etiqueta,
        "formulario": entry.get("form"),
        "presentado": entry.get("filed"),
        "accn": entry.get("accn"),
        "inicio": entry.get("start"),
        "fin": entry.get("end"),
        # De una resta (`_resta`): cómo se obtuvo y qué se le quitó.
        **({"derivado": entry["derivado"], "restado": entry["restado"]} if entry.get("derivado") else {}),
    }


def _resta(entero: dict, parte: dict, etiqueta_parte: str, metodo: str) -> dict:
    """El hecho que sale de quitarle a `entero` una `parte` suya, con el linaje de los dos."""
    return {**entero, "val": entero["val"] - parte["val"], "derivado": metodo,
            "restado": procedencia(parte, etiqueta_parte)}


# Duraciones en días de cada tipo de hecho de flujo. Un 10-Q trae el trimestre
# Y el acumulado del año (6 y 9 meses) con la misma etiqueta: sin filtrar por
# duración se mezclarían.
_DIAS_TRIMESTRE = (75, 105)
_DIAS_SEIS_MESES = (165, 200)
_DIAS_NUEVE_MESES = (250, 290)
_DIAS_ANO = (300, 400)


def _dias(entry: dict) -> float | None:
    try:
        return (
            time.mktime(time.strptime(entry["end"], "%Y-%m-%d"))
            - time.mktime(time.strptime(entry["start"], "%Y-%m-%d"))
        ) / 86400
    except (KeyError, TypeError, ValueError):
        return None


def _originales(units: list[dict], rango: tuple[int, int] | None) -> dict[tuple, dict]:
    """El hecho PUBLICADO PRIMERO para cada periodo exacto (inicio, fin).

    Misma disciplina que `_annual_entries`: una reexpresión posterior no
    sustituye a la cifra que se conoció en su momento.
    """
    salida: dict[tuple, dict] = {}
    for e in units:
        if not e.get("end") or e.get("val") is None:
            continue
        if rango is None:
            if e.get("start"):
                continue
        else:
            d = _dias(e)
            if d is None or not rango[0] <= d <= rango[1]:
                continue
        clave = (e.get("start"), e["end"])
        previo = salida.get(clave)
        if previo is None or (e.get("filed") or "9999") < (previo.get("filed") or "9999"):
            salida[clave] = e
    return salida


def _es_original(entry: dict) -> bool:
    """¿Se publicó en los 120 días siguientes a su cierre? `fy`/`fp` de EDGAR
    describen el FILING, no el hecho: la cifra comparativa del año anterior viaja con
    la etiqueta del año actual. Solo se fían en el hecho original."""
    try:
        retraso = date.fromisoformat(entry["filed"]) - date.fromisoformat(entry["end"])
    except (KeyError, TypeError, ValueError):
        return False
    return retraso.days <= 120


def _calendario_fiscal(gaap: dict) -> tuple[list[tuple[str, str]], int | None, int]:
    """(ejercicios cerrados [(inicio, cierre)], mes en que cierran, desfase de su nombre).

    El desfase es lo que la empresa resta al año de su cierre para nombrarlo: Home
    Depot llama 2024 al que cerró el 2 feb 2025 (−1); quien cierra en diciembre, 0.
    Sale de los `fy` de sus 10-K originales, por mayoría, y es UNO para el año y sus
    trimestres. Con el Q4 rotulado por el mes de cierre y Q1-Q3 por el `fy`, Home
    Depot tenía un «2026-Q4» que cerró en febrero de 2025, el «2024-Q4» era el de un
    año antes y sus resultados se registraban en el evento equivocado. No se copia el
    `fy` de cada hecho: en el primer 10-K de una empresa, los tres años comparativos
    llevan el mismo.

    Votan los últimos ejercicios, uno por voto. Con los quince años de EDGAR, a quien
    cambió de convenio en 2023 le ganaba el viejo, y el año y sus trimestres volvían a
    llamarse distinto."""
    anuales = [
        e for etiquetas in _FLOW_TAGS.values() for tag in etiquetas
        for e in _annual_entries(((gaap.get(tag) or {}).get("units") or {}).get(MONEDA_ESTADOS) or [], True).values()
    ]
    meses = Counter(_cierre_nominal(e["end"]).month for e in anuales)
    por_ejercicio: dict[int, Counter] = {}
    for e in anuales:
        if _es_original(e) and str(e.get("fy") or "").isdigit():
            ano = _cierre_nominal(e["end"]).year
            por_ejercicio.setdefault(ano, Counter())[int(e["fy"]) - ano] += 1
    # Del último al primero: `most_common` deja el empate en el más reciente.
    votos = Counter(por_ejercicio[ano].most_common(1)[0][0]
                    for ano in sorted(por_ejercicio, reverse=True)[:_EJERCICIOS_QUE_VOTAN])
    desfase = votos.most_common(1)[0][0] if votos else 0
    return (
        sorted({(e["start"], e["end"]) for e in anuales}),
        meses.most_common(1)[0][0] if meses else None,
        # Un ejercicio no se nombra a más de un año de su cierre: eso es un `fy` roto.
        desfase if abs(desfase) <= 1 else 0,
    )


def _etiqueta_fiscal(entry: dict, mes_cierre: int | None, desfase: int = 0) -> tuple[str | None, str | None]:
    """(año fiscal, trimestre) de un hecho trimestral: los del filing si el hecho es el
    original de un 10-Q; si no, deducidos del mes de cierre del ejercicio.

    El `fp` de un 10-K es «FY» aunque el hecho dure un trimestre (salía «2024-FY»):
    ese también se deduce."""
    if _es_original(entry) and entry.get("fy") and str(entry.get("fp") or "").startswith("Q"):
        return str(entry["fy"]), entry["fp"]
    nominal = _cierre_nominal(entry.get("end"))
    if mes_cierre is None or nominal is None:
        return None, None
    trimestre = ((nominal.month - mes_cierre - 1) % 12) // 3 + 1
    ano = nominal.year if nominal.month <= mes_cierre else nominal.year + 1
    return str(ano + desfase), f"Q{trimestre}"


def _primer_documento(por_campo: dict[str, list[tuple[str, dict]]]) -> dict:
    """{periodo: el día en que se presentó por primera vez algo suyo}."""
    primeros: dict = {}
    for candidatas in por_campo.values():
        for _, hechos in candidatas:
            for clave, e in hechos.items():
                primeros[clave] = min(primeros.get(clave, "9999"), e.get("filed") or "9999")
    return primeros


def _tope(cierre: str) -> str:
    """Hasta qué día puede salir el documento de un periodo que cierra en `cierre`."""
    return (date.fromisoformat(cierre) + timedelta(days=_HASTA_EL_SIGUIENTE)).isoformat()


def _de_su_documento(primeros: dict):
    """¿Lo presentó el documento del propio periodo, y no como comparativo un año después?

    Las cuentas se dan por publicadas con su partida más tardía. Si en el 10-K de 2025 una
    empresa cambia de etiqueta para el deterioro, los de 2023 y 2024 aparecen por primera
    vez en febrero de 2026, y con ellos los dos ejercicios enteros: entre medias la acción
    se comparaba con el BPA de 2022 (revisión del 24 dic). Quien sale a bolsa presenta tres
    años de una vez: ahí el primer documento ES el suyo, por tarde que llegue."""
    return lambda periodo, e: (e.get("filed") or "") <= max(primeros.get(periodo, ""), _tope(e["end"]))


def _elegir(candidatas: list[tuple[str, dict]], suyo, hasta=max) -> dict:
    """{periodo: (etiqueta, hecho)} de una partida, con la primera etiqueta XBRL que llega
    al último periodo. `hasta`: hasta cuál llegan los hechos de una etiqueta.

    Con «la primera con datos gana», una empresa que dejó de usar la etiqueta preferida en
    2020 se quedaba sin ingresos desde entonces, aunque los presentara todos los años con
    la segunda. Los huecos de una no se rellenan con otra, porque con y sin impuestos
    indirectos no miden lo mismo y el cambio parecería un salto; salvo que en TODOS los
    periodos que comparten den la misma cifra: es la misma partida, que cambió de nombre.
    Un hecho que no es de su documento (`suyo`) sirve para comparar y nada más."""
    propios = [{k: (tag, e) for k, e in hechos.items() if suyo(k, e)} for tag, hechos in candidatas]
    ultimos = [(hasta(h) if h else None) or "" for h in propios]
    if not any(ultimos):
        return {}
    i = ultimos.index(max(ultimos))
    elegida, todos = dict(propios[i]), candidatas[i][1]
    for j, (_, otros) in enumerate(candidatas):
        comunes = todos.keys() & otros.keys()
        # Dos ceros coinciden siempre: no prueban nada.
        if (j != i and any(todos[k]["val"] for k in comunes)
                and all(todos[k]["val"] == otros[k]["val"] for k in comunes)):
            elegida = propios[j] | elegida
    return elegida


def _candidatas(gaap: dict, etiquetas: list[str], leer, unidad: str = MONEDA_ESTADOS) -> list[tuple[str, dict]]:
    """[(etiqueta, {periodo: hecho})] de las etiquetas de una partida que traen algo."""
    def hechos(tag: str) -> dict:
        return {k: e for k, e in leer(((gaap.get(tag) or {}).get("units") or {}).get(unidad) or []).items()
                if e.get("val") is not None}

    salida = [(tag, h) for tag in etiquetas if (h := hechos(tag))]
    return [(tag, _sin_lo_corriente(h, hechos("LongTermDebtCurrent")) if tag == "LongTermDebt" else h)
            for tag, h in salida]


def _sin_lo_corriente(deuda: dict, corriente: dict) -> dict:
    """`LongTermDebt` es TODA la deuda a largo, también la parte que vence en un año, que
    `short_term_debt` suma aparte: con 5 mil M, todos a menos de un año, salían 10.

    Solo se resta la de su mismo cierre y su mismo documento. Sin ella no se supone cero ni
    otra cosa: va el total, que puede contar de más y nunca de menos."""
    def neta(k, total: dict) -> dict:
        parte = corriente.get(k)
        if (parte is None or parte["end"] != total["end"] or parte["val"] > total["val"]
                or (parte.get("filed") or "") > max(total.get("filed") or "", _tope(total["end"]))):
            return total
        return {**_resta(total, parte, "LongTermDebtCurrent", "deuda a largo total − la parte que vence en un año"),
                "filed": max(total.get("filed") or "", parte.get("filed") or "") or None}

    return {k: neta(k, total) for k, total in deuda.items()}


def _trimestres(hechos: dict, derivar: bool) -> dict[str, tuple[str, dict]]:
    """{cierre: (etiqueta, hecho)} de cada trimestre que dan los hechos de una partida
    ({(inicio, cierre): (etiqueta, hecho)}, de cualquier duración): el suelto o, si no
    viene, el acumulado menos el acumulado anterior del MISMO ejercicio (mismo inicio).

    Los 10-Q dan el flujo de caja solo acumulado, así que sin esto el CFO del segundo y
    del tercer trimestre no existiría."""
    duracion = {k: _dias(e) or 0 for k, (_, e) in hechos.items()}

    def de(rango: tuple[int, int]) -> dict:
        return {k: v for k, v in hechos.items() if rango[0] <= duracion[k] <= rango[1]}

    trimestres, seis, nueve, anos = (de(r) for r in (_DIAS_TRIMESTRE, _DIAS_SEIS_MESES, _DIAS_NUEVE_MESES, _DIAS_ANO))
    salida: dict[str, tuple[str, dict]] = {}
    for (_, fin), v in trimestres.items():
        salida.setdefault(fin, v)
    if not derivar:
        return salida
    for previos, largos, metodo in ((trimestres, seis, "seis meses − primer trimestre"),
                                    (seis, nueve, "nueve meses − seis meses"),
                                    (nueve, anos, "año (10-K) − nueve meses")):
        for (inicio, fin), (tag, largo) in largos.items():
            corto = next((v for (i, _), v in previos.items() if i == inicio), None)
            if fin in salida or corto is None:
                continue
            derivado = _resta(largo, corto[1], corto[0], metodo)
            salida[fin] = (tag, {**derivado, "fp": "Q4"} if largos is anos else derivado)
    return salida


def parse_quarters(facts_json: dict, maximo: int = 12) -> list[dict]:
    """Trimestres normalizados, con su fecha de publicación y su linaje.

    El cuarto trimestre casi nunca se presenta suelto: el 10-K da el AÑO. Se
    deriva como año menos nueve meses —y se marca `derivado`— solo para
    partidas de flujo que se suman; el BPA no se deriva así (el número de
    acciones cambia entre trimestres y la resta daría un número falso).
    """
    gaap = (facts_json.get("facts") or {}).get("us-gaap") or {}
    ejercicios, mes_cierre, desfase = _calendario_fiscal(gaap)
    cierres = {cierre for _, cierre in ejercicios}
    por_fin: dict[str, dict] = {}

    def anotar(campo: str, fin: str, tag: str, e: dict) -> None:
        q = por_fin.setdefault(fin, {"end_date": fin, "_hechos": {}, "fuentes": {}})
        q[campo] = e["val"]
        q["fuentes"][campo] = procedencia(e, tag)
        q["_hechos"][campo] = e

    def ultimo_10q(fines) -> str | None:
        """Hasta qué trimestre llega una etiqueta. El cierre del ejercicio cuenta como el
        10-Q anterior, porque la etiqueta de los trimestres la dice el 10-Q: si el 10-K usa
        otra, llega a diciembre sin dar los demás, y al presentarse desaparecían los
        ingresos de los tres primeros hasta el 10-Q de mayo."""
        return max(((date.fromisoformat(f) - timedelta(days=100)).isoformat() if f in cierres else f for f in fines),
                   default=None)

    def leer_flujos(units: list[dict]) -> dict:
        return _originales(units, (_DIAS_TRIMESTRE[0], _DIAS_ANO[1]))

    flujos = {campo: _candidatas(gaap, tags, leer_flujos) for campo, tags in _FLOW_TAGS.items()}
    flujos["eps_diluted"] = _candidatas(gaap, ["EarningsPerShareDiluted"], leer_flujos, "USD/shares")
    suyo = _de_su_documento(_primer_documento(flujos))
    for campo, candidatas in flujos.items():
        en_trimestres = partial(_trimestres, derivar=campo != "eps_diluted")
        elegidos = _elegir(candidatas, suyo, lambda hechos, de=en_trimestres: ultimo_10q(de(hechos)))
        for fin, (tag, e) in en_trimestres(elegidos).items():
            anotar(campo, fin, tag, e)

    # Un saldo, solo si lo trae el documento del trimestre: el de diciembre se repite en los
    # tres 10-Q siguientes, y con otra etiqueta retrasaba el cuarto trimestre hasta mayo.
    conocido = {fin: max(f["presentado"] or "9999" for f in q["fuentes"].values()) for fin, q in por_fin.items()}
    for campo, etiquetas in _BALANCE_TAGS.items():
        saldos = _elegir(
            _candidatas(gaap, etiquetas, lambda units: {fin: e for (_, fin), e in _originales(units, None).items()}),
            lambda fin, e: (e.get("filed") or "") <= conocido.get(fin, ""), ultimo_10q)
        for fin, (tag, e) in saldos.items():
            anotar(campo, fin, tag, e)

    salida = []
    for fin in sorted(por_fin):
        q = por_fin[fin]
        hechos = q.pop("_hechos")
        if q.get("revenue") is None and q.get("net_income") is None:
            continue
        # La fecha de publicación del trimestre es la MÁS TARDÍA de sus
        # partidas: el trimestre completo no se conoció antes que su último dato.
        publicadas = [f.get("presentado") for f in q["fuentes"].values() if f.get("presentado")]
        q["filed_at"] = max(publicadas) if publicadas else None
        ano, trimestre = _etiqueta_fiscal(hechos.get("revenue") or hechos.get("net_income") or {}, mes_cierre, desfase)
        ejercicio = next((cierre for inicio, cierre in ejercicios if inicio < fin <= cierre), None)
        if ejercicio:
            # Con el ejercicio cerrado, sus trimestres llevan su nombre, y el que cierra con
            # él es el cuarto.
            ano, trimestre = str(_cierre_nominal(ejercicio).year + desfase), "Q4" if fin in cierres else trimestre
        q["fiscal_year"], q["fiscal_period"] = ano, trimestre
        q["periodo"] = (
            f"{q['fiscal_year']}-{q['fiscal_period']}"
            if q.get("fiscal_year") and q.get("fiscal_period")
            else None
        )
        salida.append(q)
    return salida[-maximo:]


def _portada_del_ejercicio(periodo: dict, portadas: list[dict]) -> dict | None:
    """La portada con el número de acciones que acompaña a las cuentas de ESTE ejercicio:
    la del documento que da sus cifras o, si no la trae, la primera posterior al cierre.

    La portada se fecha al presentar, así que la del 10-K de 2025 cae en 2026. Se cogía
    la primera del año natural, que era la del 10-K ANTERIOR: Netflix valoraba 2025 con
    los 427 M de acciones de enero de 2025 y no con los 4.222 M de después de su 10×1, y
    el DCF por acción salía entre 224 y 1.020 en vez de entre 23 y 104. Nunca una anterior
    al cierre, ni la del ejercicio siguiente: sin portada propia, no hay dato."""
    cierre = date.fromisoformat(periodo["end_date"])
    tope = (cierre + timedelta(days=_HASTA_EL_SIGUIENTE)).isoformat()
    suyas = sorted(
        (e for e in portadas if e.get("val") is not None and cierre.isoformat() <= (e.get("end") or "") < tope),
        key=lambda e: (e["end"], e.get("filed") or ""),
    )
    documentos = {f["accn"] for f in periodo["fuentes"].values() if f.get("accn")}
    return next((e for e in suyas if e.get("accn") in documentos), suyas[0] if suyas else None)


def parse_companyfacts(facts_json: dict) -> list[dict]:
    """Convierte el companyfacts de EDGAR en periodos anuales normalizados.

    Función pura (testeable con fixtures sin red). Devuelve una lista
    cronológica de dicts con end_date y los campos disponibles; un campo que
    la empresa no reporta queda como None, nunca se inventa.
    """
    gaap = (facts_json.get("facts") or {}).get("us-gaap") or {}
    dei = (facts_json.get("facts") or {}).get("dei") or {}

    per_year: dict[str, dict] = {}

    def publicado(period: dict, entry: dict) -> None:
        # La fecha de publicación más tardía entre los campos del
        # ejercicio: el periodo completo no se conoció antes que su
        # último dato. Quedarse con la más temprana adelantaría la
        # disponibilidad, que es el sesgo que esto viene a evitar.
        filed = entry.get("filed")
        if filed and filed > period.get("filed_at", ""):
            period["filed_at"] = filed

    def leer_flujos(units: list[dict]) -> dict:
        return _annual_entries(units, True)

    por_campo = {campo: _candidatas(gaap, tags, leer_flujos) for campo, tags in _FLOW_TAGS.items()}
    por_campo |= {campo: _candidatas(gaap, tags, lambda units: _annual_entries(units, False))
                  for campo, tags in _BALANCE_TAGS.items()}
    por_campo["eps_diluted"] = _candidatas(gaap, ["EarningsPerShareDiluted"], leer_flujos, "USD/shares")
    suyo = _de_su_documento(_primer_documento(por_campo))
    for campo, candidatas in por_campo.items():
        for year, (tag, entry) in _elegir(candidatas, suyo).items():
            period = per_year.setdefault(year, {"end_date": entry["end"], "fuentes": {}})
            period[campo] = entry["val"]
            # Linaje por partida: de qué etiqueta, de qué documento y de
            # qué fecha sale ESTE número. Sin esto, «CFO / beneficio =
            # 1,20×» no se podía reconstruir hasta el filing.
            period["fuentes"][campo] = procedencia(entry, tag)
            period["end_date"] = max(period["end_date"], entry["end"])
            publicado(period, entry)

    # Acciones en circulación: las de la portada del propio documento.
    portadas = (
        (dei.get("EntityCommonStockSharesOutstanding") or {}).get("units") or {}
    ).get("shares") or []
    for period in per_year.values():
        portada = _portada_del_ejercicio(period, portadas)
        if portada is not None:
            period["shares_outstanding"] = portada["val"]
            period["fuentes"]["shares_outstanding"] = procedencia(portada, "dei:EntityCommonStockSharesOutstanding")
            publicado(period, portada)

    # El ejercicio se nombra como lo nombra la empresa, igual que sus trimestres.
    _, _, desfase = _calendario_fiscal(gaap)
    periods = [
        {"fiscal_year": str(int(year) + desfase), **fields}
        for year, fields in sorted(per_year.items())
        if fields.get("revenue") is not None or fields.get("total_assets") is not None
    ]
    return periods[-8:]  # últimos 8 ejercicios: suficiente para CAGR 5A y F-score


class EdgarProvider(DataProvider):
    name = "edgar"
    capabilities = frozenset({"financials", "filings", "filing_document"})

    def __init__(self, user_agent: str, timeout: float = 30.0):
        self.user_agent = user_agent
        self.timeout = timeout

    def get_filing_document(self, url: str) -> dict:
        """El TEXTO de un filing concreto, no su metadato.

        `get_filings` devuelve la lista con sus URLs; esto trae el documento en
        sí, que es lo que hace falta para leer el MD&A o los factores de riesgo.
        Se restringe a sec.gov a propósito: la URL viaja desde la respuesta de
        otro endpoint y un fetch sin restringir sería una puerta abierta a que
        un dato de terceros dirija peticiones desde el servidor.
        """
        if not url.startswith("https://www.sec.gov/Archives/"):
            raise DataNotFoundError(
                "edgar: solo se descargan documentos de https://www.sec.gov/Archives/"
            )
        try:
            resp = httpx.get(
                url,
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"edgar: error de red: {exc}") from exc
        if resp.status_code == 404:
            raise DataNotFoundError(f"edgar: documento no encontrado: {url}")
        if resp.status_code != 200:
            raise ProviderError(f"edgar: HTTP {resp.status_code} al leer el documento")
        return {"url": url, "html": resp.text, "as_of": iso_utc()}

    def _get(self, url: str) -> dict:
        try:
            resp = httpx.get(
                url, headers={"User-Agent": self.user_agent}, timeout=self.timeout
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"edgar: error de red: {exc}") from exc
        if resp.status_code == 404:
            raise DataNotFoundError("edgar: recurso no encontrado")
        if resp.status_code == 403:
            raise ProviderError(
                "edgar: acceso rechazado — revisa que EDGAR_USER_AGENT tenga "
                "tu nombre y email reales (requisito de la SEC)"
            )
        if resp.status_code != 200:
            raise ProviderError(f"edgar: HTTP {resp.status_code}")
        # Como en Finnhub: un 200 que no es JSON es un fallo del proveedor, no
        # un ValueError que sube sin capturar (revisión de M3).
        try:
            return resp.json()
        except ValueError as exc:
            raise ProviderError("edgar: respuesta no es JSON") from exc

    def _cik_for(self, symbol: str) -> int:
        now = time.time()
        if not _cik_cache["map"] or now - _cik_cache["fetched_at"] > _CIK_TTL:
            data = self._get(TICKER_MAP_URL)
            _cik_cache["map"] = {
                row["ticker"].upper(): int(row["cik_str"]) for row in data.values()
            }
            _cik_cache["fetched_at"] = now
        # La SEC escribe las clases con guion («BRK-B»); la app y Finnhub, con punto.
        cik = _cik_cache["map"].get(symbol.upper()) or _cik_cache["map"].get(con_guion(symbol))
        if cik is None:
            raise DataNotFoundError(
                f"edgar: {symbol} no está registrado en la SEC (¿empresa no-EE. UU. o ETF?)"
            )
        return cik

    def get_financials(self, symbol: str) -> dict:
        cik = self._cik_for(symbol)
        facts = self._get(FACTS_URL.format(cik=cik))
        periods = parse_companyfacts(facts)
        if not periods:
            raise DataNotFoundError(f"edgar: sin estados financieros anuales para {symbol}")
        return {
            "symbol": symbol.upper(),
            "cik": cik,
            "entity": facts.get("entityName"),
            "periods": periods,
            "moneda": MONEDA_ESTADOS,
            # Trimestres con fecha de publicación y linaje: los resultados de
            # cada trimestre frente a lo que se esperaba de él.
            "quarters": parse_quarters(facts),
            "as_of": iso_utc(),
        }

    def get_filings(self, symbol: str) -> dict:
        cik = self._cik_for(symbol)
        data = self._get(SUBMISSIONS_URL.format(cik=cik))
        recent = (data.get("filings") or {}).get("recent") or {}
        forms = recent.get("form") or []
        dates = recent.get("filingDate") or []
        accessions = recent.get("accessionNumber") or []
        docs = recent.get("primaryDocument") or []
        items = recent.get("items") or []

        filings, insider = [], []
        for i, (form, date, accn, doc) in enumerate(zip(forms, dates, accessions, docs)):
            entry = {
                "type": form,
                "filed_at": date,
                "accession_no": accn,
                "url": (
                    f"https://www.sec.gov/Archives/edgar/data/{cik}/"
                    f"{accn.replace('-', '')}/{doc}"
                ),
            }
            if form == "8-K" and i < len(items):
                # De qué va: «2.02,9.01» son resultados; «5.02», un cambio de directivos.
                entry["items"] = items[i]
            if form in _INSIDER_FORMS and len(insider) < 40:
                insider.append(entry)
            elif form in _COMPANY_FORMS and len(filings) < 40:
                filings.append(entry)
        return {
            "symbol": symbol.upper(),
            "cik": cik,
            "filings": filings,
            "insider_filings": insider,
            "as_of": iso_utc(),
        }
