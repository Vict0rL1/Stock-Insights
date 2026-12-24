"""Dos peticiones a la vez del mismo dato que aún no está en la caché.

Al abrir Inicio, la cartera y las alertas piden la cotización de la misma empresa.
Las dos veían que no había fila y las dos insertaban: la segunda moría con un
IntegrityError, y la cartera entera salía «No se pudo cargar» (24 dic)."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.cache.cache import CacheStore, MarketDataService
from app.db import models  # noqa: F401
from app.db.engine import Base


class _Router:
    def __init__(self):
        self.llamadas = 0

    def fetch(self, _tipo, **kw):
        self.llamadas += 1
        time.sleep(0.05)
        return {"symbol": kw["symbol"], "price": 10.0, "source": "x", "as_of": "2026-12-24T00:00:00+00:00"}


def _fabrica(tmp_path):
    # En fichero, como la base de verdad: en memoria todos comparten conexión.
    engine = create_engine(f"sqlite:///{tmp_path}/c.db", connect_args={"timeout": 30})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def test_quien_llega_a_la_vez_espera_y_lee_lo_que_trajo_el_primero(tmp_path):
    router = _Router()
    servicio = MarketDataService(router, CacheStore(_fabrica(tmp_path)))
    salida = threading.Barrier(8)

    def pedir(i):
        salida.wait()
        return servicio.get("quote", symbol="AAPL" if i % 2 else "KO")["price"]

    with ThreadPoolExecutor(8) as ex:
        assert list(ex.map(pedir, range(8))) == [10.0] * 8
    assert router.llamadas == 2  # una por símbolo, no una por petición


def test_dos_procesos_guardando_lo_mismo_no_chocan(tmp_path):
    """La vigilancia es otro proceso: su cerrojo no es el del servidor."""
    fabrica = _fabrica(tmp_path)
    caches = [CacheStore(fabrica) for _ in range(6)]
    salida = threading.Barrier(6)

    def guardar(i):
        salida.wait()
        caches[i].set("quote", {"symbol": "AAPL"}, {"price": float(i)})

    with ThreadPoolExecutor(6) as ex:
        list(ex.map(guardar, range(6)))
    assert caches[0].get("quote", {"symbol": "AAPL"})["price"] in range(6)


def test_lo_que_vive_una_semana_tambien_se_puede_rescatar(tmp_path):
    """El histórico largo caducaba a los siete días, que era también el techo del rescate."""
    cache = CacheStore(_fabrica(tmp_path))
    for tipo in ("price_history_long", "etf_data", "quote", "fundamentals"):
        assert cache.margen_de_rescate(tipo) > cache.ttls[tipo]
    assert cache.margen_de_rescate("quote") == 30 * 60
