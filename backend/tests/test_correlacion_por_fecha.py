"""El tope por correlación casa los retornos por fecha (revisión del 24 dic, CARTERA-1),
y un saldo de cero no deja en «desconocido» el resto del efectivo (CARTERA-14)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

from app import contexto_cartera, oportunidad
from app.db.models import CashBalance, Instrument, Position
from tests.fakes_empresa import ServicioFalso

AHORA = datetime.now(timezone.utc)
DIAS = [d for i in range(420, 0, -1) if (d := AHORA.date() - timedelta(days=i)).weekday() < 5]


def _pareja(ruido=0.004, semilla=7):
    """Dos series que se mueven juntas (correlación ~0,9)."""
    rng = random.Random(semilla)
    a, b, pa, pb = [], [], 100.0, 100.0
    for d in DIAS:
        comun = rng.gauss(0, 0.01)
        pa *= 1 + comun + rng.gauss(0, ruido)
        pb *= 1 + comun + rng.gauss(0, ruido)
        a.append((d, pa))
        b.append((d, pb))
    return a, b


def _ficha(session_factory, serie_qqq, serie_idea):
    """La ficha de NVDA con un 24 % en QQQ y un 76 % en efectivo."""
    servicio = ServicioFalso(AHORA).empresa("QQQ", precio=100.0, score=None)
    servicio.cache.set("price_history_long", {"symbol": "QQQ"},
                       {"bars": [{"ts": d.isoformat(), "close": v} for d, v in serie_qqq], "as_of": AHORA.isoformat()})
    with session_factory() as s:
        inst = Instrument(symbol="QQQ", currency="USD", sector="ETF")
        s.add(inst)
        s.flush()
        s.add(Position(instrument_id=inst.id, quantity=240, cost_basis=90.0, stop=70.0, opened_at=AHORA))
        s.add(CashBalance(moneda="USD", importe=76000.0, as_of=AHORA, registrado_en=AHORA))
        s.commit()
        ctx = contexto_cartera.construir(s, servicio, ahora=datetime.now(timezone.utc))
        analisis = {"symbol": "NVDA", "sector": "Technology", "confianza": {"nivel": "alta"},
                    "decision": {"action": "comprar", "levels": {"peso_bruto_pct": 10.0}},
                    "mercado": {"vol_diaria_pct": 1.0, "precio": {"moneda": "USD"}}}
        return oportunidad.evaluar(s, analisis, ctx, serie_idea, datetime.now(timezone.utc))


@pytest.mark.parametrize("retraso", [0, 1, 3])
def test_unas_sesiones_de_retraso_no_borran_el_tope(session_factory, retraso):
    """El largo de QQQ vive siete días en la caché; la serie de la idea, seis horas."""
    qqq, nvda = _pareja()
    r = _ficha(session_factory, qqq[:-retraso or None], nvda)
    assert r["tamano"]["maximo_permitido"] == pytest.approx(0.01)
    assert any("grupo NVDA+QQQ" in x for x in r["sizing"]["recortes"])


def test_los_festivos_de_cada_bolsa_no_desordenan_nada():
    """Royal Bank en Nueva York y en Toronto, con todo recién bajado: 0,55 por posición
    en la lista y 0,93 por fecha."""
    ry, ry_to = _pareja(ruido=0.002)
    ny = [p for i, p in enumerate(ry) if i % 40 != 5]
    toronto = [p for i, p in enumerate(ry_to) if i % 40 != 17]
    c = oportunidad.correlaciones_por_fecha({"RY": ny, "RY.TO": toronto})
    assert c[("RY", "RY.TO")] > 0.9


def test_se_mide_el_ultimo_ano_tambien_para_decir_con_que_se_mueve(session_factory, monkeypatch):
    """Dos que solo se mueven juntas este último año: 0,09 con todo el histórico en «se
    mueve con X» y 1,0 en el tope, de la misma pareja en la misma ficha."""
    rng = random.Random(3)
    qqq, nvda, pa, pb = [], [], 100.0, 100.0
    for i in range(3000):
        d, z = AHORA.date() - timedelta(days=3000 - i), rng.gauss(0, 0.01)
        pa *= 1 + z
        pb *= 1 + (z if i > 2600 else rng.gauss(0, 0.01))
        qqq.append((d, pa))
        nvda.append((d, pb))
    comparados, evaluar = [], oportunidad.motor.evaluar
    monkeypatch.setattr(oportunidad.motor, "evaluar", lambda c, comparables, **k: (
        comparados.extend(comparables), evaluar(c, comparables, **k))[1])
    _ficha(session_factory, qqq, nvda)
    assert [(c["symbol"], c["correlacion_con_candidata"]) for c in comparados] == [("QQQ", 1.0)]


def test_una_posicion_con_poco_historico_no_deja_a_las_demas_sin_medir():
    a, b = _pareja()
    c = oportunidad.correlaciones_por_fecha({"A": a, "B": b, "NUEVA": a[-10:]})
    assert set(c) == {("A", "B")}


def test_cero_en_cualquier_moneda_son_cero_dolares(session_factory):
    """Con 10.000 USD y unos CAD que se pusieron a 0 porque no se pueden borrar."""
    with session_factory() as s:
        for moneda, importe in (("USD", 10000.0), ("CAD", 0.0)):
            s.add(CashBalance(moneda=moneda, importe=importe, as_of=AHORA, registrado_en=AHORA))
        s.commit()
        servicio = ServicioFalso(AHORA)  # sin ningún tipo de cambio
        r = oportunidad.efectivo_con_cambio(s, servicio, datetime.now(timezone.utc))
        assert (r["usd"], r["estado"]) == (10000.0, "valido")
        assert {d["moneda"]: d["usd"] for d in r["detalle"]} == {"USD": 10000.0, "CAD": 0.0}
        assert servicio.llamadas == []  # ni se pide el tipo
        s.add(CashBalance(moneda="CAD", importe=500.0, as_of=datetime.now(timezone.utc),
                          registrado_en=datetime.now(timezone.utc)))
        s.commit()
        assert oportunidad.efectivo_con_cambio(s, servicio, datetime.now(timezone.utc))["estado"] == "desconocido"
