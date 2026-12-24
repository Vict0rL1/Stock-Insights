"""Llevar una cifra a la escala del precio de hoy (`app/desdoblamientos.py`).

Los desdoblamientos son los que da Yahoo de NVIDIA."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app import desdoblamientos as de
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError

NVDA = [{"fecha": "2021-07-20", "factor": 4.0}, {"fecha": "2024-06-10", "factor": 10.0}]


@pytest.mark.parametrize("momento, factor", [
    (date(2021, 1, 4), 40.0), (date(2024, 5, 6), 10.0), ("2024-05-06", 10.0),
    (datetime(2024, 6, 9, 23, tzinfo=timezone.utc), 10.0),
    (date(2024, 6, 10), 1.0),  # ese día ya se negocia en la escala nueva
    # Con hora, lo escrito antes de las 9:30 de Nueva York va en la vieja: la noche del 9 (ya
    # 10 en UTC) y esa mañana.
    (datetime(2024, 6, 10, 0, 30, tzinfo=timezone.utc), 10.0), ("2024-06-10T13:29:00+00:00", 10.0),
    (datetime(2024, 6, 10, 13, 30, tzinfo=timezone.utc), 1.0), (datetime(2024, 6, 10, 13, 30), 1.0),
    (date(2026, 1, 1), 1.0), (None, 1.0),
])
def test_el_factor_cuenta_solo_los_posteriores(momento, factor):
    assert de.factor_desde(NVDA, momento) == factor


def test_el_importe_no_cambia_al_ajustar():
    f = de.factor_desde(NVDA, date(2024, 5, 6))
    acciones, coste, stop = de.acciones(5, f), de.por_accion(900.0, f), de.por_accion(675.0, f)
    assert (acciones, coste, stop) == (50, 90.0, 67.5) and acciones * coste == 5 * 900.0
    assert de.por_accion(None, f) is None and de.acciones(None, f) is None


def test_un_agrupamiento_va_al_reves():
    f = de.factor_desde([{"fecha": "2025-03-03", "factor": 0.1}], date(2025, 1, 1))
    assert (de.acciones(100, f), de.por_accion(0.5, f)) == (pytest.approx(10), pytest.approx(5.0))
    assert de.describir([{"fecha": "2025-03-03", "factor": 0.1}], date(2025, 1, 1)) == "se agrupó 1×10 el 3 mar 2025"


def test_se_dice_cual_fue():
    assert de.describir(NVDA, date(2024, 5, 6)) == "se desdobló 10×1 el 10 jun 2024"
    assert de.describir(NVDA, date(2021, 1, 4)) == "se desdobló 4×1 el 20 jul 2021 y se desdobló 10×1 el 10 jun 2024"
    assert de.describir(NVDA, date(2025, 1, 1)) is None


def test_lo_ilegible_y_el_ruido_no_ajustan_nada():
    sucios = [{"fecha": "2025-01-01", "factor": 0.0}, {"fecha": None, "factor": 2.0}, {"fecha": "2025-01-01", "factor": 1.001},
              None, {"fecha": "2025-01-01", "factor": float("nan")}]
    assert de.factor_desde(sucios, date(2020, 1, 1)) == 1.0


class _Servicio:
    def __init__(self, r):
        self.r = r

    def get(self, *_, **__):
        if isinstance(self.r, Exception):
            raise self.r
        return self.r


def test_no_saberlo_no_es_que_no_hubiera():
    assert de.consultar(_Servicio({"splits": NVDA}), "NVDA") == de.Consulta(NVDA, True)
    assert de.consultar(_Servicio(DataNotFoundError("x")), "X") == de.Consulta([], True)
    assert de.consultar(_Servicio(AllProvidersFailedError("splits", {"yfinance": "HTTP 503"})), "X") == de.Consulta()


@pytest.mark.parametrize("ahora, sesion", [
    (datetime(2024, 6, 10, 13, 30, tzinfo=timezone.utc), date(2024, 6, 10)),  # lunes, 9:30 ET
    (datetime(2024, 6, 10, 13, 29, tzinfo=timezone.utc), date(2024, 6, 7)),  # aún no ha abierto: la del viernes
    (datetime(2024, 6, 9, 18, tzinfo=timezone.utc), date(2024, 6, 7)),  # domingo
    (datetime(2024, 12, 24, 1, tzinfo=timezone.utc), date(2024, 12, 23)),  # las 20:00 del 23 en Nueva York
])
def test_la_ultima_sesion_que_abrio(ahora, sesion):
    assert de.ultima_apertura(ahora) == sesion


def test_un_factor_ilegible_se_rechaza_entero():
    from app import validacion

    assert validacion.validar("splits", {"splits": NVDA})["splits"] == NVDA
    for malo in ({"splits": None}, {"splits": [{"fecha": "2024-06-10", "factor": 0}]}, {"splits": [{"factor": 2}]}):
        with pytest.raises(validacion.PayloadInvalido):
            validacion.validar("splits", malo)


# --- Las cuentas de EDGAR en la escala del precio --------------------------------------

# Booking: 25×1 el 6-abr-2026, después de presentar el 10-K de 2025.
BKNG = [{"fecha": "2026-04-06", "factor": 25.0}]


def _periodo(ano: str, presentado: str, bpa: float, acciones: float) -> dict:
    f = {"presentado": presentado}
    return {"fiscal_year": ano, "end_date": f"{ano}-12-31", "filed_at": presentado, "revenue": 26.9e9,
            "eps_diluted": bpa, "shares_outstanding": acciones, "fuentes": {"eps_diluted": f, "shares_outstanding": f}}


def test_el_bpa_y_las_acciones_van_en_la_escala_del_precio():
    cuentas = {"periods": [_periodo("2025", "2026-02-20", 165.6, 32.3e6)], "quarters": []}
    p = de.ajustar_cuentas(cuentas, BKNG)["periods"][0]
    assert p["eps_diluted"] == pytest.approx(6.624) and p["shares_outstanding"] == pytest.approx(807.5e6)
    assert p["revenue"] == 26.9e9  # el importe total no cambia
    assert p["desdoblamiento"] == "se desdobló 25×1 el 6 abr 2026"
    assert cuentas["periods"][0]["eps_diluted"] == 165.6  # una copia: lo cacheado no se toca


def test_un_10k_posterior_al_desdoblamiento_ya_trae_la_escala_nueva():
    p = de.ajustar_cuentas({"periods": [_periodo("2026", "2027-02-20", 7.1, 800e6)]}, BKNG)["periods"][0]
    assert (p["eps_diluted"], p["shares_outstanding"]) == (7.1, 800e6) and "desdoblamiento" not in p


def test_cada_cifra_con_su_propia_fecha_de_presentacion():
    # Las acciones salen de una portada posterior al BPA.
    p = _periodo("2025", "2026-02-20", 165.6, 807.5e6)
    p["fuentes"]["shares_outstanding"] = {"presentado": "2026-05-05"}
    a = de.ajustar_cuentas({"periods": [p]}, BKNG)["periods"][0]
    assert a["eps_diluted"] == pytest.approx(6.624) and a["shares_outstanding"] == 807.5e6


def test_sin_poder_consultarlos_las_cuentas_lo_dicen():
    cuentas = {"periods": [_periodo("2025", "2026-02-20", 165.6, 32.3e6)]}
    a = de.ajustar_cuentas(cuentas, None)
    assert a["desdoblamientos_sin_comprobar"] is True and a["periods"] == cuentas["periods"]
    assert "desdoblamientos_sin_comprobar" not in de.ajustar_cuentas(cuentas, [])
    assert de.ajustar_cuentas(None, []) is None


@pytest.mark.parametrize("factor, es", [
    # Los 18 que trajo Yahoo del S&P 500 el 24 dic: diez desdoblamientos y ocho que no.
    (0.2, True), (2.0, True), (25.0, True), (4.0, True), (5.0, True), (1 / 3, True), (10.0, True), (8.0, True), (3.0, True),
    (2.793, False), (1.272, False), (1.067, False), (6.665, False), (1.241, False), (0.9535, False), (1.118, False),
    (1.057, False),
    (1.5, True), (4 / 3, True), (0.05, True),
])
def test_una_escision_no_es_un_desdoblamiento(factor, es):
    assert de.es_desdoblamiento(factor) is es


def test_de_una_escision_no_se_dice_que_se_desdoblara():
    ctva = [{"fecha": "2026-10-01", "factor": 6.665}]
    assert de.describir(ctva, "2026-02-10") == (
        "dividió su precio entre 6,67 el 1 oct 2026 (una escisión u otra operación, no un desdoblamiento)")
    cuentas = {"periods": [{"filed_at": "2026-02-10", "eps_diluted": 2.0, "shares_outstanding": 675e6}]}
    (p,) = de.ajustar_cuentas(cuentas, ctva)["periods"]
    assert p["acciones_solo_de_escala"] is True
    (n,) = de.ajustar_cuentas(cuentas, [{"fecha": "2026-10-01", "factor": 2.0}])["periods"]
    assert "acciones_solo_de_escala" not in n
