"""Un companyfacts de EDGAR montado con la forma del de verdad.

Lo que los dobles de antes no tenían, y por eso no veían los fallos del 24 dic: cada
10-K repite los dos ejercicios anteriores con el `fy` del filing, la portada lleva la
fecha en que se presenta (la del 10-K de 2025 es de 2026) y los 10-Q traen la suya."""

from __future__ import annotations

from datetime import date, timedelta


def dias(iso: str, n: int) -> str:
    return (date.fromisoformat(iso) + timedelta(days=n)).isoformat()


def ejercicio(inicio: str, fin: str, fy: int, acciones: float | None = None, **partidas) -> dict:
    """Un ejercicio con sus partidas de us-gaap tal como se presentaron."""
    return {"inicio": inicio, "fin": fin, "fy": fy, "acciones": acciones, "partidas": partidas}


BALANCE = {"Assets", "StockholdersEquity", "LongTermDebt", "LongTermDebtNoncurrent", "LongTermDebtCurrent",
           "CashAndCashEquivalentsAtCarryingValue"}


def montar(ejercicios: list[dict], portadas_10q: list[tuple] = (), trimestres: bool = False,
           presentar: int = 45) -> dict:
    """`portadas_10q`: [(fecha, acciones)]. `trimestres`: además, los tres 10-Q de cada
    ejercicio (91 días cada uno), con un cuarto de los ingresos y su acumulado."""
    hechos: dict[str, dict[str, list]] = {}
    portadas = []

    def anotar(tag, e, val, fy, fp, form, filed, accn, inicio=None, fin=None):
        unidad = "USD/shares" if tag.startswith("EarningsPerShare") else "USD"
        hecho = {"end": fin or e["fin"], "val": val, "fy": fy, "fp": fp, "form": form, "filed": filed, "accn": accn}
        if tag not in BALANCE:
            hecho["start"] = inicio or e["inicio"]
        hechos.setdefault(tag, {}).setdefault(unidad, []).append(hecho)

    for i, e in enumerate(ejercicios):
        filed, accn = dias(e["fin"], presentar), f"10K-{e['fy']}"
        for anterior in ejercicios[max(0, i - 2):i + 1]:
            for tag, val in anterior["partidas"].items():
                anotar(tag, anterior, val, e["fy"], "FY", "10-K", filed, accn)
        if e["acciones"] is not None:
            portadas.append({"end": dias(filed, -7), "val": e["acciones"], "accn": accn, "fy": e["fy"], "fp": "FY",
                             "form": "10-K", "filed": filed})
        if trimestres and "Revenues" in e["partidas"]:
            cuarto = e["partidas"]["Revenues"] / 4
            for k in range(3):
                desde, hasta = dias(e["inicio"], 91 * k), dias(e["inicio"], 91 * (k + 1) - 1)
                comun = (e["fy"], f"Q{k + 1}", "10-Q", dias(hasta, 25), f"10Q-{e['fy']}-{k + 1}")
                anotar("Revenues", e, cuarto, *comun, inicio=desde, fin=hasta)
                if k:
                    anotar("Revenues", e, cuarto * (k + 1), *comun, fin=hasta)
    for fecha, acciones in portadas_10q:
        portadas.append({"end": fecha, "val": acciones, "accn": f"10Q-{fecha}", "form": "10-Q", "fp": "Q1",
                         "fy": int(fecha[:4]), "filed": dias(fecha, 5)})
    return {
        "entityName": "Prueba",
        "facts": {
            "us-gaap": {t: {"units": u} for t, u in hechos.items()},
            # EDGAR las da en orden de fecha.
            "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": sorted(portadas, key=lambda p: p["end"])}}},
        },
    }


# Los cierres de verdad de tres empresas que no cierran el 31 de diciembre.
JNJ = [("2017-01-02", "2017-12-31", 2017, 76.5e9), ("2018-01-01", "2018-12-30", 2018, 81.6e9),
       ("2018-12-31", "2019-12-29", 2019, 82.1e9), ("2019-12-30", "2021-01-03", 2020, 82.6e9),
       ("2021-01-04", "2022-01-02", 2021, 93.8e9), ("2022-01-03", "2023-01-01", 2022, 94.9e9),
       ("2023-01-02", "2023-12-31", 2023, 85.2e9), ("2024-01-01", "2024-12-29", 2024, 88.8e9)]
# Home Depot nombra el ejercicio por el año en que EMPIEZA.
HD = [("2021-02-01", "2022-01-30", 2021, 151.2e9), ("2022-01-31", "2023-01-29", 2022, 157.4e9),
      ("2023-01-30", "2024-01-28", 2023, 152.7e9), ("2024-01-29", "2025-02-02", 2024, 159.5e9),
      ("2025-02-03", "2026-02-01", 2025, 164.7e9)]


def de_cierres(cierres: list[tuple], **kw) -> dict:
    return montar([ejercicio(a, b, fy, 1e9, Revenues=v, Assets=2 * v) for a, b, fy, v in cierres], **kw)
