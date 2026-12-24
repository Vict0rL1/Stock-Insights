# Glosario

Un término por concepto en toda la app (ítem 1.8 del plan de correcciones).
La columna **Nunca** no es decorativa: `backend/tests/test_glosario.py` la lee
y falla si uno de esos términos aparece en un texto para el usuario, sea del
backend (sobre el paquete de casos extremos), del frontend (cadenas y texto
JSX de `frontend/src`) o del diccionario de etiquetas (`backend/app/etiquetas.py`).
Para añadir una prohibición, se añade aquí.

Las etiquetas de los códigos internos (`gross_margin` → «margen bruto») viven
en `backend/app/etiquetas.py`; este documento fija las palabras. Lo que la ficha
explica al tocar un término («¿qué es el PER?») vive en `frontend/src/lib/glosario.ts`:
cada entrada nombra su fila de aquí por el concepto, y `glosario.test.ts` falla si
el término no es el de esta tabla o si su definición usa algo de la columna «Nunca».

| Concepto | Término | Nunca | Nota |
|---|---|---|---|
| Beneficio por acción | BPA | EPS | «BPA diluido», «crecimiento del BPA». |
| Flujo de caja libre | flujo de caja libre (FCF) | FCF yield, free cash flow | «FCF» solo como abreviatura en compuestos ya fijados: «margen de FCF», «FCF de partida», «rentabilidad por FCF». |
| Rentabilidad del flujo de caja libre sobre el precio | rentabilidad por FCF | FCF yield | |
| Rentabilidad por dividendo | rentabilidad por dividendo | Div. yield, dividend yield | |
| Coste anual de un ETF | coste anual | Expense ratio | Se explica en dinero: «75 al año por cada 10.000 invertidos». |
| Nivel de salida por pérdida | stop | stop loss, stop-loss | Se fija al abrir la posición. |
| Valor relativo frente a comparables | puntuación | | «z-score» solo dentro de una explicación técnica. |
| Postura escrita sobre una empresa | tesis | | Con puntos de invalidación medibles. |
| Precio entre beneficio por acción | PER | | Precio de hoy / BPA del último ejercicio. En la ficha, «PER (precio / beneficio)». **Pendiente**: las tablas de Fundamentales básicos, Valoración e Informe aún dicen «P/E». |
| Beneficio de la operación sobre las ventas | margen operativo | | Resultado operativo / ingresos. |
| Precio medio de cierre de las últimas 200 sesiones | media de 200 sesiones | | La que mide la tendencia en el motor. En el gráfico, la línea «SMA 200» hasta 1Y; en 5Y y 10Y las barras son semanas y la línea también («SMA 200 semanas»). |
| Crecimiento del FCF que justifica el precio | crecimiento que da por hecho el precio | | El DCF inverso: con supuestos fijos, no es una previsión. |
| Valor en bolsa de la empresa | capitalización | | Precio por acciones en circulación. |
| Calidad de la evidencia de una decisión | confianza | | Alta, media o baja; no es la probabilidad de acertar. |
| Lo que tienes de un valor | posición | | Varios lotes del mismo símbolo son una posición. |
| Todo lo que tienes | cartera | | «Mi cartera» (`/cartera`) junta Portafolio, Cartera, Tesis y Vigilancia en tres sub-pestañas (fase 3, 3.1 y 3.2). |
| Lista de valores seguidos | lista de seguimiento | | En Mi cartera › Tesis y vigilancia ya se llama así; quedan «watchlist» en textos de otras pantallas y del backend. |
| Previsión que publica la propia empresa | guidance de la dirección | | Extraída por IA con cita verificada; nunca se presenta como dato calculado. |
| Ganancia o pérdida | P&L | | «realizado» (posiciones cerradas) y «no realizado» (abiertas). |
| Precio que no es de ahora porque las fuentes fallan | precio viejo | | La última copia guardada; siempre con su antigüedad. |
| Último precio de algo comprado, excluido o suspendido | ya no cotiza | | «No ha vuelto a cotizar desde el 30 oct 2026»: no falló ninguna fuente ni va a llegar uno más nuevo. El criterio, en `docs/PORTFOLIO_RISK.md`. |
| Dato que falta | sin datos / desconocido | | Ausente ≠ cero: nunca se rellena con 0. |

## Sectores

Los nombres de sector llegan de las fuentes en inglés: los once sectores GICS en los universos de
acciones (`backend/app/data/universe_*.csv`) y los de Yahoo en el perfil de yfinance y en el desglose de
un ETF. Se guardan y se sirven tal cual —son la clave con que se agrupa en los topes por sector y en la
exposición, y la que congelan las instantáneas— y se escriben en español al mostrarlos, con una sola
tabla: `SECTORES` en `backend/app/etiquetas.py` (`nombre_de_sector`; en el frontend, `nombreDeSector`,
sobre su copia exportada). Decisión de Victor, 30 nov. `backend/tests/test_glosario.py` comprueba que
estas dos tablas y la del código dicen lo mismo, y que cada sector de los universos está aquí.

Un sector que no está en la tabla (la industria que da Finnhub en el perfil, como «Banking») sale como lo
trae la fuente: es un dato, no un código.

| Sector GICS | Término | Nota |
|---|---|---|
| Communication Services | servicios de comunicación | |
| Consumer Discretionary | consumo discrecional | |
| Consumer Staples | consumo básico | |
| Energy | energía | |
| Financials | financiero | Como el universo «Financiero». |
| Health Care | salud | |
| Industrials | industria | |
| Information Technology | tecnología de la información | |
| Materials | materiales | |
| Real Estate | inmobiliario | |
| Utilities | servicios públicos | |
| Cripto | cripto | El universo de cripto ya lo nombra en español. |

Los de Yahoo que no coinciden con un nombre GICS (los que coinciden se escriben igual). El desglose de
un ETF trae los mismos como claves (`healthcare`, `financial_services`…), con el mismo término.

| Sector de Yahoo | Término | Nota |
|---|---|---|
| Technology | tecnología | Otra clasificación que GICS: no se iguala a «tecnología de la información». |
| Healthcare | salud | |
| Financial Services | servicios financieros | |
| Consumer Cyclical | consumo cíclico | |
| Consumer Defensive | consumo defensivo | |
| Basic Materials | materiales básicos | |
