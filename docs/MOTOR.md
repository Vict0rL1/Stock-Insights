# El motor: qué comprar, a qué precio y cuánto

La lista del día, las reglas de decisión, los niveles, el tamaño y las pruebas que dicen si
funciona. El código está en `backend/app/analysis/`.

## La lista del día

Es **Explorar › Ideas de la app**, y sus tres primeras salen en Inicio. (El código y los comentarios
la llaman «Hoy», su nombre hasta el rediseño del 24 nov.) Abre en **Mejores ideas**: como mucho cinco empresas, cada una con su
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
filtra por sector o se busca por ticker o nombre, y cada fila se despliega para
ver los niveles concretos y de dónde sale la puntuación.

### Mercados

| Mercado | Empresas | Por qué así |
|---|---|---|
| **EE. UU. — S&P 500** | 502 | Los componentes del índice, por sector GICS. Todas reportan a la SEC, así que EDGAR cubre sus fundamentales gratis. |
| **NASDAQ — grandes cotizadas** | 276 | Las mayores del NASDAQ por bolsa y tamaño, sin preferentes, warrants, fondos ni símbolos que ya no existen. **No se presenta como el índice Nasdaq-100**: no hay fuente pública de su composición que se pueda automatizar, y afirmar que lo es sería atribuirle una precisión que el dato no tiene. |
| **Cripto — grandes por capitalización** | 20 | **Sin estados financieros no hay valor ni calidad: la puntuación es momentum y nada más.** La app lo avisa en pantalla antes de enseñar ninguna idea, y el motor de convicción penaliza sola una idea sostenida por un factor único. Lista curada por capitalización y liquidez — no viene de un índice publicado, a diferencia de los mercados de acciones. |
| **Canadá — cotizadas en EE. UU.** | 44 | Grandes canadienses con cotización en NYSE/NASDAQ. **Se usan sus tickers estadounidenses a propósito**: esas empresas presentan formulario 40-F ante la SEC, así que tienen los mismos datos que una estadounidense. Con los tickers de Toronto habría que bajar a yfinance, que el proyecto solo admite como respaldo. Emera (EMA) sale sin puntuar: es la única eléctrica y no hay con quién compararla. |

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
**Todas** lleva el universo entero —favorables, neutrales y a evitar—. Casi la
mitad del S&P 500 cae en la franja neutral, y si no se pudiera consultar, buscar
una empresa concreta y no encontrarla parecería que el modelo no la cubre cuando
en realidad la ha puntuado y ha salido del montón. Se busca desde cualquier vista
(`docs/PLAN_NAVEGACION.md`), por nombre y por símbolo, con punto o con guion
(«BRK.B», «BRK-B»), también entre las que no se pudieron puntuar. **«No está en
EE. UU. — S&P 500» solo se dice si es verdad**: cuando la lista da cuenta de todas
las del mercado, puntuadas o en `unavailable` (`symbol`, `name` y `reason`). Si no,
dice si está en otra vista, si está sin puntuar y por qué, o que la lista va a
medias.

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
descarta entero en vez de contaminar la lista con z-scores sin sentido, y sus
empresas van a `unavailable` con el motivo que toque: no hay con quién
compararlas, o falló una fuente y se reintenta en la pasada siguiente.

**Las cuentas van en la escala del precio.** El precio de la descarga masiva
viene ya dividido por los desdoblamientos, y EDGAR da el BPA y las acciones como
se presentaron: Booking (25×1 en abril de 2026, tras su último 10-K) salía con un
PER de 0,9 en vez de 23 y pasaba del puesto 34 al 4 de su sector. Se ajustan con
los `splits` de esa misma descarga (un año, sin gastar ninguna llamada:
`desdoblamientos.ajustar_cuentas`); si no se sabe si hubo alguno, no hay PER, P/B
ni rentabilidad por FCF. Cómo se hace en la ficha y en el DCF está en
`docs/VALORACION.md`.

**Con patrimonio negativo no hay ROE ni deuda/capital que puntúen.** Los dos cambian de
signo, como el P/B, que ya iba sin valor: McDonald's (40 mil M de deuda, −1,8 mil M de
patrimonio) puntuaba como la de menos deuda de su sector y, a la vez, como la de peor
ROE; y con pérdidas los dos signos la favorecían (Boeing, con las cuentas de 2024,
entre los cinco industriales de más calidad de 81). Ahora van sin valor en la lista, el
Multifactor y los dos backtests (`backtest.metrics_from_period`; decisión de Victor,
24 dic), y una deuda/capital negativa que mande otra fuente, igual. **No resta ni
suma**: la calidad se queda con el margen operativo y la cobertura de intereses, que sí
mide cuánto le pesa la deuda. Por eso unas bajan y otras suben: medido con las cuentas
anuales de las 502 del S&P 500 (de Yahoo, no de EDGAR), cambian 17 acciones, y de las 31
con patrimonio negativo HP deja de ser «comprar», Iron Mountain y Wynn pasan a «evitar» y
Verisign sube a «comprar». Con otras cuentas el total va de 15 a 19. Que una empresa tiene
más deudas que activos lo dicen la ficha y el informe.

### Precio y minigráfico gratis

Cada fila muestra el último precio, la variación del día y un minigráfico del
último año; al desplegarla, el rango de 52 semanas y en qué percentil de ese
rango cotiza. **No cuesta ninguna llamada adicional**: la descarga masiva que
el momentum ya hacía por sector trae un año de cierres diarios y solo usaba dos
puntos. Pedir una cotización por empresa serían ~500 llamadas contra un tier de
60/min — inviable; derivarlas de lo ya descargado es gratis.

El precio hereda la frescura de esa descarga (caché de 6 h, fuente yfinance), y
la fila desplegada lo dice con su fuente y su día. «Cierre del 23 dic 2026» solo
si ese día había acabado al descargarlo (`sesion_cerrada`: las 16:20 de Nueva
York o, en cripto, las 00:00 UTC); si no, «precio del 24 dic 2026, hace 3 h». De
Bitcoin se escribía «cierre del 24 dic» con catorce horas de día por delante.

**Lo que ya no cotiza no tiene precio de hoy.** Yahoo sigue contestando de una
empresa comprada o excluida con su último cruce: Warner Bros. (WBD) salía a 30,95,
su cierre del 5 de octubre, como precio del 24 de diciembre. Con más de diez días
sin un cierre (`punto_en_el_tiempo.DIAS_SIN_COTIZAR`, más que el puente más largo
de una bolsa) no se puntúa, porque movería la nota de las que sí cotizan, y queda
en `unavailable` como «sin cotizar desde el 5 oct 2026».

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
presupuesto, 80 descargas). **Con EDGAR caída la lista avanza igual**
(`app/cuentas_edgar.py`): tras tres fallos seguidos deja de preguntar por cada
empresa y usa la copia guardada de sus cuentas, de como mucho una semana, sin
gastar presupuesto; de vez en cuando vuelve a probar, cada vez más espaciado. La
que no tiene copia se pide a Finnhub. Sin eso cada pasada gastaba el presupuesto
en las mismas empresas y la lista no pasaba de las 120 primeras. Y una empresa que
**ninguna fuente tiene** (EDGAR y Finnhub contestaron que no) se recuerda 24 h
(`signals.SIN_FUNDAMENTALES`, como `RECORDAR_FALLO` con las cotizaciones): antes
gastaba una unidad en cada pasada.

Un fallo de las fuentes (caídas, sin cuota) no se recuerda: se reintenta en la
pasada siguiente, y mientras quede alguna empresa así la lista **no está
completa** (`fallidas` en la respuesta y en cada sector; `complete = pending == 0
y fallidas == 0`). Cuenta lo mismo que falte por las cuentas que por el precio:
la descarga masiva se lee en `app/descarga_masiva.py`, que separa lo que Yahoo no
pudo dar de lo que no tiene, y en la pasada siguiente pide solo lo que faltó.
Antes contaba como «sin fundamentales en ninguna fuente» y una lista con un
sector caído salía completa (revisión 15; con Yahoo limitando justo al pedir
Tecnología, sin esas 74 empresas, 24 dic). Una cadena sin ninguna fuente
configurada no es un fallo: no hay a quién volver a preguntar. La UI muestra la
barra de cobertura, cuántas quedan sin analizar por un fallo, y un botón para
continuar. Los nombres de las empresas salen del propio archivo del universo: pedirlos al API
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
progreso (revisión 15). Inicio y Mi cartera siguen la misma regla
(`docs/PLAN_NAVEGACION.md`).

### De dónde salen las listas

`backend/app/data/universe_*.csv` los genera `scripts/refresh_universes.py`
desde fuentes públicas citables, no escritas a mano: son más de 800 empresas con
su sector, y un sector equivocado no es cosmético, distorsiona el z-score de todos
sus comparables. La excepción es la de cripto, elegida a mano.

```bash
cd backend && python scripts/refresh_universes.py
```

- **S&P 500:** [datasets/s-and-p-500-companies](https://github.com/datasets/s-and-p-500-companies) (Open Data Commons PDDL).
- **NASDAQ y Canadá:** [JerBouma/FinanceDatabase](https://github.com/JerBouma/FinanceDatabase) (MIT), filtrando por bolsa, tamaño y país.

El script descarta lo que no es acción ordinaria: por el nombre y la forma del
ticker (warrants tipo `CVE-WT`, preferentes, notas, ETF, «when issued») y, en el
NASDAQ, por la quinta letra, que dice qué es (las cuatro preferentes de AGNC
puntuaban como cuatro inmobiliarias más con las cuentas de la ordinaria). Lleva
además dos listas cortas de defectos de la fuente, cada uno con su motivo:
`KNOWN_BAD` (`AQNB` son notas de Algonquin y no su acción; `IOT`, Samsara, es
estadounidense pese a figurar como canadiense; `STRC`, `STRD`, `STRF` y `STRK`
son preferentes de Strategy, y la lista llegó a decir «Comprar» de una) y
`SECTOR_CORREGIDO` (Fiserv, Wise y PayPay figuraban como inmobiliarias; Brookfield,
como la única de consumo básico de Canadá, y no se puntuaba nunca). Canadá se
deduplica contra el S&P 500.

FinanceDatabase no quita lo que deja de cotizar (Cerner y Xilinx, compradas en
2022, seguían ahí), así que lo que sale de ella se comprueba contra Yahoo: hace
falta red hacia GitHub y hacia Yahoo. Las que Yahoo no pudo dar se quedan y se
dicen; si corta a mitad, el script se para sin escribir ningún archivo.
`universes_meta.json` guarda la procedencia y la fecha, y la UI muestra cuándo se
actualizó el universo. El archivo del NASDAQ se corrigió el 24 dic con estas
reglas sin volver a descargarlo, por eso su fecha sigue siendo el 6 ago 2026.

## Motor de decisión: qué comprar, a qué precio y cuándo vender

La puntuación dice *cuál* mira primero. El motor de decisión
(`backend/app/analysis/decision.py`) dice **qué hacer con ella**: una acción
concreta, sus niveles y los disparadores que la cancelan. Es la diferencia
entre un ranking y una herramienta que se puede ejecutar.

### Las reglas, completas

Están todas aquí. Si una es mala, se ve y se cambia: no hay criterio discrecional
escondido.

**Si no tienes la empresa:**

| Condición | Acción |
|---|---|
| Puntuación ≤ −0,35 | **Evitar** — queda por detrás de sus comparables de sector |
| Puntuación ≥ +0,35 **y** cierra en o por encima de su media de 200 sesiones + 2 % | **Comprar** |
| Puntuación ≥ +0,35 pero por debajo de la media de 200 + 2 % | **Vigilar** — buena empresa sin la tendencia a favor (bajo la media o aún dentro de la banda) |
| Entre ambos umbrales | **Sin acción** |
| Tocaría comprar, pero presenta resultados en los próximos 7 días | **Vigilar** — entrar dos días antes es cara o cruz: se aplaza, no se descarta |
| Tocaría comprar, pero el calendario de resultados ha fallado | **Vigilar** — se aplaza hasta poder consultarlo |
| Tocaría comprar, pero no hay clave de Finnhub (no hay calendario) | **Comprar**, con el aviso de comprobarlo antes de entrar |
| Tocaría comprar, pero el precio es viejo (las fuentes fallaron) | **Vigilar** — no se compra sobre un precio que no es de ahora |
| Tocaría comprar, pero ya no cotiza (más de diez días sin un cruce) | **Vigilar**, sin zona de compra ni disparadores — «hoy no se puede comprar» |
| Falta el precio o la puntuación | **Sin datos** — no se decide, y se dice qué falta |

**No saber si presenta resultados no es «no presenta».** El calendario solo lo da
Finnhub (`app/calendario.py`, el mismo para la lista y la ficha): caído o sin su
clave, la regla queda «desconocido» en vez de «no cumple» y la confianza cuenta un
punto débil. Antes salía «Comprar» sin una palabra la víspera de unos resultados.
Qué pasa con la compra depende de por qué no se sabe (decisión de Victor, 24 dic):

- **Ha fallado** (caído, sin cuota, una clave rechazada, una respuesta rota): se
  aplaza. Dura horas, y esperar no cuesta casi nada. La fila lleva
  `aplazada_por_calendario`, también sin traza, y la lista dice una vez cuántas esperan
  y el motivo (`calendario_sin_consultar`). Con una clave mal puesta no habrá ninguna
  compra de acciones hasta arreglarla: el motivo lo dice.
- **No hay clave**: solo se avisa (`sin_calendario`). Esperar no la trae, y la app no
  recomendaría comprar nunca.

En cripto no hay resultados que presentar y la regla no cambia nada.

Una copia caducada del día da sus fechas, pero de las que no salen en ella ya no se
sabe: también se aplazan. Con el precio viejo manda el precio, que es lo primero que
hay que recuperar.

La lista se guarda 6 h y un fallo puede durar un minuto: al servirla, si se puntuó sin
calendario, se vuelve a preguntar y se deciden otra vez las filas que esperaban por él
(`_calendario_al_servir`). Sin hacer esperar: como mucho 2 s, y tras un fallo no insiste
hasta pasado un minuto (`calendario.volver_a_consultar`); si la respuesta no llega a
tiempo, el motivo es el último que se supo, lo preguntara la lista, la ficha o quien
fuera. El calendario no compite por la cuota con la puntuación, que va de fondo: es una
llamada y decide la lista entera.

Si las compras van aplazadas y el día aún no tiene registro, no se congela, como con una
fuente caída: guardaba solo lo de «Evitar» y constaba como registrado. Se congela con la
primera lista que se puntúe con el calendario, y mientras tanto se dice
(`instantaneas.sin_congelar`). Con el día ya registrado se congela como siempre: no
cambia lo de la mañana y una venta de la tarde entra.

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

**Si ya la tienes** (el motor cruza la lista con tus posiciones abiertas):

| Condición | Acción |
|---|---|
| Puntuación ≤ −0,35 | **Vender** — la razón por la que la compraste ya no se sostiene |
| Precio ≤ stop calculado sobre **tu precio de coste** | **Vender** |
| Cierra en o por debajo de su media de 200 sesiones − 1 % | **Reducir** |
| Resto | **Mantener**, con tu P&L sobre el precio de compra |

Un precio viejo no cambia la acción sobre lo que ya tienes: callar un stop perforado
por no tener un precio fresco sería el error caro. Se dice, y se manda a comprobarlo
en tu bróker. De lo que ya no cotiza (Kenvue, comprada en octubre) se dice desde
cuándo: la acción y tu stop siguen a la vista, pero sin «cuándo actuar» ni qué la
cambiaría, porque ningún nivel puede saltar ya.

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
  cotización de ahora» (decisión de Victor, 30 nov), o «solo un precio de la lista de
  antes del cierre… (hace 3 h)» si se descargó a media sesión. De una cotización con
  más de diez días se dice «no ha vuelto a cotizar desde el D», no que fallaran las
  fuentes. Cada fila dice de dónde y de cuándo es su precio (`precio_fuente`,
  `precio_proveedor`, `precio_fecha`; todos los mirados en `precios`).
- **Stop:** el de CADA lote, con la misma función que el Portafolio
  (`portfolio.stop_del_lote`: el fijado al abrir, leído en la rejilla, o, sin él
  o si es provisional, el recalculado desde el coste de ese lote). Un símbolo está
  perforado si lo está cualquiera de sus lotes; se sirve el stop más alto y cuántos
  lotes lo recalculan (`lotes`, `lotes_recalculados`, `lotes_por_clase`,
  `lotes_provisionales`, `lotes_sin_stop`; `stop_provisional` del servido).
- **Coste:** una cotización por posición y petición, de la caché; con las
  fuentes caídas, el fallo se recuerda un minuto (`docs/DATOS.md`).
- **Con tu cartera de ahora (M3, decisión de Victor del 30 nov):** la lista sigue
  cacheada 6 h —la puntuación del universo es lo caro—, pero al servirla (vigente,
  recién calculada o la caducada de `vencida=aceptar`) se recalcula lo que depende
  de tu cartera: la decisión de cada posición que tienes ahora o que la lista daba
  por tuya (`signals.decisiones_con_la_cartera_de_ahora`, con el precio y la
  puntuación de la lista) y la lista corta con su tamaño, con tus posiciones y tu
  efectivo de ahora. Una lectura de la cartera y del efectivo, una decisión por
  posición; nada del universo, salvo las filas que se decidieron sin calendario de
  resultados («No saber si presenta resultados…», arriba). Las instantáneas siguen
  siendo las de cuando se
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

El script y los dos endpoints leen lo mismo de cada empresa (`app/datos_de_backtest.py`:
cuentas, histórico y desdoblamientos), y la que no se puede leer entera se queda
fuera y se nombra. El script espera si se agota la cuota propia (60 llamadas por
minuto a Yahoo) y, si más de un tercio de las empresas se queda fuera por un fallo
de las fuentes, no se ejecuta: lo medido no sería el universo pedido (de 110 salía
con 72, sin avisar). Con `--no-guardar` se ve igual, sin que cuente como validación.

El de reglas es el que valida lo que la app realmente ejecuta, y es una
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
entonces) y cómo volver a ejecutarlo. La versión de ahora es la 4. La 3 trajo las cuentas en la
escala del precio, los múltiplos con el cierre sin restarle los dividendos (los dos,
en «Point-in-time de verdad», abajo) y ninguna entrada cuyo resultado se mida dentro
del holdout; la 4, el ROE y la deuda/capital sin valor con patrimonio negativo. Lo medido
con una anterior está «sin calibrar» hasta relanzarlo, y dice qué cambió desde entonces
para su clase. Si no cambió nada, sigue valiendo: en cripto solo hay momentum, y la 4 mide
lo mismo que la 3. Si cambia algo
de lo que el backtest simula (la puntuación, la entrada, la forma de medir el stop),
se sube `rule_backtest.VERSION_METODO`; la banda, el umbral y los números del stop y
del objetivo (`decision.TOPES_STOP`, `STOP_VOLATILIDADES`, `CIERRES_VOL`,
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

La probabilidad que llevan las filas de la lista y de Señales sale de la primera
tabla, y su nota lo dice: son las mismas observaciones con que se calculó, así que no
está comprobada fuera de muestra. La segunda viaja aparte
(`calibracion_fuera_de_muestra`, en la respuesta de `POST /api/signals/backtest`).
Cada tabla guardada lleva su versión (`backtest.VERSION_CALIBRACION`, la 3), y una
anterior no publica probabilidades. Se mide con acciones puntuadas en valor, calidad
y momentum, así que en cripto, que solo tiene momentum, no se enseña.

**Point-in-time de verdad, no solo por fecha de filing.** EDGAR devuelve las
cifras **reexpresadas**: puntuar 2021 con un dato corregido en 2023 es
look-ahead aunque se respete la fecha de publicación. Ahora se conserva el valor
tal como se reportó **la primera vez**, junto con la fecha real en que ese dato
concreto se publicó — más precisa que el retardo de 90 días que había que
suponer. La disponibilidad se degrada, nunca se adelanta.

Los precios también traen el futuro dentro, porque Yahoo reescribe todo el histórico
con lo que pasa después:

- **Los desdoblamientos posteriores lo dividen.** NVIDIA salía en abril de 2021 con un
  PER de 2 (era 80) por el 40×1 que vino luego, y una empresa se desdobla porque subió:
  las reglas compraban a las que luego subirían. El BPA y las acciones se llevan a la
  escala del precio.
- **Los dividendos posteriores se restan.** Verizon cerró a 59,09 el 1 abr 2019 y su
  histórico dice 38,14: parecía un 35 % más barata de lo que estaba. Los múltiplos usan
  el cierre sin restarlos (`close_sin_dividendos`, `backtest.cierre_para_multiplos`);
  el momentum, la media, el stop y el rendimiento siguen con el ajustado, porque cobrar
  un dividendo no es una caída.

Si de una empresa no se puede comprobar alguna de las dos cosas, no entra. Eso vale
para Yahoo: cómo ajusta Twelve Data su histórico está sin comprobar, y con su clave
puesta una parte puede salir de ahí.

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

De los fondos cuya composición Yahoo no publica (el oro de GLD, los bonos de BND) el
solapamiento es desconocido, no un 0 %, y se dice de cuál; de las posiciones
compartidas sin peso, cuáles quedan sin contar. Si no se pudo leer ninguno de los
fondos pedidos, la respuesta es un 502 con el motivo de cada uno cuando falló la
fuente, y un 422 cuando no existen.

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
la instantánea de la lista guarda la base y el efectivo. Lo que depende de tu
cartera y tu efectivo se calcula con los de ahora en cada visita, también sobre una
lista guardada; las posiciones que un barrido no cubre (otro mercado, sin precio) quedan fuera de los topes, lo cual se avisa en vez de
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

## Screener multifactor: `multifactor.py`

Seis exposiciones estándar, normalizadas dentro de cada sector, con los pesos en
manos de quien mira. Es una herramienta distinta del compuesto de la lista
diaria: aquella tiene tres familias (valor, calidad y momentum) con pesos fijos y el
backtest de reglas la mide, con el resultado que sea (calibrada, refutada o sin
calibrar); esta tiene seis, no la mide ninguno y sirve para explorar.

| Familia | Se construye con | Evidencia |
|---|---|---|
| **value** | E/P, B/P, rentabilidad por FCF | Sólida y muy replicada. Se paga con rachas malas largas |
| **quality** | ROE, ROIC (con un impuesto supuesto del 21 %: `aviso_roic`, en pantalla), margen operativo, cobertura de intereses, apalancamiento invertido | Sólida, la más estable |
| **momentum** | 12-1 (saltándose el último mes) | Sólida. Se desploma en los giros de mercado |
| **growth** | CAGR de ingresos, BPA y FCF | **Débil como factor de retorno.** Pagar por crecimiento pasado tiende a restar; lo que funciona en la literatura es rentabilidad + inversión, no ventas pasadas |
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

**Lo que ese ahorro no ve se queda sin dato.** La descarga masiva solo trae los
desdoblamientos del último año, y son los que mandan: van en la escala del precio que
llegó con ellos. De la copia de la ficha, si la hay, solo se usan los anteriores.
Basta para el último ejercicio, pero no para el BPA de hace cinco: si el número de
acciones que se deduce de él salta ×1,2 o más entre dos ejercicios
(`fundamentals.salto_de_acciones`), el crecimiento del BPA no se mide. Con ese margen
se ve hasta el 3×2 de una empresa que recompra (W. R. Berkley, ×1,47, salía con un BPA
cayendo un 3,4 % anual cuando crece un 10,6 %); a cambio, quien amplíe capital más de
un 20 % en un año se queda sin él. Y tras una escisión, que Yahoo apunta en la misma
columna que los desdoblamientos, no se sabe cuántas acciones hay y falta el tamaño
(Corteva capitalizaba 6,7 veces lo que vale).

**Qué cubre el ranking se dice siempre** (`nota_cobertura`, también con el mercado
completo). Cada petición descarga como mucho 60 cuentas nuevas (`budget`) y la
siguiente sigue por donde iba. Con EDGAR caída tira de la copia guardada, como la
lista del día, pero sin respaldo de Finnhub:

| Empresas | Qué pasa con ellas |
|---|---|
| `pendientes` | No cupieron en el presupuesto: vuelve a lanzarlo. |
| `fallidas` (`{symbol, motivo}`) | Una fuente no pudo dar su precio o sus cuentas: fuera del ranking. Entraban solo con momentum y volatilidad, y las cinco primeras del S&P 500 eran financieras sin una cuenta leída. |
| `cuentas_viejas` | Van con la copia guardada de sus cuentas, de como mucho una semana, porque EDGAR no contesta. |
| `precios_viejos` | Van con el precio de una copia guardada, porque Yahoo no contesta. La nota dice de qué día. |
| Sin `EDGAR_USER_AGENT` | Van sin cuentas: solo momentum, volatilidad y lo que no sale de ellas. |
| Las que EDGAR no tiene | Van sin valor, calidad ni crecimiento. No quita el `completo`: no hay a quién volver a preguntar. |

`completo` es falso con cualquiera de las cuatro primeras.

### El percentil histórico: lo que el corte transversal no puede ver

La parte que casi ningún screener enseña, y la que cambia lecturas.

Un z-score dice quién va mejor **ahora mismo**: una empresa con ROE del 18 %
puntúa bien contra su sector. Lo que no dice es que ese mismo negocio venía del
30 % y lleva tres años cayendo. El z-score la sigue premiando mientras se
deteriora, porque compara hacia los lados y no hacia atrás. Y al revés: un margen
en el máximo de toda su historia puntúa como excelencia cuando puede ser un pico
del ciclo a punto de revertir.

Por eso cada empresa de las 40 que enseña la pantalla (`con_historia`) trae sus métricas
situadas **frente a sus propios ejercicios** (ocho como mucho): valor de hoy,
mediana, rango y percentil, calculados desde los estados que la empresa presentó a
la SEC. Sale gratis, porque esos estados ya están descargados para puntuar los
factores. Al mover los pesos puede subir alguna que no la trae: se marca «historia sin
mirar», que no es «sin histórico», y hay que recalcular.

Tres detalles que evitan leerlo al revés:

- **El valor actual no entra en la serie contra la que se compara.** Compararse
  consigo mismo arrastra el percentil hacia el centro.
- **Cada métrica lleva su orientación.** Estar en el percentil 90 de deuda es la
  peor lectura posible, no la mejor, y `percentil_favorable` es lo único que se
  puede colorear sin equivocarse.
- **Un ratio que deja de tener lectura se avisa.** Si en el último ejercicio el
  patrimonio (ROE, deuda/capital) o el capital invertido (ROIC) no es positivo, la
  métrica lleva `sin_lectura: true` con su `motivo`, y `avisos` trae uno de tipo
  `sin_lectura`, en ámbar, también con pocos ejercicios. Antes desaparecía de la
  tabla sin decir nada, justo el año en que empeora.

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

### El screener por filtros

`POST /api/screener/run` (en Explorar › Con mis propios filtros, junto al Multifactor)
no puntúa: mira si cada empresa de las que le das cumple tus límites. Un dato que
falta ni aprueba ni suspende (`sin_comprobar`), y **un múltiplo negativo no es un
múltiplo bajo**: un P/E, P/B, P/S o deuda/capital negativo frente a un «≤» también
queda sin comprobar, con su `motivo` (con un P/B de −586, McDonald's pasaba «P/B ≤ 3»).
La misma regla
(`screener.multiplo_sin_lectura`) vale en la comparativa con pares de la ficha
(`GET /api/stocks/{s}/peers`): el percentil sale solo de los múltiplos no negativos,
con tres como mínimo, y el de una empresa con el suyo en negativo no existe.

## Contra los baselines: ¿bate esto a lo simple?

La pregunta que ordena todo lo demás, y la única cuya respuesta puede hacer que
el resto sobre. Un sistema puede tener esperanza positiva y aun así ser peor que
comprar el índice y no mirarlo — y entonces puntuar, filtrar y rebalancear no
solo no aporta: cuesta comisiones y atención.

`analysis/baselines.py` compara la estrategia con tres alternativas tontas y un índice:

1. **Comprar el universo y no tocarlo.**
2. **Equiponderada con rebalanceo periódico** (paga la rotación).
3. **Momentum de 12 meses**, top N rebalanceado.
4. **El índice externo** (SPY; en cripto, Bitcoin), si se puede bajar: la única vara
   que no comparte el sesgo de supervivencia del universo.

**Un solo motor, un selector por cartera.** Todas las carteras se simulan con el
mismo código y solo difieren en una función: *dado este día, ¿qué tengo?*
Comparar implementaciones distintas es como se cuelan las ventajas ficticias —
una paga costes y otra no, una mira un dato que la otra no tiene. Aquí eso es
imposible por construcción.

**La estrategia opera en las fechas de sus operaciones, y con todas ellas.** Se
compara mes a mes, pero compra y vende el día que toca: mirando solo las fechas
mensuales, doce operaciones a −20 % que saltaban el stop dentro del mes dejaban la
curva en 1,0, sin costes. Lo vendido queda en liquidez hasta la siguiente entrada.
Los retornos que se comparan son netos de costes en todas.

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
universo y resultado, también las que se lanzan desde Señales: el backtest de reglas
y el del modelo. Se escribe **siempre, salga bien o mal**: registrar solo
los aciertos es justo lo que rompe el descuento, porque el recuento sale corto y
todo parece mejor de lo que es. La excepción es el script con `--no-guardar`, que no
anota nada: lo que mires así falta en el recuento.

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
sobre las comparaciones con los baselines, porque responden a preguntas
distintas: Bonferroni controla la probabilidad de *un solo* falso positivo (muy
estricto), BH controla la *proporción* de falsos entre los declarados — lo adecuado
cuando buscas candidatos que luego vas a verificar por separado.

**4· Holdout bloqueado.** El tramo final del periodo (el 30 %) queda reservado y
ningún experimento de desarrollo lo toca. El corte se fija una vez, con la ventana
mensual de las reglas (`experiments.corte_fijo`), y no se
mueve con los datos nuevos; es **cronológico**, porque partir al azar dejaría
un holdout que comparte régimen de mercado con el desarrollo y no sería
información nueva.

No basta con que la entrada sea anterior al corte: una operación abierta dos semanas
antes se sigue hasta un año dentro del tramo reservado. Por eso quedan fuera de los
dos lados las entradas cuyo resultado se mediría ahí: en el de reglas, las de los 371
días anteriores (`experiments.DIAS_DE_SEGUIMIENTO`, 252 sesiones con sus festivos; la
respuesta las cuenta en `particion.fechas_purgadas`), y en el del modelo, las de su
propio horizonte. Sin fechas suficientes antes del corte, los dos endpoints responden
422 y piden más años. Lo ejecutado antes del 24 de diciembre de 2026 sí miró dentro,
y eso no se deshace.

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
6-12 meses. El sentimiento solo entra aquí y si marcas la casilla; la lista del día
puntúa las otras tres.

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
hacia delante contra la mediana del universo. Solo recorre fechas de desarrollo,
trimestrales, con la misma partición que el de reglas («Holdout bloqueado»), y
queda anotado como un experimento más. El factor de sentimiento queda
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
