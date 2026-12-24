# La interfaz: color, gráficos y formularios

Por qué los colores se llaman como se llaman, qué se aprendió dibujando los gráficos y cómo se
dice que algo se ha rechazado o ha fallado. El menú y las pantallas, en `PLAN_NAVEGACION.md`.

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

## RSI y MACD dibujados, no solo transportados

Decía la lista de pendientes: «los datos ya viajan en el API, solo falta dibujarlos». Era literal:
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

**El rango es lo que se enseña, no con lo que se calcula.** `/api/stocks/{s}/history` pide
siempre 600 barras diarias o 730 semanales, calcula las medias, el RSI y el MACD, y recorta
después. Con solo las barras del rango, el RSI de Bitcoin era 44,3 en 1Y y 21,4 (sobreventa) en
1M el mismo día, y la media de 200 no existía por debajo del año. El recorte es por fecha,
contando hacia atrás desde la última barra (`indicators.primera_barra`): contando 252 barras, el
«1Y» de una cripto, que cotiza todos los días, eran ocho meses. «YTD» arranca en el último cierre
del año anterior, que es su base, con el año de Nueva York.

**En 5Y y 10Y cada vela es una semana, y las medias también**: la leyenda dice «SMA 200 semanas»
y el pie, que la media de 200 sesiones con que la app mide la tendencia está en los rangos de un
año o menos.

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

## Formularios y errores: con qué palabras se dice que no

**Un rechazo de validación se escribe en español y nombra el campo.** 0 acciones daba «Input
should be greater than 0»; ahora, «Número de acciones: tiene que ser más de 0 (hay 0)». Lo traduce
`frontend/src/lib/validacion.ts`, uno solo para todos los formularios y para Valoración: un campo
nuevo que escriba una persona necesita su nombre en `NOMBRE_DE_CAMPO` y, si se teclea en %, estar en
`EN_PORCENTAJE`. El mensaje que ya escribió el backend en español pasa tal cual.

**Mientras se guarda no se puede enviar otra vez.** Guardar puede tardar (el histórico, el perfil
de la empresa) y dos clics a 150 ms anotaban dos lotes. El botón se desactiva y dice lo que hace
(«Anotando…»); en la compra y la venta se bloquean también los campos, para que lo que se guarda
sea lo que se ve.

**Un bloque que falla al pintarse no se lleva el menú.** `ErrorBoundary` rodea la página dentro de
`Layout`, y otra vez toda la app como última red; al cambiar de dirección vuelve a intentarlo.
