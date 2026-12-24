"""El gráfico de la ficha: por fecha, y con indicadores que no dependen del rango.

Con Yahoo real (24 dic): el RSI 14 de BTC-USD era 44,3 en 1Y y 21,4 (sobreventa)
en 1M, con las mismas barras; «YTD» empezaba el 18 de diciembre del año anterior y
«1Y» de una cripto eran ocho meses (PANTALLAS_EMPRESA-7 y 9, VALORACION-13,
PROVEEDORES-14).
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

import pytest
import time_machine
from fastapi.testclient import TestClient

from app.deps import get_service
from app.main import app


def _barras(hasta: date, paso_dias: int = 1, n: int = 1500, laborables: bool = True) -> list[dict]:
    """Un precio que sube y baja, para que el RSI dependa de cuánta historia vea."""
    dias, d = [], hasta
    while len(dias) < n:
        if paso_dias > 1 or not laborables or d.weekday() < 5:
            dias.append(d)
        d -= timedelta(days=paso_dias)
    salida = []
    for i, dia in enumerate(reversed(dias)):
        c = 100.0 + 0.02 * i + 12.0 * math.sin(i / 23.0) + 3.0 * math.sin(i / 3.0)
        salida.append({"ts": f"{dia} 00:00:00", "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1e6})
    return salida


class Servicio:
    """Devuelve las últimas `outputsize` barras, como los proveedores de verdad."""

    def __init__(self, hasta: date, laborables: bool = True, n: int = 1500):
        self.diarias = _barras(hasta, laborables=laborables, n=n)
        self.semanales = _barras(hasta, paso_dias=7, n=n)
        self.pedidos: list[tuple] = []

    def get(self, tipo, **kw):
        assert tipo == "price_history"
        self.pedidos.append((kw["interval"], kw["outputsize"]))
        barras = self.semanales if kw["interval"] == "1week" else self.diarias
        return {"symbol": kw["symbol"], "interval": kw["interval"], "currency": "USD", "source": "yfinance",
                "as_of": datetime.now(timezone.utc).isoformat(), "bars": barras[-kw["outputsize"]:]}


@pytest.fixture
def pedir():
    def _pedir(servicio, rango, ahora):
        app.dependency_overrides[get_service] = lambda: servicio
        with time_machine.travel(ahora, tick=False):
            r = TestClient(app).get(f"/api/stocks/ACME/history?range={rango}")
        assert r.status_code == 200, r.text
        return r.json()
    yield _pedir
    app.dependency_overrides.clear()


HOY = date(2026, 12, 24)
AHORA = datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc)


def _dia(barra) -> date:
    return date.fromisoformat(barra["ts"][:10])


def test_el_rsi_y_las_medias_son_los_mismos_en_todos_los_rangos_diarios(pedir):
    sv = Servicio(HOY)
    r = {rango: pedir(sv, rango, AHORA)["indicators"] for rango in ("1M", "3M", "6M", "YTD", "1Y")}
    for clave in ("rsi14", "sma20", "sma50", "sma200"):
        ultimos = {rango: ind[clave][-1] for rango, ind in r.items()}
        assert None not in ultimos.values() and len(set(ultimos.values())) == 1, (clave, ultimos)
    assert len({ind["macd"]["macd"][-1] for ind in r.values()}) == 1
    # Y una sola descarga sirve para los cinco (la misma entrada de caché).
    assert len(set(sv.pedidos)) == 1


# En cripto el año son 366 barras, no 252: es el caso que pide 600 (con 520 bastaba en acciones).
@pytest.mark.parametrize("laborables", [True, False], ids=["accion", "cripto"])
@pytest.mark.parametrize("rango", ["1M", "YTD", "1Y", "5Y", "10Y"])
def test_los_indicadores_cubren_todo_el_rango_y_van_alineados(pedir, rango, laborables):
    d = pedir(Servicio(HOY, laborables=laborables), rango, AHORA)
    n = len(d["bars"])
    for clave in ("sma20", "sma50", "sma200", "rsi14"):
        assert len(d["indicators"][clave]) == n
        # La SMA 200 no existía en 1M, 3M ni 6M, y en 1Y solo en las últimas 53 barras.
        assert None not in d["indicators"][clave], clave
    assert all(len(serie) == n for serie in d["indicators"]["macd"].values())


@pytest.mark.parametrize(("rango", "desde"), [
    ("1M", date(2026, 11, 24)), ("3M", date(2026, 9, 24)), ("6M", date(2026, 6, 24)), ("1Y", date(2025, 12, 24)),
    ("5Y", date(2021, 12, 24)), ("10Y", date(2016, 12, 24)),
])
@pytest.mark.parametrize("laborables", [True, False], ids=["accion", "cripto"])
def test_cada_rango_empieza_en_su_fecha_tambien_en_cripto(pedir, rango, desde, laborables):
    d = pedir(Servicio(HOY, laborables=laborables), rango, AHORA)
    margen = 7 if rango in ("5Y", "10Y") else 3  # una semana; un fin de semana
    assert timedelta(0) <= _dia(d["bars"][0]) - desde < timedelta(days=margen)
    assert _dia(d["bars"][-1]) == HOY


def test_ytd_empieza_en_el_ultimo_cierre_del_ano_anterior(pedir):
    d = pedir(Servicio(HOY), "YTD", AHORA)
    # La base del YTD es ese cierre; antes empezaba el 18 de diciembre.
    assert [str(_dia(b)) for b in d["bars"][:2]] == ["2025-12-31", "2026-01-01"]


def test_ytd_a_primeros_de_enero(pedir):
    # El 5 de enero, de cinco barras solo dos eran del año.
    d = pedir(Servicio(date(2026, 1, 5)), "YTD", datetime(2026, 1, 5, 22, 0, tzinfo=timezone.utc))
    assert [str(_dia(b)) for b in d["bars"]] == ["2025-12-31", "2026-01-01", "2026-01-02", "2026-01-05"]


def test_ytd_antes_de_la_primera_sesion_no_sale_vacio(pedir):
    d = pedir(Servicio(date(2025, 12, 31)), "YTD", datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc))
    assert [str(_dia(b)) for b in d["bars"]] == ["2025-12-31"]


def test_el_ano_de_ytd_es_el_de_nueva_york(pedir):
    # Las 02:00 UTC del 1 de enero siguen siendo el 31 de diciembre en ET.
    d = pedir(Servicio(date(2026, 12, 31)), "YTD", datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc))
    assert _dia(d["bars"][0]) == date(2025, 12, 31) and len(d["bars"]) > 200


def test_un_historico_viejo_no_sale_corto(pedir):
    # Desde la última barra, no desde hoy: con una copia de hace tres semanas, 1M sigue siendo un mes.
    d = pedir(Servicio(date(2026, 12, 3)), "1M", AHORA)
    assert _dia(d["bars"][0]) == date(2026, 11, 3) and _dia(d["bars"][-1]) == date(2026, 12, 3)


def test_una_salida_a_bolsa_reciente_ensena_lo_que_hay(pedir):
    d = pedir(Servicio(HOY, n=40), "1Y", AHORA)
    assert len(d["bars"]) == 40
    assert all(v is None for v in d["indicators"]["sma50"])  # sin historia no hay media: no se inventa
