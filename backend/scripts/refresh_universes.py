"""Regenera los universos de mercado a partir de fuentes públicas.

Por qué un script y no una lista escrita a mano: son más de 800 empresas con su
sector (la de cripto, veinte, sí está elegida a mano). Escribirlas de memoria garantizaría erratas silenciosas (un ticker
mal, una empresa que ya salió del índice, un sector equivocado que además
distorsiona los z-scores). Aquí la lista sale de fuentes citables y se puede
volver a generar cuando envejezca.

    python scripts/refresh_universes.py

Fuentes:
- S&P 500: datasets/s-and-p-500-companies (Open Data Commons PDDL), que a su
  vez sigue la lista de Wikipedia. Trae símbolo, nombre y sector GICS.
- NASDAQ: JerBouma/FinanceDatabase (MIT), sin fondos, preferentes ni derechos.
- Canadá: la misma, filtrada a empresas canadienses
  cotizadas en NYSE/NASDAQ. Se usan sus tickers estadounidenses a propósito:
  esas empresas presentan ante la SEC (formulario 40-F), así que EDGAR las
  cubre igual que a las estadounidenses y no hay que bajar a fuentes peores.

FinanceDatabase no quita lo que deja de cotizar, así que lo que sale de ella se
comprueba contra Yahoo (`solo_las_que_cotizan`): hace falta red hacia las tres.
"""

from __future__ import annotations

import bz2
import csv
import io
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import punto_en_el_tiempo as pit  # noqa: E402
from app import validacion  # noqa: E402

DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "data"

SP500_URL = (
    "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/"
    "main/data/constituents.csv"
)
FINDB_URL = (
    "https://raw.githubusercontent.com/JerBouma/FinanceDatabase/"
    "main/compression/equities.bz2"
)

# Solo acciones ordinarias: descarta warrants (CVE-WT), preferentes y notas,
# que cotizan con el ticker de la empresa pero no son la acción.
COMMON_STOCK_RE = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")
NOT_COMMON_IN_NAME = ("%", " Note", " Notes", " Pfd", " Preferred", " Warrant", " ETF", " When Issued")
# En el NASDAQ, la quinta letra dice qué es: preferentes (I, M, N, O, P), bonos
# convertibles (G, H), derechos (R), con warrants (T), unidades (U), «when issued»
# (V) y warrants (W). Las cuatro clases preferentes de AGNC (AGNCM, N, O y P) se
# puntuaban con las cuentas de la ordinaria como cuatro inmobiliarias más. Las demás
# (A, B y K, clases con voto; L; Y y F, extranjeras) son acciones: GOOGL, RYAAY.
NO_ORDINARIA_NASDAQ_RE = re.compile(r"^[A-Z]{4}[GHIMNOPRTUVW]$")

# Defectos de la fuente que los filtros mecánicos no pueden detectar. Cada
# entrada lleva su motivo: esto documenta un error ajeno, no es criterio
# propio sobre qué empresa merece estar.
KNOWN_BAD = {
    # NYSE lista AQN (acción ordinaria) y AQNB por separado; AQNB son las
    # "6.20% Fixed-to-Floating Subordinated Notes Series 2019-A due 2079",
    # es decir deuda. Sus "fundamentales" no son los de una acción.
    "AQNB": "notas subordinadas de Algonquin, no la acción ordinaria (AQN)",
    # Samsara es estadounidense (sede en San Francisco); FinanceDatabase la
    # etiqueta como canadiense.
    "IOT": "empresa estadounidense mal etiquetada como canadiense en la fuente",
    # La fuente da a las preferentes de Strategy el mismo nombre que a la ordinaria
    # (MSTR) y su ticker no lo dice: la lista llegó a decir «Comprar» de STRD.
    **{s: "preferente de Strategy, no la acción ordinaria (MSTR)" for s in ("STRC", "STRD", "STRF", "STRK")},
}

# Sectores mal puestos en la fuente. Un sector equivocado mueve el z-score de todas
# las demás: con Fiserv, Wise y PayPay entre las inmobiliarias del NASDAQ, lo que se
# decía de Equinix no significaba nada; y Brookfield (BN), única empresa de «consumo
# básico» de Canadá, no se puntuaba nunca. Los de FFIV, FISV y TTWO, como en el S&P 500.
SECTOR_CORREGIDO = {
    "BN": "Financials",
    "FFIV": "Information Technology",
    "FISV": "Financials",
    "PAYP": "Financials",
    "TTWO": "Communication Services",
    "WSE": "Financials",
}


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "analisis-bursatil"})
    with urllib.request.urlopen(request, timeout=180) as response:
        return response.read()


def is_common_stock(symbol: str, name: str) -> bool:
    if not COMMON_STOCK_RE.match(symbol) or NO_ORDINARIA_NASDAQ_RE.match(symbol):
        return False
    return not any(token in name for token in NOT_COMMON_IN_NAME)


def build_sp500() -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(fetch(SP500_URL).decode("utf-8"))))
    out = []
    for row in rows:
        symbol, name, sector = row["Symbol"], row["Security"], row["GICS Sector"]
        if not (symbol and name and sector):
            continue
        out.append({"symbol": symbol, "name": name, "sector": sector})
    return sorted(out, key=lambda r: r["symbol"])


def _findb_rows() -> list[dict]:
    raw = bz2.decompress(fetch(FINDB_URL)).decode("utf-8", "replace")
    return list(csv.DictReader(io.StringIO(raw)))


def build_nasdaq(rows: list[dict]) -> list[dict]:
    """Grandes cotizadas del NASDAQ, por bolsa y tamaño.

    NO es el índice Nasdaq-100: no hay fuente pública y fiable de su
    composición que se pueda automatizar, y afirmar que lo es sería atribuirle
    una precisión que el dato no tiene. Es lo que dice ser — las mayores
    cotizadas del NASDAQ — y así se etiqueta en la UI.

    A diferencia de Canadá, este mercado **no** deduplica contra el S&P 500:
    los mercados son vistas, no particiones. Que NVDA salga en ambas listas es
    correcto, y su puntuación difiere en cada una porque cambia con quién se
    la compara.
    """
    out = []
    for row in rows:
        if row["exchange"] != "NMS":
            continue
        if (row["delisted"] or "").strip().lower() in {"true", "1", "yes"}:
            continue
        if row["market_cap"] not in {"Mega Cap", "Large Cap"}:
            continue
        symbol, name, sector = row["symbol"], row["name"], row["sector"]
        if not (symbol and name and sector) or not is_common_stock(symbol, name):
            continue
        if symbol in KNOWN_BAD:
            continue
        out.append({"symbol": symbol, "name": name.strip(), "sector": SECTOR_CORREGIDO.get(symbol, sector)})
    return sorted(out, key=lambda r: r["symbol"])


def build_canada(rows: list[dict], exclude: set[str]) -> list[dict]:
    out = []
    for row in rows:
        if row["country"] != "Canada" or row["exchange"] not in {"NMS", "NYQ"}:
            continue
        if (row["delisted"] or "").strip().lower() in {"true", "1", "yes"}:
            continue
        # Solo grandes: por debajo de esto la cobertura de fundamentales en los
        # tiers gratuitos es tan irregular que el z-score sería ruido.
        if row["market_cap"] not in {"Mega Cap", "Large Cap"}:
            continue
        symbol, name, sector = row["symbol"], row["name"], row["sector"]
        if not (symbol and name and sector) or not is_common_stock(symbol, name):
            continue
        if symbol in KNOWN_BAD:
            continue
        # Una empresa ya presente en el S&P 500 no se duplica: se puntúa una vez,
        # en el mercado donde la comparación con sus pares es más limpia.
        # Canadá es un mercado residual: recoge empresas que no cubre ya el
        # S&P 500, donde sus comparables son más limpios. Por eso deduplica y
        # el NASDAQ no.
        if symbol in exclude:
            continue
        out.append({"symbol": symbol, "name": name.strip(), "sector": SECTOR_CORREGIDO.get(symbol, sector)})
    return sorted(out, key=lambda r: r["symbol"])


def solo_las_que_cotizan(rows: list[dict], proveedor=None, bloque: int = 100) -> list[dict]:
    """Quita las que Yahoo ya no tiene o cuyo último cierre es de hace semanas.

    La marca `delisted` de FinanceDatabase no basta: Cerner (comprada en 2022),
    Xilinx (2022) o Signature Bank (quebró en 2023) seguían en la lista, sin precio.
    Las que Yahoo no pudo dar se quedan, y se dicen: no saberlo no es que no coticen.
    Si cortó a mitad de un bloque no se sigue: no se sabría cuáles quitar, y las
    muertas volverían a entrar. Con el proveedor sin pasar por el router, que es quien
    rechaza esa descarga, se pasa aquí la misma comprobación."""
    if proveedor is None:
        from app.providers.yfinance_provider import YFinanceProvider

        proveedor = YFinanceProvider()
    vivas = []
    for i in range(0, len(rows), bloque):
        trozo = rows[i:i + bloque]
        r = proveedor.get_bulk_momentum([x["symbol"] for x in trozo])
        try:
            validacion.validar("bulk_momentum", r)
        except validacion.PayloadInvalido as exc:
            raise SystemExit(f"Yahoo cortó a mitad ({exc}): no se escribe ningún archivo. Repítelo más tarde.") from None
        for fila in trozo:
            precio = r["prices"].get(fila["symbol"])
            if fila["symbol"] in r["fallidos"]:
                print(f"  se queda {fila['symbol']}: Yahoo no pudo decir si cotiza")
                vivas.append(fila)
            elif precio is None:
                print(f"  fuera {fila['symbol']}: Yahoo no la tiene")
            elif pit.sin_cotizar(precio.get("fecha_cierre"), r["as_of"]):
                print(f"  fuera {fila['symbol']}: sin cotizar desde {precio['fecha_cierre']}")
            else:
                vivas.append(fila)
    return vivas


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["symbol", "name", "sector"])
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Todo se comprueba antes de escribir nada: a medias, los archivos no cuadrarían
    # entre sí ni con lo que dice `universes_meta.json`.
    sp500 = build_sp500()
    findb = _findb_rows()  # se descarga una vez y lo usan los dos mercados
    nasdaq = solo_las_que_cotizan(build_nasdaq(findb))
    canada = solo_las_que_cotizan(build_canada(findb, exclude={r["symbol"] for r in sp500}))

    write_csv(DATA_DIR / "universe_us_sp500.csv", sp500)
    write_csv(DATA_DIR / "universe_nasdaq.csv", nasdaq)
    write_csv(DATA_DIR / "universe_canada.csv", canada)

    meta = {
        "retrieved_at": datetime.now(timezone.utc).date().isoformat(),
        "markets": {
            "us_sp500": {"source": SP500_URL, "companies": len(sp500)},
            "nasdaq": {"source": FINDB_URL, "companies": len(nasdaq)},
            "canada": {"source": FINDB_URL, "companies": len(canada)},
        },
    }
    (DATA_DIR / "universes_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"S&P 500: {len(sp500)} empresas")
    print(f"NASDAQ:  {len(nasdaq)} empresas")
    print(f"Canadá:  {len(canada)} empresas")


if __name__ == "__main__":
    main()
