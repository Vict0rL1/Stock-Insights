"""Router de fuentes: orden de proveedores por tipo de dato, rate limits,
backoff exponencial y fallback.

Los routers HTTP nunca llaman a un proveedor directamente: siempre pasan por
aquí (envuelto además por la capa de caché). Así, agotar el tier gratuito de
una API degrada el servicio a la siguiente fuente en vez de romper la app.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app import validacion
from app.etiquetas import etiqueta, lista_en_texto
from app.registro import log
from app.config import PROVIDER_RATE_LIMITS
from app.db.models import ApiCallLog
from app.providers.base import (
    DataNotFoundError,
    DataProvider,
    NotSupportedError,
    ProviderError,
    RateLimitError,
)

# Orden de fuentes por tipo de dato. Finnhub no aparece en price_history
# porque su endpoint de velas dejó de ser gratuito en 2024. EDGAR y FRED son
# gratuitos e ilimitados en la práctica: por eso los datos que pueden salir
# de ellos NO tienen alternativa de pago en la lista (minimizar créditos).
DEFAULT_SOURCE_ORDER: dict[str, list[str]] = {
    "quote": ["finnhub", "twelvedata", "yfinance"],
    "price_history": ["twelvedata", "yfinance"],
    # Solo yfinance: Twelve Data recorta a 5000 barras sin avisar, y un recorte
    # silencioso aquí se leería como «esta posición no existía en 2008».
    "price_history_long": ["yfinance"],
    "splits": ["yfinance"],
    "profile": ["finnhub", "yfinance"],
    "fundamentals": ["finnhub", "yfinance"],
    "financials": ["edgar"],
    "filings": ["edgar"],
    "filing_document": ["edgar"],
    # Yahoo solo tiene los tipos de cambio: sin clave de FRED, o con FRED caído, una
    # posición en Toronto se quedaba fuera del total de la cartera.
    "macro": ["fred", "yfinance"],
    "news": ["finnhub"],
    "earnings_calendar": ["finnhub"],
    "peers": ["finnhub"],
    "etf_data": ["yfinance"],
    # Solo yfinance: el resto cobra la cadena de opciones aparte.
    "options_chain": ["yfinance"],
    "bulk_momentum": ["yfinance"],
}

RETRY_ATTEMPTS = 2       # reintentos ante error transitorio, por proveedor
RETRY_BASE_DELAY = 1.0   # segundos; crece exponencialmente (1s, 2s)


# Cómo empieza el mensaje de AllProvidersFailedError. Quien solo tiene el texto
# (`analisis_empresa._traer` guarda el motivo, no la excepción) lo usa para no
# confundir «no respondieron» con «no lo tienen».
TODAS_FALLARON = "Todas las fuentes fallaron"

# Los tres motivos que pone el propio router. Son texto y no un enum porque el
# motivo de una fuente también puede ser lo que dijo ella; quien los distingue
# mira cómo empiezan (`fallo_de_las_fuentes`).
SIN_CLAVE = "no configurado (falta API key o credencial en .env)"
NO_SOPORTA = "no soporta este tipo de dato"
SIN_CUOTA = "límite de llamadas agotado en esta ventana"


def _con_nombre(fuente: str, motivo: str) -> str:
    """«Finnhub: sin cotización para X». Los proveedores firman su motivo con el
    código («finnhub: sin…»); la pantalla lo enseña con su nombre, una vez."""
    return f"{etiqueta(fuente)}: {motivo.removeprefix('no encontrado: ').removeprefix(f'{fuente}: ')}"


def _explicar(data_type: str, reasons: dict[str, str]) -> str:
    """El fallo, para una persona. Primero lo que hizo cada fuente que se pudo
    consultar; al final, las que no tienen clave.

    Se leía «Todas las fuentes fallaron para 'quote' (finnhub: no configurado
    (falta API key o credencial en .env); yfinance: límite de llamadas agotado en
    esta ventana)»: códigos en crudo y nada de lo que se puede hacer, que era
    esperar un minuto (recorrido con datos reales, 24 dic)."""
    sin_clave = [etiqueta(n) for n, m in reasons.items() if m.startswith("no configurado")]
    sin_cuota = [etiqueta(n) for n, m in reasons.items() if m == SIN_CUOTA]
    otras = [_con_nombre(n, m) for n, m in reasons.items()
             if m not in (SIN_CUOTA, NO_SOPORTA) and not m.startswith("no configurado")]
    partes = list(otras)
    if sin_cuota:
        partes.append(f"{lista_en_texto(sin_cuota)} {'ha' if len(sin_cuota) == 1 else 'han'} llegado a su tope de "
                      "llamadas gratuitas (el de cada minuto se recupera solo: prueba dentro de un momento)")
    if sin_clave:
        partes.append(f"{lista_en_texto(sin_clave)}, sin clave en el archivo .env")
    if not partes:
        partes.append("ninguna de las configuradas lo ofrece")
    return f"{TODAS_FALLARON} para «{etiqueta(data_type)}». " + "; ".join(partes) + "."


class AllProvidersFailedError(Exception):
    def __init__(self, data_type: str, reasons: dict[str, str]):
        self.data_type = data_type
        self.reasons = reasons
        super().__init__(_explicar(data_type, reasons))


def fallo_de_las_fuentes(exc: Exception) -> bool:
    """Si `exc` es un FALLO de las fuentes (caídas, sin cuota, una respuesta
    rota), no la respuesta «no la tengo».

    La diferencia decide si una lista cubre el mercado (revisión 15, H1): lo que
    ninguna fuente tiene no lo tendrá en la pasada siguiente y no impide
    completarla; lo que una fuente no pudo dar quizá lo dé, y mientras tanto la
    lista no es la del mercado entero. Antes las dos iban a `unavailable` y solo
    `pending` contaba: con EDGAR dando 503 y Finnhub sin cuota para un sector
    entero, la lista salía `complete` y se congelaba como la decisión del día
    sin ese sector. Una cadena sin ninguna fuente configurada («no configurado»,
    «no soporta») tampoco es un fallo: no hay a quién volver a preguntar.

    Vivía en `routers/signals.py`; el Multifactor daba «Universo completo» con
    EDGAR caído porque no la tenía (24 dic)."""
    if not isinstance(exc, AllProvidersFailedError):
        return False
    return any(not m.startswith(("no configurado", "no soporta")) for m in exc.reasons.values())


def solo_falta_cuota(exc: Exception) -> list[str]:
    """Las fuentes que solo han agotado el tope de llamadas que se pone la app; [] si alguna
    ha fallado de otra forma."""
    motivos = {n: m for n, m in getattr(exc, "reasons", {}).items()
               if not m.startswith(("no configurado", "no soporta"))}
    return list(motivos) if all(m == SIN_CUOTA for m in motivos.values()) else []


# --- La cuota, repartida entre la persona y el trabajo de fondo ---------------
#
# Puntuar el mercado pide cientos de fundamentales y gastaba la ventana entera:
# quien abría una ficha mientras tanto encontraba cotización, perfil, gráfico y
# fundamentales en error durante un minuto (recorrido con datos reales, 24 dic).
# Lo de fondo deja libre esta parte de cada ventana.
PARTE_RESERVADA = 4  # una de cada cuatro llamadas

_de_fondo: ContextVar[bool] = ContextVar("de_fondo", default=False)


@contextmanager
def trabajo_de_fondo():
    """Lo que se pida dentro deja sin gastar la cuota reservada a la persona."""
    ficha = _de_fondo.set(True)
    try:
        yield
    finally:
        _de_fondo.reset(ficha)


@contextmanager
def primer_plano():
    """Dentro de un trabajo de fondo, lo que no puede quedarse sin cuota: una sola
    llamada de la que depende el resultado entero."""
    ficha = _de_fondo.set(False)
    try:
        yield
    finally:
        _de_fondo.reset(ficha)


def _normalize_windows(value) -> tuple[tuple[int, int], ...]:
    """Acepta (max, ventana) o ((max, v1), (max, v2), ...) — un proveedor
    puede tener límite por minuto Y por día a la vez (p. ej. Twelve Data)."""
    if isinstance(value[0], int):
        return (value,)
    return tuple(value)


class RateLimiter:
    """Controla cuántas llamadas quedan por proveedor según api_call_log."""

    def __init__(self, session_factory, limits: dict | None = None):
        self.session_factory = session_factory
        self.limits = {
            name: _normalize_windows(windows)
            for name, windows in (limits or PROVIDER_RATE_LIMITS).items()
        }

    def usage(self, provider: str) -> dict:
        """Uso en la ventana MÁS restrictiva ahora mismo (mínimo restante)."""
        windows = self.limits.get(provider, ((10_000, 60),))
        binding: dict | None = None
        with self.session_factory() as session:
            for limit, window in windows:
                cutoff = datetime.now(timezone.utc) - timedelta(seconds=window)
                used = session.execute(
                    select(func.count())
                    .select_from(ApiCallLog)
                    .where(
                        ApiCallLog.provider == provider,
                        ApiCallLog.called_at >= cutoff,
                    )
                ).scalar_one()
                candidate = {
                    "provider": provider,
                    "limit": limit,
                    "window_seconds": window,
                    "used": used,
                    "remaining": max(limit - used, 0),
                }
                if binding is None or candidate["remaining"] < binding["remaining"]:
                    binding = candidate
        return binding  # type: ignore[return-value]

    def viene_fallando(self, provider: str) -> bool:
        """Si sus tres últimas llamadas fallaron. Una fuente caída también agota el tope de
        la app, con sus reintentos: que «falte cuota» no quiere decir que vaya a contestar."""
        with self.session_factory() as session:
            ultimas = session.execute(
                select(ApiCallLog.status).where(ApiCallLog.provider == provider).order_by(ApiCallLog.id.desc()).limit(3)
            ).scalars().all()
        return len(ultimas) == 3 and all(estado != "ok" for estado in ultimas)

    def allow(self, provider: str) -> bool:
        uso = self.usage(provider)
        reserva = uso["limit"] // PARTE_RESERVADA if _de_fondo.get() else 0
        return uso["remaining"] > reserva

    def limpiar(self) -> int:
        """Borra llamadas más viejas que la ventana más larga configurada.

        El registro solo sirve para contar lo gastado en la ventana vigente;
        pasada la ventana más larga (un día, la de Twelve Data), una fila ya no
        cuenta para nada y solo ocupa sitio. Sin esto la tabla crecía una fila
        por llamada, para siempre.
        """
        ventana = max(
            (w for ventanas in self.limits.values() for _, w in ventanas),
            default=24 * 3600,
        )
        corte = datetime.now(timezone.utc) - timedelta(seconds=ventana)
        with self.session_factory() as session:
            filas = session.execute(
                select(ApiCallLog).where(ApiCallLog.called_at < corte)
            ).scalars().all()
            for fila in filas:
                session.delete(fila)
            session.commit()
            return len(filas)

    def record(self, provider: str, endpoint: str, status: str = "ok") -> None:
        with self.session_factory() as session:
            session.add(ApiCallLog(provider=provider, endpoint=endpoint, status=status))
            session.commit()


class DataRouter:
    def __init__(
        self,
        providers: dict[str, DataProvider],
        limiter: RateLimiter,
        source_order: dict[str, list[str]] | None = None,
        sleep=time.sleep,
    ):
        self.providers = providers
        self.limiter = limiter
        self.source_order = source_order or DEFAULT_SOURCE_ORDER
        self._sleep = sleep  # inyectable para tests

    def fetch(self, data_type: str, **kwargs) -> dict:
        """Intenta cada fuente en orden; devuelve el payload con `source`.

        - Proveedor no configurado (sin API key) → se salta.
        - Sin llamadas restantes en la ventana → se salta sin gastar la llamada.
        - RateLimitError del propio API → se registra y se pasa a la siguiente.
        - Error transitorio → backoff exponencial y reintento acotado.
        - DataNotFoundError → se propaga: el dato no existe, no es un fallo.
        """
        reasons: dict[str, str] = {}
        # Quién dijo «no lo tengo», y por qué. Solo si lo dicen TODAS las
        # fuentes que se pudieron consultar se puede afirmar que el dato no
        # existe, y entonces su motivo es lo que se le dice a una persona.
        no_encontrado: dict[str, str] = {}
        # _order permite forzar fuentes para casos especiales (p. ej. índices
        # tipo ^VIX que solo cubre yfinance) sin tocar el orden global.
        order = kwargs.pop("_order", None) or self.source_order.get(data_type, [])
        # Las demás directivas (`_resultados`) son para la fuente, que las recibe sin el
        # guion: el guion solo las deja fuera de la clave de caché.
        kwargs = {k.removeprefix("_"): v for k, v in kwargs.items()}
        for name in order:
            provider = self.providers.get(name)
            if provider is None:
                reasons[name] = SIN_CLAVE
                continue
            if data_type not in provider.capabilities:
                reasons[name] = NO_SOPORTA
                continue
            if not self.limiter.allow(name):
                reasons[name] = SIN_CUOTA
                continue

            last_error: str | None = None
            for attempt in range(RETRY_ATTEMPTS + 1):
                try:
                    payload = provider.fetch(data_type, **kwargs)
                    # La respuesta se comprueba ANTES de darla por buena. Un
                    # payload inválido es un fallo del proveedor, no un dato:
                    # se registra como error y se pasa a la siguiente fuente.
                    # Antes, el primer proveedor con una respuesta rota ganaba
                    # —devolvía `{"price": None}` y la cadena de fallback ni se
                    # tocaba— y eso acababa cacheado durante todo el TTL.
                    payload = validacion.validar(data_type, payload)
                    self.limiter.record(name, data_type, "ok")
                    payload["source"] = name
                    return payload
                except validacion.PayloadInvalido as exc:
                    self.limiter.record(name, data_type, "error")
                    last_error = f"respuesta inválida: {exc}"
                    log("validacion").warning(
                        "%s/%s devolvió un payload inválido: %s", name, data_type, exc
                    )
                    break  # reintentar no arregla un payload mal formado
                except RateLimitError as exc:
                    self.limiter.record(name, data_type, "rate_limited")
                    last_error = str(exc)
                    log("proveedor").info("%s/%s: límite del API: %s", name, data_type, exc)
                    break  # no reintentar contra un rate limit: siguiente fuente
                except DataNotFoundError as exc:
                    # «No lo tengo» de UNA fuente no es «no existe». Antes se
                    # propagaba en el acto y la cadena se cortaba: Finnhub
                    # gratuito devuelve ceros para la bolsa de Toronto, así que
                    # una acción canadiense se quedaba sin precio sin que nadie
                    # preguntara a yfinance, que sí la cubre. Cuesta como mucho
                    # una llamada más por símbolo inexistente.
                    self.limiter.record(name, data_type, "ok")
                    no_encontrado[name] = str(exc)
                    last_error = f"no encontrado: {exc}"
                    break
                except NotSupportedError:
                    # Tiene el tipo de dato pero no este en concreto (una serie que
                    # no es una divisa, noticias a una fecha pasada). No se llamó a
                    # nadie: ni cuenta como fallo ni gasta cuota.
                    last_error = NO_SOPORTA
                    break
                except ProviderError as exc:
                    self.limiter.record(name, data_type, "error")
                    last_error = str(exc)
                    log("proveedor").warning(
                        "%s/%s falló (intento %d): %s", name, data_type, attempt + 1, exc
                    )
                    if attempt == RETRY_ATTEMPTS:
                        break
                    self._sleep(RETRY_BASE_DELAY * (2**attempt))
            reasons[name] = last_error or "error desconocido"

        # Todas las que respondieron dijeron «no existe» y ninguna falló por
        # otra causa: ahora sí se puede afirmar. Si una dijo «no existe» y otra
        # estaba caída, NO se puede — quizá la caída lo tenía — y el fallo va
        # como AllProvidersFailedError, que además permite el rescate de caché.
        consultadas = [n for n in reasons if not reasons[n].startswith(("no configurado", "no soporta"))]
        if no_encontrado and set(no_encontrado) == set(consultadas):
            # El motivo de cada fuente («edgar: SHOP.TO no está registrado en
            # la SEC…»), no «'financials' no existe en ninguna fuente»: ese era
            # un código interno en crudo, y la pantalla lo enseñaba como la
            # explicación de la ausencia (segunda revisión del 2.1).
            raise DataNotFoundError(" · ".join(_con_nombre(n, m) for n, m in no_encontrado.items()))
        error = AllProvidersFailedError(data_type, reasons)
        log("proveedor").error("%s", error)
        raise error
