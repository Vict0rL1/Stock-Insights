# La cartera y las tesis

Qué cuenta la app de lo que tienes: el seguimiento de las tesis, cómo se anota una compra,
el recorrido, la concentración y el estrés. El riesgo por posición y el coste de oportunidad, en
`PORTFOLIO_RISK.md`.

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
| **`crecimiento`** | Un CAGR, hasta cinco años atrás, que acaba en el último ejercicio publicado | Igual de sólido, más lento en reaccionar |
| **`noticia`** | Palabras clave en titulares | **Busca palabras, no entiende** |

El tercero se declara en cada resultado, en la API y en pantalla: dará falsos
positivos (la palabra puede referirse a otra empresa del titular) y se perderá lo
que venga dicho de otra forma — «revisión voluntaria del producto» no contiene
«recall». Es una red de arrastre gruesa, no vigilancia, y la diferencia con un
umbral de margen es enorme y no se ve. Una palabra de hasta cuatro letras
(`thesis_watch.LETRAS_DE_UNA_CORTA`) se busca entera, con su plural y sus formas
inglesas en -ed e -ing: «SEC» saltaba con «second quarter» y con «sector». Una más
larga, también al principio de otra: «investiga» encuentra «investigará».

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

**Un ratio sin lectura tampoco es «no cruzado».** Con el patrimonio negativo, el ROE y la
deuda/capital cambian de signo: ABBV pasó de 20,19 veces a −20,64, el punto «> 3» decía que
no se había cruzado y la tesis volvía sola a «intacta» justo al empeorar. Un punto de
**deuda/capital por encima de X** con patrimonio cero o negativo cuenta como **cruzado**: es
peor que cualquier umbral, y sin comprobar la posición perdía el «Revisar» (decisión de
Victor, 25 dic; `thesis_watch.PEOR_SIN_LECTURA`). Va sin cifra y con el porqué. Uno de
deuda/capital por debajo de X, uno de ROE, o uno de ROIC con el capital invertido no positivo
quedan sin comprobar con ese motivo (`sin_lectura` en los ratios de `fundamentals.py`). Y si
alguno de los cuatro últimos ejercicios no tiene lectura, el punto va
sin `serie` ni `tendencia`: los años que quedan se saltan justo el peor. Lo mismo un
crecimiento cuyo último ejercicio no trae la partida: queda sin comprobar, en vez de medirse
hasta el último año que la tuviera. El del BPA lleva todos los ejercicios a la misma escala,
y si no se pudo consultar si la acción se ha desdoblado, tampoco se mide.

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
salir mal y una temeraria puede salir bien. Tras un desdoblamiento, el precio de
entonces se enseña en la escala de hoy y se dice (`aviso_escala`): sin eso, el 10×1 de
NFLX era una caída del 90 %. Si no se pudo comprobar si lo hubo, también se dice. El
precio congelado no se toca: sigue en `contexto.precio`.

**La tesis enlazada tiene que ser de la misma empresa** (422 si no): sus puntos se
comprueban con las cuentas de la decisión, y con la de otra quedaban congelados cruces
que no eran suyos en un registro que no se corrige. «BRK.B» y «BRK-B» son la misma; GOOG y
GOOGL, no.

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

## Anotar una compra, una venta, y borrar la que fue un error

**La compra lleva su fecha** (`opened_at`; vacía, ahora). Todo lo que se mide desde que
compraste sale de ella: el coste en dólares, con el tipo de cambio de ese día; el límite de
pérdida, con la volatilidad que se conocía entonces; y el recorrido. Cuando el formulario
no la pedía, 100 acciones canadienses de hace 250 días ganaban 276 USD en vez de perder 614.
Una fecha futura es un 422, y una anterior a 1970 también: tecleando «26», el campo entrega
el año 0026 y lo da por bueno.

**Escribe lo que dice el extracto, aunque sea de antes de un desdoblamiento.** Cinco NVDA a 900
de mayo de 2024 se guardan como 50 a 90, y `aviso_desdoblamiento` lo cuenta. Hay brokers que ya
enseñan la compra ajustada, así que no se supone: se compara con el precio de aquel día, y si no
casa con ninguna de las dos escalas se guarda como la escribiste y se dice.

**La misma compra dos veces pide confirmación.** Misma empresa, cantidad y precio, abiertas casi
a la vez: 409 con `codigo: posicion_duplicada`, y la pantalla ofrece «Anotarla igualmente»
(`confirmar_duplicado`). Vale también con las dos peticiones a la vez.

**La venta puede ser de una parte y de otro día** (`POST /api/portfolio/positions/{id}/close` con
`exit_price` y, si hace falta, `quantity` y `closed_at`). Una parcial parte el lote: lo vendido
queda en una fila cerrada y el resto sigue abierto con su coste, su stop y sus fechas; `restante`
dice cuántas quedan. Vender no se bloquea por no poder comprobar un desdoblamiento: se guarda, se
dice, y su stop deja de mandar vender. Las cerradas se enseñan en la escala de hoy mientras se
guarde la lista de desdoblamientos de esa acción; después, como se anotaron, que es el mismo
dinero.

**Límite.** Una venta con fecha pasada no guarda cuándo se anotó: una reconstrucción entre esas
dos fechas la da ya por vendida.

**«Borrar (anotada por error)»**, en las abiertas y en las cerradas
(`DELETE /api/portfolio/positions/{id}`), quita el lote como si no se hubiera anotado:
también del realizado y del recorrido. No es una venta: un lote de 100 cerrado a 104 por
error dejaba para siempre una ganancia que nunca existió. Si la compra era buena y lo que
estaba mal era la venta, hay que volver a anotar la compra.

**Fijar un stop en o por encima del último precio pregunta antes**, y si se insiste el
servidor lo rechaza (409) cuando la cotización vale. 736 por 73,6 con la acción a 93,59 deja la
fila perforada desde el primer momento, y un stop fijado no se baja
(`PORTFOLIO_RISK.md`, «El stop guardado, como se lee»).

### Todo se lee en la escala de acciones de hoy

El precio viene reescrito con cada desdoblamiento y lo que anotaste, no: diez NVDA a 397,70 son
hoy cien a 39,77, y salían con un −64,6 %, «perforado» y «vende». Se ajusta AL LEER y la fila no se
toca: `contexto_cartera.leer_lotes` para las posiciones, `vigilancia.condicion_de_hoy` para las
alertas y `contexto_cartera.senal_de_hoy` para el precio de una lista guardada. Vale desde las 9:30
de Nueva York del día del desdoblamiento, y cuenta desde que se ANOTÓ el lote (`registrado_en`).

- **Una escisión no es un desdoblamiento.** Yahoo las apunta en la misma columna. El coste y el
  stop sí se dividen (el precio bajó), pero las acciones son las mismas: son dos factores,
  `factor_desde` y `factor_de_acciones_desde`. Con uno solo, cien Corteva eran 666,5 y al vender las
  cien quedaban 566,5. La fila pide comprobar las acciones: en un canje sí cambian, y no se sabe a
  cuántas.
- **No poder comprobarlo se dice.** Con Yahoo caído, un lote anotado antes de la última apertura
  lleva `desdoblamientos_sin_comprobar`: «por encima» pasa a «sin comprobar», un perforado sigue
  avisando con la duda al lado (Inicio, Mi cartera, Explorar, el correo y la pregunta a la IA), y
  fijar un stop es un 503. Tras dos fallos seguidos no se vuelve a preguntar en 15 minutos.
- **Un lote que no dice cuándo se anotó** (de antes de la columna y con un día tecleado) se lee con
  el stop más alto de los posibles y se marca `escala_dudosa`.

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
calculado solo sobre las posiciones abiertas ese día **y el anterior**, cada lote
con el peso de lo que valía el día anterior. Una que
entra o sale no aporta retorno el día del movimiento. El índice no se entera de
compras ni de ventas, así que su drawdown es lo que de verdad hizo el mercado.

| | Antes | Ahora |
|---|---|---|
| Peor caída vivida | −11,8 % (la venta) | **−5,1 %** (mercado) |
| Fechas | alrededor de la venta | un episodio real |

(Medido entonces, con la primera versión del índice.)

Con eso aparece gratis un número que no existía: el **rendimiento sin contar
aportes ni ventas**, que es el único comparable con un índice.

### Cinco decisiones más que deciden si la curva miente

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
4. **Lo invertido va al cambio del día de cada compra.** Con el de cada día, 100 RY.TO
   oscilaban entre 8.494 y 10.364 USD sin comprar ni vender.
5. **El valor no lleva dividendos y el rendimiento sí.** Yahoo resta de todo el histórico
   los dividendos posteriores: 1.000 KO compradas a 57,61 «valían» 52.972 el mismo día. El
   valor usa el cierre de cada día; el rendimiento y la peor caída los cuentan como
   reinvertidos. Las dos cosas se dicen bajo el gráfico.

## Del análisis por acción al análisis de cartera

Ocho análisis buenos de ocho empresas no son un análisis de la cartera. La
diferencia no es de agregación: es que las preguntas cambian. «¿Es buena esta
empresa?» y «¿qué le pasa a mi dinero si el mercado se gira?» se contestan con
datos distintos, y la segunda no se deduce de ocho respuestas a la primera.

El motor está en `backend/app/analysis/portfolio_risk.py`, lo sirve
`GET /api/portfolio/riesgo` y se ve en **Mi cartera › Riesgo**.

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

**Los fondos que un ETF lleva dentro se abren un nivel** (`etfs.composicion_abierta`): VFV.TO es
100 % VOO, y sin abrirlo no compartía nada con SPY. El que además tienes tú cuenta como doble vía.
**Una canadiense se reconoce con el ticker de Nueva York y con el de Toronto**, solo las del mercado
Canadá de la app: BMO y BMO.TO son la misma; IAG.TO es iA Financial, no IAMGOLD, y T.TO es Telus.
Lo que no se pudo leer de un fondo se nombra con su peso: un «ninguna posición se solapa» sin decir
que falta el 40 % de la cartera no vale.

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

Una posición cuenta en una crisis solo si su histórico la cubre **entera**, con diez
días de margen en cada extremo (`MARGEN_EXTREMOS_DIAS`). Bastaban veinte sesiones
sueltas, y con una acción de Visa, que salió a bolsa en marzo de 2008, la caída de toda la
cartera se medía desde entonces: −45 % en vez de −55 %, y decía que la cubría entera.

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
  décadas para enterarse del cierre de ayer. Esa copia vale para el estrés y para
  Opciones; medir cómo salió una decisión (`docs/DECISION_REPLAY.md`) pide una nueva si
  la que hay no llega al último cierre.

De los dos cierres de cada barra (`docs/DATOS.md`), el estrés y Opciones miden con
`close`, el rendimiento total. Contra un precio o un stop guardados se compara
`close_sin_dividendos`: con el otro, MO «tocaba» un stop de 42,31 sin haber bajado de
43,42. La respuesta trae además sus `splits`, porque su escala es la de esa descarga.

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
