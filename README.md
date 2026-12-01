# Análisis Bursátil

Aplicación web **local** de investigación y decisión sobre acciones y ETFs:
precios, fundamentales, valoración por escenarios, noticias, screener,
portafolio, registro de tesis y un **motor de decisión que dice qué comprar, a
qué precio, con qué stop y cuándo vender**. Herramienta personal — **no predice
precios y no ejecuta órdenes**.

## Principios de diseño (no negociables)

- **Una señal es una regla, no una opinión.** El motor de decisión emite
  comprar/vigilar/mantener/reducir/vender a partir de condiciones escritas en
  `analysis/decision.py`, con sus umbrales visibles y sus tests. Se puede leer
  por qué dijo lo que dijo, discutirlo y cambiarlo. Lo que nunca hace es
  presentar una corazonada con aire de cálculo.
- **Toda cifra lleva fuente y fecha.** El backend nunca entrega un número sin
  `source` y `as_of`; la UI lo muestra siempre (badge junto a cada bloque),
  incluyendo si el dato viene de caché y desde cuándo.
- **Sin predicciones puntuales.** El DCF devuelve un rango por escenario
  bajista/base/alcista con supuestos editables y dice qué supuesto mueve más
  el resultado, nunca un precio objetivo. Hay uno solo, el del módulo
  Valoración, y la ficha y el informe enseñan su resumen.
- **Lo calculado ≠ lo generado por LLM.** Indicadores y ratios se calculan a
  partir de datos; el contenido de IA aparece con etiqueta morada, modelo
  usado y disclaimer, y queda registrado en `llm_outputs`.
- **Analizar y dimensionar son dos preguntas, y viven en módulos distintos.**
  `decision.py` mira UNA empresa: si la tesis se sostiene, dónde está el stop,
  qué la invalidaría. El tamaño no se puede contestar desde ahí — depende de qué
  más tienes, de cuánto se parecen tus posiciones y de la volatilidad del
  conjunto — así que lo decide `sizing.py` viendo la cartera entera.
- **El riesgo se suma, no se mira de una en una.** Cada idea se dimensiona
  para arriesgar un 1 %, pero ocho posiciones al 1 % son un 8 % en riesgo
  simultáneo — y si cinco son del mismo sector caen juntas, así que cuentan
  como una apuesta grande. El Portafolio suma el riesgo abierto total y por
  grupo correlacionado (cripto va en bloque), y avisa al pasar los topes.
- **Registro de aciertos.** Toda tesis y escenario se guarda con fecha y
  precio ancla; la vista de Tesis compara después cómo envejeció, con tasa de
  acierto y error mediano de estimación. Si el modelo falla seguido, se ve.
- **Un dato ausente se muestra como "—", nunca como cero.** Un filtro del
  screener nunca se aprueba por falta de datos, ni se suspende: la empresa
  queda «sin comprobar» y se cuenta aparte de las que no pasan; una posición
  sin precio no vale cero, queda fuera de los totales y la UI lo dice.

## Tema oscuro por inversión de paleta

La interfaz se escribió en claro (`bg-white`, escala `slate`). Pasarla a oscuro
tocando cada componente serían cientos de ediciones y otras tantas ocasiones de
dejarse una a medias — así se acaba con texto gris sobre gris. En vez de eso,
`src/index.css` **redefine la paleta**: `bg-white` deja de ser blanco y
`text-slate-900` deja de ser casi negro, y el árbol entero cambia a la vez.

La contrapartida hay que saberla: los nombres ya no describen el color.
`slate-50` es el fondo más **oscuro** y `slate-900` el texto más **claro**. Un
componente nuevo se escribe pensando en jerarquía —fondo, superficie, texto—, no
en claro/oscuro. Los acentos (verde, rojo, ámbar, azul) se conservan porque son
semánticos; solo se oscurecen sus tintes de fondo, que en claro eran pastel y
sobre oscuro serían manchas.

## Stack

- **Backend:** Python 3.11+, FastAPI, SQLAlchemy (SQLite), pandas/numpy.
- **Frontend:** React 19 + Vite + TypeScript, Tailwind CSS 4,
  `lightweight-charts` para precios.
- **IA (opcional):** SDK de Anthropic (Claude) para la capa de interpretación.

## Setup

Una sola terminal, un solo comando:

```bash
./start.sh
```

La primera vez crea el entorno virtual de Python, instala las dependencias de
backend y frontend y genera `.env` a partir de la plantilla (tarda un par de
minutos). Después arranca directo en unos segundos. `Ctrl+C` para los dos
procesos a la vez.

Antes de la primera ejecución real, rellena tus API keys:

```bash
open -e .env      # macOS; en Linux, el editor que uses
```

Abre http://localhost:5173. La documentación interactiva del API está en
http://localhost:8000/docs. Los logs quedan en `/tmp/bolsa-backend.log` y
`/tmp/bolsa-frontend.log`.

`start.sh` reinstala las dependencias de Python solo si `requirements.txt`
cambió (compara un hash), y libera los puertos 8000 y 5173 si quedaron
ocupados por una ejecución anterior que no cerró bien.

El backend escucha solo en 127.0.0.1 y, además, solo atiende a una cabecera
`Host` de esta máquina (`localhost`, `127.0.0.1`, `[::1]`); cualquier otra es un
400. Escuchar en local no basta: con *DNS rebinding*, una web puede hacer que su
dominio resuelva a 127.0.0.1 y llamar a la API con su propio `Host`. Para usar
otro nombre, `ALLOWED_HOSTS` en `.env` (lista JSON): lo que pongas se **añade** a
los de esta máquina, que siguen siempre (el proxy de Vite llama como `localhost`).

Tampoco atiende a otras webs abiertas en el mismo navegador: una petición cuyo
`Origin` no es la interfaz (`CORS_ORIGINS`, el Vite de `localhost:5173`) ni el
propio backend, o que sin `Origin` llega marcada `Sec-Fetch-Site: cross-site` o
`same-site` (o, sin ninguna de las dos, con un `Referer` de otra web), es un 403.
`Sec-Fetch-Site: same-origin`, que pone el navegador, siempre pasa: abierta como
`localhost`, `127.0.0.1` o `[::1]`, la interfaz por el proxy de Vite funciona en
cualquier puerto. Para abrirla con un nombre de `ALLOWED_HOSTS`, Vite también tiene
que aceptarlo: por defecto solo escucha en `localhost` y rechaza otro `Host` antes de
llegar al proxy («Blocked request»), así que hace falta `server.allowedHosts` (y
`server.host` si el nombre no resuelve a 127.0.0.1) en `frontend/vite.config.ts`. Por
http, con ese nombre el navegador no manda Fetch Metadata y se miran el `Origin` o el
`Referer`: valen los puertos de `CORS_ORIGINS` (el 5173 de Vite por defecto); con Vite
en otro puerto, añade ese origen a `CORS_ORIGINS`, o hasta las lecturas dan 403. CORS solo impide *leer* la respuesta:
sin esto, un `<img>` de cualquier web congelaba análisis en tu historial y gastaba
la cuota de los proveedores. Límite: a un nombre de `ALLOWED_HOSTS` en http el
navegador no le manda Fetch Metadata, y una petición sin `Origin` ni `Referer` pasa;
con `localhost` no hay ese hueco. `start.sh` da el backend por arrancado solo si `/api/meta/health`
responde sin error (`curl -sf`).

### La base de datos se migra sola (desde el RC1)

Al arrancar, la app pone `backend/data/app.db` al día con Alembic, y **si no
puede, no arranca**: es mejor un error claro al principio que un esquema que
no coincide con el código y falla lejos de la causa. La primera vez que
arranques esta versión sobre una base existente:

```bash
cp backend/data/app.db backend/data/app.db.antes-rc1   # copia de seguridad
./start.sh
```

Además hay una copia automática en `copias/app-AAAAMMDD-HHMMSS.db`, junto a la base
(por defecto `backend/data/copias/`), que guarda las 10 últimas: `./start.sh` la hace cada
vez que arranca, y el backend la hace también antes de aplicar cualquier migración pendiente
(venga de `start.sh`, de un script o de un `alembic upgrade` a mano). Si la copia falla, no
se migra. Para copiar a mano: `cd backend && .venv/bin/python -m app.db.copia`.

Las migraciones son 0001–0013 y ninguna borra datos. Si encuentra posiciones imposibles (cantidad ≤ 0 o
coste negativo) se niega a seguir y dice cuáles: corrígelas y vuelve a
arrancar. Para mirar o mover versiones a mano: `cd backend && alembic current`.

### Tareas programadas

Dos, ninguna obligatoria. La vigilancia con la app cerrada (stops, alertas y un
resumen diario por correo) se programa sola:

```bash
./start.sh vigilancia instalar   # macOS: LaunchAgent cada 15 min; Linux: te da la línea de cron
./start.sh vigilancia estado     # ¿está programada?, ¿última pasada?, ¿correo configurado?
./start.sh vigilancia probar     # un correo y una notificación de prueba
./start.sh vigilancia quitar
```

El correo se configura en `.env` (`CORREO_*`, con ejemplos para Gmail e iCloud en
`.env.example`). Lo demás, en «Alertas que avisan con la app cerrada».

```cron
# Forward testing: medir las decisiones congeladas, una vez al día tras el cierre
30 22 * * 1-5       cd /ruta/al/repo/backend && /usr/bin/python3 scripts/evaluar_instantaneas.py >> ~/.instantaneas.log 2>&1
```

El nivel de detalle del registro se ajusta con `APP_LOG_LEVEL` (INFO por
defecto); cada línea lleva su categoría (`app.proveedor`, `app.riesgo`…).

<details>
<summary>Arranque manual (dos terminales)</summary>

```bash
# 1. Variables de entorno
cp .env.example .env      # y rellena tus API keys

# 2. Backend (puerto 8000)
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload

# 3. Frontend (puerto 5173; proxya /api al backend)
cd frontend
npm install
npm run dev
```

</details>

### Tests

```bash
cd backend && .venv/bin/python -m pytest   # lógica financiera, caché, router, API
cd frontend && npm run build               # type-check estricto + build
```

### Capturas de pantalla

Todas las pantallas, a 1440 px, a 820 px (tableta) y a 390 px, con datos ficticios (nunca tu base):

```bash
cd frontend && npm run capturas -- /ruta/de/salida               # todos los escenarios
cd frontend && npm run capturas -- /ruta --escenarios con_ia --solo 08_
```

Levanta su propio backend de demostración (`backend/tests/fixtures/servidor_demo.py`,
puerto 8077) con el paquete de casos extremos y el reloj congelado, así que dos
pasadas del mismo código dan las mismas imágenes. Escenarios: normal, cartera vacía,
día sin candidatas, empresa sin datos y contenido de IA visible. La primera vez:
`npx playwright install chromium`.

A 820 y a 390 px la pasada **falla** (sale con código 1) si una pantalla desborda en
horizontal, si un contenedor con `overflow-x: hidden` recorta texto o si parte un texto
palabra a palabra; a 390 fotografía además el menú de móvil abierto y la
navegación desde él. Los clics son normales, no «a la fuerza»: si algo tapa un botón,
es un fallo de la pantalla.

### Validación con datos reales

Los tests usan datos fabricados; no pueden ver si EDGAR etiqueta los trimestres
como el parser supone o si el consenso llega en otra escala. Esto sí, con tus
claves y sin necesitar ninguna verdad externa (los datos se cruzan entre sí):

```bash
./start.sh validar                       # AAPL MSFT JPM, CAD y EUR, con informe
./start.sh validar NVDA KO --monedas CAD # lo que pases va al script tal cual
cd backend && .venv/bin/python scripts/validar_con_datos_reales.py NVDA --solo-cache   # sin informe
```

Comprueba que los cuatro trimestres sumen el año, que cada periodo se publicara
después de cerrar y a tiempo de ser la primera publicación, la escala del
consenso, el tipo de cambio de FRED (banda y frescura), la cotización frente al
último cierre, que analizar → congelar → reproducir devuelva lo mismo y que un
análisis a una fecha pasada no contenga nada posterior. Cada fila sale PASS,
FAIL o UNKNOWN (no se pudo comprobar; nunca cuenta como PASS) y el código de
salida es 1 si hay algún FAIL. Usa la caché y la cuota de la app; la ida y
vuelta congela en una base en memoria, no en la tuya. Las comprobaciones viven
en `app/coherencia.py`.

`./start.sh validar` (o el script con `--informe`) deja además
`backend/data/validacion/validacion_AAAAMMDD.md`: cada fila con lo que se
comparó y qué mirar a mano para confirmarlo, y al final la lista de lo que
ningún script puede comprobar por ti (trimestres de EDGAR contra un 10-Q real,
unidades del consenso, dirección del tipo de cambio, un replay al día siguiente).

## Fuentes de datos y sus límites (verificado 2026)

| Fuente | Uso | Tier gratuito |
|---|---|---|
| **SEC EDGAR** | Estados financieros, filings, insiders | **Gratis, sin key** — fuente prioritaria |
| **FRED** | Macro: tasas, curva, inflación, desempleo | Gratis con key |
| Finnhub | Cotizaciones, perfil, fundamentales TTM, noticias, calendario, pares | ~60 llamadas/min |
| Twelve Data | Histórico de precios | 8/min y ~800 créditos/día |
| yfinance | **Solo respaldo** + composición de ETFs | No oficial, puede romperse |
| Alpha Vantage | *No se usa por defecto* | 25/día no da para un flujo útil |
| Anthropic (Claude) | Interpretación de noticias (opcional) | De pago, solo bajo demanda |

Notas: el endpoint de velas de Finnhub dejó de ser gratuito en 2024, por eso
el histórico viene de Twelve Data. IEX Cloud cerró en 2024; Polygon.io ahora
se llama Massive (no se usan).

El calendario del panel de Mercado (`GET /api/market/calendar`) sirve los 120
resultados más próximos de los 14 días y `total`, cuántos hay antes de recortar
(la pantalla enseña 40 y dice «40 de N, los más próximos»). Si el calendario no
responde, `events` y `total` son `null` y `error` dice por qué, y la pantalla lo
pinta como fallo, con «Reintentar»: con `events: []` un calendario caído se leía
«Ninguna empresa anuncia resultados en los próximos 14 días» (revisión 13).

## Cómo se minimiza el gasto de API

El coste es una restricción de diseño, no una optimización posterior:

| Palanca | Detalle |
|---|---|
| **EDGAR primero** | Una descarga de `companyfacts` (gratis, caché 24 h) alimenta ratios, crecimiento, DCF, Altman Z y Piotroski F. **También la puntuación diaria**: los múltiplos salen del último ejercicio publicado más el precio que la descarga de momentum ya trajo, así que puntuar las 502 del índice cuesta **cero llamadas de Finnhub**. Antes iban ahí y su tier de 60/min se agotaba en los primeros 60 símbolos, dejando el resto sin puntuar y secando la cuota que necesitan noticias y calendario. |
| **TTL por tipo de dato** | Cotización 1 min · histórico 15 min · fundamentales/filings 24 h · calendario 12 h · **pares 7 días · composición de ETFs 7 días**. Una cotización que fallan todas las fuentes (sin copia que rescatar) también se recuerda 1 min (`cache.RECORDAR_FALLO`): con las fuentes caídas, los reintentos (tres por fuente, 3 s de espera por fuente) se pagan una vez por minuto, no en cada petición. |
| **Carga perezosa en la UI** | La vista de ticker solo pide datos de la pestaña abierta; el resto no gasta nada hasta que la abres. |
| **LLM bajo demanda** | La interpretación de una noticia solo se genera con botón explícito, con `max_tokens` acotado, y se guarda con hash del prompt: repetirla no vuelve a llamar al API. |
| **Screener acotado** | Evalúa el universo que le das (máx. 25 tickers) con fundamentales cacheados, en vez de fingir un barrido de mercado imposible con tiers gratuitos. |
| **Rate limiter multiventana** | Modela límites simultáneos (Twelve Data: 8/min *y* 800/día) y salta un proveedor sin cuota antes de gastar la llamada. |
| **Bloqueo por resultados** | Una sola llamada al calendario, cacheada 12 h, cubre el mercado entero: aplicar el filtro a 500 empresas cuesta lo mismo que a una. Entrar dos días antes de una presentación convierte una apuesta de factores en cara o cruz, así que la compra se **aplaza**, no se descarta. |
| **Contador visible** | Cada API muestra sus llamadas restantes en la barra lateral. |

## Arquitectura de datos

```
endpoint HTTP → MarketDataService → CacheStore (SQLite, TTL por tipo de dato)
                                  → DataRouter  (orden de fuentes por tipo,
                                                 rate limits, backoff, fallback)
                                  → DataProvider (edgar | fred | finnhub |
                                                  twelvedata | yfinance)
```

- **`DataProvider`** (`backend/app/providers/base.py`): interfaz común; cada
  API es una clase intercambiable. Si una API muere, se reemplaza una clase.
- **Caché primero** (`backend/app/cache/cache.py`): toda respuesta se guarda
  con timestamp y conserva su `source` original al servirse desde caché.
- **Router de fuentes** (`backend/app/providers/router.py`): orden por tipo de
  dato, salta proveedores sin key o sin cuota, reintenta con backoff
  exponencial y cae a la siguiente fuente ante rate limit. `DataNotFoundError`
  no dispara fallback: si el símbolo no existe, probar otra fuente solo quema
  cuota.
- **Capa LLM** (`backend/app/llm/`): interfaz `LLMProvider` con implementación
  Anthropic; la app funciona igual sin `ANTHROPIC_API_KEY` (el endpoint
  devuelve 503 explicándolo).

### Decisiones de arquitectura

- **SQLite con migraciones Alembic** (`backend/migrations/versions/`, nunca
  destructivas): `init_db()` migra al arrancar, con una copia de la base antes
  de cada migración. App local de un solo usuario; la base vive en
  `backend/data/app.db` (gitignored).
- **Unidades normalizadas:** márgenes, ROE, crecimientos y yields se guardan
  como *fracción* (0.25 = 25 %) sin importar cómo los reporte cada API.
- **Las API keys nunca llegan al navegador:** el frontend habla solo con el
  backend local (proxy `/api` en Vite).
- **El precio ancla se captura al crear el escenario**, no al evaluarlo: sin
  ese ancla el registro de aciertos no podría existir.

## Módulos

| Vista | Qué hace |
|---|---|
| **Hoy** | Pantalla de entrada. S&P 500, NASDAQ y grandes canadienses puntuadas, cruzadas con tu cartera y resueltas en una acción concreta —comprar, vigilar, mantener, reducir, vender— con precio de entrada, stop y tamaño (el objetivo lo calcula el motor para el backtest, no se enseña). Ver abajo. |
| **Mercado** | Índices vía ETFs proxy, sectores SPDR, curva de rendimientos y spread 10A-2A, macro FRED, próximos resultados. |
| **Acciones** | Gráfico de velas con SMA/RSI/MACD, fundamentales, estados financieros de EDGAR, resumen del DCF del módulo Valoración (un rango por escenario y el enlace al análisis completo), Altman Z (no aplica a financieras) / Piotroski F, riesgo (beta, volatilidad, drawdown), filings e insiders. |
| **Noticias** | Feed por ticker o general, con interpretación de IA bajo demanda claramente etiquetada. |
| **ETFs** | Composición, expense ratio, AUM, desglose sectorial, comparador y **solapamiento entre ETFs**. |
| **Screener** | Filtros combinables con presets que documentan su lógica de inversión. |
| **Portafolio** | Posiciones con P&L realizado y no realizado, pesos, exposición sectorial, avisos de concentración, watchlist y alertas de precio. |
| **Señales** | Modelo cuantitativo de factores con validación walk-forward. Ver abajo. |
| **Tesis** | Tesis fechadas con criterios de invalidación, escenarios anclados al precio del día y **registro de aciertos** con tasa de acierto y error mediano. |

## Informe de analista (pestaña «Informe completo»)

Deep dive por empresa que reúne negocio, crecimiento, márgenes, deuda, caja,
valoración, riesgos, catalizadores y una lectura conjunta. **Todo se calcula a
partir de datos** (EDGAR + precios cacheados); la narrativa en prosa es un
botón aparte, opcional, y va etiquetada como IA.

La pieza que no existía en ningún otro sitio de la app es **valoración frente
a su propia historia**: series de P/E, P/B y FCF yield reconstruidas mes a mes
con disciplina point-in-time (cada punto usa el ejercicio que ya estaba
publicado en esa fecha), y el percentil donde cae el múltiplo actual dentro de
su propio rango de 10 años. Responde a "¿está cara o barata frente a sí
misma?", que suele informar más que compararla con el mercado.

Va con dos advertencias que el módulo no esconde: los múltiplos usan el EPS
anual publicado (no TTM trimestral), así que la serie es más rugosa que la de
un terminal profesional; y **cotizar barato frente a su historia no implica
estar infravalorada** — una empresa en declive estructural se abarata de forma
permanente. Esa es la trampa de valor clásica, y la app la nombra.

La sección **Lectura conjunta** sintetiza qué dicen los datos con su postura
(constructiva / mixta / cautelosa), lo que juega a favor y en contra, y —
siempre — **qué observaciones futuras romperían esa lectura**. Lo que mira y no
pudo comprobar por falta del dato (la valoración frente a su historia, la
cobertura de intereses, el Altman Z…) se nombra aparte (`sin_comprobar`): con
algo sin comprobar, «en contra» dice «nada entre lo que se pudo comprobar», no
«sin señales de alarma».

Reglas de la postura (decididas por Victor el 30 nov; `deep_dive.build_verdict`):

- Sale del recuento de lo comprobado: «constructiva» con dos o más a favor que en
  contra; «cautelosa», al revés; si no, «mixta» (`stance_por_recuento`).
- **Con alguna comprobación sin dato no puede ser «constructiva»**: queda en «mixta»
  y lo dice (`stance_motivo`, y el resumen empieza por «Lectura mixta: lo comprobado
  apunta en dirección favorable, pero faltan comprobaciones clave»). «Cautelosa» no se
  suaviza por lo que falta.
- **Lee el último trimestre publicado si cierra después del último ejercicio**
  (`trimestre`, de `trimestre_posterior`: `posterior`, `ninguno_posterior` o
  `sin_trimestres`), y solo para restar: unos ingresos por debajo del mismo
  trimestre del año anterior van en contra (salvo que los anuales ya estén en
  contracción: no se cuenta dos veces), y si la lectura anual cuenta el margen
  operativo a favor (por encima del 15 %) y el del trimestre ya no lo supera,
  también. Un trimestre bueno no suma (puede ser estacional); uno malo sí avisa. Sin
  el mismo trimestre de hace un año, sus ingresos quedan sin comprobar.
- **El DCF precargado no entra**: es un rango con supuestos, no un dato. Lo dice el
  alcance (`alcance`), que también dice qué ejercicio y qué trimestre se leen.
- **El Altman Z de una financiera no se aplica** (M16): con el sector o la industria
  del perfil de banco, aseguradora o gestora (`health.es_financiera`), la Z sale
  `aplica: false` con su `motivo`, sin puntuación ni zona, y la lectura la pone en
  `no_aplica`: ni en contra, ni sin comprobar. La sección de deuda dice «El Altman Z no
  aplica a financieras» en vez de «falta Altman Z», y lo mismo la pestaña Salud
  (`GET /api/stocks/{symbol}/health`). Sin sector conocido se calcula como siempre. Los riesgos hacen lo mismo con sus umbrales
sin dato (`riesgos_sin_comprobar`), y los catalizadores dicen qué son
(`catalysts_note`: resultados previstos a 120 días y los últimos documentos
presentados), sin prometer un plazo. Si el calendario o la lista de documentos no
responden, la lista vacía no es «ninguno»: `catalysts_sin_comprobar` nombra la
fuente caída y la nota lo dice (una fuente que responde que no hay sigue siendo
una lista vacía). La narrativa de la IA recibe las dos listas: sin ellas leía
«Ninguno relevante detectado» con la deuda/capital sin calcular, y «Ninguno
identificado» con el calendario caído (revisión 13). Es contexto para
entender la empresa, no la decisión: quien dice comprar o vender es el motor de
decisión de la vista **Hoy**, con sus reglas y sus niveles.

## La vista «Hoy»

La app abre en **Mejores ideas**: como mucho cinco empresas, cada una con su
puesto, por qué está ahí, a qué precio comprar, dónde vender y qué porcentaje de
cartera destinarle. Debajo, **lo que NO comprar ahora**.

**Por qué existe esta vista.** El motor de decisión llegaba a marcar ~100
empresas como «Comprar», y eso no es una recomendación: es un filtro. Un umbral
contesta *¿quién califica?*; una recomendación contesta *¿cuáles pocas?* Cien
opciones dejan el trabajo difícil —elegir— exactamente donde estaba.

La convicción que ordena la lista corta no es la puntuación a secas:

- **Cuánto supera el listón**, no si lo supera. Pasar de 0,36 y pasar de 1,20 son
  situaciones que un umbral binario aplasta.
- **Si los factores están de acuerdo.** Una empresa buena en valor, calidad y
  momentum a la vez es más sólida que otra con la misma nota media sostenida por
  un solo factor mientras otro se hunde — esa segunda es una apuesta a un factor
  disfrazada por el promedio.
- **Cuánto hay que arriesgar para participar.** A igualdad de todo, gana la del
  stop más ceñido: permite más posición con el mismo riesgo.
- **Máximo dos por sector.** Cinco tecnológicas no son cinco ideas, son una
  apuesta repartida en cinco tickets; se hunden juntas.

La lista corta **ordena y recorta, no relaja nada**: solo entran empresas que ya
pasaron todas las reglas del motor. Y las demás no desaparecen — siguen en «Todas
las que califican», porque esconder información no es simplificar.

Si un día no cumple ninguna, lo dice: *«Hoy no hay ninguna compra. No actuar
también es una decisión»*. Rellenar la lista con lo mejor de un día malo es
justo cómo una herramienta te empuja a operar cuando no toca. Y dice qué haría
falta con las cifras de la regla, que viajan en los `thresholds` de la lista
(la puntuación y, desde el 30 nov, la banda de tendencia,
`banda_tendencia_entrar_pct` y `banda_tendencia_salir_pct`): «cerrar en o por
encima de su media de 200 sesiones + 2 %». Una lista guardada antes, sin la
banda, la nombra sin cifra.

**«Lo que NO comprar» tiene su propio texto**, no el de las ideas al revés. Decir
«destaca en valor» de algo que la app te dice que evites invita justo a lo
contrario; ahí manda lo que va en contra, y cuando una empresa está barata pero
en declive se nombra por lo que es: la trampa de valor clásica.

Las demás vistas siguen ahí: **Todas las que califican**, **Vigilar**, **Mi
cartera** y **Todas**. No hay que elegir universo ni configurar nada — se
filtra por sector o se busca por ticker, y cada fila se despliega para ver los
niveles concretos y de dónde sale la puntuación.

### Mercados

| Mercado | Empresas | Por qué así |
|---|---|---|
| **EE. UU. — S&P 500** | 502 | Los componentes del índice, por sector GICS. Todas reportan a la SEC, así que EDGAR cubre sus fundamentales gratis. |
| **NASDAQ — grandes cotizadas** | 310 | Las mayores del NASDAQ por bolsa y tamaño. **No se presenta como el índice Nasdaq-100**: no hay fuente pública de su composición que se pueda automatizar, y afirmar que lo es sería atribuirle una precisión que el dato no tiene. |
| **Cripto — grandes por capitalización** | 20 | **Sin estados financieros no hay valor ni calidad: la puntuación es momentum y nada más.** La app lo avisa en pantalla antes de enseñar ninguna idea, y el motor de convicción penaliza sola una idea sostenida por un factor único. Lista curada por capitalización y liquidez — no viene de un índice publicado, a diferencia de los mercados de acciones. |
| **Canadá — cotizadas en EE. UU.** | 44 | Grandes canadienses con cotización en NYSE/NASDAQ. **Se usan sus tickers estadounidenses a propósito**: esas empresas presentan formulario 40-F ante la SEC, así que tienen los mismos datos que una estadounidense. Con los tickers de Toronto habría que bajar a yfinance, que el proyecto solo admite como respaldo. |

**Los sectores, en español** (decisión de Victor, 30 nov). Los universos traen el nombre GICS
en inglés («Health Care», «Information Technology») y así se guarda, se sirve (`sector_name`,
`sectors[].key` y `name`, `sector` de cada posición) y se agrupa; la pantalla y los textos que
escribe el backend (los recortes del tamaño, el riesgo abierto por grupo, la nota de la
exposición, los avisos del Multifactor) lo escriben con los términos de `docs/GLOSARIO.md`
(«Salud», «Tecnología de la información»), con una sola tabla, `SECTORES` en
`backend/app/etiquetas.py`: la misma que ya traducía el desglose de los ETF y que ahora rotula
los sectores SPDR del tablero de mercado (`/api/market/sectors`, que tenía su propia traducción
con «Utilities» en inglés). Un sector que no está en la tabla —la industria que da Finnhub en el
perfil de una posición, como «Banking»— sale como lo trae la fuente.

**Qué queda fuera, y por qué.** Los universos cubren empresas con cotización en
NYSE o NASDAQ. Una canadiense que solo cotice en Toronto — Aritzia (ATZ.TO), por
ejemplo — no aparece: sus fundamentales no están en EDGAR ni en el tier gratuito
de Finnhub, y la única fuente sería yfinance, que el proyecto admite como
respaldo pero no como fuente única de un mercado entero. La vista **Acciones**
sí analiza cualquier ticker que la fuente reconozca, esté o no en los universos.

**Nada queda inalcanzable.** Las vistas por acción son un filtro, no un recorte:
**Todas** lleva el universo entero —favorables, neutrales y a evitar— con
buscador por ticker o nombre. Casi la mitad del S&P 500 cae en la franja neutral,
y si no se pudiera consultar, buscar una empresa concreta y no encontrarla
parecería que el modelo no la cubre cuando en realidad la ha puntuado y ha salido
del montón.

**Los mercados son vistas, no particiones.** El NASDAQ se solapa con el S&P 500
(unas 150 empresas) y eso es correcto: se mira un mercado cada vez, y una
empresa puntúa distinto en cada lista porque cambia con quién se la compara —
NVDA frente a las tecnológicas del S&P no es lo mismo que frente a las del
NASDAQ. La excepción es Canadá, que es un mercado *residual*: excluye lo que ya
cubre el S&P 500, donde esas empresas tienen comparables más limpios.

**Se puntúa dentro de cada sector y luego se mezclan los resultados.** Es más
caro que un z-score global (uno por sector en vez de uno solo) pero es la única
forma honesta de producir una lista única: comparar el P/E de un banco con el
de una tecnológica premiaría a sectores enteros por tener múltiplos
estructuralmente bajos. Un sector con menos de 3 empresas puntuables se
descarta entero en vez de contaminar la lista con z-scores sin sentido.

### Precio y minigráfico gratis

Cada fila muestra el último cierre, la variación del día y un minigráfico del
último año; al desplegarla, el rango de 52 semanas y en qué percentil de ese
rango cotiza. **No cuesta ninguna llamada adicional**: la descarga masiva que
el momentum ya hacía por sector trae un año de cierres diarios y solo usaba dos
puntos. Pedir una cotización por empresa serían ~500 llamadas contra un tier de
60/min — inviable; derivarlas de lo ya descargado es gratis.

El precio hereda la frescura de esa descarga (caché de 6 h, fuente yfinance), y
la UI lo dice: la fila desplegada muestra fuente y antigüedad. Es un cierre
reciente, no una cotización en tiempo real, y la app no finge lo contrario.

### Cobertura incremental

**La app completa la cobertura sola**, encadenando hasta cuatro pasadas: tener
que pulsar «Seguir completando» tres o cuatro veces era trabajo manual para
llegar a algo que la app ya sabía que le faltaba. El tope existe porque cada
pasada gasta cuota de APIs gratuitas y agotarla en silencio dejaría el resto del
día sin datos; a partir de ahí el botón sigue estando.

El S&P 500 son ~500 empresas y los tiers gratuitos dan 60 llamadas/minuto. El
limitador de cuota **descarta, no espera**, así que lanzar 500 llamadas de
golpe puntuaría las primeras 60 y perdería el resto. En su lugar cada petición
descarga como mucho 120 fundamentales nuevos (`budget`, por defecto
`DEFAULT_FETCH_BUDGET`), los cachea 24 h y deja el resto pendiente; la siguiente
pasada sigue por donde iba, porque lo ya cacheado sale gratis. Cuenta **cada
empresa que descarga algo, una vez**: su companyfacts de EDGAR o, si EDGAR no la
tiene, sus fundamentales de Finnhub. Hasta noviembre de 2026 solo contaba el
respaldo de Finnhub, y la primera pasada bajaba los ~500 companyfacts de EDGAR de
una vez (varios MB cada uno: un par de minutos) por pequeño que fuera el
presupuesto. Lo guardado de cada fuente se mira por separado: con los
fundamentales de Finnhub guardados y sin los de EDGAR (EDGAR falló un rato), la
empresa se puntúa con los de Finnhub y no se vuelve a pedir su companyfacts hasta
que caducan; antes salía gratis pero bajaba EDGAR sin contarlo (con 40 de
presupuesto, 80 descargas). Y una empresa que **ninguna fuente tiene** (EDGAR y
Finnhub contestaron que no) se recuerda 24 h (`signals.SIN_FUNDAMENTALES`, como
`RECORDAR_FALLO` con las cotizaciones): antes gastaba una unidad en cada pasada.
Un fallo de las fuentes (caídas, sin cuota) no se recuerda: se reintenta en la
pasada siguiente, y mientras quede alguna empresa así la lista **no está
completa** (`fallidas` en la respuesta y en cada sector; `complete = pending == 0
y fallidas == 0`). Antes contaba como «sin fundamentales en ninguna fuente» y una
lista con un sector caído salía completa (revisión 15). Una cadena sin ninguna
fuente configurada no es un fallo: no hay a quién volver a preguntar. La UI
muestra la barra de cobertura, cuántas quedan sin analizar por un fallo, y un
botón para continuar. Los
nombres de las empresas salen del propio archivo del universo: pedirlos al API
costaría otras 500 llamadas por información puramente cosmética.

### La primera carga, sin bloquear

Sin lista vigente (caché de 6 h), Hoy se quedaba en «Puntuando el universo…» los
minutos de una pasada. Ahora la pantalla (`frontend/src/hooks/useListaDiaria.ts`)
pide primero **la lista guardada**, que no calcula nada:

| Petición | Respuesta |
|---|---|
| `GET /api/signals/today?market=…&vencida=aceptar` con lista vigente | La de siempre (`cached: true`, sin `estado`). |
| Ídem, con la lista caducada pero de la última semana (el margen de rescate de la caché) | Esa copia, al momento, con `estado: "viejo"`, `antiguedad_segundos` (null si no se sabe) y su `fetched_at`. **No vuelve a puntuar ni congela instantáneas**: una lista servida es la decisión de cuando se calculó, que ya se congeló entonces. Lo que depende de tu cartera sí se recalcula (abajo). Una copia con la forma de otra versión no se sirve. |
| Ídem, sin ninguna | `404` con el motivo en `detail` («No hay ninguna lista de … guardada, ni vigente ni de la última semana…»). |
| `vencida` con otro valor, o junto a `refresh=true` | `422`: una pide lo guardado al momento y la otra recalcular. |

En los tres casos de `200` el repaso de stops (`cartera`) y lo que depende de tu
cartera (las decisiones sobre tus posiciones y la lista corta con su tamaño,
`signals.con_la_cartera_de_ahora`) se calculan en esa petición: la lista puede ser
de hace 9 h, lo que depende de tu cartera es de ahora (decisión de Victor del 30
nov, M3). Con la copia caducada, el último cierre de cada señal entra en el repaso
como precio **viejo** (`contexto_cartera.senales_para_el_stop`): sin cotización, un
cierre de hace días por encima del stop daba «por encima»; ahora da `sin_comprobar`
(revisión 14), como cualquier cierre de la lista sin cotización (30 nov).

Con la copia caducada a la vista («Lista de hace 9 h; actualizando…»), la pantalla
pide la normal detrás y la sustituye al llegar. Sin ninguna (primera vez, o más de
una semana sin abrir la app), la primera pasada va **corta** (`budget=40`,
`PRIMERA_PASADA`): unos segundos en vez de minutos y, aunque EDGAR fallara entero,
40 llamadas a Finnhub dejan margen en su minuto para lo demás de la pantalla. Las
cuatro pasadas automáticas de 120 completan el resto (40 + 4 × 120 = 520 ≥ 502:
cada empresa gasta como mucho una unidad en 24 h, también la que ninguna fuente
tiene; si las fuentes fallan, lo fallido se reintenta y vuelve a gastar, la lista
no se da por completa y, si la fuente sigue caída al llegar al tope de pasadas,
la pantalla dice cuántas quedan sin analizar por un fallo y ofrece «Seguir
completando») con la barra
«Analizando el mercado en segundo plano: 312 de 502 empresas. Ya puedes usar la
app; las ideas se completan solas.» Esa primera lista es **parcial y lo dice**:
el presupuesto se gasta sector a sector, así que cubre los primeros sectores del
universo.

**Una lista parcial no congela instantáneas.** La decisión del día
(`decision_snapshots`, la primera gana y es inmutable) se congela con la primera
lista que cubre el mercado entero (`complete`; las empresas que ninguna fuente
tiene no lo impiden, las que una fuente caída no pudo dar sí), y la respuesta
parcial lo dice en `instantaneas.sin_congelar` (`null` cuando se congeló), con lo
que falta contado por su causa («22 sin datos por un fallo de las fuentes, que se
reintentan»). Explorar lo dice en una línea junto a la cobertura parcial, y
también si la congelación falló (`instantaneas.error`, el detalle en el log). Antes congelaba la primera
pasada, de 40 o 120 de 502: con el segundo sector puntuado contra una parte de sí
mismo y «evitar» lo peor de 40, no de 502, y ninguna pasada posterior podía
corregirlo. Un día sin lista completa se queda sin instantánea (`docs/DECISION_REPLAY.md`).

Las peticiones en vuelo y la última lista se comparten por mercado entre las
pantallas que la usan: montar otra pantalla con la lista ya recibida no pide nada
(si tiene más de un minuto, la pide una vez para tener el repaso de stops de
ahora, y solo encadena pasadas si el backend la recalculó), y StrictMode no
duplica ninguna petición. **La lista en memoria envejece**: el hook guarda
cuándo se calculó (no su edad), y pasadas 6 h (`VIGENCIA_LISTA_HORAS`, la vigencia
de la caché del backend) la enseña como vieja, con su edad al día, aunque no
venga de la copia caducada; también mientras pide la de ahora o si esa falla. El
aviso dice entonces que el repaso de stops es de cuando llegó, no de ahora. La
cabecera de Explorar («Calculado hace 3 h») usa esa misma fecha
(`lista.calculadaEn`) y se repinta cada minuto (`lib/usePintarCadaMinuto.ts`), como
el precio de cada stop; y pasado un minuto, el «nada urgente» lleva la edad de su
repaso («nada urgente · repaso de hace 3 h»). Antes la cabecera se quedaba en
«hace 5 min» y, con la copia caducada, decía una edad distinta de la línea de
progreso (revisión 15).

### De dónde salen las listas

`backend/app/data/universe_*.csv` los genera `scripts/refresh_universes.py`
desde fuentes públicas citables — nunca escritas a mano, porque son ~550
empresas con su sector y un sector equivocado no es cosmético: distorsiona el
z-score de todos sus comparables.

```bash
cd backend && python scripts/refresh_universes.py
```

- **S&P 500:** [datasets/s-and-p-500-companies](https://github.com/datasets/s-and-p-500-companies) (Open Data Commons PDDL).
- **NASDAQ y Canadá:** [JerBouma/FinanceDatabase](https://github.com/JerBouma/FinanceDatabase) (MIT), filtrando por bolsa, tamaño y país.

El script descarta lo que no es acción ordinaria (warrants tipo `CVE-WT`,
preferentes, notas), deduplica contra el S&P 500 y lleva una lista corta de
defectos conocidos de la fuente, cada uno con su motivo: `AQNB` son notas
subordinadas de Algonquin y no su acción, e `IOT` (Samsara) es estadounidense
pese a figurar como canadiense. `universes_meta.json` guarda la procedencia y
la fecha, y la UI muestra cuándo se actualizó el universo.

## Motor de decisión: qué comprar, a qué precio y cuándo vender

La puntuación dice *cuál* mira primero. El motor de decisión
(`backend/app/analysis/decision.py`) dice **qué hacer con ella**: una acción
concreta, sus niveles y los disparadores que la cancelan. Es la diferencia
entre un ranking y una herramienta que se puede ejecutar.

### Las reglas, completas

Solo son ocho condiciones y están todas aquí. Si una es mala, se ve y se
cambia — no hay criterio discrecional escondido.

**Si no tienes la empresa:**

| Condición | Acción |
|---|---|
| Puntuación ≤ −0,35 | **Evitar** — queda por detrás de sus comparables de sector |
| Puntuación ≥ +0,35 **y** cierra en o por encima de su media de 200 sesiones + 2 % | **Comprar** |
| Puntuación ≥ +0,35 pero por debajo de la media de 200 + 2 % | **Vigilar** — buena empresa sin la tendencia a favor (bajo la media o aún dentro de la banda) |
| Entre ambos umbrales | **Sin acción** |

El filtro de la media de 200 sesiones es el que evita el error caro de este
tipo de modelo: comprar algo *barato porque sigue cayendo*. Una empresa puede
puntuar excelente en valor precisamente porque el mercado la está descontando
por algo que los estados financieros aún no reflejan. La regla no la descarta,
la manda a **Vigilar** y espera a que el precio supere la media con margen.

La banda (`BANDA_TENDENCIA_ENTRAR_PCT` y `BANDA_TENDENCIA_SALIR_PCT` en
`decision.py`) evita que un precio que oscila alrededor de la media cambie de
acción cada día: para entrar hay que cerrar en o por encima de la media + 2 %, y
para reducir, en o por debajo de la media − 1 %. Entre las dos, la acción no
cambia por la tendencia. Los umbrales que se escriben se redondean hacia el lado
en que la frase es cierta: «Comprar cuando cierre en o por encima de 102,01» con
un umbral exacto de 102,00408.

La comparación con la banda es **exacta** (decisión de Victor, 30 nov): media,
banda y cierre se toman en decimal, tal como se escriben, sin multiplicar en
coma flotante. Un cierre justo en la media + 2 % compra (14 × 1,02 es
14,280000000000001 en coma flotante, y un cierre de 14,28 no compraba), y uno por
debajo no compra aunque podar el ruido lo igualara: con la media en 0,0000123452,
podar a nueve decimales dejaba el umbral en 0,000012592 en vez de 0,000012592104.
La misma comparación (`decision._tendencia`) decide en el motor, en «Qué la
cambiaría», en el backtest de reglas y en los ETF.

«Sin acción» es un estado propio y no un sinónimo de «Vigilar»: casi la mitad
del S&P 500 cae en la franja neutral, y meterla en la lista de espera la
volvería inútil. Vigilar es para empresas buenas esperando que gire la
tendencia, no para el montón.

**Si ya la tienes** (el motor cruza la lista con tus posiciones abiertas del
Portafolio):

| Condición | Acción |
|---|---|
| Puntuación ≤ −0,35 | **Vender** — la razón por la que la compraste ya no se sostiene |
| Precio ≤ stop calculado sobre **tu precio de coste** | **Vender** |
| Cierra en o por debajo de su media de 200 sesiones − 1 % | **Reducir** |
| Resto | **Mantener**, con tu P&L sobre el precio de compra |

### Los niveles: stop, objetivo y tamaño

Toda propuesta de compra viene con su salida ya definida. Se calculan así (y se
sirven con el mismo redondeo con que se escriben, `formato.redondear`: a la mitad
hacia arriba sobre la cifra decimal, no con `round()`, que mira el binario; un
stop de 90,615 se servía 90,61 y se escribía «90,62»; decisión de Victor, 30 nov):

- **Zona de entrada:** ±2 % sobre el último cierre. Perseguir un precio que ya
  se escapó cambia la relación riesgo/beneficio de la operación.
- **Stop:** 2 desviaciones mensuales (volatilidad diaria de 63 sesiones ×
  √21), acotado **según la clase de activo**: acciones 8-25 %, ETFs 6-20 %,
  cripto 15-60 %. Los topes no son un adorno: con el rango de las acciones
  aplicado a cripto, Bitcoin (27 %), Ethereum (37 %) y cualquier altcoin (60 %)
  se pegaban **todas** al tope de 25 % — el stop dejaba de dimensionarse por
  volatilidad y pasaba a ser una constante que el ruido normal perfora una y
  otra vez. Un stop que salta por ruido no protege, solo materializa pérdidas.
  La contrapartida se paga donde toca: con un stop del 60 %, arriesgar el mismo
  1 % obliga a una posición del 1,7 % de la cartera. Un stop fijo del 10 % para una utility y
  para una biotech no protege de nada: en una es imposible de tocar y en la
  otra salta con el ruido de un martes cualquiera.
- **Objetivo:** el doble del stop (ratio 1:2). Con esa relación no hace falta
  acertar más de la mitad de las veces para no perder dinero. **No se enseña en
  pantalla** (decisión de Victor, 30 nov): el motor lo calcula (`levels.objetivo`)
  y el backtest de reglas sale por él, pero junto al precio se leía como un precio
  objetivo, que la app no da. Por lo mismo, «Cuándo actuar» ya no dice «Tomar
  beneficios en…».
- **Peso sugerido:** el que hace que **saltar el stop cueste el 1 % de la
  cartera**. Stop lejano → posición pequeña. Así una idea equivocada cuesta lo
  mismo que cualquier otra, y el tamaño lo fija el riesgo en vez de la
  convicción. Es un **porcentaje de la cartera, no un número de acciones**: la
  app solo sabe el dinero que tienes si anotas el efectivo en Cartera (más abajo,
  «Tamaño de posición»), y no va a fingir que sí.

Cada fila desplegada muestra además **cuándo actuar**: la lista de
disparadores que ejecutan o cancelan la idea (comprar en este rango, salir
bajo este precio, revisar si pierde la media).

**Sobre una posición que ya tienes, los niveles cuelgan de tu coste, no del
precio de hoy.** El stop es un % bajo tu precio de compra —el que fijaste al
entrar, no uno recalculado cada día— y el objetivo se ancla igual; lo que se
muestra en pantalla es la distancia que queda **desde el precio actual**, que
puede ser positiva si el stop ya está perforado. Dos matices (decisiones de Victor
del 30 nov): si al abrirla no había histórico con que medir la volatilidad, su
stop es el punto medio de su clase y es **provisional** —no se fija, se recalcula
desde tu coste con el histórico cuando lo haya, y la pantalla, la traza del motor
y los correos lo dicen (`stop_provisional`)—; y un stop guardado con más decimales
de los que admite la rejilla de precios (los lotes abiertos entre el 30 sep y el
20 oct) se lee en la rejilla hacia arriba, el lado que hace saltar antes el stop,
al compararlo y en pantalla (`decision.stop_guardado`), sin reescribir lo guardado. No hay zona de compra ni peso
sugerido: no se propone entrar en algo que ya tienes, y menos si la acción es
vender.

**El stop de TODA tu cartera se repasa en Hoy, esté o no en el mercado elegido.**
La lista solo decide sobre las empresas que puntúa; una posición de otro mercado
(una canadiense en `.TO`, una que no está en el S&P 500) quedaba fuera y su stop
no lo miraba nadie: la cabecera decía «Para vender 0 · nada urgente» con un stop
perforado. Ahora `/api/signals/today` trae `cartera` —calculado en cada petición,
fuera de la caché de la lista— con cada posición abierta y su estado con la regla
del motor (`perforado`: en o por debajo del stop; `por_encima`; o `sin_comprobar`
con su motivo). Lo perforado sale arriba en rojo y cuenta en «Para vender»; lo que
no se pudo comprobar sale en ámbar y «nada urgente» solo se dice si se miró todo.
«En cartera» cuenta todas las abiertas y dice cuántas quedan fuera de la lista;
«Mi cartera» las enseña aparte, con su stop.

El repaso mira lo mismo que el Portafolio (revisión 13):

- **Precio:** la cotización (caché de 1 min, la del Portafolio) de TODAS las
  posiciones, y el último cierre de la lista solo como reserva. Antes, para las
  de la lista, ese cierre (de hasta 12 h: 6 de la descarga y 6 de la lista): KO a
  112 con el stop en 116 salía «por encima» en Hoy y perforada en el Portafolio.
  Fail-safe: perforada si la perfora cualquiera de los precios que haya;
  `por_encima` solo con una cotización válida; un precio viejo por encima del
  stop es `sin_comprobar`, con su antigüedad, y sin ninguna cotización el último
  cierre de la lista también: «solo el último cierre de la lista, X el D: sin
  cotización de ahora» (decisión de Victor, 30 nov). Cada fila dice de dónde y de cuándo es su
  precio (`precio_fuente`, `precio_proveedor`, `precio_fecha`; todos los mirados
  en `precios`).
- **Stop:** el de CADA lote, con la misma función que el Portafolio
  (`portfolio.stop_del_lote`: el fijado al abrir, leído en la rejilla, o, sin él
  o si es provisional, el recalculado desde el coste de ese lote). Un símbolo está
  perforado si lo está cualquiera de sus lotes; se sirve el stop más alto y cuántos
  lotes lo recalculan (`lotes`, `lotes_recalculados`, `lotes_por_clase`,
  `lotes_provisionales`, `lotes_sin_stop`; `stop_provisional` del servido).
- **Coste:** una cotización por posición y petición, de la caché; con las
  fuentes caídas, el fallo se recuerda un minuto (ver «TTL por tipo de dato»).
- **Con tu cartera de ahora (M3, decisión de Victor del 30 nov):** la lista sigue
  cacheada 6 h —la puntuación del universo es lo caro—, pero al servirla (vigente,
  recién calculada o la caducada de `vencida=aceptar`) se recalcula lo que depende
  de tu cartera: la decisión de cada posición que tienes ahora o que la lista daba
  por tuya (`signals.decisiones_con_la_cartera_de_ahora`, con el precio y la
  puntuación de la lista) y la lista corta con su tamaño, con tus posiciones y tu
  efectivo de ahora. Una lectura de la cartera y del efectivo, una decisión por
  posición; nada del universo. Las instantáneas siguen siendo las de cuando se
  calculó. Hasta entonces la lista guardaba su huella (`huella_cartera`) y Hoy
  servía `lista_desfasada` con lo que había cambiado, remitiendo a «Actualizar»:
  ya no hace falta y se retiró (una lista guardada antes con la huella no la
  sirve). El repaso de `/api/portfolio` (Inicio, Mi cartera, la ficha) y
  «Pregúntale a la IA» leen las mismas decisiones recalculadas.
- **Las tres pantallas, una fuente (revisión 14):** `GET /api/portfolio` sirve el
  mismo repaso (`repaso`, con la lista guardada de Inicio y las `senales` de lo
  abierto) y cada fila mira su stop con esos precios (`stop_perforado`,
  `stop_perforado_por`). La línea de Mi cartera e Inicio lo leen con
  `avisosDeCartera`, por símbolo, como «Para vender» en Explorar. Detalle en
  `docs/PORTFOLIO_RISK.md`.
- **La tesis invalidada pone la posición en «Revisar» (decisión de Victor, 30 nov):**
  si la tesis vigente de una posición tiene un punto de invalidación cruzado
  (`puntos_cruzados`), su aviso pasa de «Mantener» a «Revisar» con el motivo de la
  tesis («Tu tesis «X» tiene un punto de invalidación cruzado: …. Reléela antes de
  decidir: no es una orden de venta.»); «Vender», «Reducir» y un stop sin comprobar
  conservan su verbo y llevan la tesis como un paso más. El motor no cambia. Inicio,
  Mi cartera y Explorar lo leen de una sola fuente, `GET /api/theses/vigilancia`, que
  sirve el `estado` de cada tesis con la regla de la ficha
  (`thesis_watch.estado_de_la_tesis`) y cuál es la `vigente` de su símbolo
  (`analisis_empresa.tesis_vigente`, la que lee la ficha); la ficha la lee de su
  propio análisis (la misma tesis y la misma regla). Inicio no repite la tarjeta de
  la tesis de una posición que ya sale en «Revisar».
- **Una regla para el símbolo y para el lote (revisión 15):**
  `contexto_cartera.estado_del_stop` decide el repaso de cada símbolo y la fila de
  cada lote (`stop_estado`, `stop_motivo`, `stop_precio`). El último cierre de la
  lista nunca da «por encima» (sí perfora): con una cotización, aunque sea vieja,
  decide ella; sin ninguna, `sin_comprobar` citando ese cierre y su fecha (decisión
  de Victor del 30 nov; hasta entonces lo daba, revisión 13). Un precio de
  antes de abrir el lote no cuenta para su stop. Las posiciones del mercado que una
  lista parcial aún no ha puntuado van `pendiente`, y `repaso.lista` dice si es
  `completa`. Inicio y Mi cartera solo afirman «la regla no manda vender ni reducir»
  de las que la lista decide, y dicen de cuándo es la lista. La ficha
  (`/api/empresa/{symbol}/analisis`) trae el `repaso` de su posición y avisa con él,
  y el motor decide con el stop de cada lote: con varios lotes y alguno sin stop
  guardado, el más protector de todos, con el recalculado desde su coste
  (`stop_recalculado`), en vivo.

### ¿Y funcionan? El backtest de reglas

Hay **dos backtests** en la app porque hay dos preguntas, y una puede salir
bien con la otra mal:

| Backtest | Pregunta | Endpoint |
|---|---|---|
| **Modelo** | ¿La puntuación ordena las empresas mejor que la mediana? | `POST /api/signals/backtest` |
| **Reglas** | ¿Comprar sobre la SMA200 con este stop y este objetivo gana dinero? | `POST /api/signals/rule-backtest` |

Se ejecuta desde la línea de comandos sobre un universo amplio — es la forma que
vale para calibrar:

```bash
cd backend
.venv/bin/python scripts/run_rule_backtest.py                # 40 del S&P 500, 6 años
.venv/bin/python scripts/run_rule_backtest.py --n 110 --anos 8  # 10 por sector
.venv/bin/python scripts/run_rule_backtest.py --sin-divisa   # si evitas el coste de cambio
.venv/bin/python scripts/run_rule_backtest.py --mercado nasdaq --n 60
.venv/bin/python scripts/run_rule_backtest.py --cripto       # cripto, solo momentum
```

o desde **Herramientas avanzadas › Señales › Universo propio → Validar reglas**
(hasta 15 tickers, el tope del formulario): solo para probar, porque con 15
empresas salen pocas operaciones y el intervalo de confianza no concluye nada.

Las 40 se toman **alternando sectores**, no las primeras alfabéticamente: un
backtest sobre 40 empresas del mismo sector mide ese sector, no las reglas. El
resultado se guarda igual que desde la interfaz, así que al terminar la lista del
día, la ficha y Señales dejan de decir «sin calibrar».

El segundo es el que valida lo que la app realmente ejecuta, y es una
**simulación por eventos**: en cada fecha se puntúa el universo con datos
point-in-time, se abre posición en las que cumplen las reglas (la misma
tendencia que el motor, con su banda: media + 2 %), y cada operación se sigue
sesión a sesión hasta que salta el stop, toca el objetivo o vence el año.

**Puntúa por sector, como la lista del día** (M10, decisión de Victor, 30 nov).
Cada empresa se compara con las de su sector —el de la lista de su mercado
(`--mercado`, por defecto el S&P 500)— con la misma función que la lista
(`factors.puntuar_sector`), no con un z-score de todo el universo: si no, el
veredicto que se calibraba no era el que enseña la app. En cada fecha, los pares
son las del sector con datos ya publicados entonces, y un sector con menos de 3
queda fuera esa fecha, como en la lista. Dos diferencias con la lista, dichas en
el resultado (`puntuacion.nota`): los pares son las empresas del backtest, no el
sector entero del índice (con 40, 3 o 4 por sector; con `--n 110`, 10), y el
sector es el de hoy, como el universo son los miembros de hoy. Una empresa que no
está en el mercado no tiene sector y no se puntúa (`puntuacion.sin_sector`). Por
eso el botón de Señales necesita al menos 3 de un mismo sector.

**Un backtest guardado con la regla anterior no calibra** (decisión de Victor,
30 nov). Cada resultado guarda con qué se midió (`version_metodo`,
`banda_tendencia_pct`, `umbral`, `filtro_tendencia` y los números del stop y del
objetivo, `stop`: topes de su clase, desviaciones, cierres de la volatilidad y
ratio del objetivo), y al leerlo (`rule_backtest.vigencia`) solo vale si coincide
con lo que la app ejecuta hoy.
Los guardados antes de este cambio no llevan `version_metodo`: todos puntuaban
con el z-score global; los que tampoco llevan `banda_tendencia_pct` (antes de la
revisión 4, 27 oct) entraban con «precio > media»; y la volatilidad del stop
anterior a la revisión 8 no dejó huella en lo guardado, así que solo la fecha la
delata, y solo hacia atrás (guardado antes del 6 nov a las 20:30 UTC: seguro la
vieja; después, una copia sin actualizar pudo usarla igual). Por eso el criterio
es la versión, no la fecha. Ninguna fila se borra ni se reescribe: uno de otro
método llega a la decisión sin sus cifras —ni «calibrada», ni «refutada», ni
escenarios— y la pantalla dice «sin calibrar», por qué (qué cambió, y lo que salió
entonces) y cómo volver a ejecutarlo. Si cambia algo de lo que el backtest simula
(la puntuación, la entrada, la forma de medir el stop), se sube
`rule_backtest.VERSION_METODO`; la banda, el umbral y los números del stop y del
objetivo (`decision.TOPES_STOP`, `STOP_VOLATILIDADES`, `CIERRES_VOL`,
`RATIO_OBJETIVO`) se comprueban solos: moverlos invalida lo medido con los de
antes. El objetivo simulado es el del motor (`RATIO_OBJETIVO`), no un 2 escrito
aparte.

Tres decisiones gobiernan la simulación:

- **Se entra al cierre siguiente a la señal.** Comprar al precio del día en que
  se conoce la señal es comprar con información que aún no tenías. Es el error
  que hace brillar a los backtests caseros.
- **Los costes van dentro, desagregados.** Comisión (0,10 %), media horquilla
  (0,03 %), deslizamiento (0,02 %) y —por defecto— conversión CAD→USD (1,50 %),
  todos **por lado**: una operación completa paga el doble, ~3,3 %. Van
  separados porque son mecanismos distintos y ajustarlos al bróker propio exige
  saber cuál toca. La horquilla es *media* porque se cruza una vez por lado, no
  entera.
- **Ante la duda, el caso malo.** Con datos diarios no se sabe si dentro de una
  sesión se tocó antes el stop o el objetivo: se asume stop. Y la salida usa el
  cierre real, no el precio del stop, porque un hueco a la baja no te llena
  donde querías.

**Ventanas rodantes.** El periodo se parte en cuatro y cada una se mide por
separado, porque una media agregada no puede contestar a la pregunta que
importa: *¿la ventaja es estable o sale entera de un tramo afortunado?* Un
sistema que gana en tres ventanas y pierde en una es otra cosa que uno que gana
en las cuatro — y el promedio los presenta idénticos.

**Distribución, no un número.** Se publican percentiles reales del histórico
simulado (p10 / mediana / p90, etiquetados bajista / base / alcista), no
supuestos. Dos sistemas con la misma media son cosas muy distintas si uno gana
poco casi siempre y el otro pierde nueve veces y acierta una enorme. La mediana
describe la operación corriente; el p10, lo que hay que poder aguantar.

**Calibración fuera de muestra.** `calibrate()` ajusta la tabla con TODAS las
observaciones y luego publica esas mismas tasas como si fueran predicciones —
es circular. `calibrate_walk_forward()` predice cada observación usando solo las
anteriores y comprueba después: reentrenamiento en cada paso. Ese número será
peor que el in-sample, y **si sale igual es señal de que algo no se está
midiendo bien**.

**Point-in-time de verdad, no solo por fecha de filing.** EDGAR devuelve las
cifras **reexpresadas**: puntuar 2021 con un dato corregido en 2023 es
look-ahead aunque se respete la fecha de publicación. Ahora se conserva el valor
tal como se reportó **la primera vez**, junto con la fecha real en que ese dato
concreto se publicó — más precisa que el retardo de 90 días que había que
suponer. La disponibilidad se degrada, nunca se adelanta.

Siempre se compara contra **comprar el universo entero a ciegas** en las mismas
fechas. Un 55 % de aciertos no significa nada si no hacer nada daba más — y en
las pruebas hechas hasta ahora, a veces daba más. La app lo dice en esos
términos: *«las reglas ganan menos que no hacer nada; el trabajo extra no se
paga»*. También mide el **filtro de la media de 200 sesiones con y sin él**,
porque mantener una regla sin poder comprobar si aporta es un acto de fe.

**Sesgo de supervivencia: presente y declarado.** Los universos son los miembros
de HOY del índice; las que quebraron o fueron expulsadas no están. Cualquier
resultado está inflado en una cantidad que no se puede medir con fuentes
gratuitas, y la UI lo dice en cada ejecución en vez de esconderlo en la
metodología.

### La advertencia que no se quita

Cada decisión lleva un campo `confidence` con tres valores que importan:

| Valor | Qué significa |
|---|---|
| **calibrada** | El backtest de reglas tiene ≥ 30 operaciones, esperanza positiva y supera a comprar a ciegas. |
| **refutada** | Se probaron y **perdieron dinero**, o ganaron menos que no hacer nada. |
| **sin calibrar** | No se ha ejecutado el backtest, no hay muestra suficiente, falta la esperanza o la comparación con comprar a ciegas (lo que no se pudo medir no cuenta a favor), o el último guardado se midió con la regla anterior (arriba: vuelve a ejecutarlo). |

Solo cuenta un backtest guardado que midió las reglas de ahora (arriba, «Un
backtest guardado con la regla anterior no calibra»). Qué se puede decir de las
reglas y por qué lo sirve `GET /api/signals/rule-backtest/estado?clase=accion|cripto`
(el panel de Herramientas avanzadas › Señales, con la orden que lo vuelve a
ejecutar) y, en cada visita, `validacion_reglas` de `/api/signals/today`: la
confianza de cada fila, el pie de la lista y ese estado se leen con el backtest
que vale AHORA, también en la lista servida de la caché (seis horas, o la
caducada).

`refutada` es el estado que ninguna herramienta enseña y el único que de verdad
ahorra dinero, así que no va en gris: la fila desplegada lo pinta en rojo y dice
que la operación mostrada es lo que dictan las reglas, no una recomendación.
Pesa más que una probabilidad del modelo de factores, porque son cosas distintas
—el modelo puede ordenar bien y las reglas perder igualmente—; por lo mismo, una
probabilidad calibrada del modelo tampoco basta para llamar «calibradas» a las reglas.

Las reglas son defendibles —dimensionar el stop por volatilidad, no comprar
contra la tendencia, arriesgar lo mismo en cada idea—, pero *razonable* y
*validado* no son lo mismo, y la app no usa una palabra por la otra. Que el
sistema diga «Comprar» significa que se cumplen unas condiciones escritas, no
que la empresa vaya a subir.

## ETFs: otro activo, otros criterios

El modelo de factores de las acciones **no se reutiliza aquí**, y hacerlo sería
el error más fácil: un ETF no tiene P/E ni ROE propios, y los que se le calculan
son medias de sus posiciones — comparar el «P/E» de un ETF de tecnología con el
de uno de utilities mide en qué invierte cada uno, no cuál es mejor. Un z-score
de valor ahí produciría un ranking con aspecto riguroso y sin significado.

`GET /api/etfs/recomendar?symbols=VOO,QQQ` (botón **Analizar y recomendar** en la vista
ETFs) usa lo que sí predice el resultado de un ETF:

1. **El coste, con peso doble.** Es el único factor con evidencia robusta y, a
   diferencia de la rentabilidad, es un dato conocido y garantizado: lo pagas
   gane o pierda el fondo. Se muestra en dinero —«75 al año por cada 10.000
   invertidos»— porque «0,75 %» no significa nada a simple vista. Sin símbolo
   de moneda: es una proporción, y vale igual para un fondo en dólares.
2. **La tendencia.** El mismo filtro de la media de 200 sesiones que las acciones, con
   su banda: compra en o por encima de la media + 2 %, y dentro de la banda espera.
   Es la regla del motor (`decision._tendencia`), con su comparación exacta; que
   los ETF la usen lo aprobó Victor el 30 nov.
3. **El tamaño.** Por debajo de 100 M de patrimonio hay riesgo real de liquidación, y si
   cierran el fondo te devuelven el dinero cuando a ellos les conviene.

Y avisa del error más caro al montar una cartera de ETFs: **dos fondos que se
solapan al 60 % no son dos ideas, son una repetida.** Se compran tres creyendo
que se diversifica y los tres llevan dentro las mismas diez empresas, así que la
cartera concentra justo lo que creía repartir.

Lo que **no** hace: predecir qué sector irá mejor. Elegir entre salud y energía
es una apuesta sectorial, y esa decisión es tuya.

## Tamaño de posición: `sizing.py`

Tenerlo dentro de `decide()` producía un error silencioso: cada idea devolvía
«peso sugerido 12,5 %» mirándose sola, así que aceptar ocho ideas daba el 100 %
de la cartera en ocho apuestas, varias del mismo sector, sin que nada lo
impidiera. **Cada número era correcto; el conjunto, insostenible.**

Ahora `decide()` devuelve `peso_bruto_pct` —lo que ese stop permite arriesgando
el 1 %— y el dimensionador aplica cuatro límites en cadena:

| Límite | Por qué |
|---|---|
| **10 % por posición** | Un stop ceñido puede justificar aritméticamente un 25 % en una empresa. El modelo puede estar equivocado sobre esa empresa, y entonces el tamaño no te salva el stop. |
| **25 % por sector** | Cinco tecnológicas no son cinco apuestas. |
| **25 % por clúster de correlación** | El sector es una aproximación. Dos empresas de sectores distintos con correlación 0,85 son una sola posición repartida. Se agrupa por enlace simple: basta un camino de correlación alta, porque exigir que *todas* las parejas lo estén partiría clusters reales y daría falsa diversificación. |
| **Volatility targeting al 12 %** | Se escala el libro entero. **Solo hacia abajo**: escalar hacia arriba es apalancarse, y esa decisión no la toma un algoritmo. |

Verificado de punta a punta: `12,5 % bruto → 10 % (tope) → 9,24 % (volatilidad)`,
con la cartera al 18,5 % invertido y volatilidad estimada clavada en el objetivo.

La volatilidad de cartera es √(wᵀΣw), no la suma ponderada: sumar volatilidades
ignora que las posiciones no se mueven a la vez y siempre exagera. Cuando una
correlación no se puede medir **se asume 0,5** — ni independencia (que
subestimaría) ni movimiento idéntico — y eso se declara como el supuesto que es.

### Los cuatro límites cuentan lo que YA tienes

Un tope que solo mira las ideas nuevas no es un tope. Con un 20 % en tecnología
ya en el libro, el dimensionador seguía autorizando otro 25 % del mismo sector:
45 % en una sola apuesta con el límite marcando verde. Ahora las posiciones
abiertas **ocupan presupuesto** en los cuatro límites:

- El tope por posición cuenta lo que ya tienes de ese símbolo.
- Sector y clúster reparten su 25 % entre lo que tienes y lo que añades.
- Los clústeres se calculan sobre candidatas **y** posiciones abiertas: una idea
  nueva correlacionada con algo que ya llevas es la que más falta hace detectar,
  y mirando solo las candidatas entre sí era invisible.
- El objetivo de volatilidad se mide sobre la cartera combinada. Si la que ya
  tienes se pasa sola, las ideas nuevas salen al 0 % y se dice por qué: no es
  que sean malas, es que no cabe más riesgo. Eso vale también para las que
  califican fuera de la lista corta, que no pasan por el dimensionador: la
  respuesta lo dice con `shortlist.sin_hueco_de_riesgo` (`true` solo con ese
  recorte) y Explorar las pinta «Sin sitio», no «Comprar» (revisión 14). Solo con
  la cartera medida sobre el capital (`sizing.base_cartera: capital`): sin efectivo
  anotado, o sin sumarlo por una posición sin valorar, la cartera se mide como
  invertida al 100 % y «no cabe» es una conclusión del supuesto, así que la bandera
  es `null` (no se sabe) y las ideas salen con el tamaño sin calcular y «anota tu
  efectivo», nunca «vende algo antes», como el INDETERMINADO del coste de
  oportunidad (revisión 15).

Las posiciones abiertas **no se redimensionan** aquí — qué hacer con lo que ya
tienes es mantener o soltar, y eso lo decide `decide()` mirando la tesis. Los
pesos que salen del dimensionador son **lo que se añade**, no el peso final.

Cada recorte dice a qué ideas afecta (decisión de Victor, 30 nov): `recortes`
sigue siendo la lista de frases, y `recortes_ideas` la misma lista, en el mismo
orden, con `{texto, limite, ideas, todas}` —el límite que recortó, las ideas
dimensionadas que recorta y si vale para cualquier idea nueva (la volatilidad de
la cartera entera)—. La tarjeta de cada idea lo deducía del texto buscando su
símbolo en la frase; ahora lee la lista, y sin ella (una respuesta de antes) no
atribuye ninguno.

Dos supuestos que van escritos en la respuesta y en pantalla: el peso de lo que
tienes se mide sobre tu capital total —posiciones más el efectivo anotado en
Cartera (migración 0008), con la misma conversión que el coste de oportunidad—,
y si no hay efectivo anotado, o está en una moneda sin tipo de cambio, sobre el
valor de las posiciones abiertas: tu concentración real es entonces menor y los
topes aprietan antes de lo debido, y la nota lo dice. Si hay posiciones que el
barrido no puede valorar, el efectivo tampoco se suma (sumarlo entero a media
cartera inventaría liquidez) y la nota no afirma ninguna dirección: las que
faltan aflojan los topes de su sector y las valoradas pesan de más, así que el
tamaño puede quedarse corto o pasarse; sin ninguna valorada, los topes no ven
nada y el tamaño es una cota superior. Sin ninguna posición abierta no habla de
«lo que ya tienes»: con efectivo, los pesos y la liquidez son porcentajes de ese
efectivo; sin él (o sin tipo de cambio), de un capital que la app no conoce, y lo
dice. La nota dice qué efectivo se usó y de qué fecha (y
la del tipo de cambio si tiene más de una semana; nunca se usa uno posterior), y
la instantánea de la lista guarda la base y el efectivo. Hoy se calcula con la
cartera y el efectivo del momento en que se puntuó la lista (caché de 6 h):
tras anotar efectivo o abrir una posición, «Actualizar» la recalcula; y las posiciones que un barrido no cubre
(otro mercado, sin precio) quedan fuera de los topes, lo cual se avisa en vez de
dejar que un tope calculado sobre media cartera pase por completo.

### Correlaciones: gruesas, pero existentes

El límite por correlación estaba escrito, probado y documentado, y **no se
ejecutaba ni una vez**: `dimensionar()` aceptaba `retornos` y el router la
llamaba sin ellos, así que la matriz salía vacía y `clusters` salía siempre `[]`.
Una función correcta a la que nunca se le pasan los datos es una función que no
existe.

Ahora las series salen de la miniatura de precio que ya viaja en cada señal, a
coste cero en llamadas. La contrapartida se dice: son 32 puntos muestreados
sobre el año, o sea retornos de ~11 sesiones y 31 observaciones — una estimación
**gruesa**, buena para detectar «esto se mueve claramente junto» y no para dar un
número fino. Solo se cruzan símbolos con historiales de longitud parecida: 32
puntos sobre 250 sesiones y 32 sobre 100 cubren periodos distintos, y
correlacionarlos daría un número con la misma pinta que uno bueno.

Cada control del dimensionador dice si se aplicó (`controles[].aplicado`), y uno sin
aplicar lleva su `motivo` y deja `todos_los_limites_aplicados` en falso. **Con una
sola posición** (una idea y nada más en cartera, o reforzar la única que tienes) no
hay ninguna pareja que medir, y el de correlación tiene un estado propio (decisión
de Victor del 30 nov; golden `sizing` y `analisis` con su visto bueno del 1 dic):
`aplicado: null`, `no_aplica: true`, `parejas_posibles: 0` y el motivo «No aplica:
una sola posición, sin parejas que medir.». No es un tope cumplido ni uno sin
comprobar: no cuenta contra `todos_los_limites_aplicados`, no deja aviso en el
registro y no entra en el veredicto del coste de oportunidad. Antes salía
`aplicado: false` («Solo se pudieron medir 0 de 0 parejas… NO se ha comprobado») y
cada pantalla lo filtraba a mano con `parejas_posibles`. Explorar («Cómo se repartió
el tamaño», plegado y sin rojo) y la ficha (el coste de oportunidad) lo dicen:
«Tope por correlación. No aplica: una sola posición, sin parejas que medir.». Una
respuesta de antes (la lista en caché, una instantánea) con `aplicado: false` y 0
parejas posibles se lee igual (`limiteNoAplica` en `lib/avisos.ts`).

### Ningún retorno se enseña sin su caída al lado

«+12 % anual» y «+12 % anual con un −45 % por el camino» son propuestas
distintas, y quien solo ve la primera abandona en el peor momento — con lo cual
nunca cobra ese +12 %. `con_caida_esperada()` empareja las dos por construcción.

La caída no sale de un supuesto: se aplica **la cartera actual** a todo el
histórico disponible y se reporta la peor racha real, con sus fechas. Y con la
advertencia que más se olvida:

> ATENCIÓN: el histórico solo cubre 2,2 años, desde 2021. Esta cartera NO ha
> vivido la crisis financiera de 2008, ni el desplome de marzo de 2020. Su peor
> caída histórica es el peor de los escenarios que dio tiempo a ocurrir, que no
> es lo mismo que el peor escenario posible.

Se simula con **mezcla constante**, rebalanceando a los pesos que tienes en cada
paso. Comprar y no tocar contesta a otra pregunta: los pesos derivan solos hacia
lo que más subió, y una cartera declarada 50/50 acaba simulada como 92/8. El
sesgo no tiene signo fijo —lo que se desploma al final llega sobreponderado y
exagera la caída; lo que baja despacio se diluye y la tapa— así que no se
corrige leyendo el número con cuidado. En un caso construido a propósito la
diferencia era **−29 % contra −4 %** sobre la misma cartera.

Y si el histórico común no llega a la ventana pedida, la peor ventana sale
**vacía** en vez de recortarse al periodo disponible: antes un −29 % de diez
semanas viajaba rotulado como «peor 12 meses», y un número mal rotulado es peor
que ninguno porque se compara con otros que sí significan lo que dicen.

Las posiciones sin histórico guardado (o con menos de 60 sesiones) no entran, y
el resto se repondera: por eso `/api/portfolio` dice qué parte del dinero mide
(`estres.cobertura_peso`) y cuáles se quedan fuera (`sin_historico`, cada una con
su motivo en el aviso del panel), como el estrés de crisis. Antes se quitaban en
silencio y la caída de un 9 % de la cartera pasaba por la de toda. Las series van
en dólares, como los pesos (una acción canadiense plana mientras el CAD caía
«no perdía nada»), y el tramo final sale de las mismas copias que el stop y el
minigráfico: el de un año vigente, el mismo caducado hace menos de un día o el
largo si se descargó hace menos de un día. El largo vive 7 días en la caché:
servirlo antes que una copia de un año de hace horas daba el stop perforado en la
Cartera y no en la ficha. El stop y el minigráfico se quedan con el último año; el
estrés empalma delante el largo mientras siga en la caché (`_cierres_empalmados`,
el mismo empalme que Opciones), porque recortado a 252 sesiones la peor ventana
de 12 meses (que pide más de 252) no salía nunca, y con el largo solo de menos de
un día, al día siguiente de descargarlo «Peor 12 meses» desaparecía y la nota
decía «solo hay guardado el último año» con 700 sesiones guardadas (revisión 13).
En la costura, lo anterior se lleva a la escala de la copia reciente con una
sesión común: el largo viene ajustado por dividendos y el año puede no estarlo, y
un split entre las dos descargas partía la serie en una «caída» que no ocurrió.
Una posición con el largo pero sin ninguna copia reciente queda fuera (acabaría
hace días y cortaría a las demás), con ese motivo. Si aun así no llega, la nota
dice con cuántas sesiones mide, entre qué fechas, y qué posiciones no tienen
ningún largo guardado: lo baja Cartera («Descargar histórico completo») y vale
mientras siga en la caché (7 días).

Nada de esto se calculaba en la aplicación hasta ahora: `peor_ventana()` y
`con_caida_esperada()` existían en el repositorio, con sus tests, y **no las
llamaba ningún endpoint**. Hoy `/api/portfolio` las sirve y el portafolio las
enseña — la caída va pegada a la rentabilidad en la misma tarjeta, no en otra
pantalla.

## Seguimiento de tesis: la app se acuerda de mirar

Escribir «qué me haría cambiar de opinión» es la mitad fácil. La difícil es
acordarse de mirarlo dentro de ocho meses, cuando la empresa lleva un año
subiendo y la tesis se ha convertido en identidad. Esta parte hace esa mitad.

### Texto libre y umbrales ejecutables, los dos

`Thesis.invalidation_criteria` ya existía y es texto libre: sirve para pensar,
pero **nadie lo vigila** — «si los márgenes se deterioran» no es comprobable. Los
`ThesisTrigger` son la versión ejecutable: métrica, operador y umbral.

Las dos formas conviven a propósito. El texto captura el matiz que ningún umbral
recoge; el disparador captura lo automatizable. Obligar a que todo fuera numérico
dejaría fuera la mitad de las razones por las que uno cambia de opinión.

### Tres tipos, y el tercero es mucho peor que los otros dos

| Tipo | Fuente | Solidez |
|---|---|---|
| **`metrica`** | Un ratio del último ejercicio (EDGAR) | Sólido: sale de lo que la empresa presentó a la SEC |
| **`crecimiento`** | Un CAGR contra un umbral | Igual de sólido, más lento en reaccionar |
| **`noticia`** | Palabras clave en titulares | **Busca palabras, no entiende** |

El tercero se declara en cada resultado, en la API y en pantalla: dará falsos
positivos (la palabra puede referirse a otra empresa del titular) y se perderá lo
que venga dicho de otra forma — «revisión voluntaria del producto» no contiene
«recall». Es una red de arrastre gruesa, no vigilancia, y la diferencia con un
umbral de margen es enorme y no se ve.

**Solo se vigilan métricas del NEGOCIO.** No hay múltiplos en el catálogo:
vigilar el P/E sería vigilar la cotización, y para eso están las alertas de
precio. Un punto de invalidación habla de la empresa.

**Cada métrica en su unidad.** El catálogo (`GET /api/theses/vigilancia/metricas`) dice
la `unidad` de cada una: los márgenes, el ROE, el ROIC y los crecimientos son `pct` (se
escriben en %, «18», y se guardan como fracción, 0,18); deuda/capital, ratio corriente y
cobertura de intereses son `veces` (un ratio corriente de 1,2 se escribe y se guarda 1,2).
Antes el formulario lo pedía todo en % y dividía entre 100: «ratio corriente < 1» se
guardaba como 0,01 y el punto no saltaba nunca. Los puntos nuevos guardan su `unidad`. Uno
en `veces` sin `unidad` guardada se lee de las dos formas, tal cual y ×100, solo si la
lectura ×100 cabe en la métrica (`TOPE_LEGADO`: hasta 10 veces en deuda/capital y ratio
corriente, hasta 30 en cobertura; un «D/E > 0,5» no puede ser 50 veces y se lee tal cual): si
coinciden, ese es el resultado, con un aviso de la duda; si no, queda **sin comprobar** y dice
qué daría cada una, hasta que confirmes cuál escribiste. Los topes los aprobó Victor el 30 nov.
El resultado de un punto con esa duda trae sus dos lecturas (`lecturas: {guardado, escrito}`),
y Tesis y vigilancia pregunta «¿Qué umbral escribiste?» con un botón por lectura:
`PATCH /api/theses/triggers/{id}/unidad` (`{"lectura": "guardado" | "escrito"}`) corrige EL
MISMO punto —mismo id, mismo `created_at` y la tesis sin tocar—, guarda `unidad`, el umbral
confirmado, el que había (`umbral_sin_unidad`) y cuándo (`unidad_confirmada_en`). Antes la
salida era quitarlo y crearlo de nuevo, y el nuevo nacía hoy: las reconstrucciones del pasado,
que solo cuentan los puntos que ya existían, dejaban de verlo. A un punto sin esa duda responde
409. La nota de la tesis solo dice «no se ha cruzado» de los puntos que sí se comprobaron.

**Quitar un punto deja rastro** (decisión de Victor, 30 nov; migración 0013). `DELETE
/api/theses/triggers/{id}` ya no borra la fila: la marca con la fecha de la baja
(`thesis_triggers.borrado_en`). Desde ese momento no se vigila en ningún sitio (Vigilancia, la
ficha de hoy, el registro de decisiones, las expectativas de hoy), pero el análisis de una
fecha anterior lo sigue viendo, porque entonces existía: antes la reconstrucción del 12 de una
tesis que vigilaba «demanda» salía sin ese punto. Todo el que lee los puntos pasa por
`analisis_empresa.puntos_de_la_tesis` (con `punto_en_el_tiempo.existia_en`); un punto ya
quitado responde 404 a quitarlo otra vez y a confirmar su unidad. Borrar una tesis quita sus
puntos con la misma fecha: antes se quedaban huérfanos y vigentes, y como SQLite reutiliza el
id de la última fila borrada, la tesis siguiente los heredaba en Vigilancia. Los puntos
borrados antes de la 0013 no se pueden recuperar.

**El ROIC lleva su impuesto supuesto dicho** (M16): se calcula con un 21 % fijo
(`fundamentals.ROIC_TAX_RATE`), no con el tipo efectivo de la empresa, y un punto de ROIC
lo dice en su `aviso` (que copian la ficha, «Qué cambió» y lo congelado), y también el
catálogo al elegirlo (`metricas[].aviso` en `GET /api/theses/vigilancia/metricas`), el
Multifactor (`aviso_roic`) y el rótulo de Estados financieros.

### Que un punto salte NO es una señal de venta

Es que tú, en un momento en que pensabas con más calma que ahora, dijiste que
esto importaba. Lo que toca al verlo es **releer la tesis**, no vender. Va escrito
en la respuesta y en la pantalla, porque un aviso rojo invita a actuar y la app no
opina sobre qué hacer: solo se acuerda de mirar.

Y **«no se pudo medir» nunca se cuenta como «está bien»**. Van en contadores
separados: confundirlos convertiría un fallo de datos en tranquilidad, justo
cuando falta información. Eso incluye las noticias: si no se pudieron descargar,
el punto de noticias queda sin comprobar (no «ninguno de los 0 titulares…»), y la
instantánea de una decisión guarda también qué puntos no se pudieron comprobar.
Desde el 30 nov (decisión de Victor), **tampoco cuenta como comprobada una fuente
que respondió sin ningún titular en los 14 días**: no se ha leído nada en que buscar
las palabras, y una fuente que cubre mal la empresa devuelve la lista vacía igual que
una semana tranquila. Queda sin comprobar con su motivo propio («La fuente de noticias
respondió, pero sin ningún titular de los últimos 14 días…»), distinto del de la
descarga fallida.

**Los 14 días son los que acaban en el momento del análisis**, no en el reloj de la
máquina (decisión de Victor, 30 nov). `thesis_watch.evaluar_noticia` ya no tiene
`datetime.now`: recibe `ahora` y la hora de la descarga, y cada titular pasa por
`punto_en_el_tiempo.en_ventana` (lo publicado después de la decisión no entra; lo que
no trae fecha solo se revisa si la lista estaba en la mano, es decir, en vivo). En un
análisis a una fecha pasada, además, el proveedor recibe `hasta` (Finnhub `to`) y
devuelve los 14 días anteriores a esa fecha: antes devolvía los de hoy, todos
posteriores, y la tesis se quedaba sin un titular que mirar. En vivo la petición es
la misma de siempre (sin `hasta`, la misma entrada de caché), y Vigilancia toma como
momento el de después de descargar, para que un titular publicado mientras se
descargaba no quede fuera como «posterior».

### El registro de decisiones: lo que sabías, no lo que recuerdas

Cada decisión guarda el razonamiento **de entonces** —obligatorio, sin él no es un
registro sino una fila— y una **instantánea del contexto**: precio, tesis vigente
y qué disparadores estaban saltando en ese momento.

Esa última parte es la que hace útil el registro. Reconstruir seis meses después
por qué compraste algo es imposible: la memoria reescribe el pasado para que
encaje con lo que pasó, y uno acaba recordando que «siempre tuvo dudas» sobre lo
que salió mal. La instantánea congela lo que la app tenía delante.

El diario enseña el precio de entonces y el de ahora juntos, a propósito: releer
el razonamiento con el resultado delante es incómodo y por eso sirve. Lo que **no**
se hace es puntuar el razonamiento por el resultado — una decisión correcta puede
salir mal y una temeraria puede salir bien.

También se cuenta lo que no cuadra, aunque incomode: decisiones sin tesis
enlazada, y compras hechas con puntos de invalidación ya saltando (que puede estar
perfectamente justificado —los escribiste tú— pero es justo el caso que después
cuesta explicar).

### Al añadir una posición, no al día siguiente

`POST /api/portfolio/positions` y `POST /api/watchlist` aceptan una tesis en
línea, porque el único momento en que uno tiene clara la razón es cuando decide;
una semana después, «me pareció barata» es todo lo que queda.

No se obliga: alguien puede estar anotando una posición que ya tenía, y estorbar
solo conseguiría que dejara de anotar. Lo que sí se hace es contarlo y decirlo en
`/api/theses/sin-tesis`, que informa sin bloquear.

### Un bug de tema que este trabajo destapó

La insignia «CRUZADO» salía como un rectángulo amarillo **sin letras**. El tema
oscuro invierte la paleta por `@theme`, pero solo los tonos 50, 100, 800 y 900 de
cada familia — el 200 se queda claro. Así que `bg-amber-200 text-amber-900` pinta
texto claro sobre fondo claro.

Había **otra instancia previa**: la insignia «Cumplida» de las alertas de precio,
o sea que la alerta que salta era justo la que no se podía leer. Las dos usan
ahora el par 100/800, y la restricción está escrita en `index.css`, que es donde
alguien la va a buscar. Lo que no se hizo fue rellenar el hueco del 200 en la
paleta: `border-amber-200` se usa en catorce sitios como borde visible de las
cajas de aviso, y oscurecerlo habría roto los catorce para arreglar dos.

## RSI y MACD dibujados, no solo transportados

`TODO.md`: «los datos ya viajan en el API, solo falta dibujarlos». Era literal:
la serie completa del RSI y las tres del MACD llegaban en cada respuesta de
histórico y **solo se usaba el último valor del RSI**, como número suelto en la
cabecera. Un 50 no dice nada; un 50 que viene bajando desde 80 dice bastante.

Ahora van en panes de lightweight-charts debajo del precio, con el eje de
tiempo compartido. En panes y no superpuestos: sus escalas no tienen nada que
ver con la del precio (0-100 el RSI, alrededor de cero el MACD) y meterlos en
el mismo eje aplastaría las velas hasta dejarlas ilegibles.

Dos decisiones que los hacen legibles en vez de decorativos:

- **El RSI lleva escala FIJA 0-100.** Con escala automática, el eje se reajusta
  en cada rango y un RSI de 55 parece un extremo porque es el máximo de esa
  ventana. Con 0-100, la altura significa siempre lo mismo. Y las bandas 70/30
  van dibujadas: un RSI sin ellas es una curva sin referencia. En su eje solo
  salen las bandas: las marcas automáticas caían en 75 y 25, debajo de ellas.
- **El histograma del MACD va en verde o rojo según el signo**, porque el signo
  ES la señal y un solo color la escondería.

### Lo que costó cuatro intentos, medido en vez de adivinado

El RSI salía en una franja de 27 px donde la línea no se distinguía, pese a
pedirle 90. Midiendo las alturas reales en el navegador aparecieron dos
comportamientos que la documentación no menciona:

1. **Con `autoSize`, el dimensionado llega por `ResizeObserver`** — después del
   efecto de React— y se lleva por delante cualquier altura fijada dentro. Hay
   que fijarlas tras el layout.
2. **El panel del precio no es redimensionable**: absorbe lo que sobre. Y entre
   subpaneles, el último en fijarse consigue su valor exacto mientras el otro se
   queda con el resto. Repartirlos a partes iguales no se puede; lo que sí se
   garantiza es que ninguno baje del mínimo legible.
3. **Las opciones de la escala derecha de un panel se copian a las de la
   gráfica**, y el panel que se crea después las hereda: la escala fija y sin
   cifras del RSI acababa también en el MACD. Se fijan cuando ya existen todos.

El gráfico no se queda con la página: la rueda y el arrastre vertical (también
con el dedo) la desplazan; el gráfico se mueve arrastrando en horizontal y se
amplía con dos dedos, arrastrando un eje o con los rangos. Con los bordes fijos
la serie no deja un hueco a la derecha y la primera fecha del eje sale entera, y
ninguna cifra de un eje sale cortada por el borde de su panel (revisión 12).

## El recorrido de la cartera, no solo el P&L de hoy

El portafolio decía cuánto vale HOY y cuánto llevas ganado HOY. Faltaba lo único
que contesta «¿cómo ha ido esto de verdad?»: el camino. Un +17 % que subió en
línea recta y otro que llegó ahí tras estar un −30 % son la misma cifra y no la
misma experiencia, y la segunda es la que hace vender abajo.

`GET /api/portfolio/historial` reconstruye el valor día a día desde la primera
compra, con la línea de lo invertido al lado —los escalones son las compras— y
las ventas marcadas.

### Un bug que solo apareció al leer los números de salida

La primera versión publicaba **«peor caída vivida: −11,8 %»**. Resulta que la
venta de una posición había hundido la línea un 10,5 %: el resumen estaba
presentando **tu propia decisión de vender** como un golpe del mercado, que es
justo lo contrario de lo que sirve para saber si aguantarías otra vez.

El arreglo es un **índice encadenado**: cada día se encadena el retorno
calculado solo sobre las posiciones abiertas ese día **y el anterior**. Una que
entra o sale no aporta retorno el día del movimiento. El índice no se entera de
compras ni de ventas, así que su drawdown es lo que de verdad hizo el mercado.

| | Antes | Ahora |
|---|---|---|
| Peor caída vivida | −11,8 % (la venta) | **−5,1 %** (mercado) |
| Fechas | alrededor de la venta | un episodio real |

Con eso aparece gratis un número que no existía: el **rendimiento sin contar
aportes ni ventas**, que es el único comparable con un índice.

### Tres decisiones más que deciden si la curva miente

1. **Es el valor de las posiciones ABIERTAS, no el de tu cuenta.** La app no
   lleva la cuenta del efectivo (el que anotas es una foto, no un saldo que se
   mueva con cada venta), así que un cierre hace bajar la línea — y eso es una
   retirada, no una pérdida. Se dice en cada respuesta y se marca cada fecha.
2. **El cambio es el de CADA DÍA, no el de hoy.** Convertir el histórico al tipo
   actual convertiría un movimiento de divisa en uno de la acción. Hay un test
   con el precio congelado y el CAD depreciándose: si se usara el tipo de hoy,
   la depreciación desaparecería del gráfico.
3. **El resumen se calcula sobre la serie completa, no sobre la adelgazada.** La
   curva se recorta a 260 puntos para caber en el payload —forzando el mínimo y
   el máximo dentro, como en la curva de crisis— pero los números de al lado no
   dependen de cuántos puntos quepan en el dibujo.

## Divisas: sumar dólares con euros es la peor clase de error

La cartera sumaba `market_value` de todas las posiciones sin mirar la moneda.
Una posición canadiense y otra estadounidense se sumaban como si un dólar fuera
el otro, y eso no daba un aviso ni un hueco: daba **un número perfectamente
creíble y equivocado**, del que además cuelgan los pesos, la concentración y el
presupuesto de riesgo. `TODO.md` lo tenía marcado como lo primero que arreglar.

En una cartera de prueba con siete posiciones en USD, dos en CAD y una en JPY:

| | |
|---|---|
| Suma cruda (lo que hacía antes) | **102.440** |
| Total realmente convertido | **45.362** |

Más del doble. La posición japonesa contaba 56.000 ¥ como 56.000 $ — un 147 %
de más ella sola.

### La trampa está en la dirección, no en la conversión

FRED publica los tipos pero **sin dirección uniforme**:

    DEXCAUS  =  dólares canadienses por UN dólar estadounidense   (1,37)
    DEXUSEU  =  dólares estadounidenses por UN euro               (1,08)

Los dos son «el cambio con el dólar» y van en sentidos opuestos. Leer uno del
revés convierte 1,37 en 0,73 y la cartera sale casi al doble o casi a la mitad,
sin fallar ni avisar. Así que en `analysis/fx.py` la dirección va **escrita a
mano en cada entrada con el título literal de FRED al lado**, y hay un test que
lee ese título y comprueba que coincide con la dirección declarada: invertir una
sola entrada hace fallar cuatro tests.

Encima hay una segunda red: una banda de cordura por divisa. No valida el
mercado — detecta la inversión. Se aplica dos veces: al recibir la serie del
proveedor (`validacion.py`: fuera de banda es un fallo del proveedor, como un
NaN, así que no se guarda en caché y se prueba la siguiente fuente) y al convertir.

Desde el 30 nov (decisión de Victor; propuesta del revisor B6) la banda de cada
divisa es **su rango de 30 años** (`fx.RANGOS_30_ANOS`: el mínimo y el máximo de
la serie diaria de FRED desde 1996, redondeados hacia fuera, con la fecha de cada
extremo al lado) **ensanchado un 10 % por cada lado** (`fx.MARGEN_BANDA`). Antes
eran bandas puestas a ojo, tan anchas que no veían una inversión cerca de la
paridad: la libra a 0,75 por dólar, leída del revés, da 1,33, dentro de su vieja
banda (0,4–1,5); con la nueva (0,43–1,03) se rechaza, y también en su mínimo de
2022. El dólar canadiense a 1,37 del revés (0,73) sigue fuera (suelo 0,83).

| Divisa | Rango de 30 años (por dólar) | Banda | Zona ciega |
|---|---|---|---|
| CAD | 0,91–1,62 | 0,83–1,78 | 0,83–1,21 (2007–2014, y por poco en 2021) |
| EUR | 0,62–1,21 | 0,56–1,33 | 0,75–1,33 (**hoy**, ~0,86) |
| GBP | 0,47–0,94 | 0,43–1,03 | 0,97–1,03 (nunca en 30 años) |
| AUD | 0,90–2,08 | 0,82–2,29 | 0,82–1,22 (2007–2014) |
| CHF | 0,70–1,83 | 0,64–2,01 | 0,64–1,57 (**hoy**, ~0,80) |
| BRL | 0,95–6,30 | 0,86–6,93 | 0,86–1,16 (1996–1998) |
| las otras diez | en `fx.RANGOS_30_ANOS` | rango ±10 % | ninguna |

La **zona ciega** (`fx.zona_ciega`) son los tipos cuya inversa también cae en la
banda: ahí una serie del revés pasaría el detector. El euro y el franco viven hoy
dentro de la suya, porque en 30 años los dos han estado a un lado y al otro de la
paridad; ninguna banda que deje pasar su historia puede verlo. Se dice en vez de
esconderse: `./start.sh validar` añade al PASS del tipo «en la zona ciega de su
banda…», y la dirección la protege `SERIES`, escrita a mano y con su test.

Las cifras de la tabla se escribieron sin descargar la serie (la sesión no tenía
red): `./start.sh validar` las comprueba contra la serie real desde 1996
(`coherencia.rango_historico`; FAIL si un extremo real queda fuera, con el
extremo y su fecha). Un tipo real que saliera de la banda no se convierte —queda
fuera del total con su motivo, que dice que la banda se amplía a mano— antes que
convertir mal. Una divisa sin rango propio no tiene banda y se convierte como
antes las que no la tenían, sin detector, y la nota de la cartera lo dice («Sin
banda de cordura para…»); un NaN lo para `a_por_usd` aunque no haya banda.

**El tipo es el del momento del análisis.** `tipo_desde_observaciones`,
`inicio_de_ventana` y `_fx_completo` reciben `ahora` y solo usan las observaciones
que ya se conocían entonces (`fx.conocidos_en`, con `punto_en_el_tiempo.en_la_mano`
y la hora de la descarga): antes contaban desde `date.today()` y cogían la última de
la serie, así que un análisis a una fecha pasada (`contexto_cartera`, el efectivo de
Hoy) convertía con el tipo de hoy y servía la serie con los tipos de después
(decisión de Victor, 30 nov). En vivo, con la serie recién descargada, el tipo es la
misma observación —también la de hoy, si FRED ya la publicó— y la serie, la misma.

### Lo que no se puede convertir no se suma

Sin tipo, la posición queda **fuera del total** y se nombra en pantalla con su
motivo, en vez de convertirse a la par o sumarse a pelo. Un total parcial que se
sabe parcial sirve; uno que se cree completo, no. La divisa, por cierto, siempre
venía en la cotización y el portafolio se quedaba solo con el precio. Lo mismo una
cotización en peniques o centavos (GBX, ZAC, ILA): se ve, fuera del total, con el
motivo («son céntimos de GBP, no una moneda»), sin suponer que un penique es una libra.
Yahoo los escribe con minúscula («GBp» son peniques; «GBP», libras): todo código de
moneda que llega se lee con `fx.codigo`, nunca con un `upper()` a ciegas. La fila cuenta
como otra divisa (los importes llevan su código) y la curva y las cerradas dicen el
mismo motivo.

## Tres gráficos que enseñan lo que un número esconde

Todo en SVG a mano (`frontend/src/components/Sparkline.tsx`): cabe en unos
cientos de píxeles y no necesita ejes ni leyendas, así que una librería de
charts serían cientos de KB para apagar lo que no hace falta.

**La curva de cada crisis.** Las tarjetas de 2008/2020/2022 daban el destino
(−45 %) y no el camino. Un −45 % en línea recta y otro que baja un 60 %, rebota
y acaba en −45 % son experiencias distintas, y la segunda es la que hace vender
en el suelo. El dato ya se calculaba dentro de `estres_en_crisis` y se tiraba.

Se remuestrea a ~60 puntos para no engordar la respuesta, **forzando el mínimo y
el máximo dentro**: coger una de cada seis sesiones se salta el suelo con
bastante probabilidad, y entonces el dibujo enseñaría menos caída que el titular
de al lado. Dos números contradiciéndose en la misma tarjeta, y gana el dibujo.

**Sparkline por fila** en cartera y watchlist, de lo ya cacheado y sin gastar una
llamada. La columna de P&L dice el mismo «+17,6 %» para una posición que viene
de subida y otra que viene de caída; la forma del año las separa de un vistazo.

**Histograma del backtest.** `distribucion()` calculaba percentiles, el endpoint
los servía, y **la pantalla no los enseñaba**. Media y Sharpe esconden justo las
colas, que es de lo que va el riesgo. Las barras se anclan en múltiplos del
ancho para que el 0 % caiga en una frontera exacta, y las que pierden van en
rojo.

### Dos cosas que solo se vieron mirando la pantalla

1. **El marcador del suelo era invisible.** Lo pinté rojo sobre una línea roja,
   es decir, justo en las crisis que caen — las únicas en las que alguien busca
   el fondo. Ahora es un anillo con el relleno en el tono 50 (que el tema
   invierte), así que contrasta en claro y en oscuro. Y si el mínimo es el primer
   punto no se dibuja: no hay suelo que señalar y quedaba medio anillo cortado
   contra el borde, que se lee como un fallo de render.
2. **La etiqueta «0 %» del histograma estaba centrada**, y con un rango
   asimétrico (−40 a +50) el cero real cae bastante a la izquierda. El corte de
   color marca el cero exacto y la etiqueta decía otra cosa: un eje mal rotulado
   desmiente al propio dibujo. Ahora se posiciona donde cae.

## Logos e icono: imágenes sin abrirle la puerta a nadie

Logo de cada empresa junto a su tícker en la ficha, la cartera, la watchlist y
la lista de «Hoy», más un icono propio de la app (que no tenía: `index.html` no
declaraba ninguno y el navegador pedía un `/favicon.ico` que daba 404).

### El logo pasa por tu backend, no por tu navegador

`<img src="https://cdn-de-un-tercero/AAPL.png">` habría sido una línea. El
precio de esa línea es que **tu navegador** le pide una imagen a un tercero cada
vez que abres un valor, con tu IP y tu referer, y ese tercero acaba con la lista
de qué acciones miras y cuándo. Toda la app está montada sobre lo contrario —el
navegador solo habla con `localhost`— y un adorno no es razón para romperlo.

Así que `GET /api/stocks/{symbol}/logo` lo descarga una vez, lo guarda en
`backend/data/logos/` (que ya está en .gitignore) y lo sirve. La red externa la
toca el servidor. La URL sale del perfil de Finnhub que **ya se pedía**: el
campo `logo` estaba en la respuesta y se tiraba, así que capturarlo no cuesta
ninguna llamada.

### Descargar una URL que te da un tercero es SSRF si no se acota

Esa URL es entrada no confiable y quien la descarga es un proceso dentro de tu
red. Sin límites, un `logo` apuntando a `http://169.254.169.254/` o a tu propio
`localhost:8000` convertiría el endpoint en una forma de leer desde dentro.
Cuatro defensas, en `backend/app/analysis/logos.py`, todas con test:

| Defensa | Por qué |
|---|---|
| **Solo https** | `file://` sería leer ficheros del servidor |
| **Nada de IPs privadas** | se resuelve el nombre y se rechazan loopback, enlace local, privadas y reservadas — y se exige que **todas** las direcciones del nombre sean públicas, no solo la primera |
| **Sin seguir redirecciones** | el destino de un 302 no pasa por ninguna comprobación |
| **Tamaño y tipo reales** | se corta por lo que LLEGA (un `Content-Length` mentido es gratis) y el formato se decide por los bytes de cabecera, no por el `Content-Type` |

Un detalle del último: `RIFF` también es WAV y AVI, así que para WebP hay que
mirar el byte 8. Hay un test con un WAV disfrazado.

### Cuando no hay logo, hay monograma

Es el caso NORMAL fuera de las grandes: la mayoría de las empresas no tienen
logo en ninguna fuente gratuita. Un hueco en blanco en una tabla se lee como
«esto está roto», no como «no hay imagen», así que se pinta un cuadro con las
dos iniciales. El color sale del propio tícker de forma determinista —AAPL es
siempre del mismo color— porque así funciona como identificador de un vistazo;
uno aleatorio sería solo ruido. Solo tonos 100/800, por la restricción de
paleta documentada en `index.css`.

## Señales del mercado de opciones, al lado del fundamental

El mercado de opciones cotiza algo que el fundamental no cotiza: cuánto se
espera que se mueva la acción, hacia qué lado duele más, y cuánto se paga por
cubrirse. Motor en `backend/app/analysis/options.py`, servido por
`GET /api/options/{symbol}` y visible como pestaña **Opciones** en la ficha del
valor — hermana de Fundamentales y Valoración, no dentro de ellas.

### Por qué no hay un score de opciones

Es la restricción explícita del encargo y también la decisión correcta: fundir
estas señales en un número, o sumarlas al score fundamental, **borraría lo único
que las hace útiles**. Una empresa barata con la volatilidad implícita disparada
está diciendo dos cosas a la vez, y esa contradicción es la información. Un
promedio la elimina justo cuando más informa. Hay un test que lo fija:
`test_el_panel_no_devuelve_ningun_score_unico`.

### Las cuatro señales

| Señal | La pregunta | El límite declarado |
|---|---|---|
| **Prima de riesgo** | ¿se paga más por cubrirse de lo que la acción se mueve? | IV mira 30 días adelante, la realizada 30 atrás |
| **Skew 25Δ** | ¿a qué lado le tiene miedo el mercado? | la cadena no trae delta: se calcula con Black-Scholes |
| **Estructura temporal** | ¿el susto es ahora o más adelante? | contango es lo normal; lo informativo es la inversión |
| **Movimiento esperado** | ¿lo implícito se parece a lo que esta empresa hace? | el straddle cubre todo el periodo, no solo el día |
| **Volumen y open interest** | ¿se está montando algo hoy que no estaba ayer? | «respecto a su media» necesita una media que el día uno no existe |

### Volumen y open interest se juzgan por separado

Son la misma pregunta hecha a dos datos que pueden contestar cosas opuestas, y
**el open interest es la mitad que más informa**. El volumen se cruza en las dos
direcciones: una sesión frenética puede cerrar tantas posiciones como abre y
dejar el mercado donde estaba. El open interest es lo que QUEDÓ abierto al
final, así que su variación es lo más cercano a «hay más gente dentro que ayer»
que dan estos datos. Se publican tres lecturas —volumen contra su media, OI
contra su media, y variación del OI desde la lectura anterior— sin fundirlas.

Un detalle que apagaba la señal entera: la instantánea del día se escribe al
final de cada consulta, así que a partir de la segunda visita del día la fila de
hoy ya estaba en la base y la variación de OI daba **0 % siempre**. Hoy se
excluye explícitamente del histórico, y hay un test que abre el panel dos veces
y exige la misma referencia en ambas.

### Dos límites del dato gratuito que decidieron el diseño

**La cadena no trae delta.** Sin él, el «skew de 25 delta» del que habla todo el
mundo no se puede construir, y la alternativa fácil —comparar la IV un 10 % por
encima y por debajo del spot— cambia de significado según la empresa: ese 10 %
está lejísimos en una eléctrica y al lado en una biotecnológica, así que compara
cosas distintas y las llama iguales. Se calcula el delta con Black-Scholes a
partir de la IV que sí viene (`math.erf` para N(x), sin scipy). Y cuando la
cadena no llega al 25 delta de verdad, **se niega a dar el número** en vez de
ponerle nombre técnico al strike que hubiera.

**No hay histórico de IV ni de open interest.** «Inusual respecto a su media»
necesita una media y el día uno no existe. La salida fácil sería un umbral
universal («IV alta por encima del 40 %»), que es peor que no comparar: un 40 %
es tranquilidad en una biotecnológica y pánico en una eléctrica. Así que la
tabla `options_snapshots` guarda **una lectura por símbolo y día** —abrir el
panel diez veces en una tarde no debe pesar diez veces en la media— y hasta
tener diez, el panel dice que no tiene con qué comparar.

### Filtrar es tirar datos, y se dice cuántos

Buena parte de una cadena gratuita es basura: strikes ilíquidos con IV de 300 %,
precios de hace tres días, horquillas del 80 %. Una sola de esas IV arrastra
cualquier media y convierte el panel en ruido con aspecto de señal. Se filtran
por último cruce (≤2 días), horquilla (≤35 %) e IV (1 %–300 %), y la salida
informa de cuántos contratos se descartaron y por qué. Con menos de seis
utilizables no se calcula nada, y se distingue **una cadena que llegó fina** (la
empresa casi no tiene mercado de opciones) de **una que se quedó en nada al
filtrar** (el dato es malo): son causas distintas y el usuario necesita saber
cuál.

### Detalles que cambian el número

- **La IV a 30 días se interpola en varianza, no en volatilidad.** La varianza
  es lo que escala con el tiempo; hacerlo en vol da un número parecido y sesgado
  siempre en la misma dirección. Hay un test que exige que las dos formas
  difieran de verdad en el caso probado.
- **El movimiento implícito usa el primer vencimiento POSTERIOR a resultados.**
  Un straddle que vence antes del anuncio no dice nada del anuncio.
- **El movimiento real se mide del cierre anterior al anuncio al siguiente**, y
  el calendario de Finnhub llega entero: se filtra por símbolo, porque devuelve
  también el de las demás empresas.
- **Nada se descarga para esto**: los cierres son los ya cacheados. La
  volatilidad realizada de 30 días sale de la copia reciente, con el mismo
  lector que la Cartera (el histórico de un año, o el largo si se descargó hace
  menos de un día; nunca una copia de días, que inflaba la prima). El histórico
  largo del estrés de cartera solo aporta lo anterior, para los resultados de
  hace dos años, llevado a la escala de la copia reciente en la costura (el
  mismo empalme que el estrés del Portafolio, revisión 13). Pedirlo otra vez
  sería pagar dos veces por el mismo dato.

### Lo que no se hace

No se emite ninguna recomendación. Que el implícito supere a la mediana
histórica **no** es «vende volatilidad»: es lo habitual, y el trimestre en que
el mercado acierta se lleva por delante a quien vendió los otros cuatro. La nota
lo dice cada vez, y hay un test que lo verifica.

### Tres bugs que salió a buscar el humo sintético

1. **Una base sin dispersión se leía como normalidad.** Con desviación típica
   cero la z salía `0.0` y el panel decía «dentro de lo normal» con el volumen
   al doble de la media. Ahora se devuelve `z: null` y se explica que sin
   dispersión no hay juicio posible.
2. **El separador de miles se comía las comas de la prosa.** Estaba hecho con
   `.replace(",", ".")` sobre la frase entera: «Es un salto grande, y merece»
   salía «Es un salto grande. y merece». Ahora se formatea el número, no el
   texto.
3. **«Solo 4 contratos de 4»** sugería un filtrado que no había ocurrido. Ver
   arriba: cadena fina y cadena filtrada son cosas distintas.

## Del análisis por acción al análisis de cartera

Ocho análisis buenos de ocho empresas no son un análisis de la cartera. La
diferencia no es de agregación: es que las preguntas cambian. «¿Es buena esta
empresa?» y «¿qué le pasa a mi dinero si el mercado se gira?» se contestan con
datos distintos, y la segunda no se deduce de ocho respuestas a la primera.

El motor está en `backend/app/analysis/portfolio_risk.py`, lo sirve
`GET /api/portfolio/riesgo` y se ve en **Cartera**.

### Concentración real: cuántas apuestas hay detrás de N tickers

La concentración que se suele mirar —el peso de la posición más grande— no ve
el problema de fondo: diez posiciones distintas que se mueven juntas son una
sola apuesta repartida en diez recibos.

Se descompone la matriz de correlación en componentes principales. La primera
componente es el movimiento común de esa cartera, y su peso en la varianza
total dice cuánto del riesgo viene de una sola cosa. El número efectivo de
apuestas es el inverso del índice de concentración de los autovalores:

| Cartera | Apuestas efectivas |
|---|---|
| 10 posiciones idénticas | 1,0 |
| 10 posiciones independientes | 10,0 |
| 7 posiciones tecnológicas reales | ~2 |

Ese tercer caso es el que importa: la pantalla dice «tienes 7 posiciones pero
se comportan como 2,1 apuestas independientes», y añade que diversificar más
dentro de ese mismo movimiento no reduce el riesgo, solo reparte el mismo
riesgo en más recibos.

### Lo que llevas dentro de los ETFs

Si tienes AAPL y también un ETF del S&P 500, tu exposición a Apple no es la de
tu posición en AAPL: es esa más el ~7 % de Apple que lleva dentro el fondo. Es
la forma más común de estar más concentrado de lo que uno cree, y no aparece
en ninguna tabla de posiciones.

El límite se declara en pantalla: la fuente gratuita solo da los ~10 mayores
holdings de cada fondo, así que se informa **qué fracción del fondo cubre esa
lectura** (para un S&P 500, en torno al 28 %). Lo que encuentra es real; lo que
no sale puede existir igual, y un «no hay solape» sobre el 28 % del fondo no es
un «no hay solape».

### Correlación: sobre retornos, y con la ventana declarada

Dos decisiones que cambian el resultado:

- **Retornos, no precios.** Dos precios que suben correlacionan siempre. Hay un
  test que construye dos series con tendencia común y ruido independiente:
  correlación de precios > 0,8, correlación de retornos < 0,15. Si el módulo
  devolviera lo primero, el test falla.
- **Dos años, no todo el histórico.** La correlación media de 2006-2024 es un
  promedio de regímenes que ya no existen. El estrés sí usa todo el histórico:
  son preguntas distintas sobre los mismos precios.

Y se dice **qué posición limita la ventana**: si una se compró el año pasado,
todas se correlacionan sobre ese año, y quien mira la tabla cree estar viendo
la correlación de siempre.

### Estrés en 2008, 2020 y 2022: la honestidad está en el denominador

Fechas fijas y públicas (pico a valle del S&P 500), escritas en el código y no
calculadas sobre la propia cartera, que es como se eligen ventanas que quedan
bonitas.

Si de siete posiciones solo seis existían en 2008, el resultado **no es «tu
cartera en 2008»**: es «las seis que existían, reponderadas». Se calcula igual
—es informativo— pero:

- se reporta qué fracción del dinero cubre y **qué posiciones faltan, por
  nombre**;
- por debajo del 50 % de cobertura se apaga el titular (`titular_fiable:
  false`) y la nota dice que el número «describe esa parte reponderada, NO tu
  cartera»;
- sin ningún histórico se dice «no es que aguantara bien: es que no existía o
  no hay datos», porque el silencio se lee como buena noticia.

Las series van **en dólares**, como los pesos, con una serie de cambio que
empieza en una fecha fija, un mes antes de la crisis de 2008 (la misma ventana
y la misma entrada de caché para toda la Cartera): en moneda local, una acción
canadiense plana en CAD «se habría quedado plana» en 2008 mientras en dólares
caía un 27 %. Contada desde hoy, la ventana habría dejado de cubrir 2008 en
octubre de 2027 sin decirlo. Lo que no se puede convertir queda fuera y se
nombra.

Se simula con **mezcla constante**, rebalanceando a los pesos de hoy, por la
misma razón que en `sizing.peor_ventana`: comprar y no tocar deja que los pesos
deriven y acaba midiendo otra cartera. Un test lo fija con un caso donde las
dos formas dan 0 % y +50 % sobre los mismos precios.

Y el aviso que va debajo de las tres tarjetas, porque ninguna aritmética lo
arregla: aplicar los pesos de HOY al pasado responde «cómo se habría comportado
esta mezcla», no «cómo se habría comportado tu cartera» — en 2008 no la tenías,
y la empresa de hoy tampoco es la de entonces: Apple en 2008 vendía iPods.

### Lo que estas medias NO son

La tabla de características (P/E, ROE, crecimiento, volatilidad, tamaño) es una
media ponderada por peso, y se dice así. **No es una exposición a factores en
el sentido académico** —para eso hace falta una regresión contra series de
factores que las fuentes gratuitas no dan— y llamarla así sería vestir de rigor
una media ponderada.

La comparación mezcla dos estadísticos a propósito: **media ponderada** para la
cartera (dónde está tu dinero) contra **mediana** del universo escaneado (la
empresa típica). Un P/E de 900 de una empresa que casi no gana dinero arrastra
cualquier media, y la mediana es lo que sobrevive a eso. La referencia solo
aparece con al menos 20 empresas escaneadas: compararse contra tres no es
compararse contra nada.

La geografía es el **país de domicilio**, que es el dato que dan las fuentes
gratuitas. Apple está domiciliada en Estados Unidos y vende medio mundo: eso
mide riesgo regulatorio y de divisa, no exposición económica. Lo que no tiene
dato va a su propio cubo y se cuenta, en vez de repartirse entre los demás:
si un 15 % de la cartera no tiene sector conocido, esa es la información.

### El histórico largo va por su propio camino

Llegar a 2008 pide décadas de cierres, y eso no cabe en el `price_history` de
252 barras. Se añadió un tipo de dato aparte, `price_history_long`, por dos
razones concretas:

- **Twelve Data recorta a 5000 barras en silencio** (`min(outputsize, 5000)`).
  Un recorte silencioso aquí se leería como «esta posición no existía en 2008»,
  que es exactamente la mentira que el resto de esta sección intenta evitar. El
  tipo nuevo solo lo sirve yfinance.
- **Los precios de 2008 no cambian nunca.** TTL de 7 días, contra las 6 horas
  del histórico corto: refrescar veinte años cada seis horas sería descargar dos
  décadas para enterarse del cierre de ayer.

La primera carga de la pantalla **no descarga nada** (`descargar=false`): dice
qué posiciones no tienen histórico y ofrece un botón. La volatilidad anualizada
sale de ese mismo histórico ya descargado, sin gastar una llamada más.

### Un bug que solo se vio mirando la pantalla

`ventana_reciente` recorta todas las series a 504 sesiones, así que después del
recorte **todas miden lo mismo**. El `min(series, key=len)` que buscaba «la
posición con menos histórico» devolvía entonces una cualquiera, y la pantalla
llegó a decir que AAPL —con veinte años de datos— era la que recortaba la
ventana. Acusaba a una posición inocente de un recorte que no existía.

Los tests no lo cogieron porque usaban fixtures con longitudes deliberadamente
distintas, que es justo el caso en que la función acierta. Ahora solo se señala
a una posición si de verdad es más corta que las demás, y si no, se dice que
todas cubren la ventana entera. Hay un test para el caso del empate.

## Módulo de valoración: rangos, no precios objetivo

Cuatro piezas que contestan preguntas distintas, y ninguna basta sola.

### La regla, y cómo se impone

**No existe en el código ningún campo que contenga un precio objetivo.** No es
una convención de presentación: los escenarios devuelven `bajo/centro/alto`, los
comparables un intervalo de predicción y el DCF inverso una curva. Hay un test
que recorre la respuesta entera comprobando que no aparece ninguno — una regla
que solo vive en el docstring dura hasta el siguiente que añada un campo con
buena intención.

El módulo anterior decía en su docstring que «nunca devuelve el precio objetivo,
devuelve un valor por escenario». Eso era hacer trampa con las palabras: **tres
escenarios con un valor puntual cada uno son tres precios objetivo.** Ahora cada
escenario produce un rango, perturbando sus propios supuestos dentro de una banda
declarada.

Y los números se redondean a **tres cifras significativas**. Un DCF que imprime
«147,32 $» finge una precisión de céntimos sobre un método donde mover el WACC un
cuarto de punto cambia el resultado en varios euros.

### DCF inverso: la pieza más útil

Un DCF normal pregunta «¿cuánto vale?» y la respuesta depende de supuestos que
nadie sabe. El inverso le da la vuelta: toma el precio como dado —el precio sí se
conoce— y despeja **qué tendría que pasar para que ese precio fuera correcto**.
La pregunta pasa de «¿cuánto vale?» a «¿me creo esto?», que sí se puede contestar
mirando el negocio.

**El crecimiento implícito no es una propiedad de la empresa: es función del WACC
que elijas.** Sobre la misma empresa y el mismo precio, el modelo descuenta un
−0,45 % anual con un WACC del 7 % y un 18 % con uno del 12 %. Publicar «el mercado
descuenta un 14 %» como si fuera un hecho medido sería exactamente la falsa
precisión que esta app existe para evitar, así que lo que se devuelve es la curva
entera.

El margen implícito, en cambio, tiene **solución cerrada**: el valor de empresa es
proporcional al margen de FCF, así que despejarlo es una división, no una
búsqueda numérica. Separa las dos palancas — un precio se justifica creciendo
mucho con el margen de hoy, o creciendo poco y expandiendo el margen.

Verificación que sostiene todo lo demás: si el precio *es* el valor que da un DCF
al 8 %, el inverso devuelve 8,000000 %.

### Comparables ajustados: por qué el intervalo es ancho

Comparar el P/E con la mediana del sector no es un hallazgo, es no haber mirado:
una empresa que crece al 15 % con un ROE del 30 % debe cotizar más cara que una
que crece al 3 % con un ROE del 8 %. Aquí el múltiplo se explica con una regresión
sobre crecimiento y calidad, **excluyendo al objetivo del ajuste** para que su
múltiplo predicho sea una predicción fuera de muestra.

Con seis pares y dos regresores quedan **tres grados de libertad**, así que
cualquier predicción puntual sería una ficción estadística. Se devuelve el
intervalo de predicción, que es lo matemáticamente correcto y además ancho, que
es lo honesto. Tres guardianes lo protegen:

- **Muy pocos pares** (< 5) → no se regresa, se cae a los cuartiles crudos y se
  declara que NO están ajustados.
- **R² bajo** (< 0,30) → el ajuste no sostiene una conclusión y se dice.
- **Colinealidad** → el que más falta hacía. En un sector real las empresas buenas
  suelen crecer, así que crecimiento y calidad van de la mano; `inv()` no falla en
  ese caso, **devuelve basura**. Se comprueba el índice de condición de Belsley
  sobre las columnas escaladas, y por encima de 30 se rehúsa a ajustar.

La t crítica va tabulada en vez de traer scipy: con tres grados de libertad usar
1,96 estrecharía el intervalo casi a la mitad — justo el error que el módulo
existe para no cometer.

### Sensibilidad: qué supuesto decide

La matriz clásica cruza WACC × crecimiento y deja fuera al resto, entre ellos el
crecimiento a perpetuidad, que en muchas empresas es el que más manda porque el
valor terminal se lleva tres cuartas partes del total. Aquí se perturban los
cuatro de uno en uno, **con magnitudes comparables entre sí** (un punto de WACC
contra un punto de crecimiento), y se ordenan. Perturbar cada uno un 10 % de su
valor daría un orden distinto y engañoso: un 10 % de un WACC del 9 % es 0,9 pp y
un 10 % de un terminal del 2,5 % es 0,25 pp.

También se reporta la **asimetría**: si bajar el crecimiento un punto quita 30 $ y
subirlo solo añade 18 $, el riesgo no es simétrico y el escenario central está más
cerca del techo que del suelo.

### Dos bugs que salieron al mirar la pantalla

**El precio implícito se contradecía con el múltiplo.** En el mismo panel, el P/E
salía FUERA del intervalo y el precio implícito, DENTRO. Los P/E de los pares
vienen del proveedor de fundamentales (TTM, ajustado) y el BPA venía de EDGAR
(anual, GAAP): cada número era correcto y juntos no querían decir nada, porque
vivían en espacios de múltiplos distintos. Ahora el BPA se despeja del propio
múltiplo del objetivo y las dos lecturas coinciden por construcción.

**El veredicto del DCF inverso resumía el centro de un rango de dieciocho
puntos.** Con una curva de −0,5 % a 18 % —que es lo normal— concluía «descuenta
más o menos lo que la empresa ya hace, ni exige un cambio»: tranquilizador y sin
sentido. Ahora razona sobre el rango entero, y cuando el histórico cae dentro dice
lo único informativo que hay que decir — que no decide la empresa, decide tu tasa
de descuento, y dónde está la frontera.

### Un solo DCF (ítem 3.3)

Había tres DCF con supuestos distintos, y la misma empresa valía una cosa u otra
según la pantalla. Ahora hay uno, el de este módulo (`POST /api/valuation/{s}`,
funciones en `app/analysis/valuation.py`: `cimientos`, `escenarios_por_defecto`,
`escenarios_con_rango`, `rango_global`). La pestaña Valoración de la ficha enseña
un resumen de esa misma respuesta —un rango por escenario, «si va mal», «escenario
base» y «si va bien», nunca un valor suelto— con el botón **Abrir el análisis
completo**, que abre el módulo con la empresa (`/valoracion?simbolo=ACME`; el
enlace lo construye `rutaValoracion` en `components/valoracion/ruta.ts`). El
informe completo calcula su `dcf` con las mismas funciones y lo pinta con el mismo
componente (`ResumenDcf`). Un test del backend comprueba que el informe y el módulo
dan los mismos rangos y otro del frontend, que la ficha y el módulo los escriben
igual con las mismas respuestas del backend.

Lo que tenía cada uno:

| | Módulo (el que se queda) | Ficha (`/api/stocks/{s}/valuation/{defaults,dcf}`) | Informe (`dcf` precargado) |
|---|---|---|---|
| Crecimiento de partida | CAGR del FCF; si no, de ingresos; si no, un 3 % **declarado** como supuesto. Tope del 15 %; un negativo medido se respeta | El mismo CAGR, acotado a [0 %, 15 %]: un negativo medido subía a 0 %; sin histórico, campo vacío | El mismo, tope del 15 %; sin histórico, el 3 % sin declararlo |
| Crecimiento por escenario | Base × 0,4 / 1 / 1,5 (con crecimiento negativo, al revés: el bajista encoge más; con FCF negativo, bajista y alcista intercambian sus supuestos), con un suelo del −50 % que el escenario acotado declara | Base −3 (suelo −5 %) / base / +3 puntos, escrito en el frontend | Base −4 (suelo −2 %) / base / +4 puntos |
| WACC bajista / base / alcista | 11 / 9 / 8 % | 11 / 10 / 9 % | 12 / 10 / 9 % |
| Perpetuidad | 1,5 / 2,5 / 3,0 % | 2,0 / 2,5 / 3,0 % | 1,5 / 2,5 / 3,0 % |
| Años | 5 (editable de 3 a 10) | 5 (editable) | 5 |
| Resultado | Un rango por escenario (±2 pp de crecimiento, ±1 pp de WACC, tres cifras significativas), rango global y qué supuesto manda | Un valor por escenario (tres precios objetivo) y la matriz WACC × crecimiento | Un valor por escenario |
| Deuda neta desconocida | 422 que lo dice | Campo vacío que hay que escribir | Cada escenario «indeterminado» |
| Deuda parcial (Ronda 2) | `deuda_parcial` y `nota_deuda` | `deuda_parcial` y `nota_deuda` | No la leía (`total_debt`) |
| Sin acciones | 422 | Valor total de la empresa en vez de por acción, también en la matriz «valor/acción» (M4) | No se precargaba |
| Entradas editables | Por API sí; en pantalla solo los escenarios | FCF, deuda neta, acciones y años | No |

Lo que se portó al módulo: los campos **Tus entradas** (deuda neta, FCF de partida,
acciones y años; vacío es el dato del filing, nunca un cero), que se abren solos
cuando el backend no puede valorar por un dato que falta —el 422 decía «escríbela en
el campo de deuda neta» y no había campo—; el marcador de deuda parcial compartido
con Salud y el informe (`DeudaParcial`), y en el informe, la deuda parcial que no
leía. Arreglos de paso: con crecimiento negativo el escenario bajista crecía más que
el alcista (M5), y la matriz de sensibilidad y la sensibilidad ordenada caían al
valor total de la empresa con `value_per_share or equity_value` (M4): ahora es por
acción o nada. No se portó el valor total sin acciones ni la matriz WACC ×
crecimiento: la sensibilidad ordenada la sustituye y mezclar unidades era el fallo.

Lo que fijó la revisión 14 (contrato de `POST /api/valuation/{s}`):

- **404 o 502.** 404 solo si EDGAR no tiene la empresa; si no responde, 502 «No se
  pudieron descargar los estados financieros de EDGAR», como el informe completo.
  Antes los dos eran 404 «no presentan 10-K», y la ficha pintaba un EDGAR caído
  como una ausencia, sin «Reintentar».
- **Lo que se propone se acepta.** Los crecimientos propuestos tienen el mismo suelo
  que admite el validador, `CRECIMIENTO_MINIMO` = −50 % (`app/analysis/valuation.py`),
  y el escenario acotado lo dice en `procedencia.motivo` (con `crecimiento_supuesto`
  falso: es el medido, acotado). Un FCF que cae a la mitad proponía un bajista del
  −75 % que «Recalcular» rechazaba con un 422.
- **La procedencia sobrevive al recalcular** (`supuestos_con_procedencia`): un
  escenario que vuelve con el crecimiento propuesto conserva su `procedencia`, así
  que el 3 % supuesto se sigue diciendo después de escribir la deuda neta.
- **`shares_outstanding` enviado tiene que ser positivo** (422 si no): un 0 se
  cambiaba en silencio por las acciones del filing.
- En el módulo, solo un 422 con texto del backend («el filing no trae la deuda»)
  abre «Tus entradas»; uno de validación (lista de Pydantic) es un error de lo
  escrito: se dice en español, con las unidades de pantalla, y la valoración que se
  veía se queda. La ayuda de cada campo vacío es el dato del filing, no el último
  que escribiste.
- **Con el FCF de partida negativo, el bajista es el más bajo** (visto bueno de
  Victor, 25 nov). Crecer es quemar más caja, y un descuento menor y una perpetuidad
  mayor agrandan la quema: los supuestos del alcista daban el valor más bajo y la
  ficha rotulaba «Si va bien» el rango de abajo. `escenarios_por_defecto` intercambia
  los supuestos completos del bajista y el alcista cuando `base_fcf < 0` (lo dicen
  `nota_supuestos` en el módulo y una línea en `ResumenDcf`). Del mismo caso: la
  amplitud y el `recorrido_pct` de la sensibilidad se miden sobre el tamaño del
  centro, no su signo (con el centro negativo el orden se invertía y «el supuesto que
  más mueve» era el que menos), y `rango_global.factor` es `null` si el extremo bajo
  no es positivo, con una nota que dice si el rango está entero bajo cero o lo cruza.
  Cambió el golden `dcf_modulo`, solo en sus 4 casos `fcf_negativo`.

Lo que fijó la revisión 15 (sin cambiar el golden: ningún caso manda escenarios y la
prosa no entra en el canon):

- **Los escenarios que no mandas los propone la app con las entradas de esa
  llamada.** Un cuerpo con solo `escenarios.base` devuelve los tres: el base tuyo y
  el bajista y el alcista propuestos para el FCF de partida de ESA llamada (antes
  devolvía solo el base). «Recalcular con mis supuestos» manda solo los escenarios
  que tocaste (y los que ya eran tuyos): reenviaba los tres de la respuesta
  anterior, y con un FCF escrito de otro signo que el del filing el bajista
  intercambiado salía el más alto (centros 63,5 / 38,3 / 18,7). El 3 % supuesto y el
  suelo del −50 % se siguen diciendo en `procedencia`, también en los que propone.
- **`aviso_orden`** (solo cuando pasa): tus escenarios mandan aunque sus centros no
  vayan de menos a más (bajista ≤ base ≤ alcista), y entonces la respuesta lo dice,
  con los centros y la causa según el signo del FCF. Lo propuesto siempre va en
  orden, así que sin escenarios tuyos no aparece.
- La frase del intercambio de `nota_supuestos` se dice siempre que el bajista o el
  alcista que se usan sean los propuestos e intercambiados (FCF negativo), no solo
  sin cuerpo: «Recalcular» tras escribir la deuda neta la borraba.
- **Un 422 de un dato que falta lleva la cabecera `X-Dato-Que-Falta`** con el campo
  del cuerpo (`base_fcf`, `net_debt` o `shares_outstanding`); el `detail` no cambia.
  Con ella, el campo vacío de «Tus entradas» dice «sin dato en el filing» en vez de
  prometer «la del filing» junto al 422 que dice que no la trae.
- Un fallo que no es un dato que falta (un 502 de EDGAR) al recalcular la misma
  empresa deja la valoración que se veía y lo escrito, dice el fallo y deja volver a
  pulsar; antes la borraba y con ella «Recalcular con mis supuestos».
- `rango_global` recibe el FCF de partida: la nota de un rango entero bajo cero da
  la causa según su signo (con FCF positivo, la deuda neta que los flujos no cubren;
  culpaba siempre al FCF), y un rango de 0 a 0 es «cero», no «por debajo de cero».
  Con un FCF de partida de cero, la sensibilidad no nombra un `dominante` (todos los
  recorridos son 0 %) y lo dice, un centro de cero es un valor (no «no producen un
  valor»), y la nota del rango de cada escenario dice que es un solo punto.
- **El `dcf` del informe completo lleva `disponible`.** Con el FCF de partida no
  positivo, sin FCF o sin acciones el informe no lo precarga (Victor decidió que se
  quede así), pero ya no calla: `{"disponible": false, "motivo": …}`, y el informe lo
  pinta con el enlace al módulo (`rutaValoracion`), que sí lo valora. Antes era
  `null` y la sección desaparecía.
- En la ficha, la pulsación de «Qué cambió» vale para la visita, no solo para el
  símbolo: buscar la misma empresa desde su ficha y volver «atrás» a
  `?pestana=novedades` ya no lo monta ni congela otra vez.

**La moneda de las entradas** (decisión de Victor del 30 nov; golden `dcf_modulo`
con su visto bueno del 1 dic). `entradas.moneda` en `POST /api/valuation/{s}` y en el
`dcf` del informe completo, que tiene la misma forma: la que declaran los estados
financieros en `financials` (EDGAR, `MONEDA_ESTADOS`: solo lee hechos en USD). Sin
ella (una copia en caché de antes), `null`, sin suponer. También vale para lo que
escribas en «Tus entradas»: el DCF no convierte. El FCF de partida y la deuda neta
se rotulan con ella en «De dónde salen las entradas» del módulo y en el pie de
`ResumenDcf` (la pestaña Valoración de la ficha y el informe), que antes no los
enseñaba: en M y mil M con su código (`fmtCompacto(valor, moneda)`), como las cifras
de la empresa en el resto de la app; sin moneda, sin código. Las acciones no son un
importe y van sin ella.

**`GET /api/stocks/{s}/valuation/defaults` y `POST /api/stocks/{s}/valuation/dcf`
son alias obsoletos durante una versión**: responden lo de siempre (el golden
`dcf_ficha` lo congela) y, desde el 30 nov, los valores de partida llevan `moneda`,
la de los estados financieros (EDGAR la declara: solo lee hechos en USD), para
rotular el FCF y la deuda con su código; sin ella, `null` y no se supone, van marcados `deprecated` en OpenAPI y con las cabeceras
`Deprecation: true` y `Link: </api/valuation/{s}>; rel="successor-version"`, y su
aritmética es la de `app/analysis/valuation.py`. Se retiran en la siguiente. El
frontend ya no los llama. El `dcf` de `/api/deep-dive/{s}` cambió de forma: era
`{scenarios: {bear, base, bull}, …}` con un valor por escenario y ahora es
`{escenarios, rango_global, entradas}`, la misma forma que el módulo.

## Reportes trimestrales: extracción con el API de Claude

### Lo que NO se puede analizar, dicho primero

**Las transcripciones de earnings calls no están disponibles.** El endpoint de
transcripciones de Finnhub es de pago y la SEC no las publica, porque la llamada
es un acto voluntario de la empresa y no un documento registrado. No se analizan
y la app lo dice en pantalla, en vez de sustituirlas en silencio por otra cosa y
dejar que el rótulo sugiera algo que no ha pasado.

Lo que sí llega, gratis y completo, desde EDGAR:

- **10-Q y 10-K** — el MD&A es donde la dirección explica el trimestre con sus
  propias palabras, y los factores de riesgo son la lista que sus abogados
  consideran material. Es el mismo lenguaje de la dirección que se compara entre
  trimestres.
- **8-K** — el comunicado de resultados viaja como anexo y suele traer el
  guidance con cifras, que en el 10-Q solo aparece en prosa.

### Se extraen hechos. La garantía es el esquema, no el prompt

El esquema de salida **no tiene ningún campo donde quepa una recomendación**. No
hay `accion`, ni `valoracion`, ni `precio_objetivo`. Un modelo no puede
recomendar comprar en un JSON que no tiene sitio para decirlo, y eso es más
fuerte que pedirlo por favor en el system prompt (que también se pide, y hay un
test que comprueba las dos cosas).

Los campos son fijos —`resumen`, `guidance`, `riesgos`, `temas`— y se validan
contra un esquema Pydantic con `messages.parse()`, así que la restricción se
aplica **en la generación**: no hay JSON mal formado que parchear ni campos que
aparezcan un trimestre y falten al siguiente. Para un análisis que existe para
compararse consigo mismo en el tiempo, esa garantía es el requisito.

### Cada dato lleva su cita, y la cita se verifica

Es la defensa concreta contra la alucinación. Si el modelo dice que la empresa
elevó su previsión de ingresos, tiene que copiar la frase donde lo dice, y esa
frase **se busca en el texto que se le mandó**.

Lo que no aparece **se marca, no se borra**: que el modelo se inventara una cita
es información sobre la fiabilidad de ese análisis, y borrarla dejaría un
resultado más limpio y menos veraz. En pantalla sale en rojo, con el aviso de
que el dato que sostiene no está respaldado.

La comparación normaliza comillas curvas, espacios duros y guiones tipográficos
antes de buscar: cambian según la herramienta que generó el filing, y si eso
marcara como inventadas citas correctas, nadie se creería los avisos y el
verificador entero sobraría.

### Dos llamadas, y la aritmética en Python

La primera lee el documento. La segunda —la comparación— recibe **los dos JSON,
no los dos documentos**: cuesta una fracción y, sobre todo, es auditable, porque
sus entradas están guardadas y se pueden volver a leer.

Al modelo se le pide lo que sabe hacer: alinear lenguaje, para que «presiones en
la cadena de suministro» y «restricciones de suministro» cuenten como el mismo
tema en vez de como uno que desaparece y otro que aparece. **La resta la hace
Python**, sobre los puntos medios de los rangos, y solo cuando los dos trimestres
dan cifras. Sin números no hay variación que calcular, y estimarla sería inventar
la parte más citable del análisis.

### El LLM no se llama solo, y el coste se ve antes

`GET /api/earnings/{symbol}/coste` cuenta los tokens con `count_tokens` y da el
coste estimado **sin llamar al modelo**. Un 10-Q largo cuesta bastante más que
uno corto, y eso hay que saberlo antes, no en la factura.

Sin `ANTHROPIC_API_KEY`, `coste` y `analizar` responden **503 con el motivo**,
antes de descargar nada de EDGAR (antes era un 500: «Ver qué costaría» acababa
en «Error HTTP 500»). La lista de reportes y el historial de los ya analizados
no necesitan la IA y siguen funcionando; la pantalla avisa arriba de que la
extracción la hace la IA y no ofrece «Ver qué costaría».

Un documento que no cabe en el presupuesto **se declara y no se recorta**: un
análisis sobre media sección parece completo, no lo es, y no lo dice en ninguna
parte. La app propone el 8-K del mismo trimestre, que es mucho más corto.

### Localizar las secciones: tres intentos hasta dar con la señal buena

Un 10-Q son entre 300 KB y 1 MB de HTML y solo unas páginas se leen. Las
secciones se localizan por su rótulo oficial de la SEC, pero distinguir el
encabezado de verdad de la fila del índice costó tres intentos:

1. **Por el largo de la sección.** Falló en silencio y caro: la fila del índice
   de «Item 2» tenía por detrás toda la sección de riesgos antes del marcador de
   cierre, superaba el mínimo, y el MD&A salía con los factores de riesgo pegados
   dentro sin que nada lo dijera.
2. **Por si hay otro «Item» justo detrás.** Falló al revés: los MD&A reales
   empiezan citando «see Item 1A. Risk Factors» en el primer párrafo, y eso
   descartaba el encabezado bueno.
3. **Por la maquetación**, que es lo que de verdad los distingue: el encabezado
   ocupa su propia línea y no arrastra número de página; la fila del índice sí lo
   arrastra; la referencia cruzada va a mitad de frase.

Una sección que no se encuentra **se declara ausente**. Devolver «lo que había
alrededor de donde debería estar» sería inventar la estructura del documento.

### Todo enlaza a su fuente

Cada análisis se guarda por el **número de acceso** de la SEC —el identificador
que no se reutiliza jamás— y lleva la URL del documento. Un análisis de
resultados sin su documento es una opinión anónima sobre una empresa; con él,
cualquiera puede ir a comprobarlo. Un filing se analiza una vez: la SEC no
reescribe documentos, publica enmiendas con su propio número.

## Screener multifactor: `multifactor.py`

Seis exposiciones estándar, normalizadas dentro de cada sector, con los pesos en
manos de quien mira. Es una herramienta distinta del compuesto de la lista
diaria: aquella tiene cuatro familias con pesos fijos y está backtesteada; esta
tiene seis y sirve para explorar.

| Familia | Se construye con | Evidencia |
|---|---|---|
| **value** | E/P, B/P, FCF yield | Sólida y muy replicada. Se paga con rachas malas largas |
| **quality** | ROE, ROIC (con un impuesto supuesto del 21 %: `aviso_roic`, en pantalla), margen operativo, cobertura de intereses, apalancamiento invertido | Sólida, la más estable |
| **momentum** | 12-1 (saltándose el último mes) | Sólida. Se desploma en los giros de mercado |
| **growth** | CAGR de ingresos, EPS y FCF | **Débil como factor de retorno.** Pagar por crecimiento pasado tiende a restar; lo que funciona en la literatura es rentabilidad + inversión, no ventas pasadas |
| **low volatility** | Volatilidad anualizada, invertida | Real pero discutida: buena parte se explica por calidad, y aquí se solapa con el dimensionador |
| **size** | −log(capitalización) | **La más erosionada.** En un universo de grandes cotizadas «pequeña» significa 30.000 millones: no es el factor académico |

Cada advertencia de la tabla va escrita **debajo de su control deslizante**, no
enterrada en la documentación. Seis controles idénticos sugieren seis factores
igual de sólidos, y no lo son.

**Y no son seis apuestas independientes.** Value y growth tiran en direcciones
opuestas casi por definición; quality y low-vol suelen cargar sobre los mismos
nombres. El resultado incluye la correlación entre las familias **medida en ese
universo concreto**, no copiada de un paper: subir los seis pesos al máximo no
diversifica, concentra en lo que tengan en común.

**Normalización sectorial, y se nota.** Un P/E de 9 es caro en banca y barato en
software. Un corte absoluto llenaría la lista de bancos y utilities en cualquier
mercado y cualquier año; un test lo fija comprobando que ningún sector se lleva
el podio entero. Los sectores con menos de 5 empresas en el universo no se
puntúan y se dice cuáles: puntuar contra dos comparables es ruido con formato de
número.

**Coste: cero llamadas adicionales.** Momentum, precio y volatilidad salen de la
descarga masiva por sector; los fundamentales, de EDGAR, que es gratis. Un
screener de seis factores sobre 500 empresas suele ser imposible con tiers
gratuitos — aquí sale gratis porque reaprovecha lo que ya está cacheado.

### El percentil histórico: lo que el corte transversal no puede ver

La parte que casi ningún screener enseña, y la que cambia lecturas.

Un z-score dice quién va mejor **ahora mismo**: una empresa con ROE del 18 %
puntúa bien contra su sector. Lo que no dice es que ese mismo negocio venía del
30 % y lleva tres años cayendo. El z-score la sigue premiando mientras se
deteriora, porque compara hacia los lados y no hacia atrás. Y al revés: un margen
en su máximo de diez años puntúa como excelencia cuando puede ser un pico del
ciclo a punto de revertir.

Por eso cada empresa del ranking trae sus métricas situadas **frente a sus
propios ejercicios**: valor de hoy, mediana, rango y percentil, calculados desde
los estados que la empresa presentó a la SEC. Sale gratis, porque esos estados ya
están descargados para puntuar los factores.

Dos detalles que evitan leerlo al revés:

- **El valor actual no entra en la serie contra la que se compara.** Compararse
  consigo mismo arrastra el percentil hacia el centro.
- **Cada métrica lleva su orientación.** Estar en el percentil 90 de deuda es la
  peor lectura posible, no la mejor, y `percentil_favorable` es lo único que se
  puede colorear sin equivocarse.

### Un bug que este trabajo destapó en el motor de la lista diaria

Al construir el screener, la familia `growth` salía en −0,66 para todas las
empresas de una prueba en la que **todas tenían exactamente el mismo
crecimiento**. Debía salir 0,00.

`zscores()` protegía el caso «sin dispersión» con `std == 0`, que es una
comparación exacta para una condición aproximada. Con cuarenta valores idénticos,
la suma en coma flotante deja una media que difiere del valor en 7e-17: la
desviación sale de 7e-17 —distinta de cero— y la división convierte ruido de
redondeo puro en un z-score de **−0,99**. Un factor que no distinguía a nadie
movía el compuesto casi una desviación entera, y el número tenía exactamente la
misma pinta que uno informativo.

El test que existía usaba `5.0`, cuya suma en coma flotante es exacta, así que
pasaba por casualidad. La comparación ahora es relativa a la escala del dato, y
la función vive en `factors.py` — o sea que **el fallo estaba también en la lista
diaria**, no solo en el screener nuevo.

## Contra los baselines: ¿bate esto a lo simple?

La pregunta que ordena todo lo demás, y la única cuya respuesta puede hacer que
el resto sobre. Un sistema puede tener esperanza positiva y aun así ser peor que
comprar el índice y no mirarlo — y entonces puntuar, filtrar y rebalancear no
solo no aporta: cuesta comisiones y atención.

`analysis/baselines.py` compara la estrategia con tres alternativas tontas:

1. **Comprar el universo y no tocarlo.**
2. **Equiponderada con rebalanceo periódico** (paga la rotación).
3. **Momentum de 12 meses**, top N rebalanceado.

**Un solo motor, cuatro selectores.** Las cuatro carteras se simulan con el
mismo código y solo difieren en una función: *dado este mes, ¿qué tengo?*
Comparar implementaciones distintas es como se cuelan las ventajas ficticias —
una paga costes y otra no, una mira un dato que la otra no tiene. Aquí eso es
imposible por construcción.

**Curvas de capital, no listas de operaciones.** Volatilidad, Sharpe y drawdown
son propiedades de una serie de patrimonio; una media de trades sueltos no puede
producirlas. Y sin ellas, «esperanza +4 %» no dice si el camino fue soportable:
un +4 % con un −60 % por medio no se aguanta.

**Bootstrap por bloques de 6 meses.** Los retornos están autocorrelados y
agrupan la volatilidad; remuestrear meses sueltos rompe esa estructura y da
intervalos demasiado estrechos — declararía «significativo» lo que no lo es. Se
remuestrean **pares** (no cada serie por su lado) porque las dos carteras viven
el mismo mercado.

### El veredicto no suaviza

Está escrito para poder decir que no, y dice tres cosas distintas:

- **«NO SUPERA AL BASELINE»**, con los puntos de diferencia a favor de no hacer
  nada, cuando un baseline rinde más.
- **«Trátalo como un empate»** si gana por menos de 1 punto anual: ese margen se
  lo come cualquier diferencia de comisiones o de fechas.
- **«No se distingue del azar»** si gana pero ningún intervalo deja el cero
  fuera.

Y mira el **Sharpe**, no solo el retorno: si la estrategia rinde más con peor
Sharpe, lo dice — el retorno extra viene de asumir más volatilidad, y esa
palanca se consigue sin modelo, comprando el baseline con margen.

## Registro de experimentos: ¿cuántas veces has mirado?

Si pruebas cuarenta variantes y te quedas con la mejor, esa mejor tiene buen
Sharpe **por construcción**: con cuarenta intentos sobre ruido puro alguno sale
bien. El número que publicas no mide la estrategia, mide cuántas veces miraste —
y nadie lleva la cuenta, porque las variantes descartadas se olvidan enseguida.

`analysis/experiments.py` + tabla `experiments`. Cuatro piezas, y ninguna sirve
sin las otras tres.

**1· El registro.** Cada ejecución guarda hipótesis, parámetros, periodo,
universo y resultado. Se escribe **siempre, salga bien o mal**: registrar solo
los aciertos es justo lo que rompe el descuento, porque el recuento sale corto y
todo parece mejor de lo que es.

```bash
.venv/bin/python scripts/run_rule_backtest.py --hipotesis "El filtro de tendencia aporta"
```

**2· Sharpe deflactado** (Bailey y López de Prado, 2014). Descuenta el Sharpe
que cabría esperar del mejor de N intentos aunque ninguno tuviera ventaja, y
devuelve la probabilidad de que el verdadero sea positivo. En la verificación:

| Pruebas registradas | Umbral por haber mirado | DSR | Veredicto |
|---|---|---|---|
| 1 | +0,0000 | 0,976 | HALLAZGO |
| 10 | +0,3030 | 0,723 | NO llega a hallazgo |

**El mismo resultado** deja de ser un hallazgo por haber mirado diez veces. Y el
DSR solo es tan honesto como el recuento: las variantes que pruebes sin registrar
lo inflan, y la salida lo dice cada vez.

**3· Corrección por comparaciones múltiples.** Bonferroni y Benjamini-Hochberg
sobre los tres baselines, porque responden a preguntas distintas: Bonferroni
controla la probabilidad de *un solo* falso positivo (muy estricto), BH controla
la *proporción* de falsos entre los declarados — lo adecuado cuando buscas
candidatos que luego vas a verificar por separado.

**4· Holdout bloqueado.** El último 30 % del periodo queda reservado y ningún
experimento lo toca; el corte es **cronológico**, porque partir al azar dejaría
un holdout que comparte régimen de mercado con el desarrollo y no sería
información nueva.

No se puede impedir por código que alguien mire —siempre se puede editar el
código—, pero sí que mire **sin dejar huella**. Abrirlo exige una frase exacta
(no un booleano: un `True` se teclea sin pensar), y la apertura queda registrada
para siempre:

```
$ ... --abrir-holdout "si"
El holdout está reservado y no se toca durante el desarrollo. Para abrirlo hay
que pasar exactamente: "SI, QUEMAR EL HOLDOUT".

$ ... --abrir-holdout "SI, QUEMAR EL HOLDOUT"
Primera apertura: este resultado sí es fuera de muestra. A partir de ahora el
holdout está quemado.

$ ... --abrir-holdout "SI, QUEMAR EL HOLDOUT"   # segunda vez
El holdout ya se abrió 1 vez. Este resultado NO es fuera de muestra: ya has
ajustado mirándolo, aunque haya sido sin querer. Trátalo como desarrollo.
```

## Motor de señales cuantitativas

Puntúa un universo de empresas **unas contra otras** (z-score transversal, no
umbrales absolutos) combinando cuatro familias de factores: valor (30 %),
calidad (30 %), momentum (30 %) y sentimiento de noticias (10 %). Horizonte
6-12 meses.

**La regla que gobierna el módulo: una probabilidad solo se publica si sale de
un backtest con muestra suficiente** (≥ 30 observaciones en su rango). Sin
calibrar, la app enseña la puntuación relativa y dice explícitamente que no
hay probabilidad estimada. Inventar un "72 % de subida" a partir de un z-score
sería la falsa precisión que esta app existe para evitar.

**Backtest walk-forward con disciplina point-in-time.** El error que arruina
los backtests caseros es el sesgo de anticipación: puntuar enero de 2023 con
el balance del ejercicio 2023, publicado en 2024. Aquí cada fecha de
rebalanceo usa solo estados financieros cuya **fecha de filing** es anterior
(con retardo conservador de 90 días si no se conoce), y el resultado se mide
hacia delante contra la mediana del universo. El factor de sentimiento queda
**excluido del backtest** porque las APIs gratuitas no dan histórico de
noticias — fingir que sí lo dan sería peor que omitirlo.

Los intervalos de confianza usan el **método de Wilson**, no la aproximación
normal: con muestras pequeñas o tasas extremas la normal produce intervalos
fuera de [0, 1] y subestima la incertidumbre, justo el régimen en el que
opera este modelo.

**Descubrimiento automático.** La pestaña *Descubrir* escanea universos
curados completos (mega caps, tecnología, salud, financiero, consumo, energía,
dividendos, o tu propia watchlist) y devuelve las mejor puntuadas sin que
escribas ningún ticker. El coste se controla así: el momentum de todo el
universo se descarga en **una sola operación** vía yfinance (gratis — pedirlo
a Twelve Data serían 30 créditos y 4 minutos por su límite de 8/min), los
fundamentales quedan cacheados 24 h, y el perfil (nombre y sector) solo se
pide para las finalistas, no para las 30. Si la cuota se agota a mitad, se
devuelve lo puntuado y se reporta lo que quedó fuera.

Los universos **sectoriales** dan comparaciones más limpias: contrastar el P/E
de un banco con el de una tecnológica distorsiona el factor valor.

**Este módulo puntúa; no decide.** Sus etiquetas siguen siendo *muy favorable /
favorable / neutral / desfavorable / muy desfavorable*: describen cómo queda la
empresa frente a sus comparables, y nada más. Convertir eso en «comprar» o
«vender» es trabajo del [motor de decisión](#motor-de-decisión-qué-comprar-a-qué-precio-y-cuándo-vender),
que añade el filtro de tendencia, los niveles y el tamaño. La separación
importa: así se puede cambiar un umbral de decisión sin tocar el modelo de
factores, y saber cuál de los dos falló cuando algo sale mal.

### Papel del LLM

Claude tiene exactamente dos funciones aquí, y **emitir la señal no es
ninguna de ellas** — un modelo de lenguaje predice tokens, no retornos:

1. **Clasificar noticias** en eventos estructurados (guidance al alza, riesgo
   regulatorio, dilución…) con un nivel de confianza. Los pesos numéricos los
   fija una tabla en el código, no el modelo, para que el factor sea auditable.
2. **Explicar** una señal ya calculada: qué factor tira hacia arriba, cuál
   hacia abajo, cuál es la debilidad del análisis y qué la invalidaría.

Todo lo generado por IA aparece con etiqueta morada, modelo usado y
disclaimer, y se registra en `llm_outputs`. Su Markdown (`content_md`) se pinta
con un subconjunto seguro —párrafos, negrita, cursiva, código, encabezados de
`#` a `###` y listas—, como elementos de React (`components/ia/MarkdownIA.tsx`):
el HTML que escriba el modelo se lee como texto, nunca se interpreta.

#### Activarlo

Pon `ANTHROPIC_API_KEY` en `.env` (se saca en
https://console.anthropic.com/settings/keys) y reinicia con `./start.sh`. La
barra superior muestra **IA activa** con el modelo en uso, o **IA off**
tachado si la key falta.

El modelo se elige con `CLAUDE_MODEL` en `.env`: por defecto
`claude-sonnet-5-5` (basta para la extracción con forma fija y cuesta la mitad),
o `claude-opus-5-5` si prefieres el más capaz. Un id que el API no reconoce se
dice tal cual («Modelo de Claude no válido: <id>. Revisa CLAUDE_MODEL en
.env.»). El nombre anterior, `ANTHROPIC_MODEL`, se sigue leyendo. La
estimación de coste antes de analizar un filing usa la tarifa del modelo
configurado; para un modelo sin tarifa conocida dice que no se puede estimar.
La tabla (`app/llm/coste.py`, de la tarifa oficial del API) tiene Sonnet 5.5,
Opus 5.5 y Opus 5, y también Sonnet 5 y Opus 4.8, los modelos de respaldo del
servidor: sin ellas, una respuesta servida por el respaldo con el modelo por
defecto no tenía coste en dólares (revisión 15).

**Sin key la app funciona entera**: precios, fundamentales, valoración, salud,
señales, backtest e informe cuantitativo no tocan el LLM — solo los botones
que piden algo a la IA desaparecen o salen desactivados con el motivo a la
vista (`BotonIA` consulta el estado de la IA), y Resultados avisa arriba de que
su extracción la hace la IA. Es la única API de pago del
proyecto (las demás tienen tier gratuito), así que solo corre cuando pulsas
uno de esos botones, con `max_tokens` acotado, y el resultado se guarda por
hash del prompt: repetir la misma consulta no vuelve a cobrar.

#### «Pregúntale a la IA» (`POST /api/ia/preguntar`)

Una pregunta libre (o una sugerencia: «Resúmeme el día», «Explícame la mejor
idea de hoy», «¿Qué ETF sirve para empezar?») que Claude contesta con **lo que
la app ya calculó y nada más** (`app/pregunta_ia.py`; el bloque es
`components/ia/PreguntaIA.tsx`, para Inicio). El contexto sale solo de la caché
y de la base, **sin descargar nada**: preguntar no dispara la lista del día ni
una cotización por posición.

| Bloque | De dónde sale | Fecha |
|---|---|---|
| Lista del día del mercado | la caché de `/api/signals/today`: vigente (6 h) o la última copia caducada (`get_vencido`, hasta 7 días), marcada VIEJA con su antigüedad | la de su cálculo |
| Tu cartera y sus stops | las posiciones abiertas y `stops_de_la_cartera` con los precios guardados: sin precio guardado, o con solo el cierre de una lista vieja, el stop queda «sin comprobar», nunca «por encima» | la de cada precio |
| El mercado | las cotizaciones guardadas de los índices del panel de Mercado | la de cada cotización |
| La ficha (`simbolo`) | su fila de la lista y su último análisis congelado, sin el «objetivo» de los niveles; si la fila sale de la lista caducada, el bloque hereda su estado y va VIEJO | la del análisis (la de la lista, si va VIEJO) |
| Cómo compara la app los ETFs | los umbrales de `analysis/etf_picks.py` | — (son reglas) |

Lo que no está guardado no se calcula: va en `datos_ausentes` y el prompt le
dice a la IA que falta. Las instrucciones: español claro para quien empieza,
solo cifras del contexto y con su fecha, decir cuándo falta un dato, sin precios
objetivo ni predicciones, y recordar que la decisión es tuya. La pregunta (500
caracteres como mucho) va delimitada como dato y no puede cerrar su delimitador:
se le quitan los caracteres de control, luego los delimitadores hasta que no
quede ninguno (una etiqueta escrita dentro de otra ya no deja montada la de
fuera) y los `<` y `>` sueltos se cambian por «‹ ›», así que ninguna combinación
forma una etiqueta.

- **Cuerpo:** `{ pregunta, mercado?, simbolo? }` (`mercado` por defecto
  `us_sp500`; uno desconocido, un símbolo inválido o una pregunta vacía o de más
  de 500 caracteres son un 422 en español, sin llamar al modelo).
- **Respuesta:** `generado_por: "ia"`, `content_md` (Markdown), `model`,
  `cached`, `creado_en`, `coste` (tokens de entrada y salida que dio el API y su
  precio a la tarifa del modelo; si contestó el modelo de respaldo del servidor,
  la suma de cada intento de `usage.iterations` a la tarifa de su modelo, y lo
  dice; desde caché, sin coste nuevo), `datos_usados`
  (cada bloque con `titulo`, `fuente`, `fecha`, `estado` `valido`/`viejo`,
  `antiguedad_segundos` y `nota`), `datos_ausentes` y `aviso`.
- **Antes de enviar:** `POST /api/ia/preguntar/coste`, mismo cuerpo con la
  pregunta opcional, cuenta los tokens con `count_tokens` (sin generar nada) y da
  el coste estimado (`coste_estimado`, la misma tarifa que Resultados, ahora en
  `app/llm/coste.py`) y los datos que se pasarían. El bloque lo pide al
  montarse, porque las sugerencias envían al tocarlas.
- **Sin `ANTHROPIC_API_KEY`:** las dos rutas responden **503** con cómo
  añadirla; el bloque lo explica (`.env`, `./start.sh`) en vez de desaparecer.
  Un fallo del modelo es un 502 con su motivo. Si el modelo (y su respaldo)
  declinan, el `detail` dice además lo gastado en los intentos declinados
  (`llm.base.ModeloDeclino`, `coste.coste_declinado`: tokens de cada intento a la
  tarifa de su modelo, «como mucho» si alguno declinó antes de escribir; sin
  recuento, que pudo cobrarse) y que repetir vuelve a gastar (revisión 15).
- **Caché:** la respuesta se guarda en `llm_outputs` (`kind = pregunta_ia`) por
  la huella de lo que la define (`pregunta_ia._huella`): el modelo, las
  instrucciones, la pregunta, el día de la consulta y, de cada bloque, su fuente,
  la fecha del dato, su estado, su nota y su texto (de la cartera, sus filas con
  cada precio y su fecha en vez del texto, que dice la edad de un precio viejo
  contra el reloj); no la hora de la consulta ni los «hace X» del prompt, que la
  hacían acertar solo dentro del mismo minuto. La
  misma pregunta con los mismos datos, el mismo día, no vuelve a cobrar; la
  respuesta guardada dice cuándo se generó.

## Alertas que avisan con la app cerrada

Las alertas de precio existían desde la fase 5, pero se evaluaban **dentro del
handler de `GET /api/portfolio/alerts`**: la comparación ocurría al pintar la
pestaña. Es decir, una alerta solo saltaba cuando ya estabas mirando — y si
estás mirando, no necesitas la alerta. El caso que importa es el contrario: el
precio cruza el umbral un martes por la mañana y te enteras el jueves.

### Un comando del sistema, no un demonio fingido

La evaluación se sacó a `app/analysis/alertas.py`, sin HTTP, para que la llamen
igual el endpoint y **`scripts/revisar_alertas.py`**, que es el comando que
programa `./start.sh vigilancia instalar`.

No hay hilo planificador dentro del servidor a propósito. Esta es una app local
que arrancas cuando la usas: un planificador dentro de un proceso que puede
estar apagado no vigila nada **y además mentiría**, porque la pestaña diría
«vigilando» con el servidor parado. El calendario es trabajo del sistema
operativo, que para eso está siempre encendido.

```bash
./start.sh vigilancia instalar   # y ya está: cada 15 minutos, a todas horas
```

En macOS escribe un LaunchAgent (`~/Library/LaunchAgents/local.stock-insights.vigilancia.plist`,
cada 900 s, con el python del `.venv` y el log en `~/Library/Logs/stock-insights-vigilancia.log`)
y lo carga con `launchctl`: `launchd` es más fiable que `cron` para tareas de usuario, y
ejecuta la pasada pendiente al despertar el Mac. En Linux no instala nada: imprime la línea
de cron exacta. `estado` dice si está programada, cuándo fue la última pasada y si el
correo está configurado; `probar` manda un correo y una notificación de prueba y dice si
salieron; `quitar` la descarga y borra el LaunchAgent. Si el repo está en Documentos,
Escritorio o Descargas, macOS puede no dejar a `launchd` leerlo («Operation not
permitted» en el log): muévelo a otra carpeta o da «Acceso total al disco» a ese python.

Con `--solo-cache` no gasta ni una llamada a la API (usa lo ya guardado, que puede estar
viejo y lo dice); sin esa opción, cada pasada en sesión gasta **una cotización por símbolo
con alerta activa y otra por posición abierta** (la caché de 60 s las comparte) — ocho
símbolos cada quince minutos son ~220 llamadas al día, que caben de sobra en el tier
gratuito de Finnhub.

### Un horario en ET, a prueba del cambio de hora

El comando se programa a todas horas y **decide solo** qué toca (`app/avisos.py`,
`horario`), con la hora de Nueva York (`zoneinfo`, `ZONA_MERCADO`):

| Cuándo (ET) | Qué hace |
|---|---|
| Lunes a viernes, 9:30–16:20 | Revisión completa: alertas y stops, y avisa de lo nuevo. Los 20 minutos tras el cierre captan el precio de las 16:00. |
| Laborable, desde las 16:10 | Además, el resumen del día, una vez (ver abajo). |
| Resto (noches, fines de semana) | Nada: no descarga nada. Solo deja la marca. Si el resumen del día sigue pendiente (el Mac despertó a las 19:00), repasa los stops para él: es lo único que descarga. |

`--siempre` fuerza la revisión completa a cualquier hora. El cron de antes
(`*/15 13-21 * * 1-5`) iba en la hora de la máquina y había que ajustarlo a mano: en un
Mac con la hora de Madrid, por ejemplo, 13-21 son las 7:00-15:45 de Nueva York, y se
perdía el cierre; y los dos países no cambian la hora el mismo día. Con la hora de Nueva York, el lunes
después del cambio las 20:12 UTC son las 15:12 y no tienen resumen, y el viernes anterior
eran las 16:12 y sí: hay test para los dos lados del cambio. No conoce los festivos: uno
se revisa como un día más (con los precios del último cierre, y su fecha) y también tiene
resumen.

### Por correo: los stops, las alertas y un resumen al día

Victor decidió el canal (correo, que llega al teléfono; la notificación del escritorio
se mantiene) y qué avisar (stops y alertas de precio; no las ventas del motor ni las
tesis). `app/correo.py` manda con `smtplib` y STARTTLS en el 587 (SSL si el puerto es el
465), con la configuración de `.env`: `CORREO_PARA`, `CORREO_SMTP_SERVIDOR`,
`CORREO_SMTP_PUERTO` (587 por defecto), `CORREO_SMTP_USUARIO`, `CORREO_SMTP_CONTRASENA`
(una contraseña de aplicación) y `CORREO_DE` (opcional). Igual que la notificación,
**nunca lanza**: devuelve `{enviado, motivo}`, y sin configurar dice «correo sin
configurar: falta …» con las variables que faltan. La contraseña no aparece en la salida,
el registro, el motivo de un fallo ni la marca (y un correo no lleva nunca la clave de un
proveedor: se tacha), con test. `notify.avisar` es la única puerta a los dos canales.

- **Stops.** El estado de cada posición abierta es el del repaso de Inicio y Mi cartera
  (`contexto_cartera.repaso_con_la_lista_guardada`, que vivía en el router de la cartera
  y se movió sin cambiar nada): **no hay otra regla de stop**, y un test comprueba que la
  pasada y la pestaña dicen lo mismo que `/api/portfolio` para el mismo libro. Avisa
  cuando una posición **entra** en `perforado`, una vez, con el símbolo, el precio con su
  fuente y su hora en ET, el stop y «tu regla dice vender»; se rearma si vuelve por encima
  o si cambias el stop. `sin_comprobar` avisa tras 3 revisiones seguidas, y no otra vez
  hasta pasadas 24 h — el mismo criterio que las alertas atascadas —; con el repaso
  caído, cada posición cuenta como sin comprobar. Lo ya avisado vive en la base
  (`avisos_enviados`, migración 0010) y se guarda **antes** de avisar.
- **Alertas de precio.** Las que saltan, también por correo, con su cotización (fuente y
  hora); las atascadas, igual que antes.
- **Resumen del día.** La primera pasada desde las 16:10 ET de un día laborable manda UN
  correo: cada posición (estado del stop, precio y su fecha, distancia al stop y valor),
  las alertas que saltaron ese día y una sección «Lo que falló o no se pudo comprobar»
  que nunca se omite (pasadas que fallaron, avisos que no salieron, lo que no se pudo
  mirar, o un día sin ninguna revisión completa). Sin posiciones ni alertas, uno corto
  que lo dice. Si el correo no sale (el Mac despierta sin red), se reintenta en las
  pasadas siguientes hasta 3 veces ese día. Sin correo configurado no hay resumen.

Un aviso por cada cosa nueva: los de una misma pasada van juntos en un correo por tipo
(los stops que se perforan a la vez, en uno). Los textos viven en `app/avisos.py` y pasan
por los mismos tests de fugas y de glosario que el resto de la app.

### Una alerta salta una vez, y se marca antes de avisar

`triggered_at` se escribe la primera vez que se cumple y no se vuelve a tocar.
Si se notificara en cada pasada, una alerta cumplida un lunes mandaría un aviso
cada quince minutos toda la semana, y a los dos días estarían todas silenciadas
— que es la única forma segura de no enterarse de la siguiente.

El sello se pone **antes** de intentar la notificación, no después. Si el aviso
falla, la alerta queda igualmente registrada como saltada y se ve en la app:
peor que un aviso perdido es un aviso repetido cada quince minutos hasta que lo
silencias todo. Hay un test para ese invariante, porque no se ve desde fuera.

Y el comando **siempre escribe por salida estándar**, además de notificar: con
cron eso acaba en el log o en el correo del sistema, donde el aviso sigue
existiendo aunque el escritorio no se entere. Devuelve 0 aunque salten alertas
— que una salte no es un fallo del comando, y un código distinto de 0 haría que
cron llenara el correo de falsos problemas.

### «No se pudo comprobar» no es «no salta»

Es la distinción que sostiene todo lo demás. Una alerta tiene ahora cuatro
estados, y mezclar los tres últimos es la forma de creerse cubierto sin estarlo:

| Estado | Qué significa | Cómo se pinta |
|---|---|---|
| `ok` | Se comparó con un precio real | «Cumplida», o nada |
| `sin_precio` | No se pudo consultar la cotización | «Sin comprobar», en rojo |
| `condicion_invalida` | La condición guardada no se entiende | «Condición inválida» |
| `desactivada` | La apagaste tú | «Desactivada», en gris |

La cuarta fila salió de un test. La primera versión contaba las desactivadas
como «no evaluables», así que cada alerta que apagabas aparecía en el log del
cron como **«NO se ha podido comprobar»** — y a la tercera dejas de leer el log,
que es justo donde aparecerán las que sí están rotas.

Un detalle del mismo tipo: el handler viejo trataba **cualquier operador que no
fuera `lt` como `>`**, en el backend y en el frontend. Una condición guardada
con un operador raro se evaluaba al revés, en silencio y con aplomo. Ahora los
operadores desconocidos se rechazan en vez de adivinarse.

### La pestaña dice si alguien está mirando

Antes había una frase fija: «no hay notificaciones push: es una app local». Con
el comando programado dejó de ser verdad, pero tampoco se puede poner la
contraria, porque depende de si llegaste a programarlo. Así que cada pasada deja
una marca junto a la base de datos y la pestaña dice lo que encuentre:

- **Verde** — «última revisión en segundo plano hace 8 minutos», con el recuento de
  alertas y de stops repasados, y si el correo salió. Fuera de sesión dice cuándo fue la
  última revisión completa.
- **Ámbar** — corrió, pero hace horas: está configurado y no está funcionando (máquina
  apagada, o launchd/cron roto; no es lo mismo que lo siguiente). También ámbar si los
  avisos no salen por correo: sin configurar, o el último no se pudo enviar, con su motivo.
- **Gris** — nunca ha corrido, con lo que hay que ejecutar: `./start.sh vigilancia instalar`.

La marca se escribe **también cuando no salta nada**, y fuera de sesión: una pasada
tranquila es justamente la prueba de que la vigilancia funciona. Del correo guarda si
estaba configurado (qué variables faltan, nunca un valor) y el último intento
(`GET /api/portfolio/alerts` → `vigilancia.correo`: `configurado`, `falta`, `ok`, `nota`,
`ultimo`; `vigilancia.stops`: `posiciones`, `perforadas`, `sin_comprobar`, `error`;
`completa` y `ultima_completa`).

### Un bug de zona horaria que destapó el primer test

El test comparaba `triggered_at` entre dos llamadas seguidas y fallaba:

```
'2026-09-27T20:04:50.697728+00:00'   ← la pasada que la marcó
'2026-09-27T20:04:50.697728'         ← todas las siguientes
```

El mismo instante, servido de dos formas. **SQLite no guarda la zona**: un
`datetime` escrito consciente de estar en UTC vuelve a leerse ingenuo. Y un
navegador interpreta lo segundo como hora **local**, así que «cumplida a las
14:30» cambiaba de hora al recargar la página. Ahora la zona se vuelve a poner
al serializar. (`astimezone` a secas no vale: sobre un ingenuo supone hora
local, que es precisamente la suposición equivocada.)

### Lo que no se ha podido probar aquí

**El globo de notificación del escritorio no se ha visto aparecer.** Este
contenedor no tiene sesión gráfica, así que `notify-send` no existe y no hay a
quién avisar. Lo que sí está probado es el camino de al lado, que es el que se
puede verificar: el módulo `app/notify.py` **nunca lanza**, devuelve el motivo
exacto del fallo, y la pasada real imprimió

```
[2026-09-27 20:06 UTC] 3 alerta(s) revisadas. 2 han saltado ahora: …
  (no se pudo notificar al escritorio: no hay notify-send (instala libnotify-bin))
```

— la alerta llegó igual, por el sitio que nunca falla. En macOS usa `osascript`
y en Windows PowerShell; esos dos caminos están cubiertos por tests con el
subproceso simulado, no por haberlos visto funcionar.

**Tampoco se ha mandado ningún correo de verdad ni se ha cargado el LaunchAgent en
un Mac.** El SMTP es un doble (`smtplib.SMTP`/`SMTP_SSL` sustituidos) y `start.sh
vigilancia` se prueba con un `launchctl` y un `uname` falsos en un HOME temporal. En
tu Mac: `./start.sh vigilancia instalar`, `./start.sh vigilancia probar` (tiene que
llegar el correo y salir el globo) y, con la app cerrada, una alerta que tenga que
saltar en horario de mercado; `./start.sh vigilancia estado` dice qué vio la última
pasada.

## Release Candidate 1: que falle de forma segura

Antes de intentar demostrar que el sistema gana dinero, hay que demostrar que
falla de forma segura: que un dato ausente, corrupto o viejo produce «no sé»
en vez de una recomendación. La auditoría (`docs/RELEASE_CANDIDATE_AUDIT.md`)
encontró que no era así, y casi siempre con la misma forma:

> falta un dato → se sustituye por un valor neutro → el valor neutro resulta
> ser el favorable → el sistema recomienda **más** exposición por tener
> **menos** información.

Un precio `NaN` producía «comprar» con un tamaño real. Una deuda desconocida se
valoraba como deuda cero (+95 %). Una volatilidad ausente abarataba el riesgo
de la cartera un 42 %. El stop de una posición se alejaba solo con la
volatilidad de la propia caída. La conversión de divisas no se ejecutaba si
respondía Finnhub. Veintitrés fallos de esta familia, corregidos cada uno con un
test que fallaba antes.

Lo que cambia para quien usa la app:

- **Los datos tienen estado.** `valido`, `viejo`, `desconocido` o `error`
  (`app/datos.py`). Lo que llega corrupto de un proveedor se rechaza en la
  frontera y se pasa a la siguiente fuente; si todas fallan, se sirve la última
  copia marcada como vieja, con su antigüedad.
- **Los límites de riesgo dicen si se aplicaron.** Si no se pudo medir la
  correlación, la pantalla lo dice en rojo en vez de enseñar «sin clusters». Con una
  sola posición no hay parejas que medir: el tope por correlación «no aplica», que
  no es ni cumplido ni sin comprobar (decisión de Victor del 30 nov).
- **El stop se fija al comprar** y ya no se recalcula. (Salvo el provisional de
  una compra sin histórico con que medirlo, que se recalcula cuando lo hay:
  decisión de Victor del 30 nov.)
- **Cada decisión del motor se congela** con todo lo que vio, y no se puede
  modificar: es lo que permite medir el sistema fuera del backtest.
- **El holdout está bloqueado de verdad**: fijo, y no se mira desde la interfaz.

Lo que sigue pendiente —sobre todo, ejecutar todo esto contra las APIs reales
y contrastarlo con tu broker— está en `docs/RC1_CHECKLIST.md`.

## Evolución: qué cambió, por qué, qué cuesta y si se cumplió

Cuatro preguntas que la app no sabía contestar, y las piezas que las contestan
reutilizando lo que ya había (el registro inmutable de decisiones, el motor de
reglas, EDGAR, la tesis, el dimensionador):

1. **¿Qué cambió desde la última vez?** — pestaña «Qué cambió» de cada empresa.
   El análisis completo se congela cuando cambia algo material y se compara con
   el anterior: solo lo que supera su umbral de materialidad, la aparición o
   pérdida de un dato siempre, la tesis en cuatro listas y, si cambió la acción,
   **qué reglas** cambiaron de resultado, con su valor y umbral.
2. **¿Por qué el sistema decidió esto?** — cada decisión trae la traza del motor
   («¿Por qué?») y lo que tendría que pasar para que fuera otra («¿Qué la
   cambiaría?»), también en la vista Hoy. «Decisiones y replay» reconstruye
   cualquier decisión congelada con lo que se sabía ENTONCES: nada publicado
   después entra (`docs/DECISION_REPLAY.md`).
3. **¿Qué riesgo y qué coste de oportunidad supone añadirla?** — cuánto riesgo
   aporta cada posición (no solo cuánto pesa), clústeres, y un motor que compara la
   idea con lo que ya tienes y puede concluir NO TRADE (`docs/PORTFOLIO_RISK.md`).
4. **¿Se cumplió lo que se esperaba?** — expectativas capturadas antes de los
   resultados, cada fuente por separado, comparadas después con los reales de
   EDGAR, con impacto en la tesis y calibración (`docs/EXPECTATION_TRACKING.md`).

Además: **calidad de beneficios** con nueve reglas transparentes y el linaje de
cada cifra hasta su filing, y **confianza por calidad de evidencia** (no
convicción) que el dimensionador usa como entrada declarada. Nada de esto usa un
LLM, salvo el resumen opcional del diff y el guidance extraído de filings, que
van marcados.

Migraciones nuevas: **0007** (eventos, expectativas inmutables, resultados reales),
**0008** (efectivo anotado) y **0009** (vacía la moneda «GBP» que el código anterior
guardaba por los peniques «GBp» de Londres; se vuelve a aprender del proveedor). Se
aplican solas al arrancar, como las anteriores. Después, **0010** (lo que ya avisó la
vigilancia por correo), **0011** (stop provisional) y, con la decisión 20 de Victor (30 nov),
dos que guardan qué sabía la app y cuándo: **0012** (`positions.registrado_en`, cuándo se
anotó cada lote) y **0013** (`thesis_triggers.borrado_en`, el rastro de un punto de tesis
quitado). Las dos son una columna nueva vacía y no tocan ninguna fila; solo se deshacen si
no hay nada que perder (ningún lote con fecha de registro, ningún punto quitado).

**Qué lotes había, y cuándo los sabía la app** (decisión de Victor, 30 nov). `opened_at` es la
fecha de compra que escribes, y puede ser de hace un mes; `registrado_en` la pone la app al
anotar el lote. Una reconstrucción del pasado (un análisis con `ahora` anterior, el contexto de
cartera de esa fecha) solo cuenta los lotes comprados **y anotados** entonces
(`contexto_cartera.lote_abierto_en`, la misma regla para decidir y para la cartera): un lote
anotado hoy con fecha atrasada no estaba en la reconstrucción de ayer. Los lotes anotados antes
de la 0012 no tienen fecha de registro (NULL, no se inventa): entran como hasta ahora, por su
fecha de compra, y la reconstrucción lo dice en la posición (`lotes_sin_registro`, con su
`aviso_registro`). En vivo nada cambia. La curva de evolución de la cartera sigue usando la
fecha de compra: mide lo que valían tus posiciones, no lo que sabía la app.

## Estado

Las cinco fases están completas. Ver `TODO.md` para limitaciones conocidas y
mejoras pendientes.
