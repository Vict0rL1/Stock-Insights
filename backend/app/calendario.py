"""El calendario de resultados: quién presenta pronto y, si no se sabe, por qué.

La lista del día y la ficha lo preguntaban cada una a su manera, y ninguna distinguía
«no hay clave» de «la fuente ha fallado». Desde que un fallo aplaza la compra y la falta
de clave solo avisa (decisión de Victor, 24 dic), la diferencia cambia la acción: las dos
la leen de aquí.
"""

from __future__ import annotations

import re
import threading
import time
import weakref
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.analysis.decision import CALENDARIO_CAIDO
from app.datos import Estado
from app.etiquetas import etiqueta
from app.providers.base import DataNotFoundError
from app.providers.router import TODAS_FALLARON, AllProvidersFailedError, fallo_de_las_fuentes, primer_plano
from app.registro import log
from app.simbolos import con_guion

# Nadie a quien preguntar: solo lo da Finnhub, y sin su clave no se recupera esperando.
SIN_CLAVE = "sin_clave"
# No se ha preguntado: «Pregúntale a la IA» solo lee lo guardado, y ni una copia vieja ni
# que no la haya dicen que Finnhub haya fallado.
NO_CONSULTADO = "no_consultado"

# Volver a preguntar al servir una lista guardada: cuánto se espera la respuesta y cuánto
# se recuerda un fallo antes de insistir, en segundos.
ESPERA_AL_SERVIR = 2.0
REPETIR_TRAS_UN_FALLO = 60.0


@dataclass(frozen=True)
class Calendario:
    """Con `falta`, que una empresa no salga no quiere decir que no presente."""

    fechas: dict[str, str] = field(default_factory=dict)
    falta: str | None = None  # None: se consultó · CALENDARIO_CAIDO · SIN_CLAVE · NO_CONSULTADO
    motivo: str | None = None

    def fecha(self, symbol: str | None) -> str | None:
        """«BRK-B» de tu cartera y «BRK.B» del calendario son la misma."""
        return self.fechas.get(con_guion(symbol)) if symbol else None


def _en_corto(motivo: str) -> str:
    """«Finnhub: HTTP 502.» Va dentro de una frase que ya dice qué falta, y del error de
    red basta con eso: lo demás es el texto en inglés del sistema."""
    motivo = motivo.removeprefix(f"{TODAS_FALLARON} para «{etiqueta('earnings_calendar')}». ")
    return re.sub(r"(error de red): .*", r"\1.", motivo, flags=re.S)[:200]


def consultar(service, hoy: date, dias: int) -> Calendario:
    """Quién presenta en los próximos `dias`. Nunca lanza.

    Una sola llamada cubre el mercado entero y está cacheada 12 h: aplicar el filtro a
    500 empresas cuesta lo mismo que a una. Por eso no espera su turno con lo de fondo:
    con la cuota reservada, la lista se puntuaba sin calendario y un instante después se
    servía con él."""
    try:
        with primer_plano():
            payload = service.get("earnings_calendar", start=hoy.isoformat(),
                                  end=(hoy + timedelta(days=dias)).isoformat())
        fechas: dict[str, str] = {}
        for evento in payload.get("events") or []:
            if evento.get("symbol") and evento.get("date"):
                fechas.setdefault(con_guion(evento["symbol"]), evento["date"])
        if payload.get("estado") != Estado.VIEJO.value:
            return Calendario(fechas)
        # Una copia caducada: sus fechas valen, pero que alguien no salga ya no dice nada.
        if not payload.get("aviso"):
            return Calendario(fechas, NO_CONSULTADO, "solo hay una copia caducada")
        horas = max(1, round((payload.get("antiguedad_segundos") or 0) / 3600))
        return Calendario(fechas, CALENDARIO_CAIDO, f"Finnhub ha fallado y la última copia es de hace {horas} h.")
    except DataNotFoundError as exc:
        return Calendario(falta=NO_CONSULTADO, motivo=str(exc)[:200])
    except AllProvidersFailedError as exc:
        return Calendario(falta=CALENDARIO_CAIDO if fallo_de_las_fuentes(exc) else SIN_CLAVE, motivo=_en_corto(str(exc)))
    except Exception:  # noqa: BLE001 — no se sabe quién presenta, y el porqué va al registro
        log("dato").exception("calendario de resultados: fallo inesperado")
        return Calendario(falta=CALENDARIO_CAIDO, motivo="La app no ha podido leer la respuesta de Finnhub.")


_cerrojo = threading.Lock()
_en_curso: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # servicio -> (ventana, futuro, cuándo)


def volver_a_consultar(service, hoy: date, dias: int) -> Calendario:
    """`consultar`, sin hacer esperar a quien abre una lista ya guardada.

    Con Finnhub aceptando la conexión y sin contestar, los reintentos son 33 s, y la lista
    guardada existe para salir al momento. Se espera un poco; si no llega, cuenta como
    fallo, la consulta sigue en su hilo y la visita siguiente la encuentra hecha. Tras un
    fallo no se insiste en cada visita, pero solo aquí: lo que pide una persona
    («Reintentar», «Actualizar») pregunta siempre."""
    ventana = (hoy, dias)
    with _cerrojo:
        anterior = _en_curso.get(service)
        if anterior is not None and anterior[0] == ventana:
            _, futuro, cuando = anterior
            if futuro.done() and (futuro.result().falta is None
                                  or time.monotonic() - cuando >= REPETIR_TRAS_UN_FALLO):
                anterior = None  # hecha: si fue bien, la copia ya está en la caché
        else:
            anterior = None
        if anterior is None:
            futuro = Future()
            _en_curso[service] = (ventana, futuro, time.monotonic())
            threading.Thread(target=lambda: futuro.set_result(consultar(service, hoy, dias)),
                             name="calendario", daemon=True).start()
    try:
        return futuro.result(timeout=ESPERA_AL_SERVIR)
    except TimeoutError:
        return Calendario(falta=CALENDARIO_CAIDO, motivo="Finnhub está tardando en contestar.")
