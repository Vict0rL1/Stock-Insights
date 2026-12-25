"""Capa de caché SQLite con TTL por tipo de dato.

Parte del diseño central: los tiers gratuitos no sobreviven sin caché. Todo
lo descargado se guarda con timestamp; una respuesta servida desde caché
conserva el `source` original y añade `cached: true` + `fetched_at` para que
la UI muestre frescura real, nunca aparente.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from app import punto_en_el_tiempo as pit
from app.config import CACHE_TTL_SECONDS
from app.datos import Estado
from app.db.models import ApiCache
from app.providers.base import DataNotFoundError
from app.formato import ZONA_MERCADO, fmt_fecha
from app.providers.router import SIN_CUOTA, AllProvidersFailedError, solo_falta_cuota
from app.registro import log

# Cuánto después de caducar se puede rescatar un dato si todas las fuentes
# fallan: un múltiplo de su propio TTL, con techo absoluto. Una cotización (TTL
# 60 s) se rescata durante 30 minutos; unos fundamentales, hasta el techo.
FACTOR_RESCATE = 30
TECHO_RESCATE_SEGUNDOS = 7 * 24 * 3600

# Los datos cuyo fallo total (todas las fuentes) se recuerda, y cuántos segundos;
# None, su propio TTL, igual que un acierto. Con las fuentes caídas,
# cada cotización fallida costaba tres intentos por fuente y 3 s de espera por
# fuente; el repaso de stops de Hoy pide una por posición en cada petición y la
# pantalla encadena hasta cinco: con tres posiciones, 27 llamadas y 27 s por
# petición (revisión 13). Recordado, el fallo cuesta eso una vez por minuto y
# las demás peticiones lo sirven sin llamar a nadie. Lo que haya llegado
# mientras a la caché (otra pantalla que sí la consiguió) se sirve antes de
# mirar el fallo recordado.
# Los desdoblamientos se piden por cada símbolo del diario, de la cartera y de la
# ficha: con Yahoo caído, diez símbolos eran 30 intentos y 30 s de espera en CADA
# carga (24 dic). Un cuarto de hora, no su TTL: un día entero sin saber si una
# acción se ha desdoblado es demasiado.
RECORDAR_FALLO: dict[str, int | None] = {"quote": None, "splits": 15 * 60}

# Los datos cuya copia, además de caducar, deja de valer al abrir la sesión. Los
# desdoblamientos viven 24 h, y la copia de ayer por la tarde no trae el de esta
# mañana mientras el precio ya viene en la escala nueva: el diario decía «−89,64 %» y
# el registro de aciertos, «fallido», hasta que caducaba (24 dic). Al abrir y no antes:
# hasta entonces la cotización puede seguir siendo la de ayer, y dividir lo guardado por
# el desdoblamiento de hoy daría el error contrario. Si no se consigue una nueva, se
# sigue sirviendo la de ayer, marcada como vieja.
CADUCA_AL_ABRIR = frozenset({"splits"})


def params_hash(params: dict) -> str:
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:32]


def _as_utc(dt: datetime) -> datetime:
    # SQLite guarda datetimes naive; los tratamos siempre como UTC.
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class CacheStore:
    def __init__(self, session_factory, ttls: dict[str, int] | None = None, now=None):
        self.session_factory = session_factory
        self.ttls = ttls or CACHE_TTL_SECONDS
        self._now = now or (lambda: datetime.now(timezone.utc))

    def get(self, data_type: str, params: dict) -> dict | None:
        """Devuelve el payload cacheado y vigente, o None si expiró/no existe."""
        key = params_hash(params)
        with self.session_factory() as session:
            row = session.execute(
                select(ApiCache).where(
                    ApiCache.provider == "router",
                    ApiCache.endpoint == data_type,
                    ApiCache.params_hash == key,
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            if _as_utc(row.expires_at) <= self._now():
                return None
            payload = dict(row.payload)
            payload["cached"] = True
            payload["fetched_at"] = _as_utc(row.fetched_at).isoformat()
            return payload

    def get_vencido(self, data_type: str, params: dict) -> dict | None:
        """Una entrada CADUCADA pero aún dentro del margen de rescate.

        Existe para un caso concreto: todas las fuentes han fallado y hay un
        dato de hace unos minutos. Servirlo marcado como viejo es mejor que un
        apagón — pero solo marcado, y solo si «unos minutos» sigue siendo
        cierto. Un precio de hace tres días es peor que un error honesto,
        porque el error se ve y el precio viejo no.

        El margen escala con el TTL del propio dato, que ya codifica cuánto de
        rápido se mueve: una cotización caduca en un minuto y se rescata durante
        media hora; unos fundamentales caducan en días y aguantan semanas.
        """
        key = params_hash(params)
        with self.session_factory() as session:
            row = session.execute(
                select(ApiCache).where(
                    ApiCache.provider == "router",
                    ApiCache.endpoint == data_type,
                    ApiCache.params_hash == key,
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            ahora = self._now()
            antiguedad = (ahora - _as_utc(row.fetched_at)).total_seconds()
            if antiguedad > self.margen_de_rescate(data_type):
                return None
            payload = dict(row.payload)
            payload["cached"] = True
            payload["fetched_at"] = _as_utc(row.fetched_at).isoformat()
            payload["antiguedad_segundos"] = int(antiguedad)
            return payload

    def margen_de_rescate(self, data_type: str) -> float:
        ttl = self.ttls.get(data_type, 300)
        # Al menos otro TTL entero: lo que vive siete días (el histórico largo, la
        # composición de un ETF) caducaba y dejaba de poder rescatarse a la vez.
        return min(ttl * FACTOR_RESCATE, max(TECHO_RESCATE_SEGUNDOS, 2 * ttl))

    def limpiar(self, ahora: datetime | None = None) -> int:
        """Borra lo caducado que ya ni siquiera sirve como rescate.

        No se borra en cuanto caduca: lo recién caducado es justamente lo que
        sostiene la caída a dato viejo cuando las fuentes fallan. Se borra lo
        que ya no puede servir para nada, que es lo único que solo ocupa sitio.
        """
        ahora = ahora or self._now()
        borradas = 0
        with self.session_factory() as session:
            filas = session.execute(
                select(ApiCache).where(ApiCache.provider == "router")
            ).scalars().all()
            for row in filas:
                antiguedad = (ahora - _as_utc(row.fetched_at)).total_seconds()
                if antiguedad > self.margen_de_rescate(row.endpoint):
                    session.delete(row)
                    borradas += 1
            if borradas:
                session.commit()
        log("cache").info("limpieza: %d entrada(s) caducada(s) borradas", borradas)
        return borradas

    def invalidate(self, data_type: str, params: dict) -> bool:
        """Borra una entrada concreta. Devuelve si había algo que borrar.

        Existe para un caso muy concreto: una actualización de la app cambia la
        forma de un payload y lo ya cacheado con la forma vieja sigue vigente
        durante horas. Servirlo deja la pantalla a medias sin explicación, así
        que quien detecta la forma vieja puede tirarla y volver a pedirla.
        """
        key = params_hash(params)
        with self.session_factory() as session:
            row = session.execute(
                select(ApiCache).where(
                    ApiCache.provider == "router",
                    ApiCache.endpoint == data_type,
                    ApiCache.params_hash == key,
                )
            ).scalar_one_or_none()
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    def set(self, data_type: str, params: dict, payload: dict) -> None:
        ttl = self.ttls.get(data_type, 300)
        now = self._now()
        key = params_hash(params)
        # Una sola instrucción, no «mirar y luego insertar»: dos peticiones a la vez
        # del mismo dato nuevo veían las dos que no había fila, y la segunda moría con
        # un IntegrityError teniendo el dato en la mano. La cartera entera salía como
        # «No se pudo cargar» (12 de 25 aperturas de Inicio, revisión del 24 dic).
        valores = {"payload": payload, "fetched_at": now, "expires_at": now + timedelta(seconds=ttl)}
        with self.session_factory() as session:
            session.execute(
                insert(ApiCache)
                .values(provider="router", endpoint=data_type, params_hash=key, **valores)
                .on_conflict_do_update(index_elements=["provider", "endpoint", "params_hash"], set_=valores)
            )
            session.commit()


def con_estado(data_type: str, payload: dict, estado: Estado = Estado.VALIDO) -> dict:
    """Un dato de la caché con su estado: el que diga quien lo lee (`valido` si está
    vigente), salvo una cotización que ya era vieja cuando se pidió.

    También para quien lee la caché sin pasar por el servicio (la pregunta a la IA, la
    vigilancia con `--solo-cache`).

    De una empresa comprada o excluida, Yahoo contesta con su último cruce. El 24
    dic, con Kenvue (KVUE) en cartera, la app decía «Mantener. Llevas un +13,59 %»
    y el stop «por encima», con un precio del 30 de octubre dado por el de ahora.
    `ya_no_cotiza` lo separa del precio viejo de siempre: aquí no ha fallado ninguna
    fuente ni va a llegar uno más nuevo, y quien lo escribe no puede decir ni una cosa
    ni la otra."""
    payload["estado"] = estado.value
    publicado, obtenido = pit.marca(payload.get("as_of")), pit.marca(payload.get("fetched_at"))
    if data_type == "quote" and pit.sin_cotizar(payload.get("as_of"), payload.get("fetched_at")):
        payload["estado"] = Estado.VIEJO.value
        if publicado[1] and obtenido[1]:
            payload["antiguedad_segundos"] = int((obtenido[0] - publicado[0]).total_seconds())
        payload["ya_no_cotiza"] = True
        payload["aviso"] = (f"Su último precio es del {fmt_fecha(payload['as_of'], zona=ZONA_MERCADO)}: "
                            "no ha vuelto a cotizar desde entonces.")
    return payload


class MarketDataService:
    """Fachada que usan los endpoints: caché primero, router de fuentes después."""

    def __init__(self, router, cache: CacheStore):
        self.router = router
        self.cache = cache
        # (tipo, huella de parámetros) → (cuándo falló, motivo por fuente).
        self._fallos: dict[tuple[str, str], tuple[datetime, dict]] = {}
        # Uno por dato: quien llega mientras otro lo descarga espera y lo lee de la
        # caché, en vez de pagar la misma descarga dos veces.
        self._cerrojos: dict[tuple[str, str], threading.Lock] = {}
        self._cerrojo_maestro = threading.Lock()

    def get(self, data_type: str, **kwargs) -> dict:
        # Los kwargs con "_" son directivas para el router (p. ej. _order),
        # no parámetros del dato: quedan fuera de la clave de caché.
        cache_params = {k: v for k, v in kwargs.items() if not k.startswith("_")}
        # `_descargado_desde` (un instante): la copia guardada antes no vale, aunque
        # no haya caducado: la guardó una versión anterior y le falta algo, o vive 7 días
        # (el histórico largo) y quien mide cómo salió una decisión necesita el cierre de
        # hoy. No se borra: si las fuentes fallan se rescata, marcada `viejo`. Borrarla
        # antes de saber si Yahoo contesta dejaba la lista sin un precio tras actualizar
        # (revisión del 24 dic).
        desde = kwargs.pop("_descargado_desde", None)
        if data_type in CADUCA_AL_ABRIR:
            apertura = pit.ultima_apertura(self.cache._now())
            desde = apertura if desde is None else max(desde, apertura)
        clave = (data_type, params_hash(cache_params))
        cached = self._copia(data_type, cache_params, desde)
        if cached is None:
            with self._cerrojo_maestro:
                cerrojo = self._cerrojos.setdefault(clave, threading.Lock())
            with cerrojo:
                return self._descargar(data_type, cache_params, clave, kwargs, desde)
        return con_estado(data_type, cached)

    def _copia(self, data_type: str, params: dict, desde: datetime | None) -> dict | None:
        copia = self.cache.get(data_type, params)
        if copia is not None and desde is not None and datetime.fromisoformat(copia["fetched_at"]) < desde:
            return None
        return copia

    def _descargar(self, data_type: str, cache_params: dict, clave_fallo: tuple[str, str], kwargs: dict,
                   desde: datetime | None = None) -> dict:
        cached = self._copia(data_type, cache_params, desde)
        if cached is not None:  # lo trajo otro mientras se esperaba
            return con_estado(data_type, cached)
        recordado = self._fallos.get(clave_fallo)
        if recordado is not None:
            cuando, motivos = recordado
            segundos = RECORDAR_FALLO.get(data_type)
            if segundos is None:
                segundos = self.cache.ttls.get(data_type, 0)
            if (self.cache._now() - cuando).total_seconds() < segundos:
                # El mismo fallo, sin volver a llamar (`RECORDAR_FALLO`): sigue
                # siendo un fallo, nunca un dato; con copia vieja, la copia marcada.
                fallo = AllProvidersFailedError(data_type, motivos)
                rescate = self.rescatar(data_type, cache_params, fallo)
                if rescate is None:
                    raise fallo
                return rescate
            self._fallos.pop(clave_fallo, None)
        try:
            payload = self.router.fetch(data_type, **kwargs)
        except AllProvidersFailedError as exc:
            # Todas las fuentes han fallado. Si hay un dato reciente caducado,
            # se sirve MARCADO: `estado: viejo`, su antigüedad y un aviso. Lo
            # que no se hace es servirlo como si fuera de ahora, ni inventarlo.
            # `DataNotFoundError` no entra aquí a propósito: «no existe» es una
            # respuesta, y taparla con caché vieja la contradiría.
            # Se recuerda también con copia que rescatar: con la de ayer en la mano,
            # Yahoo caído seguía costando los tres intentos en cada carga.
            # Quedarse sin cuota no: el tope de cada minuto se recupera solo y preguntar no
            # cuesta nada (el limitador ni llama). Recordado, un minuto sin cuota dejaba la
            # ficha un cuarto de hora sin PER.
            if data_type in RECORDAR_FALLO and any(m != SIN_CUOTA for m in exc.reasons.values()):
                self._fallos[clave_fallo] = (self.cache._now(), dict(exc.reasons))
            rescate = self.rescatar(data_type, cache_params, exc)
            if rescate is None:
                raise
            return rescate
        # Solo llega aquí un payload que pasó `validacion.validar` dentro del
        # router: lo inválido nunca se cachea.
        self.cache.set(data_type, cache_params, payload)
        result = dict(payload)
        result["cached"] = False
        result["fetched_at"] = self.cache._now().isoformat()
        return con_estado(data_type, result)

    def rescatar(self, data_type: str, cache_params: dict, motivo) -> dict | None:
        """La última copia, caducada y dentro de su margen, MARCADA como vieja; o None."""
        rescate = self.cache.get_vencido(data_type, cache_params)
        if rescate is None:
            return None
        minutos = rescate["antiguedad_segundos"] // 60
        log("cache").warning(
            "rescate de dato viejo: %s %s (hace %d min) porque %s",
            data_type, cache_params, minutos, motivo,
        )
        rescate["aviso"] = (
            f"Dato viejo: todas las fuentes han fallado y se sirve la última "
            f"copia, de hace {minutos} min. Motivo del fallo: {motivo}"
        )
        if any(not self.router.limiter.viene_fallando(fuente) for fuente in solo_falta_cuota(motivo)):
            rescate["sin_cuota"] = True  # se recupera sola en un minuto (`app/cuota.py`)
        # Con lo suyo si ya no cotizaba: la copia es de hace unos minutos; el precio
        # que lleva dentro, no.
        return con_estado(data_type, rescate, Estado.VIEJO)


class Pasada:
    """Muchas peticiones seguidas del mismo tipo (las cuentas de un mercado, los
    plazos de la curva), sin insistir a una fuente que no responde.

    Con EDGAR caído, cada empresa costaba tres intentos y 3 s de espera: el
    Multifactor gastaba su presupuesto entero, 180 s, en las mismas 60 cada vez que
    se relanzaba, y la curva tardaba 27 s en no enseñar nada (revisión del 24 dic).
    Tras `tope` fallos SEGUIDOS se deja de preguntar en lo que queda de pasada: cada
    dato sale de su copia guardada, marcada como vieja, o repite el fallo. No
    recuerda nada para la siguiente, que vuelve a preguntar.
    """

    def __init__(self, service, tope: int):
        self.service = service
        self.tope = tope
        self._seguidos = 0
        self._fallo: AllProvidersFailedError | None = None

    @property
    def caida(self) -> bool:
        return self._seguidos >= self.tope

    def get(self, data_type: str, **kwargs) -> dict:
        # Lo vigente de la caché no pregunta a nadie: lo sirve `service.get`, y no es viejo.
        if self.caida and self.service.cache.get(data_type, kwargs) is None:
            copia = self.service.rescatar(data_type, kwargs, self._fallo or "la fuente no responde")
            if copia is not None:
                return copia
            if self._fallo is not None:
                raise self._fallo
        try:
            payload = self.service.get(data_type, **kwargs)
        except DataNotFoundError:
            self._seguidos = 0  # contestó
            raise
        except AllProvidersFailedError as exc:
            self._seguidos += 1
            self._fallo = exc
            raise
        if payload.get("estado") == Estado.VIEJO.value:
            self._seguidos += 1
        elif not payload.get("cached"):
            self._seguidos = 0
        return payload
