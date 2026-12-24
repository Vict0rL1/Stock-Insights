"""Comparar dos reportes ya pagados, en el orden en que se analicen.

La lista de reportes sale del más reciente al más antiguo, así que lo natural es
analizar primero el último. La app respondía «Analiza el reporte previo y la
comparación aparecerá sola», la persona pagaba también el previo y la frase
volvía a salir, ahora sobre el trimestre de antes: solo se comparaba el recién
analizado hacia atrás, y la fila ya analizada perdía su botón
(24 dic). Y «el trimestre anterior» podía ser el mismo trimestre: un
10-Q de febrero se comparaba con el 8-K de resultados de dos días antes.

Con el modelo y EDGAR simulados: ningún test sale a la red.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db.engine import get_session
from app.db.models import EarningsAnalysis
from app.deps import get_llm, get_service
from app.main import app
from app.providers.base import iso_utc
from tests.test_earnings_api import HTML, FakeLLM, _filing

NUEVO, PREVIO = "0000320193-26-000010", "0000320193-25-000090"
COMUNICADO = "0000320193-26-000005"


class Servicio:
    """EDGAR con los reportes que pida cada caso; cuenta las descargas."""

    def __init__(self, *filings: dict):
        self.filings = list(filings)
        self.descargas = 0

    def get(self, data_type, **kwargs):
        comun = {"source": "edgar", "as_of": iso_utc(), "cached": False}
        if data_type == "filings":
            return {**comun, "symbol": kwargs["symbol"], "filings": self.filings}
        if data_type == "filing_document":
            self.descargas += 1
            return {**comun, "url": kwargs["url"], "html": HTML}
        raise AssertionError(f"tipo inesperado: {data_type}")


@pytest.fixture
def montar(session_factory):
    """Un cliente con los reportes dados. Devuelve (cliente, servicio, modelo)."""
    abiertos = []

    def _montar(*filings):
        service, llm = Servicio(*filings), FakeLLM()

        def sesion():
            with session_factory() as s:
                yield s

        app.dependency_overrides[get_service] = lambda: service
        app.dependency_overrides[get_llm] = lambda: llm
        app.dependency_overrides[get_session] = sesion
        cliente = TestClient(app).__enter__()
        abiertos.append(cliente)
        return cliente, service, llm

    yield _montar
    for c in abiertos:
        c.__exit__(None, None, None)
    app.dependency_overrides.clear()


def _guardar(session_factory, accn: str, fecha: str, tipo: str, bajo: float = 1.1) -> None:
    """Un análisis ya pagado, sin pasar por el modelo."""
    with session_factory() as s:
        s.add(EarningsAnalysis(
            symbol="AAPL", kind="extraccion", form_type=tipo, accession_no=accn, filed_at=fecha,
            source_url=f"https://www.sec.gov/Archives/{accn}.htm", doc_hash="x", verificacion=None,
            model="fake", usage=None,
            datos={"resumen": "", "menciona_guidance": True, "riesgos": [], "temas": [], "guidance": [
                {"metrica": "ingresos", "periodo": "Q4 2026", "valor_bajo": bajo, "valor_alto": bajo + 0.05,
                 "unidad": "miles de millones USD", "texto_literal": "…"}]}))
        s.commit()


DOS = (_filing(NUEVO, "2026-02-01"), _filing(PREVIO, "2025-11-01"))


def test_del_nuevo_al_viejo_la_comparacion_se_puede_pedir_sin_pagar_otra_vez_el_documento(montar):
    c, service, llm = montar(*DOS)
    primero = c.post("/api/earnings/AAPL/analizar", json={"accession_no": NUEVO}).json()
    assert primero["comparacion"]["disponible"] is False
    # La promesa que no se cumplía.
    assert "aparecerá sola" not in primero["comparacion"]["nota"]
    assert "Comparar con el anterior" in primero["comparacion"]["nota"]
    c.post("/api/earnings/AAPL/analizar", json={"accession_no": PREVIO})

    # El historial dice de cada análisis con cuál se puede comparar.
    pendientes = {e["accession_no"]: e["comparable_con"] for e in c.get("/api/earnings/AAPL").json()["extracciones"]}
    assert pendientes[NUEVO]["accession_no"] == PREVIO
    assert pendientes[PREVIO] is None

    descargas, llamadas = service.descargas, llm.extracciones
    r = c.post("/api/earnings/AAPL/comparar", json={"accession_no": NUEVO})
    assert r.status_code == 200
    comparacion = r.json()
    assert comparacion["disponible"] is True
    assert comparacion["accession_no"] == NUEVO
    assert comparacion["contra"]["accession_no"] == PREVIO
    assert comparacion["datos"]["variaciones_calculadas"][0]["direccion"] == "sube"
    # Una llamada, entre los dos JSON guardados: ni se descarga ni se relee nada.
    assert service.descargas == descargas
    assert llm.extracciones == llamadas + 1


def test_el_coste_de_comparar_se_ve_antes_sin_llamar_al_modelo(montar):
    c, service, llm = montar(*DOS)
    for accn in (NUEVO, PREVIO):
        c.post("/api/earnings/AAPL/analizar", json={"accession_no": accn, "comparar": False})
    descargas, llamadas = service.descargas, llm.extracciones
    r = c.get("/api/earnings/AAPL/comparar", params={"accession_no": NUEVO}).json()
    assert r["actual"]["accession_no"] == NUEVO and r["contra"]["accession_no"] == PREVIO
    assert r["coste"]["tokens_entrada"] == 12345
    assert (service.descargas, llm.extracciones) == (descargas, llamadas)


def test_una_comparacion_guardada_dice_contra_que_reporte_se_hizo(montar, session_factory):
    """Se servía solo al hacerla: el historial la devolvía sin `contra`, y
    pintarla rompía la pantalla (24 dic)."""
    c, _, _ = montar(*DOS)
    c.post("/api/earnings/AAPL/analizar", json={"accession_no": PREVIO})
    recien = c.post("/api/earnings/AAPL/analizar", json={"accession_no": NUEVO}).json()["comparacion"]
    historial = c.get("/api/earnings/AAPL").json()
    [guardada] = historial["comparaciones"]
    assert guardada["contra"] == recien["contra"]
    assert guardada["nota"] == recien["nota"] and guardada["disponible"] is True
    assert "NO una recomendación" in historial["disclaimer"]

    # Una comparación de antes no lo guardó: no se sabe, y no se supone.
    with session_factory() as s:
        fila = s.query(EarningsAnalysis).filter_by(kind="comparacion").one()
        fila.datos = {k: v for k, v in fila.datos.items() if k != "contra"}
        s.commit()
    [vieja] = c.get("/api/earnings/AAPL").json()["comparaciones"]
    assert vieja["contra"] is None


def test_el_10q_no_se_compara_con_el_comunicado_de_su_mismo_trimestre(montar, session_factory):
    _guardar(session_factory, PREVIO, "2025-11-01", "10-Q")
    _guardar(session_factory, COMUNICADO, "2026-01-30", "8-K", bajo=1.2)
    c, _, _ = montar(_filing(NUEVO, "2026-02-01"), _filing(COMUNICADO, "2026-01-30", "8-K"), _filing(PREVIO, "2025-11-01"))
    comparacion = c.post("/api/earnings/AAPL/analizar", json={"accession_no": NUEVO}).json()["comparacion"]
    assert comparacion["contra"]["accession_no"] == PREVIO


def test_si_solo_hay_el_comunicado_del_mismo_trimestre_se_dice_y_no_se_compara(montar, session_factory):
    _guardar(session_factory, COMUNICADO, "2026-01-30", "8-K")
    c, _, llm = montar(_filing(NUEVO, "2026-02-01"), _filing(COMUNICADO, "2026-01-30", "8-K"))
    comparacion = c.post("/api/earnings/AAPL/analizar", json={"accession_no": NUEVO}).json()["comparacion"]
    assert comparacion["disponible"] is False
    assert "un 8-K se compara con otro 8-K" in comparacion["nota"]
    assert llm.extracciones == 1
    # Y pedirlo aparte tampoco gasta: no hay con qué.
    assert c.get("/api/earnings/AAPL/comparar", params={"accession_no": NUEVO}).status_code == 409
    assert c.post("/api/earnings/AAPL/comparar", json={"accession_no": NUEVO}).json()["disponible"] is False
    assert llm.extracciones == 1


def test_el_10k_hace_de_cuarto_trimestre(montar, session_factory):
    _guardar(session_factory, PREVIO, "2025-11-01", "10-K")
    c, _, _ = montar(_filing(NUEVO, "2026-02-01"), _filing(PREVIO, "2025-11-01", "10-K"))
    comparacion = c.post("/api/earnings/AAPL/analizar", json={"accession_no": NUEVO}).json()["comparacion"]
    assert comparacion["contra"]["form_type"] == "10-K"


def test_comparar_un_reporte_sin_analizar_o_sin_ia_lo_dice(montar):
    c, service, _ = montar(*DOS)
    r = c.post("/api/earnings/AAPL/comparar", json={"accession_no": NUEVO})
    assert r.status_code == 404
    assert "no está analizado" in r.json()["detail"]
    app.dependency_overrides[get_llm] = lambda: None
    for r in (c.post("/api/earnings/AAPL/comparar", json={"accession_no": NUEVO}),
              c.get("/api/earnings/AAPL/comparar", params={"accession_no": NUEVO})):
        assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"]
    assert service.descargas == 0
