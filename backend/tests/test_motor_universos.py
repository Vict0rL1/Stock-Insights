"""Qué empresas compite cada mercado, y qué se dice de las que no (24 dic).

La lista del NASDAQ decía «Comprar» de STRD, una preferente de Strategy puntuada con
las cuentas de la ordinaria, y puntuaba un ETF y 19 símbolos muertos (MOTOR-8). En
Canadá, Brookfield (BN) era la única empresa de «consumo básico» y no salía en ninguna
parte (MOTOR-12).
"""

from __future__ import annotations

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.analysis.markets import MARKETS, load_market, sectores_de, universes_meta
from app.analysis.universes import UNIVERSES
from app.providers.base import iso_utc
from app.routers.signals import SECTOR_SIN_COMPARABLES, _today
from tests.fixtures.extremos import ServicioLista

_ruta = Path(__file__).resolve().parent.parent / "scripts" / "refresh_universes.py"
_spec = importlib.util.spec_from_file_location("refresh_universes", _ruta)
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)

DE_ACCIONES = [m for m in MARKETS if m != "cripto"]


@pytest.mark.parametrize("symbol, nombre, ordinaria", [
    ("AGNCM", "AGNC Investment Corp.", False), ("BPYPP", "Brookfield Property Partners L.P.", False),
    ("SOFIW", "SoFi Technologies, Inc.", False), ("BTSGU", "BrightSpring Tangible Equity Unit", False),
    ("HONAV", "Honeywell Aerospace Inc. Common Stock When Issued", False),
    ("ETHA", "iShares Ethereum Trust ETF", False),
    ("GOOGL", "Alphabet Inc.", True), ("RYAAY", "Ryanair Holdings plc", True), ("CMCSA", "Comcast Corporation", True),
    ("FCNCA", "First Citizens BancShares, Inc.", True), ("UAL", "United Airlines Holdings, Inc.", True),
    ("BRK.B", "Berkshire Hathaway", True),
])
def test_la_quinta_letra_del_nasdaq_dice_si_es_la_ordinaria(symbol, nombre, ordinaria):
    assert script.is_common_stock(symbol, nombre) is ordinaria


@pytest.mark.parametrize("mercado", DE_ACCIONES)
def test_los_archivos_cumplen_lo_que_el_script_filtraria(mercado):
    """El CSV se corrigió con la red cerrada: que no se separe de la regla escrita."""
    companias = load_market(mercado)["companies"]
    assert [c["symbol"] for c in companias
            if not script.is_common_stock(c["symbol"], c["name"]) or c["symbol"] in script.KNOWN_BAD] == []
    corregidos = {s: x for s, x in sectores_de(mercado).items() if s in script.SECTOR_CORREGIDO}
    assert corregidos == {s: script.SECTOR_CORREGIDO[s] for s in corregidos}
    assert universes_meta()["markets"][mercado]["companies"] == len(companias)


def test_los_sectores_corregidos_son_los_del_indice_cuando_esta():
    sp500 = sectores_de("us_sp500")
    comunes = {s for s in script.SECTOR_CORREGIDO if s in sp500}
    assert comunes == {"FFIV", "FISV", "TTWO"}
    assert {s: sp500[s] for s in comunes} == {s: script.SECTOR_CORREGIDO[s] for s in comunes}


def test_los_simbolos_que_cambiaron_de_nombre():
    # Uniswap es UNI7083-USD en Yahoo; BNY Mellon y Marsh McLennan estrenaron ticker.
    assert "UNI7083-USD" in {c["symbol"] for c in load_market("cripto")["companies"]}
    financiero = set(UNIVERSES["financiero"]["symbols"])
    assert {"BNY", "MRSH"} <= financiero and not {"BK", "MMC"} & financiero
    assert financiero <= set(sectores_de("us_sp500"))


def test_el_script_quita_lo_que_ya_no_cotiza_y_conserva_lo_que_no_se_pudo_saber(capsys):
    hoy = date.today()
    precios = {"VIVA": {"fecha_cierre": hoy.isoformat()}, "WBD": {"fecha_cierre": (hoy - timedelta(days=80)).isoformat()},
               "CERN": None, "CAIDA": None}

    class Yahoo:
        def get_bulk_momentum(self, symbols):
            return {"prices": {s: precios[s] for s in symbols}, "fallidos": ["CAIDA"] if "CAIDA" in symbols else [],
                    "as_of": iso_utc()}

    filas = [{"symbol": s, "name": s, "sector": "X"} for s in precios]
    assert [f["symbol"] for f in script.solo_las_que_cotizan(filas, Yahoo(), bloque=2)] == ["VIVA", "CAIDA"]
    assert "fuera CERN: Yahoo no la tiene" in capsys.readouterr().out


def test_si_yahoo_corta_a_mitad_no_se_borra_a_nadie_ni_se_escribe_nada(monkeypatch, tmp_path):
    """Con el proveedor de verdad: sacaba del NASDAQ a ADP, ADSK, AEIS y AEP, vivas,
    porque «Yahoo no la tiene»."""
    from app.providers.yfinance_provider import YFinanceProvider
    from tests.test_motor_descarga_masiva import _yahoo_real

    grupo = ["AAPL", "ABNB", "ACGL", "ADBE", "ADI", "ADP", "ADSK", "AEIS", "AEP"]
    _yahoo_real(monkeypatch, set(grupo[:5]), {})
    filas = [{"symbol": s, "name": s, "sector": "X"} for s in grupo]
    with pytest.raises(SystemExit, match="sin precio 4 de 9 símbolos.*no se escribe ningún archivo"):
        script.solo_las_que_cotizan(filas, YFinanceProvider())
    # Y sale antes de escribir el primero: el S&P 500 se guardaba aunque fallara Canadá.
    monkeypatch.setattr(script, "DATA_DIR", tmp_path)
    monkeypatch.setattr(script, "build_sp500", lambda: filas[:1])
    monkeypatch.setattr(script, "_findb_rows", list)
    monkeypatch.setattr(script, "build_nasdaq", lambda _r: filas)
    monkeypatch.setattr(script, "build_canada", lambda _r, exclude: filas)
    with pytest.raises(SystemExit):
        script.main()
    assert list(tmp_path.iterdir()) == []


def test_ninguna_empresa_de_un_mercado_desaparece_sin_motivo(session_factory):
    """«Puntuadas 42 de 44», completa y sin decir cuáles ni por qué."""
    with session_factory() as s:
        d = _today("canada", False, 600, ServicioLista(), s)
    todas = {c["symbol"] for c in load_market("canada")["companies"]}
    motivos = {u["symbol"]: u["reason"] for u in d["unavailable"]}
    assert d["complete"] and todas == {x["symbol"] for x in d["signals"]} | set(motivos)
    assert motivos == {"EMA": SECTOR_SIN_COMPARABLES}
    assert "BN" in {x["symbol"] for x in d["signals"]}


def test_un_fallo_en_un_sector_pequeno_no_se_lee_como_que_no_hay_comparables(session_factory, monkeypatch):
    """DUK, SO y NEE, con EDGAR en 503 solo para NEE: el motivo es pasajero."""
    from app.providers.base import ProviderError
    from app.routers import signals
    from app.routers.signals import SECTOR_A_MEDIAS
    from tests.test_motor_descarga_masiva import Edgar, Yahoo, servicio

    real = load_market("us_sp500")
    monkeypatch.setattr(signals, "load_market", lambda _k: {**real, "sectors": {
        sector: [{"symbol": s, "name": s} for s in symbols] for sector, symbols in {
            "Information Technology": ["AAPL", "MSFT", "NVDA"], "Utilities": ["DUK", "SO", "NEE"]}.items()}})

    class SinNee(Edgar):
        def get_financials(self, symbol):
            if symbol == "NEE":
                raise ProviderError("edgar: HTTP 503")
            return super().get_financials(symbol)

    with session_factory() as s:
        d = _today("us_sp500", True, 600, servicio(session_factory, Yahoo(), SinNee()), s)
    motivos = {u["symbol"]: u["reason"] for u in d["unavailable"]}
    assert d["complete"] is False and set(motivos) == {"DUK", "SO", "NEE"}
    assert motivos["DUK"] == motivos["SO"] == SECTOR_A_MEDIAS and "falló una fuente" in SECTOR_A_MEDIAS


def test_la_posicion_que_no_se_pudo_puntuar_lleva_su_motivo(session_factory, monkeypatch):
    from datetime import datetime, timezone

    from fastapi.testclient import TestClient

    from app.db.engine import get_session
    from app.db.models import Instrument, Position
    from app.deps import get_service
    from app.main import app

    with session_factory() as s:
        for symbol in ("EMA", "KO"):
            i = Instrument(symbol=symbol, name=symbol, currency="USD")
            s.add(i)
            s.flush()
            s.add(Position(instrument_id=i.id, quantity=10, cost_basis=50.0, stop=40.0,
                           opened_at=datetime(2026, 1, 2, tzinfo=timezone.utc)))
        s.commit()

    def sesion():
        with session_factory() as s:
            yield s

    sv = ServicioLista()
    app.dependency_overrides[get_service], app.dependency_overrides[get_session] = (lambda: sv), sesion
    try:
        with TestClient(app) as c:
            filas = {p["symbol"]: p for p in c.get("/api/signals/today?market=canada").json()["cartera"]["posiciones"]}
    finally:
        app.dependency_overrides.clear()
    assert filas["EMA"]["sin_puntuar"] == SECTOR_SIN_COMPARABLES
    assert "sin_puntuar" not in filas["KO"]  # esa sí es de fuera
