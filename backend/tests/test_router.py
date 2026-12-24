"""Tests del router de fuentes: orden, fallback, rate limits y backoff."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models import ApiCallLog
from app.providers.base import (
    DataNotFoundError,
    DataProvider,
    ProviderError,
    RateLimitError,
)
from app.providers.router import (
    DEFAULT_SOURCE_ORDER,
    AllProvidersFailedError,
    DataRouter,
    RateLimiter,
    trabajo_de_fondo,
)


class FakeProvider(DataProvider):
    capabilities = frozenset({"quote"})

    def __init__(self, name, behavior):
        self.name = name
        self.behavior = behavior  # lista de excepciones/valores por llamada
        self.calls = 0

    def get_quote(self, symbol):
        action = self.behavior[min(self.calls, len(self.behavior) - 1)]
        self.calls += 1
        if isinstance(action, Exception):
            raise action
        return dict(action)


def make_router(session_factory, providers, limits=None):
    limiter = RateLimiter(session_factory, limits or {"a": (100, 60), "b": (100, 60)})
    order = {"quote": ["a", "b"]}
    return DataRouter(providers, limiter, source_order=order, sleep=lambda s: None)


def test_usa_la_primera_fuente_disponible(session_factory):
    a = FakeProvider("a", [{"symbol": "AAPL", "price": 1.0}])
    b = FakeProvider("b", [{"symbol": "AAPL", "price": 2.0}])
    router = make_router(session_factory, {"a": a, "b": b})

    out = router.fetch("quote", symbol="AAPL")
    assert out["price"] == 1.0
    assert out["source"] == "a"  # el router etiqueta la fuente
    assert b.calls == 0


def test_fallback_ante_rate_limit_del_api(session_factory):
    a = FakeProvider("a", [RateLimitError("límite")])
    b = FakeProvider("b", [{"symbol": "AAPL", "price": 2.0}])
    router = make_router(session_factory, {"a": a, "b": b})

    out = router.fetch("quote", symbol="AAPL")
    assert out["source"] == "b"
    assert a.calls == 1  # no reintenta contra un rate limit


def test_salta_proveedor_sin_llamadas_restantes(session_factory):
    a = FakeProvider("a", [{"symbol": "AAPL", "price": 1.0}])
    b = FakeProvider("b", [{"symbol": "AAPL", "price": 2.0}])
    # Límite 0 para "a": el limiter debe saltarlo sin gastar la llamada.
    router = make_router(session_factory, {"a": a, "b": b}, {"a": (0, 60), "b": (100, 60)})

    out = router.fetch("quote", symbol="AAPL")
    assert out["source"] == "b"
    assert a.calls == 0


def test_salta_proveedor_no_configurado(session_factory):
    b = FakeProvider("b", [{"symbol": "AAPL", "price": 2.0}])
    router = make_router(session_factory, {"b": b})  # "a" sin instancia (sin key)
    out = router.fetch("quote", symbol="AAPL")
    assert out["source"] == "b"


def test_reintenta_con_backoff_ante_error_transitorio(session_factory):
    sleeps = []
    a = FakeProvider(
        "a", [ProviderError("timeout"), ProviderError("timeout"), {"symbol": "A", "price": 1.0}]
    )
    limiter = RateLimiter(session_factory, {"a": (100, 60)})
    router = DataRouter({"a": a}, limiter, source_order={"quote": ["a"]}, sleep=sleeps.append)

    out = router.fetch("quote", symbol="AAPL")
    assert out["price"] == 1.0
    assert a.calls == 3
    assert sleeps == [1.0, 2.0]  # backoff exponencial


def test_data_not_found_de_una_fuente_no_corta_la_cadena(session_factory):
    """Cambiado en el RC1. Antes: «si no existe, probar otra solo quema llamadas».

    El problema es que «no existe» dependía de la COBERTURA de la fuente, no del
    símbolo: Finnhub gratuito no cubre Toronto y lo dice como «no existe». Con la
    regla vieja, una acción canadiense nunca llegaba a yfinance.
    """
    a = FakeProvider("a", [DataNotFoundError("no existe")])
    b = FakeProvider("b", [{"symbol": "X", "price": 2.0}])
    router = make_router(session_factory, {"a": a, "b": b})

    assert router.fetch("quote", symbol="X")["source"] == "b"
    assert b.calls == 1


def test_si_ninguna_lo_tiene_el_motivo_es_el_de_las_fuentes(session_factory):
    """Segunda revisión del 2.1: el 404 decía «'quote' no existe en ninguna
    fuente (a, b)», un código interno que la ficha enseñaba como la explicación
    («Sin estados financieros: 'financials' no existe…»). Ahora lleva lo que
    dijo cada fuente, que es lo útil («no está registrado en la SEC»)."""
    a = FakeProvider("a", [DataNotFoundError("a: X no está registrado en la SEC")])
    b = FakeProvider("b", [DataNotFoundError("b: sin cotización para X")])
    router = make_router(session_factory, {"a": a, "b": b})

    with pytest.raises(DataNotFoundError) as excinfo:
        router.fetch("quote", symbol="X")
    assert str(excinfo.value) == "a: X no está registrado en la SEC · b: sin cotización para X"
    assert "'quote'" not in str(excinfo.value)


def test_error_agregado_si_todo_falla(session_factory):
    a = FakeProvider("a", [RateLimitError("límite")])
    b = FakeProvider("b", [ProviderError("caído")])
    router = make_router(session_factory, {"a": a, "b": b})

    with pytest.raises(AllProvidersFailedError) as excinfo:
        router.fetch("quote", symbol="AAPL")
    assert "a" in excinfo.value.reasons
    assert "b" in excinfo.value.reasons


def test_las_llamadas_quedan_registradas(session_factory):
    a = FakeProvider("a", [RateLimitError("límite")])
    b = FakeProvider("b", [{"symbol": "AAPL", "price": 2.0}])
    router = make_router(session_factory, {"a": a, "b": b})
    router.fetch("quote", symbol="AAPL")

    with session_factory() as session:
        rows = session.execute(select(ApiCallLog)).scalars().all()
    estados = {(r.provider, r.status) for r in rows}
    assert ("a", "rate_limited") in estados
    assert ("b", "ok") in estados


def test_el_limiter_cuenta_uso_por_ventana(session_factory):
    limiter = RateLimiter(session_factory, {"a": (5, 60)})
    assert limiter.usage("a")["remaining"] == 5
    limiter.record("a", "quote")
    limiter.record("a", "quote")
    usage = limiter.usage("a")
    assert usage["used"] == 2
    assert usage["remaining"] == 3


def test_limiter_con_varias_ventanas_usa_la_mas_restrictiva(session_factory):
    # Como Twelve Data: 3/min y 100/día. Tras 3 llamadas, la ventana de
    # minuto (restante 0) manda aunque queden 97 en la diaria.
    limiter = RateLimiter(session_factory, {"a": ((3, 60), (100, 86400))})
    for _ in range(3):
        limiter.record("a", "quote")
    usage = limiter.usage("a")
    assert usage["remaining"] == 0
    assert usage["window_seconds"] == 60
    assert not limiter.allow("a")


def test_puntuar_el_mercado_deja_cuota_a_quien_abre_una_ficha(session_factory):
    """Con datos reales (24 dic): la lista del día gastaba las 60 llamadas del minuto
    y abrir AAPL daba error en cotización, perfil, gráfico y fundamentales."""
    a = FakeProvider("a", [{"symbol": "X", "price": 1.0}])
    router = make_router(session_factory, {"a": a}, {"a": (8, 60)})
    with trabajo_de_fondo():
        for _ in range(6):
            router.fetch("quote", symbol="X")
        with pytest.raises(AllProvidersFailedError):
            router.fetch("quote", symbol="X")
    # La persona sí puede: quedan las dos reservadas (una de cada cuatro).
    router.fetch("quote", symbol="X")
    router.fetch("quote", symbol="X")
    with pytest.raises(AllProvidersFailedError):
        router.fetch("quote", symbol="X")


def test_el_fallo_se_cuenta_sin_codigos_y_diciendo_que_hacer():
    texto = str(AllProvidersFailedError("quote", {
        "finnhub": "no configurado (falta API key o credencial en .env)",
        "twelvedata": "no configurado (falta API key o credencial en .env)",
        "yfinance": "límite de llamadas agotado en esta ventana",
    }))
    assert texto == (
        "Todas las fuentes fallaron para «cotización». Yahoo Finance ha llegado a su tope de llamadas gratuitas "
        "(el de cada minuto se recupera solo: prueba dentro de un momento); Finnhub y Twelve Data, sin clave en el "
        "archivo .env."
    )
    # El motivo de un proveedor viene firmado con su código: el nombre, una sola vez.
    assert str(AllProvidersFailedError("financials", {"edgar": "edgar: HTTP 503"})) == (
        "Todas las fuentes fallaron para «estados financieros». SEC EDGAR: HTTP 503."
    )


def test_todo_tipo_de_dato_y_toda_fuente_tienen_nombre():
    from app.config import PROVIDER_RATE_LIMITS
    from app.etiquetas import FUENTES, TIPOS_DE_DATO

    assert set(DEFAULT_SOURCE_ORDER) == set(TIPOS_DE_DATO)
    assert set(PROVIDER_RATE_LIMITS) == set(FUENTES)
