"""Lo que un backtest necesita de una empresa: sus cuentas y sus precios, en la misma
escala y sin nada de lo que pasó después.

Lo leían por su cuenta los dos endpoints de Señales y `scripts/run_rule_backtest.py`,
con la misma trampa: Yahoo reescribe TODO el histórico con lo que ocurre más tarde.

- Un desdoblamiento posterior divide el precio, y el BPA y las acciones van como se
  presentaron. NVIDIA salía en abril de 2021 con un PER de 2 (era 80) porque se
  desdobló 40×1 después, y una empresa se desdobla porque subió: el factor valor veía
  el futuro y las reglas compraban cada mes a las que luego subirían (24 dic).
- Un dividendo posterior también se resta: Verizon cerró a 59,09 el 1 abr 2019 y su
  histórico dice 38,14, así que su PER salía un 35 % más barato que el de entonces. En
  la prueba, dos empresas que reparten un 6 % pasaban de 6 compras a 30.

Las cuentas van en la escala del precio (`desdoblamientos.ajustar_cuentas`) y cada barra
trae además el cierre sin restarle los dividendos (`close_sin_dividendos`), que es el de
los múltiplos (`backtest.cierre_para_multiplos`). Momentum, media, stop y rendimiento
siguen con el ajustado: cobrar un dividendo no es una caída.

Sin poder comprobar alguna de las dos cosas la empresa no entra: calibraría las reglas
con un dato inventado.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app import desdoblamientos
from app.datos import Estado
from app.providers.base import DataNotFoundError
from app.providers.router import SIN_CUOTA, AllProvidersFailedError, fallo_de_las_fuentes

SIN_DATOS = "sin cuentas o sin histórico de precios"
SIN_DESDOBLAMIENTOS = "no se pudo consultar si hubo un desdoblamiento"
CON_DIVIDENDOS_RESTADOS = "su histórico guardado lleva restados los dividendos posteriores"


class NoEntra(Exception):
    """Una empresa fuera del backtest. `fallo`: una fuente falló, así que quizá entre
    al repetirlo; `sin_cuota`: basta con esperar a la ventana siguiente."""

    def __init__(self, motivo: str, exc: Exception | None = None, fallo: bool = False):
        super().__init__(motivo)
        self.motivo = motivo
        self.fallo = fallo or (exc is not None and fallo_de_las_fuentes(exc))
        self.sin_cuota = SIN_CUOTA in getattr(exc, "reasons", {}).values()


def _pedir(service, data_type: str, motivo: str, **params) -> dict:
    try:
        return service.get(data_type, **params)
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        raise NoEntra(motivo, exc) from exc


def historico(service, symbol: str) -> dict:
    """El histórico diario, con el cierre sin restar los dividendos si lo da Yahoo.

    El que guardó una versión anterior no lo trae y vive seis horas: con él, el
    backtest volvería a ver los dividendos futuros y se guardaría como vigente. Se pide
    otra vez, y si no llega se queda fuera. A Twelve Data no se le exige: no dice
    cómo ajusta sus cierres y aquí está bloqueada, así que está sin comprobar (TODO.md)."""
    params = {"symbol": symbol, "interval": "1day", "outputsize": 5000}
    h = _pedir(service, "price_history", SIN_DATOS, **params)

    def restados(historia: dict) -> bool:
        return historia.get("source") == "yfinance" and any(
            b.get("close_sin_dividendos") is None for b in historia["bars"])

    if h.get("cached") and h.get("estado") != Estado.VIEJO.value and restados(h):
        h = _pedir(service, "price_history", SIN_DATOS, **params, _descargado_desde=datetime.now(timezone.utc))
    if restados(h):
        raise NoEntra(CON_DIVIDENDOS_RESTADOS, fallo=True)
    return h


def leer(service, symbol: str, solo_momentum: bool = False) -> dict:
    """{periods, filings, bars} de una empresa, o `NoEntra` con el motivo.

    `solo_momentum` (cripto): no hay cuentas que pedir ni múltiplos que calcular."""
    if solo_momentum:
        return {"periods": [], "filings": [], "bars": historico(service, symbol)["bars"]}
    cuentas = _pedir(service, "financials", SIN_DATOS, symbol=symbol)
    try:
        filings = service.get("filings", symbol=symbol).get("filings") or []
    except (DataNotFoundError, AllProvidersFailedError):
        filings = []  # cada ejercicio trae su fecha de publicación: es solo el respaldo
    historia = historico(service, symbol)
    # Con Yahoo vienen en el propio histórico. Aparte, solo si la fuente no los trae.
    splits = historia.get("splits")
    if splits is None:
        try:
            splits = service.get("splits", symbol=symbol)["splits"]
        except DataNotFoundError:
            splits = []
        except AllProvidersFailedError as exc:
            raise NoEntra(SIN_DESDOBLAMIENTOS, exc) from exc
    return {"periods": desdoblamientos.ajustar_cuentas(cuentas, splits)["periods"],
            "filings": filings, "bars": historia["bars"]}
