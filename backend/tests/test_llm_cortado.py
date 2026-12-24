"""Una respuesta de la IA que no llegó a su final no se sirve ni se guarda.

El proveedor real (`AnthropicProvider`) y el SDK real contra un transporte HTTP
simulado: los tests de los endpoints usan un proveedor falso, y por eso nadie
recorría lo que hace el SDK cuando el modelo se queda sin tokens o declina a mitad.
"""

from __future__ import annotations

import json
import threading
import time

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app import pregunta_ia
from app.db.engine import get_session
from app.db.models import EarningsAnalysis, LlmOutput
from app.deps import get_llm
from app.llm.anthropic_provider import MAX_SALIDA, MAX_SALIDA_EXTRACCION, AnthropicProvider
from app.llm.base import LLMProvider, LLMUnavailableError, ModeloDeclino, RespuestaInservible
from app.llm.earnings_llm import AnalisisTrimestre
from app.llm.signal_llm import extract_events
from app.main import app

SONNET = "claude-sonnet-5-5"
PENSADO = {"type": "thinking", "thinking": "", "signature": "x"}
# Lo que se leía en pantalla, y se quedaba en la caché, como si fuera la respuesta.
A_MEDIAS = "La FDA aprobó el fármaco. **Ojo:** lo que NO dice es"
ANALISIS = {"resumen": "Ingresos al alza.", "guidance": [], "riesgos": [], "temas": [], "menciona_guidance": False}
ENTERO = json.dumps(ANALISIS)


def _proveedor(responder) -> tuple[AnthropicProvider, list[dict]]:
    p = AnthropicProvider("clave-de-prueba", SONNET)
    enviados: list[dict] = []

    def manejar(peticion):
        enviados.append(json.loads(peticion.content))
        return responder()

    p.client = anthropic.Anthropic(api_key="clave-de-prueba", max_retries=0,
                                   http_client=httpx2.Client(transport=httpx2.MockTransport(manejar)))
    return p, enviados


def _mensaje(contenido: list[dict], parada: str):
    """La respuesta de `create`: 3.000 tokens de entrada y 2.048 de salida."""
    return lambda: httpx2.Response(200, json={
        "id": "m", "type": "message", "role": "assistant", "model": SONNET, "content": contenido,
        "stop_reason": parada, "stop_sequence": None, "usage": {"input_tokens": 3000, "output_tokens": 2048}})


def _texto(t: str) -> dict:
    return {"type": "text", "text": t}


def _flujo(bloques: list[dict], parada: str | None):
    """El SSE de `stream`: 90.000 de entrada y 16.000 de salida. `parada=None`: la
    conexión se acaba sin mensaje final."""
    def respuesta():
        ev = [{"type": "message_start", "message": {
            "id": "m", "type": "message", "role": "assistant", "model": SONNET, "content": [], "stop_reason": None,
            "stop_sequence": None, "usage": {"input_tokens": 90000, "output_tokens": 1}}}]
        for i, b in enumerate(bloques):
            es_texto = b["type"] == "text"
            ev.append({"type": "content_block_start", "index": i, "content_block": _texto("") if es_texto else b})
            if es_texto:
                ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": b["text"]}})
            ev.append({"type": "content_block_stop", "index": i})
        if parada:
            ev += [{"type": "message_delta", "delta": {"stop_reason": parada, "stop_sequence": None},
                    "usage": {"output_tokens": 16000}}, {"type": "message_stop"}]
        cuerpo = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev)
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=cuerpo.encode())
    return respuesta


RESPALDO = {"type": "fallback", "from": {"model": SONNET}, "to": {"model": "claude-sonnet-5"},
            "trigger": {"type": "refusal", "category": None}}


# --- interpret -----------------------------------------------------------------------


def test_una_interpretacion_cortada_es_un_error_que_dice_lo_gastado():
    p, enviados = _proveedor(_mensaje([PENSADO, _texto(A_MEDIAS)], "max_tokens"))
    with pytest.raises(RespuestaInservible) as e:
        p.interpret("sistema", "texto")
    dicho = str(e.value)
    assert "se cortó por longitud" in dicho and "8.000 tokens" in dicho and A_MEDIAS not in dicho
    # 3.000 × 2 USD/M + 2.048 × 10 USD/M.
    assert "Se cobra igual: 0,0265\u00a0USD" in dicho and "3.000 tokens de entrada y 2.048 de salida" in dicho
    assert e.value.coste["usd"] == pytest.approx(0.0265, abs=1e-4)
    assert enviados[0]["max_tokens"] == MAX_SALIDA >= 8000
    # CLAUDE_MODEL es configurable: `effort` lo rechazan algunos, y `disabled`, otros.
    assert "thinking" not in enviados[0] and "output_config" not in enviados[0]


def test_si_todo_se_fue_en_pensar_tambien_se_dice_lo_gastado():
    p, _ = _proveedor(_mensaje([PENSADO], "end_turn"))
    with pytest.raises(RespuestaInservible, match="Respuesta vacía del modelo. Se cobra igual"):
        p.interpret("sistema", "texto")


@pytest.mark.parametrize("parada", ["model_context_window_exceeded", "server_timeout", "pause_turn"])
def test_cualquier_parada_que_no_sea_el_final_no_es_una_respuesta(parada):
    p, _ = _proveedor(_mensaje([_texto(A_MEDIAS)], parada))
    with pytest.raises(RespuestaInservible) as e:
        p.interpret("sistema", "texto")
    assert "paró antes de terminar" in str(e.value) and parada not in str(e.value)  # el código, al registro


def test_una_respuesta_entera_sigue_igual():
    p, _ = _proveedor(_mensaje([PENSADO, _texto("Todo dicho.")], "end_turn"))
    assert p.interpret("sistema", "texto") == {
        "content": "Todo dicho.", "model": SONNET, "usage": {"entrada": 3000, "salida": 2048}}


def test_la_clasificacion_de_noticias_cortada_queda_ausente(caplog):
    p, _ = _proveedor(_mensaje([_texto('[{"category": "guidance_al_alza", "confi')], "max_tokens"))
    assert extract_events(p, [{"headline": "X eleva su previsión"}]) == []
    assert "se cortó por longitud" in caplog.text  # y no «respuesta no es JSON»


# --- extract -------------------------------------------------------------------------


@pytest.mark.parametrize("parada, clase, dice", [
    ("max_tokens", RespuestaInservible, "La extracción se cortó por longitud"),
    ("refusal", ModeloDeclino, "El modelo declinó analizar este documento"),
    ("schema_enforcement_failed", RespuestaInservible, "paró antes de terminar"),
    (None, RespuestaInservible, "paró antes de terminar"),
])
def test_una_extraccion_a_medias_dice_por_que_y_lo_gastado(parada, clase, dice):
    """El SDK validaba el JSON al cerrarse el bloque, antes de llegar `stop_reason`:
    salía un `ValidationError` de Pydantic, y estos mensajes no se veían nunca."""
    p, _ = _proveedor(_flujo([PENSADO, _texto('{"resumen": "La empresa infor')], parada))
    with pytest.raises(clase) as e:
        p.extract("sistema", "documento", AnalisisTrimestre)
    assert dice in str(e.value)
    if parada is None:  # sin mensaje final no hay recuento: «no se sabe» no es 1 token
        assert e.value.coste["usd"] is None and "su coste no se conoce" in str(e.value)
    else:  # 90.000 × 2 USD/M + 16.000 × 10 USD/M
        assert e.value.coste["usd"] == pytest.approx(0.34)
        assert "0,34" in str(e.value) and "90.000 tokens de entrada y 16.000 de salida" in str(e.value)


def test_una_extraccion_que_no_cumple_el_esquema_lo_dice():
    p, _ = _proveedor(_flujo([_texto('{"resumen": "sin los demás campos"}')], "end_turn"))
    with pytest.raises(RespuestaInservible, match="no devolvió una estructura válida. Se cobra igual"):
        p.extract("sistema", "documento", AnalisisTrimestre)


def test_la_extraccion_pide_lo_mismo_que_pedia_el_sdk():
    """El esquema va ahora a mano en `output_config`: el mismo cuerpo que mandaba
    `output_format=` con la clase."""
    p, enviados = _proveedor(_flujo([PENSADO, _texto(ENTERO)], "end_turn"))
    r = p.extract("sistema", "documento", AnalisisTrimestre)
    assert r["data"] == ANALISIS and r["model"] == SONNET
    assert (r["usage"]["entrada"], r["usage"]["salida"]) == (90000, 16000)
    with p.client.beta.messages.stream(
            model=SONNET, max_tokens=MAX_SALIDA_EXTRACCION, betas=["server-side-fallback-2026-07-01"],
            fallbacks="default", system="sistema", messages=[{"role": "user", "content": "documento"}],
            thinking={"type": "adaptive"}, output_format=AnalisisTrimestre) as flujo:
        flujo.get_final_message()
    assert enviados[0] == enviados[1]


@pytest.mark.parametrize("antes, despues", [
    ('{"resumen": "Ingr', ENTERO),           # el de respaldo empieza de nuevo
    (ENTERO[:40], ENTERO[40:]),              # o sigue donde lo dejó el que declinó
])
def test_si_contesta_el_de_respaldo_a_mitad_la_respuesta_no_se_pierde(antes, despues):
    p, _ = _proveedor(_flujo([_texto(antes), RESPALDO, _texto(despues)], "end_turn"))
    assert p.extract("sistema", "documento", AnalisisTrimestre)["data"] == ANALISIS


# --- Los endpoints --------------------------------------------------------------------


@pytest.fixture
def cliente(session_factory):
    def sesion():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    def _con(llm):
        app.dependency_overrides[get_llm] = lambda: llm
        app.dependency_overrides[get_session] = sesion
        return TestClient(app, raise_server_exceptions=False)

    yield _con
    app.dependency_overrides.clear()


def test_una_noticia_cortada_no_se_guarda_y_al_repetir_se_pregunta_otra_vez(cliente, session_factory):
    respuestas = [_mensaje([_texto(A_MEDIAS)], "max_tokens"), _mensaje([_texto("Entera.")], "end_turn")]
    p, enviados = _proveedor(lambda: respuestas[min(len(enviados), 2) - 1]())
    c = cliente(p)
    cuerpo = {"headline": "La FDA aprueba", "symbol": "AAPL"}
    r = c.post("/api/news/interpret", json=cuerpo)
    assert r.status_code == 502 and "se cortó por longitud" in r.json()["detail"]
    with session_factory() as s:
        assert s.query(LlmOutput).count() == 0
    r = c.post("/api/news/interpret", json=cuerpo).json()
    assert r["content_md"] == "Entera." and r["cached"] is False


def test_analizar_un_reporte_que_se_corta_no_es_un_500(cliente, session_factory):
    from tests.test_earnings_api import FakeService

    from app.deps import get_service

    p, _ = _proveedor(_flujo([_texto('{"resumen": "La empresa infor')], "max_tokens"))
    c = cliente(p)
    app.dependency_overrides[get_service] = lambda: FakeService()
    r = c.post("/api/earnings/AAPL/analizar", json={})
    assert r.status_code == 503, r.text
    assert "La extracción se cortó por longitud" in r.json()["detail"] and "0,34" in r.json()["detail"]
    with session_factory() as s:
        assert s.query(EarningsAnalysis).count() == 0


def test_si_se_corta_la_comparacion_la_extraccion_ya_pagada_no_se_pierde(cliente, session_factory):
    from tests.test_earnings_api import FakeService

    from app.deps import get_service

    entera, cortada = _flujo([_texto(ENTERO)], "end_turn"), _flujo([_texto('{"cambios_de')], "max_tokens")
    respuestas = iter([entera, entera, cortada])
    p, enviados = _proveedor(lambda: next(respuestas)())
    c = cliente(p)
    app.dependency_overrides[get_service] = lambda: FakeService()
    assert c.post("/api/earnings/AAPL/analizar", json={"accession_no": "0000320193-25-000090"}).status_code == 200
    r = c.post("/api/earnings/AAPL/analizar", json={"accession_no": "0000320193-26-000010"})
    assert r.status_code == 200 and len(enviados) == 3, r.text
    comparacion = r.json()["comparacion"]
    assert comparacion["disponible"] is False and "se cortó por longitud" in comparacion["nota"]
    with session_factory() as s:
        assert s.query(EarningsAnalysis).count() == 2


# --- La misma consulta, dos veces a la vez ----------------------------------------------


class Lento(LLMProvider):
    model = "modelo-lento"

    def __init__(self):
        self.llamadas = 0

    def interpret(self, system, prompt):
        self.llamadas += 1
        time.sleep(0.4)
        return {"content": "Interpretada.", "model": self.model}


@pytest.fixture
def base_en_fichero(tmp_path):
    """Dos hilos de verdad: la base en memoria comparte una sola conexión."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db.models import Base

    motor = create_engine(f"sqlite:///{tmp_path / 'ia.db'}")
    Base.metadata.create_all(motor)
    yield sessionmaker(bind=motor)
    motor.dispose()


def _a_la_vez(que) -> list:
    salidas: list = []
    hilos = [threading.Thread(target=lambda: salidas.append(que())) for _ in range(2)]
    hilos[0].start()
    time.sleep(0.1)
    hilos[1].start()
    for h in hilos:
        h.join(10)
    return salidas


def test_pulsar_dos_veces_interpretar_paga_una_y_no_rompe_el_titular(cliente, base_en_fichero, monkeypatch):
    llm = Lento()
    c = cliente(llm)

    def sesion():
        with base_en_fichero() as s:
            yield s

    app.dependency_overrides[get_session] = sesion
    cuerpo = {"headline": "Titular X", "summary": "s", "symbol": "AAPL"}
    r = _a_la_vez(lambda: c.post("/api/news/interpret", json=cuerpo))
    assert [x.status_code for x in r] == [200, 200] and llm.llamadas == 1
    assert sorted(x.json()["cached"] for x in r) == [False, True]


def test_un_titular_con_dos_filas_guardadas_se_sigue_leyendo(cliente, session_factory):
    """Los que ya se rompieron: `prompt_hash` no es único, y con dos filas iguales
    `scalar_one_or_none` lanzaba. Ese titular daba 500 en cada intento."""
    llm = Lento()
    c = cliente(llm)
    cuerpo = {"headline": "Titular X", "symbol": "AAPL"}
    assert c.post("/api/news/interpret", json=cuerpo).status_code == 200
    with session_factory() as s:
        fila = s.query(LlmOutput).one()
        s.add(LlmOutput(kind=fila.kind, prompt_hash=fila.prompt_hash, content_md="La última.", model=fila.model))
        s.commit()
    r = c.post("/api/news/interpret", json=cuerpo)
    assert r.status_code == 200, r.text
    assert r.json()["content_md"] == "La última." and r.json()["cached"] is True and llm.llamadas == 1


def test_la_misma_pregunta_dos_veces_a_la_vez_paga_una(base_en_fichero):
    llm = Lento()
    contexto = {"bloques": [], "ausentes": []}

    def preguntar():
        with base_en_fichero() as s:
            return pregunta_ia.responder(llm, s, "Resúmeme el día", contexto)["cached"]

    assert sorted(_a_la_vez(preguntar)) == [False, True] and llm.llamadas == 1


def test_un_fallo_suelta_el_cerrojo(cliente):
    """La primera falla: la segunda no se queda esperando para siempre."""
    class Falla(Lento):
        def interpret(self, system, prompt):
            self.llamadas += 1
            raise LLMUnavailableError("sin conexión")

    llm = Falla()
    c = cliente(llm)
    for _ in range(2):
        assert c.post("/api/news/interpret", json={"headline": "Otro"}).status_code == 502
    assert llm.llamadas == 2
