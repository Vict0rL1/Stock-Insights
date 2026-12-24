# La IA: qué hace y qué no

Claude explica lo que la app ya calculó y extrae hechos con su cita de los reportes. No decide, no
estima y no se llama sola: cada llamada la pides tú y ves antes lo que cuesta. Sin clave, todo lo
demás funciona igual.

## Papel del LLM

En Señales, Claude tiene exactamente dos funciones, y **emitir la señal no es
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

## Activarlo

Pon `ANTHROPIC_API_KEY` en `.env` (se saca en
https://console.anthropic.com/settings/keys) y reinicia con `./start.sh`. El
pie de la barra lateral dice **IA activa** con el modelo en uso, o **IA apagada**
tachado si falta la clave.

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
uno de esos botones. La interpretación de una noticia y «Pregúntale a la IA» se
guardan por la huella de la consulta: repetirla no vuelve a cobrar, y pulsar dos
veces a la vez paga una sola llamada (`llm.base.una_a_la_vez`).

**La salida va acotada, y una respuesta a medias no se sirve.** El tope son 8.000
tokens por respuesta y 16.000 en la extracción de un reporte
(`llm/anthropic_provider.py`), y cuenta también lo que el modelo piensa antes de
escribir. Si la respuesta se corta, llega vacía o no termina, es un error que dice lo
gastado (`llm.base.RespuestaInservible`) y no se guarda: una noticia interpretada
hasta «…lo que NO dice es» se enseñaba como entera y se quedaba en la caché para
siempre. En el sentimiento de Señales, el factor queda sin dato.

## «Pregúntale a la IA» (`POST /api/ia/preguntar`)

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
| La ficha (`simbolo`) | su fila de la lista y su último análisis congelado, sin el «objetivo» de los niveles; junto al BPA va su nota de escala (`nota_escala`: si la acción se desdobló, o si no se pudo consultar) y junto al PER, por qué falta o qué no se pudo comprobar de él; si la fila sale de la lista caducada, el bloque hereda su estado y va VIEJO | la del análisis (la de la lista, si va VIEJO) |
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
  el coste estimado (`coste_estimado`, la misma tarifa que Resultados, en
  `app/llm/coste.py`) y los datos que se pasarían. Supone 3.000 tokens de salida,
  porque lo que el modelo piensa también se cobra: es un supuesto sin medir, y la
  estimación lo dice. El bloque lo pide al montarse, porque las sugerencias envían al
  tocarlas.
- **Sin `ANTHROPIC_API_KEY`:** las dos rutas responden **503** con cómo
  añadirla; el bloque lo explica (`.env`, `./start.sh`) en vez de desaparecer.
  Un fallo del modelo es un 502 con su motivo. Si el modelo (y su respaldo)
  declinan, el `detail` dice además lo gastado en los intentos declinados
  (`llm.base.ModeloDeclino`, `coste.coste_declinado`: tokens de cada intento a la
  tarifa de su modelo, «como mucho» si alguno declinó antes de escribir; sin
  recuento, que pudo cobrarse) y que repetir vuelve a gastar (revisión 15). Lo mismo
  si la respuesta se corta o llega vacía.
- **Caché:** la respuesta se guarda en `llm_outputs` (`kind = pregunta_ia`) por
  la huella de lo que la define (`pregunta_ia._huella`): el modelo, las
  instrucciones, la pregunta, el día de la consulta y, de cada bloque, su fuente,
  la fecha del dato, su estado, su nota y su texto (de la cartera, sus filas con
  cada precio y su fecha en vez del texto, que dice la edad de un precio viejo
  contra el reloj); no la hora de la consulta ni los «hace X» del prompt, que la
  hacían acertar solo dentro del mismo minuto. La
  misma pregunta con los mismos datos, el mismo día, no vuelve a cobrar; la
  respuesta guardada dice cuándo se generó.

## Reportes trimestrales: extracción con el API de Claude

### Lo que NO se puede analizar, dicho primero

**Las transcripciones de earnings calls no están disponibles.** El endpoint de
transcripciones de Finnhub es de pago y la SEC no las publica, porque la llamada
es un acto voluntario de la empresa y no un documento registrado. No se analizan
y la app lo dice en pantalla, en vez de sustituirlas en silencio por otra cosa y
dejar que el rótulo sugiera algo que no ha pasado.

Lo que sí llega, gratis, desde EDGAR:

- **10-Q y 10-K** — el MD&A es donde la dirección explica el trimestre con sus
  propias palabras, y los factores de riesgo son la lista que sus abogados
  consideran material. Es el mismo lenguaje de la dirección que se compara entre
  trimestres.
- **8-K** — el comunicado de resultados viaja como anexo y suele traer el
  guidance con cifras, que en el 10-Q solo aparece en prosa. Solo se ofrecen los de
  resultados (Item 2.02), no el de un cambio de directivos, y se lee el anexo
  EX-99.1, que se busca en el índice del filing: el documento principal es una
  portada sin cifras, y analizarla acababa en «la empresa no da previsiones». Si no
  se encuentra el anexo, es un 422 que lo dice y enlaza el índice, sin llamar al
  modelo. El formato de ese índice no se ha podido comprobar contra EDGAR
  (`TODO.md`).

### Se extraen hechos. La garantía es el esquema, no el prompt

El esquema de salida **no tiene ningún campo donde quepa una recomendación**. No
hay `accion`, ni `valoracion`, ni `precio_objetivo`. Un modelo no puede
recomendar comprar en un JSON que no tiene sitio para decirlo, y eso es más
fuerte que pedirlo por favor en el system prompt (que también se pide, y hay un
test que comprueba las dos cosas).

Los campos son fijos —`resumen`, `guidance`, `riesgos`, `temas`— y el esquema
Pydantic viaja en la petición (`output_config.format`), así que la restricción se
aplica **en la generación**: no hay JSON mal formado que parchear ni campos que
aparezcan un trimestre y falten al siguiente. Para un análisis que existe para
compararse consigo mismo en el tiempo, esa garantía es el requisito. La app mira
primero si la respuesta terminó y la valida después: una extracción cortada por
longitud, o que no cumple el esquema, es un 503 con su motivo y lo gastado.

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

«Analizar» son dos llamadas como mucho. La primera lee el documento. La segunda —la
comparación— recibe **los dos JSON, no los dos documentos**: cuesta una fracción y,
sobre todo, es auditable, porque sus entradas están guardadas y se pueden volver a
leer. Si la segunda falla, la extracción ya está guardada.

**Con qué se compara.** Con el reporte analizado inmediatamente anterior del mismo
tipo: un 8-K, con otro 8-K; un 10-Q o un 10-K, entre sí. El 10-Q y el 8-K de un mismo
trimestre salen con días de diferencia, y comparados todo parecía nuevo. Un 8-K solo
sirve de «anterior» si consta que se leyó su comunicado
(`verificacion.documento = "comunicado"`); los que se analizaron por su portada no
cuentan, no se ofrecen para comparar (se pagaría una comparación con nada) y se pueden volver a
analizar. Una comparación guardada deja de enseñarse si el reporte se releyó después.

**La comparación se puede pedir aparte**, para quien analizó primero el último reporte:

- `GET /api/earnings/{symbol}/comparar?accession_no=` dice con cuál se compararía
  (`contra`) y cuánto costaría, sin llamar al modelo; 409 si no hay anterior;
- `POST /api/earnings/{symbol}/comparar` (`{accession_no}`) compara dos ya analizados
  con una sola llamada, sin releer ningún documento. Sin anterior, o si el modelo
  falla, responde `disponible: false` con el motivo en `nota`.

Las dos dan 404 si el reporte no está analizado y 503 sin `ANTHROPIC_API_KEY`.

Al modelo se le pide lo que sabe hacer: alinear lenguaje, para que «presiones en
la cadena de suministro» y «restricciones de suministro» cuenten como el mismo
tema en vez de como uno que desaparece y otro que aparece. **La resta la hace
Python**, sobre los puntos medios de los rangos, y solo cuando los dos trimestres
dan cifras. Sin números no hay variación que calcular, y estimarla sería inventar
la parte más citable del análisis.

### El LLM no se llama solo, y el coste se ve antes

`GET /api/earnings/{symbol}/coste` cuenta los tokens con `count_tokens` y da el
coste estimado **sin llamar al modelo** (supone 4.000 tokens de salida). Un 10-Q
largo cuesta bastante más que uno corto, y eso hay que saberlo antes, no en la factura.

Sin `ANTHROPIC_API_KEY`, `coste` y `analizar` responden **503 con el motivo**,
antes de descargar nada de EDGAR. La lista de reportes y el historial de los ya
analizados no necesitan la IA; la pantalla avisa arriba de que la extracción la hace la
IA y desactiva «Ver qué costaría» y «Comparar con el anterior».

**Lo pagado se puede releer.** Cada fila analizada tiene «Ver análisis», que no gasta
nada: también con la IA apagada, con EDGAR caído o si el reporte ya no sale en la lista
de la SEC. Lo sirve `GET /api/earnings/{symbol}`: cada extracción lleva
`comparable_con` (el reporte con el que se puede comparar, o `null`), y cada
comparación, `disponible`, `contra` (`null` en las guardadas antes de anotarlo) y
`nota`; `disclaimer` va una vez, para todos.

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

El final se busca igual: la sección acaba en el primer rótulo de cierre que empieza
línea, no en una remisión («…is discussed under "Item 3. Quantitative…"»), que cortaba
el MD&A antes de la liquidez y de las previsiones; si ninguno empieza línea, en el
último. Las líneas salen de las etiquetas de bloque del HTML: los saltos de línea del
fuente no cuentan (salvo en un documento de texto o con `<pre>`).

Una sección que no se encuentra **se declara ausente**. Devolver «lo que había
alrededor de donde debería estar» sería inventar la estructura del documento.

### Todo enlaza a su fuente

Cada análisis se guarda por el **número de acceso** de la SEC —el identificador
que no se reutiliza jamás— y lleva la URL del documento. Un análisis de
resultados sin su documento es una opinión anónima sobre una empresa; con él,
cualquiera puede ir a comprobarlo; en un 8-K, la URL es la del anexo que se leyó. Un
filing se analiza una vez: la SEC no reescribe documentos, publica enmiendas con su
propio número.
