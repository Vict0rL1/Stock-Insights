"""Esperar el turno de cuota en vez de tirar de la copia vieja.

La app se pone un tope de llamadas por minuto a cada fuente (`config.PROVIDER_RATE_LIMITS`)
y puntuar un mercado puede agotarlo, sobre todo con otro cálculo en marcha: el Multifactor,
o la lista de otro mercado. La caché rescataba entonces la copia de ayer como si la fuente
hubiera fallado: con EDGAR contestando a todo, 329 de 502 empresas se puntuaban con cuentas
viejas, la pantalla decía que EDGAR no respondía y el día se quedaba sin registrar (25 dic).
El tope de cada minuto se recupera solo, y puntuar va de fondo: puede esperar.

Una fuente caída también agota el tope, con sus reintentos, y entonces esperar no trae nada:
con Yahoo sin contestar, «Actualizar» pasaba de 2 s a 74 para acabar con los mismos precios
viejos. Por eso `sin_cuota` pide que la fuente viniera contestando.
"""

from __future__ import annotations

import time

from app.datos import Estado

# Segundos en total por pasada: la ventana de un minuto entera y un poco más. Si ni así hay
# turno (otro cálculo se lo está quedando), vale la copia, como antes.
ESPERA_POR_PASADA = 70
PASO = 2


class ConTurno:
    """El servicio de datos, para una pasada larga: si lo único que falta es cuota propia
    (`sin_cuota`, lo marca `cache.rescatar`), espera y vuelve a pedir."""

    def __init__(self, service):
        self._service = service
        self._queda = ESPERA_POR_PASADA

    def __getattr__(self, nombre):
        return getattr(self._service, nombre)

    def get(self, data_type: str, **kwargs) -> dict:
        datos = self._service.get(data_type, **kwargs)
        while datos.get("sin_cuota") and self._queda > 0:
            time.sleep(PASO)
            self._queda -= PASO
            datos = self._service.get(data_type, **kwargs)
            if datos.get("estado") == Estado.VIEJO.value and not datos.get("sin_cuota"):
                self._queda = 0  # hubo turno y la fuente falla: no se espera más en la pasada
        return datos
