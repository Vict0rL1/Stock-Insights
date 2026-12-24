"""«No se pudo consultar el calendario» no es «no presenta» (MOTOR-4 / TESIS-3).

Con Finnhub caído, o sin su clave —es la única fuente—, la lista recomendaba comprar
una empresa la víspera de sus resultados, con la regla «no cumple» en la traza y «sin
resultados en los próximos 7 días» como dato bueno en la confianza (24 dic). Aquí se
comprueba que se vea como desconocido. Si además aplaza la compra lo decide Victor:
la acción no cambia.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.analysis import confianza
from app.analysis.decision import decide
from app.analisis_empresa import analizar
from app.providers.router import SIN_CLAVE, AllProvidersFailedError
from app.routers.signals import _proximos_resultados
from tests.fakes_empresa import ServicioFalso, periodo

AHORA = datetime(2026, 9, 12, 14, 35, tzinfo=timezone.utc)
SANO = {"last": 104.0, "sma200": 92.0, "daily_vol_pct": 1.2, "estado": "valido"}
MOTIVOS = [{"finnhub": SIN_CLAVE}, {"finnhub": "finnhub: HTTP 502"}]


def _regla(d: dict) -> dict:
    return next(r for r in d["reglas"] if r["id"] == "resultados_proximos")


class SinCalendario(ServicioFalso):
    motivos = MOTIVOS[0]

    def get(self, tipo, **kw):
        if tipo == "earnings_calendar":
            raise AllProvidersFailedError(tipo, self.motivos)
        return super().get(tipo, **kw)


def test_el_motor_deja_la_regla_desconocida_y_lo_dice_sin_cambiar_la_accion():
    sabido = decide({"score": 0.8}, SANO)
    d = decide({"score": 0.8}, SANO, sin_calendario=True)
    assert d["action"] == sabido["action"] == "comprar" and d["levels"] == sabido["levels"]
    assert _regla(sabido)["resultado"] == "no_cumple" and "sin_calendario" not in sabido
    assert _regla(d)["resultado"] == "desconocido" and d["sin_calendario"] is True
    assert "No se sabe si presenta resultados" in " ".join(d["reasons"])


def test_cripto_no_tiene_resultados_que_consultar():
    d = decide({"score": 0.8}, SANO, clase="cripto", sin_calendario=True)
    assert _regla(d)["resultado"] == "no_cumple" and "sin_calendario" not in d


@pytest.mark.parametrize("motivos", MOTIVOS)
def test_la_lista_distingue_el_calendario_caido_del_que_no_trae_a_nadie(motivos):
    sv = SinCalendario(datetime.now(timezone.utc))
    sv.motivos = motivos
    assert _proximos_resultados(sv) is None
    vivo = ServicioFalso(datetime.now(timezone.utc))
    assert _proximos_resultados(vivo) == {}
    vivo.calendario = [{"symbol": "TRV", "date": datetime.now(timezone.utc).date().isoformat()}]
    assert set(_proximos_resultados(vivo)) == {"TRV"}


def test_las_compras_de_la_lista_llevan_el_aviso_tambien_sin_traza(session_factory):
    """La traza solo viaja en la lista corta: la marca, en todas las compras."""
    from app.routers.signals import _today
    from tests.fixtures.extremos import ServicioLista

    class Lista(ServicioLista):
        def get(self, tipo, **kw):
            if tipo == "earnings_calendar":
                raise AllProvidersFailedError(tipo, MOTIVOS[0])
            return super().get(tipo, **kw)

    with session_factory() as s:
        d = _today("us_sp500", False, 600, Lista(), s)
    compras = [x["decision"] for x in d["signals"] if x["decision"]["action"] == "comprar"]
    assert any("reglas" not in c for c in compras) and all(c["sin_calendario"] for c in compras)


def _analisis(session_factory, sv) -> dict:
    sv.empresa("ACME", score=0.8, periodos=[
        periodo(a, f"{a + 1}-02-10", revenue=1000e6 * (a - 2020), operating_income=200e6, net_income=150e6,
                eps_diluted=1.5, equity=900e6, total_assets=2000e6, cfo=220e6, capex=50e6, shares_outstanding=100e6)
        for a in (2022, 2023, 2024, 2025)])
    with session_factory() as s:
        return analizar("ACME", sv, s, ahora=AHORA, con_pares=False)


def test_la_ficha_y_su_confianza_no_dan_por_bueno_lo_que_no_se_consulto(session_factory):
    sabido = _analisis(session_factory, ServicioFalso(AHORA))
    a = _analisis(session_factory, SinCalendario(AHORA))
    assert a["decision"]["action"] == sabido["decision"]["action"] == "comprar"
    assert "calendario_sin_consultar" not in sabido and "sin clave" in a["calendario_sin_consultar"]
    factores = {f["id"]: f for f in a["confianza"]["factores"]}
    assert factores["resultados_proximos"]["estado"] == "desconocido"
    assert "no se sabe si presenta resultados" in factores["resultados_proximos"]["detalle"]
    # Una sola causa, un solo punto débil: ni en `faltan` ni entre las reglas sin evaluar.
    assert factores["reglas_desconocidas"]["estado"] == "ok"
    assert a["confianza"]["debiles"] == sabido["confianza"]["debiles"] + 1
    assert a["faltan"] == sabido["faltan"]


def test_con_fecha_conocida_manda_la_fecha():
    d = decide({"score": 0.8}, SANO, resultados_en="2026-09-15", sin_calendario=True)
    assert d["action"] == "vigilar" and _regla(d)["resultado"] == "cumple"
    con_fecha = confianza.evaluar({"resultados_proximos": "2026-09-15", "calendario_sin_consultar": "x"}, AHORA)
    assert next(f for f in con_fecha["factores"] if f["id"] == "resultados_proximos")["estado"] == "debil"


def test_la_misma_empresa_escrita_de_otra_forma_en_el_calendario(session_factory):
    from app.analisis_empresa import _resultados_proximos

    sv = ServicioFalso(AHORA)
    pasado = (AHORA + timedelta(days=2)).date().isoformat()
    sv.calendario = [{"symbol": "BRK.B", "date": pasado}, {"symbol": None, "date": pasado}]
    assert _resultados_proximos(sv, "BRK-B", AHORA) == (pasado, None)
    assert _resultados_proximos(sv, "BTC-USD", AHORA) == (None, None)
