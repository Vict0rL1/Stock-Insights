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
# se recuerda un fallo antes de insistir, en segundos. La espera es más corta que los
# reintentos del router (1 + 2 s): por eso, al agotarse, se dice lo último que se supo.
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


class _Consulta(threading.Event):
    """Una pregunta en marcha en su hilo; `cal`, cuando contesta."""

    cal: Calendario | None = None


class _Memoria:
    """Lo último que se supo del calendario para una ventana de días, lo preguntara quien
    lo preguntara: la lista al puntuarse, la ficha o la relectura al servir."""

    def __init__(self) -> None:
        self.ultimo: Calendario | None = None
        self.cuando = 0.0  # cuándo TERMINÓ esa consulta (`time.monotonic`)
        self.en_curso: _Consulta | None = None


_cerrojo = threading.Lock()
_memorias: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # servicio -> {ventana: _Memoria}


def _memoria(service, hoy: date, dias: int) -> _Memoria:
    """La de este servicio, con `_cerrojo` tomado. «Pregúntale a la IA» lo envuelve en otro
    que solo lee lo guardado (`servicio`): comparte lo que ya sabe el de verdad."""
    suyas = _memorias.setdefault(getattr(service, "servicio", service), {})
    ventana = (hoy, dias)
    if ventana not in suyas:
        # Más de una a la vez: por la tarde en América la ficha ya cuenta desde mañana
        # (UTC) y la lista desde hoy. Las de días pasados sobran.
        for vieja in sorted(suyas)[:-1]:
            del suyas[vieja]
        suyas[ventana] = _Memoria()
    return suyas[ventana]


def consultar(service, hoy: date, dias: int) -> Calendario:
    """Quién presenta en los próximos `dias`. Nunca lanza, y pregunta siempre.

    Una sola llamada cubre el mercado entero y está cacheada 12 h: aplicar el filtro a
    500 empresas cuesta lo mismo que a una. Por eso no espera su turno con lo de fondo:
    con la cuota reservada, la lista se puntuaba sin calendario y un instante después se
    servía con él."""
    cal = _preguntar(service, hoy, dias)
    if cal.falta != NO_CONSULTADO:
        with _cerrojo:
            memoria = _memoria(service, hoy, dias)
            memoria.ultimo, memoria.cuando = cal, time.monotonic()
    return cal


def _preguntar(service, hoy: date, dias: int) -> Calendario:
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


def volver_a_consultar(service, hoy: date, dias: int, motivo_guardado: str | None = None) -> Calendario:
    """`consultar`, sin hacer esperar a quien abre una lista ya guardada.

    Con Finnhub aceptando la conexión y sin contestar, los reintentos son 33 s, y la lista
    guardada existe para salir al momento. Se espera un poco; si no llega, cuenta como
    fallo y la consulta sigue en su hilo para la visita siguiente. El motivo es entonces el
    último que se supo, o el que ya traía la lista (`motivo_guardado`): con una clave
    rechazada decía siempre «está tardando», y la clave no salía en ninguna parte (24 dic).

    Tras un fallo no se insiste en cada visita, pero solo aquí: lo que pide una persona
    («Reintentar», «Actualizar») pregunta siempre, y si lo consigue vale también aquí."""
    if hasattr(service, "servicio"):  # solo lee lo guardado: no espera a nadie
        cal = _preguntar(service, hoy, dias)
        with _cerrojo:
            sabido = _memoria(service, hoy, dias).ultimo
        return sabido if cal.falta == NO_CONSULTADO and sabido is not None else cal
    with _cerrojo:
        memoria = _memoria(service, hoy, dias)
        sabido = memoria.ultimo
        if sabido is not None and sabido.falta and time.monotonic() - memoria.cuando < REPETIR_TRAS_UN_FALLO:
            return sabido
        consulta = memoria.en_curso
        if consulta is None:
            consulta = memoria.en_curso = _Consulta()

            def en_su_hilo() -> None:
                try:
                    consulta.cal = consultar(service, hoy, dias)
                finally:
                    memoria.en_curso = None
                    consulta.set()

            try:
                threading.Thread(target=en_su_hilo, name="calendario", daemon=True).start()
            except RuntimeError:  # el sistema no da más hilos: lo intentará la visita siguiente
                memoria.en_curso = None
                consulta.set()
    consulta.wait(ESPERA_AL_SERVIR)
    if consulta.cal is not None:
        return consulta.cal
    motivo = (sabido.motivo if sabido is not None else None) or motivo_guardado or "Finnhub está tardando en contestar."
    return Calendario(falta=CALENDARIO_CAIDO, motivo=motivo)
