"""Las cuentas de EDGAR para puntuar un mercado entero, sin insistir si está caída.

Puntuar 500 empresas las pide una a una y con presupuesto: lo guardado es gratis, lo
nuevo gasta. Con EDGAR dando 503 eso no avanzaba nunca: cada petición costaba tres
intentos y tres segundos, la copia de ayer que rescataba la caché no se renueva, y la
pasada siguiente volvía a gastar el presupuesto en las MISMAS empresas. El
Multifactor contestaba «Faltan 442 empresas… vuelve a lanzarlo y seguirá por donde
iba» una y otra vez, y la lista del día se quedaba en las 120 primeras aunque ayer
estuviera completa (24 dic).

Tras `FALLOS_SEGUIDOS` fallos se deja de preguntar por cada una: las que tienen una
copia guardada (de como mucho una semana, `cache.margen_de_rescate`; son cuentas
anuales) se puntúan con ella, sin gastar, y las demás cuentan como falladas. De vez
en cuando se vuelve a probar, cada vez más espaciado, por si ya contesta.
"""

from __future__ import annotations

from app.datos import Estado
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError, fallo_de_las_fuentes

FALLOS_SEGUIDOS = 3
PRIMERA_ESPERA = 5  # empresas que se saltan antes de volver a probar; se dobla cada vez


class CuentasDeEdgar:
    """Una por pasada: la siguiente vuelve a preguntar."""

    def __init__(self, service):
        self.service = service
        self._seguidos = 0
        self._motivos: dict[str, str] = {}
        self._saltadas, self._espera = 0, PRIMERA_ESPERA
        # Las servidas con una copia caducada: quien enseña el resultado lo dice.
        self.viejas: list[str] = []

    @property
    def caida(self) -> bool:
        return self._seguidos >= FALLOS_SEGUIDOS

    def _guardadas(self, symbol: str) -> dict | None:
        return self.service.cache.get("financials", {"symbol": symbol})

    def _copia(self, symbol: str) -> dict | None:
        leer = getattr(self.service.cache, "get_vencido", None)
        copia = leer("financials", {"symbol": symbol}) if leer is not None else None
        return None if copia is None else {**copia, "estado": Estado.VIEJO.value}

    def gratis(self, symbol: str) -> bool:
        """Si pedirlas no va a descargar nada: no gastan presupuesto."""
        return self._guardadas(symbol) is not None or (self.caida and self._copia(symbol) is not None)

    def pedir(self, symbol: str) -> dict:
        """Como `service.get("financials")`, con sus mismos errores."""
        cuentas = self._pedir(symbol)
        if cuentas.get("estado") == Estado.VIEJO.value:
            self.viejas.append(symbol)
        return cuentas

    def _pedir(self, symbol: str) -> dict:
        guardadas = self._guardadas(symbol)
        if guardadas is not None:
            return guardadas
        if self.caida and self._saltadas < self._espera:
            self._saltadas += 1
            copia = self._copia(symbol)
            if copia is None:
                raise AllProvidersFailedError("financials", self._motivos)
            return copia
        try:
            cuentas = self.service.get("financials", symbol=symbol)
        except AllProvidersFailedError as exc:
            self._anotar(exc.reasons if fallo_de_las_fuentes(exc) else None)
            raise
        except DataNotFoundError:
            self._anotar(None)  # «no la tengo» es una respuesta: está viva
            raise
        # Rescatadas de la caché: la fuente también falló, aunque haya algo que servir.
        rescatadas = cuentas.get("estado") == Estado.VIEJO.value
        self._anotar({"edgar": cuentas.get("aviso") or "no contestó"} if rescatadas else None)
        return cuentas

    def _anotar(self, fallo: dict[str, str] | None) -> None:
        """Un intento: con su motivo si la fuente no contestó, None si contestó. Unas
        cuentas que no se pueden leer también son una respuesta."""
        if fallo is None or all(m.startswith("respuesta inválida") for m in fallo.values()):
            self._seguidos, self._espera = 0, PRIMERA_ESPERA
            return
        if self.caida:
            self._espera *= 2
        self._seguidos, self._motivos, self._saltadas = self._seguidos + 1, fallo, 0
