"""Medir cómo salió una decisión congelada (TESIS-4 y TESIS-11, revisión del 24 dic).

La serie de la fuente se reescribe con cada desdoblamiento y cada dividendo, y la
copia de la caché puede llevar la barra de hoy a medias; la instantánea y su
resultado no se corrigen nunca. Las cifras de NFLX son las de Yahoo (10×1 el 17 nov
2025); las demás, inventadas."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import avisos
from app import punto_en_el_tiempo as pit
from app import snapshots as sn
from app.cache.cache import CacheStore, MarketDataService
from app.db.models import DecisionOutcome, DecisionSnapshot
from app.providers.router import AllProvidersFailedError

UTC = timezone.utc
GUION = Path(__file__).resolve().parent.parent / "scripts" / "evaluar_instantaneas.py"


def _t(texto: str) -> datetime:
    return datetime.fromisoformat(texto + "+00:00")


def _barra(dia, cotizado, ajustado=None) -> dict:
    return {"ts": str(dia), "close": cotizado if ajustado is None else ajustado, "close_sin_dividendos": cotizado}


def _snap(symbol="NFLX", fecha="2025-11-14", precio=1112.17, stop=950.0, objetivo=1500.0, accion="comprar"):
    return DecisionSnapshot(id=1, symbol=symbol, fecha=fecha, accion=accion, precio=precio, stop=stop,
                            objetivo=objetivo, horizonte_dias=sn.HORIZONTE_DIAS)


def _medir(snap, payload, hoy=date(2026, 1, 5)):
    serie = sn.serie_para_medir(payload, snap.symbol)
    return sn.evaluar_resultado(snap, serie["cierres"], hoy, splits=serie["splits"],
                                completa_hasta=serie["completa_hasta"], motivo=serie["motivo"])


NFLX = {
    "as_of": "2025-11-28T22:00:00+00:00",
    "splits": [{"fecha": "2015-07-15", "factor": 7.0}, {"fecha": "2025-11-17", "factor": 10.0}],
    "bars": [_barra("2025-11-13", 115.423), _barra("2025-11-14", 111.217), _barra("2025-11-17", 110.29),
             _barra("2025-11-21", 104.31), _barra("2025-11-28", 107.58)],
}


# --- TESIS-4: la escala --------------------------------------------------------


def test_un_desdoblamiento_posterior_no_cierra_la_cuenta_como_stop():
    r = _medir(_snap(), NFLX)
    assert r["estado"] == "abierta"  # antes: stop, −90,83 %, a 3 días y para siempre
    # El precio, en la escala de la instantánea; y se dice por cuánto se multiplicó.
    assert r["precio"] == pytest.approx(1075.8) and r["retorno_pct"] == -3.27
    assert r["detalle"]["factor"] == 10.0 and "10×1" in r["detalle"]["desdoblamiento"]
    assert "2015" not in r["detalle"]["desdoblamiento"]


def test_un_stop_tocado_de_verdad_tras_el_desdoblamiento_si_la_cierra():
    r = _medir(_snap(stop=1050.0), NFLX)
    assert (r["estado"], r["dias"]) == ("stop", 7) and r["precio"] == pytest.approx(1043.1)


def test_los_dividendos_cobrados_despues_no_tocan_el_stop():
    """MO: el cierre cotizado nunca bajó de 43,42; el ajustado por dividendos «tocaba» 42,31."""
    mo = {"as_of": "2023-06-30T22:00:00+00:00", "splits": [],
          "bars": [_barra("2023-01-10", 45.99, 43.0), _barra("2023-01-18", 45.0, 42.1), _barra("2023-06-30", 45.3)]}
    r = _medir(_snap("MO", "2023-01-10", 45.99, 42.31, 92.0), mo, date(2023, 6, 30))
    assert r["estado"] == "abierta" and "factor" not in r["detalle"]


def test_si_la_escala_no_cuadra_no_se_mide():
    """La fuente reescaló los precios y no trae el desdoblamiento: mejor sin datos que un −90 % inmutable."""
    r = _medir(_snap(), {**NFLX, "splits": []})
    assert r["estado"] == "sin_datos" and r["retorno_pct"] is None
    assert "escalas distintas" in r["detalle"]["motivo"]


def test_sin_cierres_de_ese_dia_la_escala_queda_sin_comprobar_y_se_dice():
    r = _medir(_snap("AAPL", "2026-06-29", 100.0, 90.0, 130.0),
               {"as_of": "2026-07-01T21:00:00+00:00", "bars": [_barra("2026-06-30", 101.0)], "splits": []}, date(2026, 7, 1))
    assert r["estado"] == "abierta" and "escala_sin_comprobar" in r["detalle"]
    assert "escala_sin_comprobar" not in _medir(_snap(), NFLX)["detalle"]


def test_un_cierre_ausente_se_salta():
    """El del propio día puede faltar: comparar la escala con él daba un TypeError."""
    r = sn.evaluar_resultado(_snap("AAPL", "2026-06-29", 100.0, 90.0, 130.0),
                             [(date(2026, 6, 29), None), (date(2026, 6, 30), 101.0), (date(2026, 7, 1), None)], date(2026, 7, 1))
    assert (r["estado"], r["precio"]) == ("abierta", 101.0)


def test_un_desplome_el_mismo_dia_no_parece_otra_escala():
    """Congelada por la mañana a 100; ese día cerró a 60 y el siguiente también: es un
    stop, y la cuenta tiene que decirlo."""
    barras = [_barra("2026-06-26", 101.0), _barra("2026-06-29", 60.0), _barra("2026-06-30", 60.0)]
    r = _medir(_snap("AAPL", "2026-06-29", 100.0, 90.0, 130.0),
               {"as_of": "2026-06-30T21:00:00+00:00", "bars": barras, "splits": []}, date(2026, 6, 30))
    assert r["estado"] == "stop" and r["retorno_pct"] == -40.0


@pytest.mark.parametrize("payload, motivo", [
    ({"as_of": "2025-11-28T22:00:00+00:00", "bars": [{"ts": "2025-11-28", "close": 107.58}]}, "sin ajustar por dividendos"),
    ({"bars": NFLX["bars"]}, "a qué hora se descargó"),
    (None, "sin histórico"),
])
def test_una_copia_que_no_sirve_para_medir_se_dice(payload, motivo):
    r = _medir(_snap(), payload)
    assert r["estado"] == "sin_datos" and motivo in r["detalle"]["motivo"]


def test_el_historico_largo_trae_los_dos_cierres_y_sus_desdoblamientos(monkeypatch):
    import pandas as pd

    from app.providers.yfinance_provider import YFinanceProvider
    from app.validacion import validar

    pedido = {}

    class Ticker:
        def history(self, **kw):
            pedido.update(kw)
            return pd.DataFrame({"Close": [115.42, 110.29], "Adj Close": [114.0, 110.29], "Stock Splits": [0.0, 10.0]},
                                index=pd.to_datetime(["2025-11-13", "2025-11-17"]).tz_localize("America/New_York"))

    p = YFinanceProvider()
    monkeypatch.setattr(p, "_ticker", lambda s: Ticker())
    r = validar("price_history_long", p.get_price_history_long("NFLX"))
    # `close` no cambia: es el que usan el estrés y Opciones.
    assert r["bars"][0] == {"ts": "2025-11-13", "close": 114.0, "close_sin_dividendos": 115.42}
    assert r["splits"] == [{"fecha": "2025-11-17", "factor": 10.0}]
    assert pedido["auto_adjust"] is False and pedido["period"] == "max"


# --- TESIS-11: solo cierres terminados ------------------------------------------


@pytest.mark.parametrize("momento, cripto, dia", [
    ("2026-07-01T14:00:00", False, date(2026, 6, 30)),  # 10:00 en Nueva York
    ("2026-07-01T20:15:00", False, date(2026, 6, 30)),  # 16:15: dentro del margen
    ("2026-07-01T20:20:00", False, date(2026, 7, 1)),
    ("2026-12-01T21:15:00", False, date(2026, 11, 30)),  # en invierno, una hora más tarde
    ("2026-07-02T02:00:00", False, date(2026, 7, 1)),   # Tokio ya va por la barra del 2
    ("2026-07-01T20:30:00", True, date(2026, 6, 30)),   # el día de cripto acaba a las 00:00 UTC
    ("2026-07-02T00:00:00", True, date(2026, 7, 1)),
    ("2026-07-01", False, None),                        # un día sin hora no prueba nada
])
def test_el_ultimo_dia_cerrado(momento, cripto, dia):
    marca = _t(momento) if "T" in momento else momento
    assert pit.ultimo_dia_cerrado(marca, cripto) == dia


def test_el_fin_de_semana_no_hay_sesion_que_esperar():
    domingo = _t("2026-07-05T12:00:00")
    assert pit.ultima_sesion_cerrada(domingo) == date(2026, 7, 3)
    assert pit.ultima_sesion_cerrada(domingo, cripto=True) == date(2026, 7, 4)


def test_el_cierre_es_el_mismo_que_el_de_la_vigilancia():
    assert (pit.CIERRE_DE_SESION, pit.MARGEN_DEL_CIERRE) == (avisos.CIERRE, avisos.MARGEN_TRAS_EL_CIERRE)


class _Mundo:
    """El comando de verdad sobre una caché de verdad, con una fuente que da lo que
    Yahoo daría en cada momento."""

    def __init__(self, session_factory, monkeypatch, barras_en, symbol="AAPL", fecha="2026-06-29T14:00:00"):
        self.reloj, self.caida, self.descargas, self.symbol = None, False, 0, symbol
        self.sesiones = session_factory

        class Router:
            def fetch(_, tipo, **kw):
                assert set(kw) == {"symbol"}, f"directiva de la caché en la fuente: {kw}"
                if self.caida:
                    raise AllProvidersFailedError(tipo, {"yfinance": "HTTP 429"})
                self.descargas += 1
                return {"symbol": symbol, "source": "yfinance", "as_of": self.reloj.isoformat(),
                        "splits": [], "bars": barras_en(self.reloj)}

        self.servicio = MarketDataService(Router(), CacheStore(session_factory, now=lambda: self.reloj))
        with session_factory() as s:
            sn.congelar(s, {"symbol": symbol, "score": 0.6, "price": {"last": 100.0, "currency": "USD"},
                            "decision": {"action": "comprar", "levels": {"stop": 90.0, "objetivo": 130.0}}},
                        origen="hoy:us_sp500", ahora=_t(fecha))
            s.commit()
        spec = importlib.util.spec_from_file_location("evaluar_instantaneas_m", GUION)
        self.guion = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.guion)
        monkeypatch.setattr(self.guion, "get_service", lambda: self.servicio)
        monkeypatch.setattr(self.guion, "SessionLocal", session_factory)
        monkeypatch.setattr(self.guion, "init_db", lambda: None)

    def visita(self, cuando: str):
        self.reloj = _t(cuando)
        self.servicio.get("price_history_long", symbol=self.symbol)

    def pasada(self, cuando: str, **kw) -> DecisionOutcome:
        self.reloj = _t(cuando)
        self.guion.evaluar(ahora=self.reloj, **kw)
        with self.sesiones() as s:
            return s.query(DecisionOutcome).order_by(DecisionOutcome.id.desc()).first()


def _un_susto_a_media_sesion(t: datetime) -> list[dict]:
    b = [_barra("2026-06-29", 100.0), _barra("2026-06-30", 101.0)]
    if t >= _t("2026-07-01T13:30:00"):
        b.append(_barra("2026-07-01", 89.5 if t < _t("2026-07-01T20:00:00") else 96.0))
    return b


def test_un_precio_de_media_sesion_no_cierra_la_cuenta(session_factory, monkeypatch):
    """A las 10:00 de Nueva York AAPL va por 89,5 con el stop en 90, y cierra a 96. La
    copia de esa hora vive 7 días, y el comando la leía como el cierre del día."""
    m = _Mundo(session_factory, monkeypatch, _un_susto_a_media_sesion)
    m.visita("2026-07-01T14:00:00")
    r = m.pasada("2026-07-01T20:30:00")
    assert (r.estado, r.precio, r.detalle["fecha_precio"]) == ("abierta", 96.0, "2026-07-01")


def test_lanzado_a_media_sesion_mide_hasta_ayer(session_factory, monkeypatch):
    m = _Mundo(session_factory, monkeypatch, _un_susto_a_media_sesion)
    r = m.pasada("2026-07-01T14:00:00")
    assert (r.estado, r.precio, r.detalle["fecha_precio"]) == ("abierta", 101.0, "2026-06-30")


def test_con_la_fuente_caida_o_solo_cache_la_copia_vale_hasta_donde_llega(session_factory, monkeypatch):
    m = _Mundo(session_factory, monkeypatch, _un_susto_a_media_sesion)
    m.visita("2026-07-01T14:00:00")
    m.caida = True
    r = m.pasada("2026-07-01T20:30:00")
    assert (r.estado, r.precio) == ("abierta", 101.0)
    r = m.pasada("2026-07-02T20:30:00", solo_cache=True)
    assert (r.estado, r.precio) == ("abierta", 101.0)
    # Y la copia sigue ahí para el estrés y Opciones.
    assert m.servicio.cache.get("price_history_long", {"symbol": "AAPL"}) is not None


def test_una_copia_que_llega_al_ultimo_cierre_no_se_vuelve_a_pedir(session_factory, monkeypatch):
    m = _Mundo(session_factory, monkeypatch, _un_susto_a_media_sesion)
    m.pasada("2026-07-03T20:30:00")
    assert m.descargas == 1
    m.pasada("2026-07-04T20:30:00")  # sábado
    m.pasada("2026-07-05T20:30:00")
    assert m.descargas == 1
    m.pasada("2026-07-06T20:30:00")
    assert m.descargas == 2


LIMITE = date(2026, 6, 29) + timedelta(days=sn.HORIZONTE_DIAS)  # 28 dic 2026


def _se_desploma_al_final(t: datetime) -> list[dict]:
    dias = [date(2026, 6, 29) + timedelta(days=i) for i in range((t.date() - date(2026, 6, 29)).days + 1)]
    return [_barra(d, 100.0 if d < LIMITE - timedelta(days=4) else 85.0) for d in dias if d.weekday() < 5]


def test_en_el_horizonte_no_se_pierde_un_stop_posterior_a_la_copia(session_factory, monkeypatch):
    m = _Mundo(session_factory, monkeypatch, _se_desploma_al_final)
    m.visita(f"{LIMITE - timedelta(days=6)}T21:30:00")
    # Con la fuente caída, la copia no llega al horizonte: no se cierra con su precio.
    m.caida = True
    assert m.pasada(f"{LIMITE}T21:30:00").estado == "abierta"
    m.caida = False
    r = m.pasada(f"{LIMITE + timedelta(days=1)}T21:30:00")
    assert (r.estado, r.retorno_pct) == ("stop", -15.0)


def test_el_dia_del_horizonte_antes_del_cierre_todavia_no_se_cierra():
    serie = {"as_of": f"{LIMITE}T15:00:00+00:00", "splits": [],
             "bars": _se_desploma_al_final(_t(f"{LIMITE - timedelta(days=5)}T21:30:00"))}
    snap = _snap("AAPL", "2026-06-29", 100.0, 90.0, 130.0)
    assert _medir(snap, serie, LIMITE)["estado"] == "abierta"
    serie["as_of"] = f"{LIMITE}T21:30:00+00:00"
    assert _medir(snap, serie, LIMITE)["estado"] == "horizonte"


def test_una_copia_de_la_version_anterior_se_vuelve_a_pedir(session_factory, monkeypatch):
    """La que guardó la app antes de descargar `close_sin_dividendos` está al día y no sirve."""
    m = _Mundo(session_factory, monkeypatch, _un_susto_a_media_sesion)
    m.reloj = _t("2026-07-01T20:25:00")
    m.servicio.cache.set("price_history_long", {"symbol": "AAPL"},
                         {"as_of": m.reloj.isoformat(), "bars": [{"ts": "2026-07-01", "close": 96.0}]})
    assert m.pasada("2026-07-01T20:30:00").precio == 96.0 and m.descargas == 1


# --- LIMPIEZA-7: el Python del cron ---------------------------------------------


def test_con_un_python_sin_dependencias_se_relanza_con_el_del_entorno(tmp_path):
    """La línea que daba el README usaba `/usr/bin/python3` y cada noche moría con
    «No module named 'sqlalchemy'». `-S -E` es un Python sin paquetes instalados."""
    raiz = tmp_path / "backend"
    (raiz / "scripts").mkdir(parents=True)
    (raiz / ".venv" / "bin").mkdir(parents=True)
    copia = raiz / "scripts" / GUION.name
    copia.write_text(GUION.read_text())
    falso = raiz / ".venv" / "bin" / "python"
    falso.write_text('#!/bin/sh\necho "relanzado: $@"\n')
    falso.chmod(0o755)
    entorno = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    r = subprocess.run([sys.executable, "-S", "-E", str(copia), "--solo-cache"], capture_output=True, text=True,
                       env=entorno, timeout=60)
    assert r.stdout.strip() == f"relanzado: {copia} --solo-cache", r.stderr
