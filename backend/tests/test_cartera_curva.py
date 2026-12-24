"""La curva de la cartera cuadra con lo que pasó (revisión del 24 dic, CARTERA-2, 8 y 9)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.analysis import historial as h
from app.main import app
from tests.fakes_empresa import ServicioFalso
from tests.test_cartera_revision9 import _cliente

HOY = date(2026, 9, 15)
DIAS = [date(2026, 1, 5) + timedelta(days=i) for i in range(200)]


def _pos(symbol, cantidad, coste=100.0, moneda="USD", abierta=DIAS[0]):
    return {"symbol": symbol, "quantity": cantidad, "cost_basis": coste, "currency": moneda,
            "opened_at": abierta, "closed_at": None}


def _exponencial(final: float, sube_y_baja: float = 0.0) -> list[tuple[date, float]]:
    """De 100 a `final` en 200 días, con un vaivén diario."""
    r = (final / 100.0) ** (1 / (len(DIAS) - 1))
    return [(d, 100.0 * r**i * (1 + (sube_y_baja if i % 2 else 0.0))) for i, d in enumerate(DIAS)]


# --- El rendimiento es el de la cartera ---------------------------------------------


@pytest.mark.parametrize("lotes", [
    [_pos("KO", 1000.0), _pos("NVDA", 1000.0)],
    [_pos("KO", 999.0), _pos("KO", 1.0), _pos("NVDA", 1000.0)],
    [_pos("KO", 1000.0), _pos("NVDA", 1.0), _pos("NVDA", 999.0)],
])
def test_comprar_y_no_tocar_rinde_lo_que_subio_el_valor(lotes):
    """A partes iguales, una plana y la otra ×5: la cartera ×3. Con los pesos del final
    de cada día, que ya llevan la subida, salía más; y con dos lotes solo contaba uno."""
    r = h.historial(lotes, {"KO": _exponencial(100.0), "NVDA": _exponencial(500.0, 0.05)}, hoy=HOY)
    real = (r["puntos"][-1]["valor"] / r["puntos"][0]["valor"] - 1) * 100
    assert r["resumen"]["rendimiento_pct"] == pytest.approx(real, abs=0.1)


def test_partir_un_lote_no_cambia_la_peor_caida():
    series = {"KO": _exponencial(100.0), "NVDA": [(d, 100.0 - (50.0 if 80 < i < 120 else 0.0)) for i, d in enumerate(DIAS)]}
    entero = h.historial([_pos("KO", 1000.0), _pos("NVDA", 100.0)], series, hoy=HOY)["resumen"]
    partido = h.historial([_pos("KO", 999.0), _pos("KO", 1.0), _pos("NVDA", 100.0)], series, hoy=HOY)["resumen"]
    assert partido == entero and entero["max_drawdown_pct"] == pytest.approx(-4.5, abs=0.1)


# --- Lo invertido no se mueve solo ----------------------------------------------------


CAD = [(DIAS[0] - timedelta(days=1), 1.25)] + [(d, 1.25 + 0.001 * i) for i, d in enumerate(DIAS)]


def test_lo_invertido_va_al_cambio_del_dia_de_la_compra():
    r = h.historial([_pos("RY.TO", 100.0, 125.0, "CAD")], {"RY.TO": _exponencial(110.0)}, {"CAD": CAD}, hoy=HOY)
    assert {p["invertido"] for p in r["puntos"]} == {10000.0}  # 12.500 CAD a 1,25
    # El valor, en cambio, sigue el cambio de cada día.
    assert r["puntos"][-1]["valor"] == pytest.approx(11000.0 / CAD[-1][1], abs=0.01)
    assert "Lo invertido, con el del día de cada compra" in r["aviso"]


def test_sin_cambio_del_dia_de_la_compra_va_al_de_hoy_y_se_dice():
    r = h.historial([_pos("RY.TO", 100.0, 125.0, "CAD")], {"RY.TO": _exponencial(110.0)}, {"CAD": CAD[60:]}, hoy=HOY)
    assert {p["invertido"] for p in r["puntos"] if p["abiertas"]} == {round(12500 / CAD[-1][1], 2)}
    assert "El coste de RY.TO va al tipo de hoy" in r["aviso"]


# --- Por la API -----------------------------------------------------------------------


@pytest.fixture
def servicio(session_factory):
    s = ServicioFalso(datetime.now(timezone.utc))
    s.cliente = _cliente(session_factory, s)
    yield s
    app.dependency_overrides.clear()


def _compra(c, **cuerpo):
    r = c.post("/api/portfolio/positions", json=cuerpo)
    assert r.status_code == 200, r.text


def test_la_curva_acaba_en_lo_mismo_que_la_tarjeta_invertido(servicio):
    hoy = servicio.ahora.date()
    dias = [hoy - timedelta(days=i) for i in range(300, 0, -1)]
    servicio.empresa("RY.TO", precio=150.0, score=None, moneda="CAD")
    servicio.historias["RY.TO"] = [{"ts": d.isoformat(), "close": 150.0} for d in dias]
    servicio.macro["DEXCAUS"] = [{"ts": d.isoformat(), "value": 1.21 + 0.0008 * i} for i, d in enumerate(dias)]
    _compra(servicio.cliente, symbol="RY.TO", quantity=100, cost_basis=125, opened_at=dias[50].isoformat())
    tarjeta = servicio.cliente.get("/api/portfolio").json()["summary"]["total_invested"]
    curva = servicio.cliente.get("/api/portfolio/historial").json()
    assert {p["invertido"] for p in curva["puntos"]} == {round(tarjeta, 2)}
    assert curva["resumen"]["invertido_actual"] == round(tarjeta, 2)


def test_el_primer_dia_vale_lo_que_costo_aunque_pague_dividendos(servicio):
    """1.000 KO a 57,61 el 20 dic 2023 «valían» 52.972 ese mismo día: el cierre
    ajustado por los dividendos que vinieron después."""
    dias = [date(2023, 12, 20) + timedelta(days=i) for i in range(400)]
    servicio.empresa("KO", precio=70.0, score=None)
    # Plana en 57,61, con dividendos: el ajustado empieza por debajo y acaba igual.
    ajustado = {d: 52.97 + (57.61 - 52.97) * i / (len(dias) - 1) for i, d in enumerate(dias)}
    servicio.historias["KO"] = [
        {"ts": d.isoformat(), "close": ajustado[d], "close_sin_dividendos": 57.61} for d in dias]
    _compra(servicio.cliente, symbol="KO", quantity=1000, cost_basis=57.61, opened_at="2023-12-20")
    r = servicio.cliente.get("/api/portfolio/historial").json()
    assert r["puntos"][0]["valor"] == r["puntos"][0]["invertido"] == 57610.0 == r["puntos"][-1]["valor"]
    assert r["resumen"]["rendimiento_pct"] == pytest.approx((57.61 / 52.97 - 1) * 100, abs=0.1)
    assert "El rendimiento y la peor caída cuentan los dividendos" in r["aviso"]
    assert "solo hay cierres ajustados" not in r["aviso"]


def test_una_reconstruccion_valora_con_el_cierre_que_se_vio(servicio, session_factory):
    from app import contexto_cartera

    dia = servicio.ahora.date() - timedelta(days=60)
    servicio.empresa("KO", precio=70.0, score=None)
    servicio.cache.set("price_history_long", {"symbol": "KO"}, {"bars": [
        {"ts": (dia + timedelta(days=i)).isoformat(), "close": 55.0, "close_sin_dividendos": 60.0} for i in range(50)]})
    _compra(servicio.cliente, symbol="KO", quantity=10, cost_basis=58, opened_at=dia.isoformat())
    with session_factory() as s:
        from app.db.models import Position

        s.query(Position).one().registrado_en = datetime(dia.year, dia.month, dia.day, tzinfo=timezone.utc)
        s.commit()
        ctx = contexto_cartera.construir(s, servicio, ahora=datetime(dia.year, dia.month, dia.day, 15, tzinfo=timezone.utc)
                                         + timedelta(days=30))
    assert ctx["posiciones"][0]["precio"] == 60.0


def test_un_historico_guardado_sin_el_cierre_de_verdad_lo_dice(servicio):
    servicio.empresa("KO", precio=70.0, score=None)
    servicio.cache.set("price_history_long", {"symbol": "KO"}, {"bars": servicio.historias["KO"]})
    _compra(servicio.cliente, symbol="KO", quantity=10, cost_basis=80,
            opened_at=(servicio.ahora.date() - timedelta(days=100)).isoformat())
    assert "De KO solo hay cierres ajustados por dividendos" in servicio.cliente.get(
        "/api/portfolio/historial").json()["aviso"]


def test_una_descarga_trae_los_dos_cierres(monkeypatch):
    """Los de T el 3 ene 2012, como los da Yahoo con `auto_adjust=False`."""
    import pandas as pd

    from app.providers.yfinance_provider import YFinanceProvider

    class Ticker:
        def history(self, **kw):
            assert kw["auto_adjust"] is False and kw["period"] == "max"
            return pd.DataFrame({"Close": [22.95], "Adj Close": [8.12]}, index=pd.to_datetime(["2012-01-03"]))

    p = YFinanceProvider()
    monkeypatch.setattr(p, "_ticker", lambda s: Ticker())
    assert p.get_price_history_long("T")["bars"] == [
        {"ts": "2012-01-03", "close": 8.12, "close_sin_dividendos": 22.95}]
