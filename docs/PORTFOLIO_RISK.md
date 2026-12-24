# Riesgo de cartera y coste de oportunidad

«AAPL es el 15 % de la cartera» dice dónde está el dinero. Aquí se contesta otra
cosa: **¿cuánto del riesgo de la cartera lo pone AAPL?** y **¿es esta idea nueva
mejor que lo que ya tengo, por lo suficiente como para pagar el cambio?**

## Contexto común: `backend/app/contexto_cartera.py`

Pesos y series en dólares, una sola vez, con las reglas de la cartera:

- varios lotes del mismo símbolo = una posición (también en `/api/portfolio/riesgo`
  y, para decidir, en `posiciones_para_decidir`: cantidad sumada, coste medio
  ponderado y el stop más protector de los fijados; en vivo, con varios lotes y
  alguno sin stop guardado, el más protector de todos, con el recalculado desde el
  coste de ese lote, como el repaso: revisión 15, costuras H1);
- el stop guardado de cada lote se lee con UNA función, `decision.stop_guardado`,
  en el Portafolio, el repaso, el motor, el riesgo y «Fijar stop» (ver «El stop
  guardado, como se lee» abajo);
- sin precio → sin peso, fuera y nombrada (no vale cero); en vivo nunca se
  rellena con el último cierre de la caché, igual que en `/api/portfolio`;
- sin moneda o sin tipo de cambio → fuera y nombrada (no se supone dólar);
- cada serie se convierte con el tipo de **su** fecha: una acción canadiense mide
  también su riesgo de divisa. Un punto de la serie de tipos fuera de la banda del
  detector cuenta como un día sin publicar (vale el anterior); el tipo de la fecha
  de la decisión, en cambio, se rechaza con su motivo. La banda es la de cada
  divisa, su rango de 30 años con un 10 % de margen (`fx.RANGOS_30_ANOS`,
  `fx.MARGEN_BANDA`; decisión de Victor, 30 nov), y la serie llega solo hasta lo
  que ya se conocía en la fecha de la decisión (`_fx_completo(…, ahora=)`): antes
  se pedía sin el momento y llegaba hasta hoy.

Solo lee el histórico de la caché, salvo que se pida descargar.

**El stop de cada posición, también fuera de la lista: `stops_de_la_cartera`.** Hoy
lo pide en cada petición (`cartera` en `/api/signals/today`, fuera de la caché de
la lista) para TODAS las posiciones abiertas, también las que la lista del mercado
no puntúa, que antes nadie miraba. También cuando se sirve al momento la lista
guardada y caducada (`vencida=aceptar`, `estado: "viejo"`; `docs/MOTOR.md`, «La primera
carga, sin bloquear»): la lista es de cuando se calculó, el repaso es de ahora. Y
las pantallas que comparten la lista (`useListaDiaria`) la vuelven a pedir al
montar si la recibieron hace más de un minuto, lo que vive una cotización en la
caché: un repaso de hace horas no se enseña como si fuera de ahora. Tampoco en Inicio
ni en Mi cartera, que dicen de cuándo es y lo repiten al volver a la pestaña
(`docs/PLAN_NAVEGACION.md`, «La primera carga, sin bloquear»). La comparación es una
sola, `decision.stop_perforado` (precio en o por debajo del stop; sin precio o sin
stop, `None`: no se sabe), la misma del motor, del riesgo abierto (`risk_budget`) y de
cada fila de `/api/portfolio` (`stop_perforado`), donde la tabla enseña el stop y el
perforado en rojo. El panel de riesgo abierto nombra la posición que cuenta entera por su stop perforado.

**Una fuente para Inicio, Mi cartera y Explorar (revisión 14).** La misma posición
se juzgaba distinto según la pantalla: Explorar con este repaso y las decisiones
de la lista (`frontend/src/lib/avisos.ts`, `avisosDeCartera`), Mi cartera e Inicio
con `stop_perforado` por lote y solo la cotización. KO con el stop en 118, la
lista cerrada a 117 y la cotización a 120 era «Vender» en Explorar y «en orden» en
las otras dos; una venta por puntuación no salía en ninguna de ellas; Inicio
contaba lotes como posiciones y repetía el aviso de cada uno. Ahora:

- `GET /api/portfolio` sirve **`repaso`**: `stops_de_la_cartera` con la lista
  guardada del mercado de Inicio (`DEFAULT_MARKET`), la misma que Explorar enseña al
  abrir (`vencida=aceptar`: la vigente o, caducada, la última de la semana), sin
  calcular nada (`contexto_cartera.repaso_con_la_lista_guardada`; vivía en el router
  de la cartera y se movió al dominio sin cambiar nada para que la vigilancia con la
  app cerrada, `scripts/revisar_alertas.py`, avise de los stops con este mismo repaso:
  un stop perforado avisa por correo al entrar en `perforado`, y `sin_comprobar` tras
  tres revisiones seguidas, con enfriamiento de 24 h; `docs/AVISOS.md`). Trae lo mismo
  que `cartera` en `/api/signals/today` (`abiertas`, `en_lista`, `posiciones` o
  `error`), más `senales` —las filas de esa lista de lo que sigue abierto, con su
  decisión— y `lista` (`mercado`, `as_of`, `estado`, `antiguedad_segundos`; `null` si no
  había ninguna guardada: solo la cotización, y la pantalla dice que no se ha mirado la
  decisión de la lista). Un fallo del repaso no cuesta la cartera: `error`, y ninguna
  pantalla dice «en orden».
- cada fila (`stop_perforado`) se mira con los MISMOS precios que el repaso de su
  símbolo, fail-safe: perforada si la perfora cualquiera; `stop_perforado_por` dice
  qué precio la perfora cuando no es el de la fila (el último cierre de la lista con
  la cotización por encima), y la tabla lo escribe.
- la línea de Mi cartera y las tarjetas de Inicio leen el repaso con
  `avisosDeCartera` (`components/cartera/atencion.ts`, `atencionDeCartera`): por
  símbolo, «necesita atención» = vender, reducir o sin comprobar, como «Para
  vender» y «sin comprobar» en Explorar. Inicio vuelve a pedir la cartera cuando la
  lista que enseña es otra que la que leyó el repaso (`lista.as_of`). Las alertas
  de precio y las tesis con un punto de vigilancia cruzado salen en Inicio aparte,
  como lo que son, y «Nada urgente» solo se dice con la cartera, las alertas y las
  tesis mirados.
- **una posición con su tesis invalidada pasa a «Revisar»** (decisión de Victor, 30
  nov): `atencionDeCartera(cartera, tesisInvalidadas(vigilancia))` en Inicio y Mi
  cartera, y `avisosDeCartera(…, tesis)` en Explorar, con `GET /api/theses/vigilancia`
  como única fuente (su `estado`, con la regla de la ficha, y su `vigente`). Lo que
  sería «Mantener» es `revisar_tesis` con el motivo de la tesis; vender, reducir y
  sin comprobar no se rebajan. El motor no cambia. Inicio no repite la tarjeta de la
  tesis de una posición que ya sale así.
- con la copia caducada, el cierre de cada señal viaja **viejo**
  (`contexto_cartera.senales_para_el_stop`, antes solo de «Pregúntale a la IA»),
  también en Hoy: un cierre de hace días por encima del stop daba «por encima» con
  la cotización caída; ahora solo puede dar perforado o sin comprobar.

Desde la revisión 13 el repaso mira lo mismo que el Portafolio, cosa que antes no
era cierta:

- el stop es el de cada lote (`portfolio.stop_del_lote`, extraído de
  `get_portfolio`: el fijado al abrir o, sin él o si es provisional, el recalculado
  desde el coste de ESE lote, marcado `stop_por_clase` si es el punto medio de su
  clase y `stop_provisional` si el lote se abrió sin histórico); el símbolo está
  perforado si lo está cualquiera de sus lotes, y se sirve el stop más alto con
  `lotes`, `lotes_recalculados`, `lotes_por_clase`, `lotes_provisionales` y
  `lotes_sin_stop`. Con el
  stop agregado (`agregar_lotes`, el del motor), un lote sin stop y coste 130
  perforado a 104 en el Portafolio salía «por encima» con el 70 del otro (desde la
  revisión 15 el motor también lo cuenta, ver abajo);
- el precio es la cotización (`_cotizacion`, 60 s) de todas, con el último cierre
  de la lista como reserva: perforado si lo perfora cualquiera de los precios que
  haya; `por_encima` solo con una cotización válida y todos los lotes con stop; un
  precio viejo por encima del stop es `sin_comprobar` y su motivo dice la
  antigüedad (y, desde el 30 nov, el último cierre de la lista sin ninguna
  cotización también, ver abajo). Cada fila sirve `precio_fuente` (`cotizacion` o
  `cierre_de_la_lista`), `precio_proveedor`, `precio_fecha` y todos los `precios`
  mirados;
- con las fuentes caídas, la cotización fallida se recuerda un minuto en
  `MarketDataService` (`cache.RECORDAR_FALLO`): la primera petición paga los
  reintentos (≈9 llamadas y 9 s de espera por posición) y las demás de ese minuto,
  ninguno;
- la lista cacheada guardaba con qué cartera se calculó (`huella_cartera`) y Hoy
  servía `lista_desfasada` con lo que había cambiado desde entonces. Desde el 30
  nov (M3) lo que depende de la cartera se recalcula al servirla y los dos se
  retiraron (ver «M3» abajo).

**Revisión 15: una regla para el símbolo y para cada lote, y nada que la regla no
haya mirado.** El estado sale de `contexto_cartera.estado_del_stop`, la misma
función para el repaso de cada símbolo (todos sus lotes) y para la fila de cada lote
de `/api/portfolio`:

- con una **cotización**, aunque sea vieja, solo ella puede dar `por_encima`: el
  último cierre de la lista (de hace horas, `valido` con el reloj de la lista) daba
  «por encima» con la cotización rescatada de hace 20 min, e Inicio decía «Nada
  urgente» con la fila del mismo lote «sin comprobar» (cartera H1). Perforar sí
  puede. **Sin ninguna cotización**, el cierre de la lista daba `por_encima`
  (revisión 13); desde el 30 nov (decisión de Victor) es `sin_comprobar` con el
  motivo «solo el último cierre de la lista, 117,00 USD el 27 nov 2026: sin
  cotización de ahora» (el cierre, en la moneda de la posición, y el día de la sesión,
  `fecha_cierre`; «sin fecha» si no la trae). Si la lista se descargó antes de acabar esa
  sesión (`sesion_cerrada: false`) no es un cierre, y se dice «solo un precio de la lista
  de antes del cierre», con su día y hace cuánto. Sigue pudiendo perforar. Inicio, la
  línea y la fila de Mi cartera, la ficha, Explorar y los correos de la vigilancia lo dicen igual,
  porque todos leen `estado_del_stop` (`tests/test_decisiones_30_nov.py`, un test
  por camino); la fila de Mi cartera escribe además ese cierre y su antigüedad;
- una cotización cuyo último cruce tiene **más de 10 días**
  (`punto_en_el_tiempo.DIAS_SIN_COTIZAR`, más que el cierre más largo de una bolsa) es de
  algo que ya no cotiza: comprado, excluido de la bolsa o suspendido. Yahoo sigue
  contestando con su último precio, y con Kenvue en cartera el 24 dic el stop salía «por
  encima» con el del 30 de octubre. La caché la sirve `viejo` y con `ya_no_cotiza`
  (`cache.con_estado`): por encima del stop es `sin_comprobar`, «no ha vuelto a cotizar desde
  el 30 oct 2026…»; por debajo sigue siendo `perforado`. No se dice que las fuentes
  fallaran, porque no falló ninguna ni va a llegar un precio más nuevo. En
  `/api/portfolio` la fila lleva `precio_ya_no_cotiza` y el resumen las nombra en
  `ya_no_cotizan`, aparte de `precios_viejos`; las dos entran en los totales, avisando;
- un precio fechado **antes de abrir el lote** no dice nada de su stop
  (`precios_del_lote`, con `punto_en_el_tiempo.descargado_a_tiempo`: la cotización
  cuenta por cuándo se PIDIÓ, no por la hora de su último cruce —con la bolsa cerrada, una
  compra salía «sin comprobar» hasta la sesión siguiente—, y el cierre de la lista, por su
  fecha y llevado a la escala de hoy; sin fecha, también, fail-safe). Un cierre de la lista de antes de comprar perforaba el stop de un lote
  abierto hace una hora: «Vender» en Mi cartera, Inicio y la fila, hasta 7 días con la
  lista caducada (cartera H4). El símbolo está perforado si lo está alguno de sus
  lotes con sus precios; se sirve el stop del perforado más alto, o el más alto;
- `sin_comprobar` dice también «sin precio desde que abriste el lote» cuando todo lo
  que hay es de antes de la compra;
- cada fila de `/api/portfolio` trae `stop_estado` (`perforado`, `por_encima`,
  `sin_comprobar`), `stop_motivo` y `stop_precio` (el precio que decide ese estado),
  y la pantalla lee eso (`atencion.estadoDelStop`): la fila y la línea salen del mismo
  cálculo. `stop_perforado` y `stop_perforado_por` siguen, con la misma regla; la
  tabla escribe la fecha del precio que perfora y, sin cotización, el cierre con que
  se comprobó;
- cada posición del repaso trae `pendiente`: del mercado de la lista, pero una lista
  parcial aún no la ha puntuado (`pendientes_de_la_lista`); salía `en_lista: false`
  como una de otro mercado, y Explorar la pintaba «Fuera de EE. UU. — S&P 500»
  (costuras H2). `repaso.lista` trae `completa`, `puntuadas` y `pedidas`. En
  `/api/signals/today`, una de ese mercado que la lista no pudo puntuar lleva
  `sin_puntuar`, el motivo: con Brookfield en cartera, Explorar la ponía «Fuera de Canadá»;
- Inicio y Mi cartera solo dicen «la regla no manda vender ni reducir ninguna» de las
  posiciones que la lista decide como posición (`atencion.alcanceDeLaRegla`); de las
  demás nombran por qué solo se ha mirado su stop (no está en la lista, aún sin puntuar,
  sin datos para decidir, o en la lista pero sin decisión: una respuesta a medias, porque
  la decisión se recalcula con tu cartera de ahora) y, con la lista caducada, de cuándo es
  la regla, también sin ninguna venta. «Tu cartera» rotula «solo su límite de pérdida»;
- el motor decide con el stop de cada lote: con varios lotes y alguno sin stop
  guardado, `posiciones_para_decidir` (con el servicio, en la ficha y en la lista
  del día) agrega el más protector de TODOS, el recalculado desde el coste de ese
  lote incluido (`portfolio.stop_del_lote`, el del repaso), y lo marca
  (`stop_recalculado`; la traza dice «el de uno sin stop guardado, recalculado desde
  su coste» y `levels.stop_fijado_al_abrir` es falso). Con el más alto de los fijados,
  KO con un lote de stop 70 y otro viejo sin stop y coste 130 decidía «Mantener… ni ha
  llegado a tu stop» a 104 mientras Inicio decía «KO bajó de tu límite de pérdida»
  (119,60; costuras H1). Un solo lote sin stop no cambia (el motor ya lo recalculaba
  desde su coste) y en una reconstrucción del pasado tampoco: el recalculado usaría la
  volatilidad de la caché de hoy. El golden master no cambia: no tiene ninguna posición
  de varios lotes con uno sin stop;
- la ficha (`/api/empresa/{symbol}/analisis`) sirve además `repaso`, el de su posición
  (fuera de `analisis`: es de ahora y no se congela), y «Qué dice la app» avisa con él:
  si aun así el repaso lo da por perforado o sin comprobar (otro precio, la lista
  guardada), la ficha no escribe «ni ha llegado a tu stop»;
- en Inicio, la tarjeta de idea lee el repaso de `/api/portfolio` cuando ha llegado,
  el mismo que «Tu cartera» (costuras H3).

**Antes que nada, la escala.** Un lote se lee con las acciones, el coste y el stop de hoy
(`contexto_cartera.Lote`; `CARTERA.md`, «Todo se lee en la escala de acciones de hoy»).
`por_encima` exige además haber comprobado los desdoblamientos desde la última apertura; si no,
es `sin_comprobar`.

**El stop guardado, como se lee (decisiones de Victor del 30 nov).** Una sola
función, `decision.stop_guardado(stop, coste, clase, provisional)`, para el
Portafolio (`portfolio.stop_del_lote`), el repaso, el motor
(`contexto_cartera.agregar_lotes` / `posiciones_para_decidir`), el riesgo
(`contexto_cartera.construir`) y «Fijar stop»:

- **En la rejilla de precios, hacia arriba** (`decision.stop_en_rejilla`, la misma
  regla con que se guarda un stop tecleado al abrir): el lado que protege, el que
  hace saltar antes el stop. Los lotes abiertos entre el 30 sep y el 20 oct
  guardaron el stop con `round(…, 4)` (92,3456): la fila decía «por encima» a 92,35
  y el repaso escribía 92,34. Ahora se compara y se escribe 92,35, y a 92,35 está
  perforado. Un stop bajo el coste que al subirlo llegaría al coste se queda como
  está (como al abrir). Sin migración: lo guardado no se reescribe.
- **Provisional**: un lote abierto sin histórico con que medir la volatilidad
  recibía el punto medio de su clase y quedaba congelado como «fijado al abrir»;
  con el histórico ya no se podía bajar al medido (revisión 9). Ahora ese stop no
  se fija: se lee como el de un lote sin stop guardado (`stop: None`), se
  recalcula desde su coste con la regla de siempre (sin histórico, otra vez el
  punto medio; con él, el medido) y se marca `stop_provisional`. «Fijar stop» lo
  deja fijar en cualquier valor —también por debajo, en el medido— y entonces ya
  es un stop fijado. El motor lo dice en su traza (la regla `stop_perforado` se
  escribe «…el stop provisional de la posición…», con `datos.provisional`) y en sus
  razones; `levels.stop_provisional` en la decisión; la fila, el repaso, la
  creación (`stop_provisional` en la respuesta de `POST /api/portfolio/positions`)
  y los correos también.
- **Cómo se distingue**: columna nueva `positions.stop_provisional` (migración
  0011, aditiva: ninguna fila se toca). Los lotes nuevos la llevan (True el
  provisional; False medido, tecleado o fijado con «Fijar stop»). Los guardados
  antes (NULL) se deducen del valor: es provisional si es exactamente el punto
  medio de su clase desde su coste, con la rejilla o con `round(…, 4)`. La
  deducción sola no basta a partir de ahora, por eso la columna: un stop medido o
  fijado a mano que caiga justo en el punto medio (16,5 % en acciones, la
  distancia de una acción de volatilidad media) se leería como provisional. Para
  los ya guardados el riesgo es ese mismo, acotado: un stop medido al abrir justo
  en el 16,5 % pasa a provisional y se recalcula (se ve: la fila lo marca y ofrece
  «Fijar stop»).

**M3: lo que depende de la cartera, con la de ahora (decisión de Victor, 30 nov).**
La lista del día se cachea 6 h —puntuar el universo es lo caro— y se calculaba con
la cartera y el efectivo de entonces; Hoy decía qué había cambiado
(`lista_desfasada`) y remitía a «Actualizar». Ahora, al servirla —vigente, recién
calculada o la caducada de `vencida=aceptar`—, `signals.con_la_cartera_de_ahora`
recalcula:

- la decisión de cada posición que tienes ahora o que la lista daba por tuya
  (`decisiones_con_la_cartera_de_ahora`: `_decision_segura`, la de `_today`, con el
  precio y la puntuación de la señal; el calendario de resultados solo si alguna
  dejó de ser tuya);
- la lista corta y su tamaño (`_lista_corta_dimensionada`) con tus posiciones y tu
  efectivo de ahora: una idea comprada después deja de serlo, una posición cerrada
  vuelve a la lista, y el efectivo anotado mueve el tamaño en la misma visita.

Coste: una lectura de la cartera y del efectivo, una decisión por posición y el
tamaño de la lista corta; nada del universo se vuelve a puntuar ni a descargar. Solo si
la lista se puntuó sin calendario de resultados se pregunta otra vez por él y se deciden
de nuevo las filas que lo esperaban, con su precio y su puntuación (`docs/MOTOR.md`). Lo
congelado no cambia: las instantáneas del día se toman al calcular la lista
(`_today`). El repaso de `/api/portfolio` (`repaso.senales`: Inicio, Mi cartera, la
ficha, la vigilancia) y «Pregúntale a la IA» leen las mismas decisiones
recalculadas. `lista_desfasada`, `huella_cartera`, `huella_de_cartera` y
`cambios_de_cartera` se retiraron (contrato: la respuesta de `/api/signals/today`
ya no trae `lista_desfasada`; el frontend dejó de pintar su aviso).

## Contribución al riesgo: `portfolio_risk.contribucion_al_riesgo`

Descomposición de Euler de la volatilidad (anualizada, retornos diarios en fechas
comunes, ventana de dos años):

```
σ_p          = √(wᵀ Σ w)
marginal_i   = (Σw)_i / σ_p
componente_i = w_i · marginal_i        (suman σ_p)
%_i          = componente_i / σ_p      (suman 100 %)
```

Por posición: peso, volatilidad, contribución %, marginal, correlación y beta con
la cartera, beta frente a SPY si su serie está, **riesgo por unidad de peso** (>1:
aporta más riesgo que dinero), sector, industria y moneda. Concentración: top 3
por capital frente a top 3 por riesgo.

Una posición sin histórico suficiente queda **DESCONOCIDA**: se quita la más corta
hasta que el tramo común alcanza el mínimo, y el total dice qué fracción del peso
describe («el riesgo real es mayor que el medido, no igual»).

**Clústeres** (`clusters_de_riesgo`), modulares y con criterios objetivos:
sector, industria, moneda, correlación medida ≥ 0,70 (enlace simple,
`sizing.agrupar_por_correlacion`) y beta ≥ 1,3. Cada uno con su peso y su
contribución. No es un modelo de factores y no lo finge. El de sector sirve en `etiqueta` el
nombre de la fuente («Health Care»), como `sector` en cada posición, en la exposición y en el
riesgo abierto por grupo: la pantalla lo escribe en español con la tabla de `etiquetas.SECTORES`,
y los textos del backend (la nota de la exposición, los avisos del riesgo abierto, los recortes
del tamaño) ya lo traen escrito así (decisión de Victor, 30 nov).

**Una sola correlación.** La del tope al añadir una idea y la de «se mueve con X» salen de la
misma matriz (`oportunidad.correlaciones_por_fecha`): cada pareja, sobre las fechas que
comparten en el último año, con 20 retornos como mínimo. Emparejando por posición en la lista,
un histórico una sesión más viejo bajaba la de QQQ y NVDA de 0,74 a −0,12 y dejaba comprar un
10 % donde el tope era un 1,3 %.

`riesgo_de_anadir` simula la idea nueva al peso que propone el motor (reescalando
el resto): volatilidad antes y después, su contribución y su correlación.

API: `GET /api/portfolio/contribucion?descargar=`. El análisis de empresa incluye
la sección `riesgo` (lo que aporta si la tienes; lo que aportaría si no). Sin
ninguna posición abierta, `/contribucion` y `/riesgo` responden `disponible: false`
con `sin_posiciones: true`, y Cartera no ofrece descargar el histórico de nada; con
posiciones sin precio no llevan esa marca, porque reintentar puede traerlo.

## Coste de oportunidad: `analysis/coste_de_oportunidad.py` + `app/oportunidad.py`

No dice «vende X y compra Y». Concluye una de cinco:

| Veredicto | Cuándo |
|---|---|
| `NO_ACCION` | la señal de la idea no es de compra |
| `COMPRAR_CON_EFECTIVO` | el efectivo cubre el tamaño permitido |
| `REVISAR_PARA_FINANCIAR` | una posición es claramente peor, por más del umbral y los costes — candidata a **revisión**, no orden de venta |
| `NO_TRADE` | nada actual es claramente peor, o no cabe (y se cita el límite) |
| `INDETERMINADO` | falta un dato que decide: el efectivo (si no cabe con el efectivo desconocido, se dice que es una conclusión del supuesto) |

**Entradas, sin inventar ninguna.** Un saldo de 0 en cualquier moneda no necesita tipo de
cambio. Tamaño máximo del dimensionador de siempre
(cartera abierta, confianza de la idea como entrada declarada). Efectivo
anotado por el usuario (`POST /api/portfolio/efectivo`, migración 0008; sin anotar =
desconocido). Cuenta lo que ya se sabía en la fecha de la decisión: un saldo fechado antes
**y anotado antes** (`registrado_en`); entre esos, manda el saldo más reciente (`as_of`), no
la última fila, y con el mismo `as_of` la anotación posterior corrige a la anterior. Un
`as_of` de solo día es el saldo de ese día UTC, no su medianoche: el de hoy (o el de mañana en
UTC, que es el hoy de quien está al este) vale ahora y el de un día pasado, su último instante; uno con hora unos minutos adelantado (reloj de quien llama) se
guarda como ahora. Las posiciones, con la misma idea (decisión de Victor, 30 nov; migración
0012): un lote cuenta si estaba comprado (`opened_at`) **y anotado** (`registrado_en`) en la
fecha de la decisión (`contexto_cartera.lote_abierto_en`); uno anotado antes de la columna entra
por su fecha de compra, como antes, y la reconstrucción lo dice (`lotes_sin_registro`). El POST
del efectivo responde `vigente` y, si un saldo más reciente sigue mandando, una
`nota` que lo dice. La pantalla de efectivo usa la misma regla. Otra moneda se convierte con
el último tipo que ya se conocía en la fecha de la decisión (`punto_en_el_tiempo`: el del
mismo día no, FRED lo publica después), nunca con uno posterior; sin ninguno, el
efectivo es desconocido; con uno de más de 7 días (`fx.DIAS_FRESCO`) se convierte igual
pero el estado es `viejo` y la nota de Hoy dice su fecha. El veredicto de la ficha y de
«Evaluar idea» dice lo mismo (`aviso_efectivo`): con el efectivo anotado pero sin tipo a esa
fecha no pide «Anota tu efectivo», y con un tipo viejo lo advierte. Las posiciones del capital, igual:
las abiertas en esa fecha (también las cerradas después), al último cierre conocido si la
cotización es posterior (o, al reconstruir el pasado, si hoy no hay cotización; en vivo,
sin cotización la posición queda fuera y nombrada), y convertidas con el mismo tipo que el efectivo.
Con alguna posición abierta sin valorar, el efectivo anotado **no se suma** (como en Hoy, base
`invertido_parcial`), el veredicto nombra siempre las posiciones que faltan (con efectivo anotado
o sin él, una vez y solo si hubo tamaño) y avisa de que los topes por sector y correlación no
las cuentan mientras las valoradas pesan de más: el tamaño puede quedarse corto o pasarse. Sin
ninguna valorada no hay nada que pese de más y el tamaño es una cota superior. Es la misma frase
que el `aviso_cartera` de Hoy (`sizing.aviso_cartera_parcial`). Un tope de correlación o de
volatilidad que no se pudo aplicar llega también al veredicto de la ficha («Tope por
correlación. …», como en el panel de Hoy); sin ninguna pareja que comprobar (la cartera vacía o
nada valorado) el dimensionador lo marca «no aplica» (`aplicado: null`, `no_aplica: true`; decisión
de Victor del 30 nov): no hay aviso en el veredicto, `sizing.todos_los_limites_aplicados` no lo
cuenta en contra, y la ficha lo dice aparte, sin alarma («Tope por correlación. No aplica: una sola
posición, sin parejas que medir.»). El riesgo se mide solo sobre las posiciones con precio e histórico y
nombra las que faltan, cada una con su motivo (`aviso`); si ninguna se
pudo valorar, o la propia empresa está sin valorar, es desconocido y no «sin cartera». De cada posición, su última
lectura **congelada** que ya existía en la fecha de la decisión (una posterior no esconde la
anterior) (acción, tesis, valoración, confianza): no se reanaliza la
cartera entera; sin lectura, «analízala primero».

**Reglas visibles.**

- *Atractivo* (idea y posiciones): señal (comprar +2 … vender −3), tesis
  (intacta +1, puntos cruzados −2), valoración frente a su historia (barata +1,
  cara −1: crecimiento implícito del DCF inverso frente al crecimiento histórico,
  con márgenes de −2 / +5 pp), confianza (alta +1, baja −1), riesgo por peso > 1,5
  (−1).
- *Prioridad de revisión*: el motor ya dice soltarla (+3 vender, +2 reducir), tesis
  con puntos cruzados (+3) o sin vigilancia (+1), cara (+2), riesgo por peso > 1,2
  (+1/+2), correlación ≥ 0,70 con la idea (+1: cambiarla no duplica exposición),
  evidencia baja (+1), sobreponderada (+1).

**Anti-churn.** Mejora mínima de 3 puntos **más** un punto por cada 1 % de coste
del cambio (comisión, horquilla y deslizamiento por lado, más divisa si cambia la
moneda, más impuestos si se indica el tipo). Con plusvalía e impuestos
desconocidos se exige un punto más y se dice que el coste real es mayor. Lo
comprado hace menos de 30 días no se propone. `NO_TRADE` es una respuesta válida
y frecuente.
