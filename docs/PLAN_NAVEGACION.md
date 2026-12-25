# Plan de navegación (fase 3, ampliada)

Estado: **aprobado por Victor el 24 nov (las cuatro decisiones de abajo: sí) e implementado**
en la rama `claude/great-goodall-0k3gv0` (ver «Cómo quedó» al final). Maqueta navegable de las
cuatro pantallas clave: https://claude.ai/artifact/92HRFFRVxe7aakgGQz15Xj (datos de
demostración). Junto con la aprobación, Victor pidió «que las alertas de compra y venta sean
más claras»: es la sección «Avisos de compra y venta».

## Por qué

Petición del 24 nov: «para un usuario inexperto le costaría identificar cómo utilizar la
aplicación (…) hay demasiadas pestañas (…) quiero un diseño más simple en donde el usuario
logre entender fácilmente todo lo que está viendo». Lo que hay hoy:

- **15 entradas en el menú** en tres grupos (Hoy, Mercado, Acciones; siete herramientas;
  Portafolio, Cartera, Tesis, Vigilancia) y **11 pestañas en la ficha** de una empresa.
  Nada dice por dónde empezar.
- **La primera carga del día bloquea Hoy**: sin lista vigente en caché (6 h), la pantalla
  se queda en «Puntuando el universo…» mientras `/api/signals/today` descarga hasta 120
  fundamentales (`DEFAULT_FETCH_BUDGET`), un par de minutos con los límites gratuitos.
- Lo mismo aparece en dos sitios (exposición por sector y concentración en Portafolio y en
  Cartera; dos DCF con supuestos distintos) y las cifras técnicas no se explican.

## Principios del rediseño

1. **Una pantalla de inicio que contesta tres preguntas**: ¿pasa algo con lo mío?, ¿qué
   hay para invertir hoy?, ¿cómo está el mercado? Todo lo demás está a un toque.
2. **Primero la frase, después la cifra.** Cada veredicto empieza con una frase en
   lenguaje claro («Buena empresa frente a su sector, pero su precio va a la baja…»); la
   traza de reglas y los números siguen ahí, debajo. Los términos (stop, PER, momentum)
   llevan su explicación del glosario (`docs/GLOSARIO.md`).
3. **Nada bloquea.** Cada tarjeta carga por su cuenta y dice su estado; la puntuación del
   universo va en segundo plano con una barra de progreso.
4. **Las reglas de siempre no cambian**: ausente ≠ cero, UNKNOWN nunca es PASS, cada cifra
   con fuente y fecha, lo calculado y lo de la IA separados y etiquetados, sin precios
   objetivo. El rediseño no toca ninguna regla de decisión ni ningún umbral.

## Menú nuevo: de 15 entradas a 3 (+ avanzadas)

| Nuevo | Ruta | Qué contiene | Viene de |
|---|---|---|---|
| **Inicio** | `/` | Guía de tres pasos (se oculta), progreso del análisis, avisos urgentes (stop perforado, tesis rota), mercado en tres cifras, tu cartera en una línea por posición, las 3 mejores ideas (acciones / ETFs), «Pregúntale a la IA», próximos resultados y noticias | Hoy (cabecera, recuentos, «Mi cartera», panel de stops), Mercado (resumen) |
| **Explorar acciones y ETFs** | `/explorar` | Selector Acciones · ETFs. Acciones: la lista completa de Hoy con filtros por señal (Ideas de compra, Vigilar, Evitar, Todas), mercado y búsqueda; debajo, «Cómo se repartió el tamaño» y «Lo que NO comprar», plegados; y «Buscar con mis propios criterios», plegado. ETFs: recomendación, comparador y solapamiento | Hoy (lista), Screener, Multifactor, ETFs |
| **Ficha de empresa** | `/empresa/:symbol` | Cuatro pestañas (abajo) | Acciones (`/ticker/:symbol`) |
| **Mi cartera** | `/cartera` | Sub-pestañas Posiciones · Riesgo · Tesis y vigilancia (3.1 y 3.2; un solo bloque de exposición por sector y uno de concentración) | Portafolio, Cartera, Tesis, Vigilancia |
| **Herramientas avanzadas** | `/avanzado/…` | Mercado completo, Señales y backtest, Valoración DCF completa, Calendario de resultados, Noticias. Con el subtítulo «explora; no decide» y la nota «La decisión de compra sale de Explorar › Ideas de compra» (3.4) | Mercado, Señales, Valoración, Resultados, Noticias |

En el móvil, el menú pasa a una barra inferior con cuatro botones: Inicio, Explorar,
Cartera y Más (avanzadas). La búsqueda de empresa o ETF está arriba en todas las pantallas.

### Ficha de empresa: de 11 pestañas a 4

| Pestaña nueva | Qué junta |
|---|---|
| **Resumen** | «Qué dice la app» en una frase (veredicto, confianza y qué lo cambiaría), gráfico con su media de 200 sesiones, «Lo que comprueba la app» (la traza de `decision.py` resumida, con enlace a la completa), aviso de tesis rota y cuatro cifras clave explicadas. Botones: «Explícamelo con IA», «Avisarme si…», «Anotar una compra» |
| **Números** | Fundamentales, Salud y riesgo, Calidad de beneficios |
| **Valoración** | Resumen del DCF (un rango bajista · base · alcista) y «Abrir el análisis completo» (3.3) |
| **Novedades** | Qué cambió, Resultados vs expectativas, Filings y noticias de la empresa |
| *Más detalle (enlace)* | Informe completo, Opciones, Decisiones y replay |

Cómo quedó (fase B):

- La pestaña va en la URL: `?pestana=resumen|numeros|valoracion|novedades|detalle`, o el nombre
  de una sección (`salud`, `filings`…). Acepta también los once identificadores de antes; la
  tabla de traducción es `PESTANAS_VIEJAS` en `frontend/src/lib/pestanasFicha.ts` (con
  `pestanaNueva()` para las redirecciones). Números abre Fundamentales; Novedades, «Qué cambió»
  (que congela al abrirse, como antes); «Más detalle» no abre nada hasta elegir. «Qué cambió»
  solo se abre con una pulsación en la ficha: volver con «atrás», recargar o abrir un enlace
  con `?pestana=novedades` (o `cambios`) abre Novedades sin abrir ninguna parte, porque lo
  montaba solo y volvía a congelar sin que nadie lo pidiera (revisión 14).
- «Qué dice la app» lee el análisis con `GET /api/empresa/{s}/analisis?congelar=false` (el
  parámetro ya existía): abrir la ficha no congela instantáneas. La frase sale de la traza del
  motor (`frontend/src/lib/queDiceLaApp.ts`), probada contra decisiones reales de `decide()`
  (`frontend/src/test/fixtures/decisiones_motor.json`, exportadas por el backend).
- «Explícamelo con IA» (solo con la IA encendida) abre «Más detalle › Informe completo» y pide
  su narrativa una vez. Los términos se explican con `components/Termino.tsx`, con las
  definiciones en `frontend/src/lib/glosario.ts`.
- La cabecera no dice «hoy» de lo que pasó ayer: el cambio va rotulado «sobre el cierre
  anterior» y el máximo y el mínimo, «En la sesión del 23 dic 2026», con el día de Nueva York.
  El retraso de la fuente («~15 min») solo sale si la cotización tiene menos de 60 minutos.

### Redirecciones (las rutas viejas siguen funcionando)

| Ruta vieja | Va a |
|---|---|
| `/hoy` | `/` |
| `/dashboard` | `/avanzado/mercado` |
| `/ticker`, `/ticker/:symbol` | `/explorar`, `/empresa/:symbol` (la pestaña vieja se traduce a la nueva) |
| `/screener`, `/multifactor` | `/explorar?filtros=simples`, `/explorar?filtros=factores` |
| `/etfs` | `/explorar?tipo=etfs` |
| `/portafolio` | `/cartera` |
| `/tesis`, `/vigilancia` | `/cartera?pestana=tesis` |
| `/senales`, `/valoracion`, `/resultados`, `/noticias` | `/avanzado/senales`, `/avanzado/valoracion`, `/avanzado/resultados`, `/avanzado/noticias` |

**Lo que se mira en Explorar también va en la dirección** (`frontend/src/lib/vistaDeLaLista.ts`):
`?mercado=`, `?vista=` (`ideas`, `comprar`, `vigilar`, `evitar`, `cartera`, `todas`), `?sector=` y
`?buscar=`; en ETFs, `?simbolos=`. Con la vista en el estado de la pantalla, entrar en una ficha y
pulsar «Atrás» volvía siempre al S&P 500: para mirar diez empresas canadienses había que elegir
Canadá diez veces. Mercado y vista son un paso de «Atrás»; el sector y la búsqueda no, porque se
recorrería lo escrito letra a letra. Con una búsqueda o un sector, «Mejores ideas» pasa a «Todas»:
la lista corta no se filtra. Un mercado o una vista que no existen abren los de siempre. «Atrás» no
recupera la fila que estaba desplegada.

## La primera carga, sin bloquear

1. **Inicio no espera a la lista.** Mercado, cartera, avisos de stop y calendario son
   peticiones aparte y se pintan en cuanto llegan; la tarjeta de ideas dice su propio
   estado.
2. **Lista anterior mientras se recalcula.** Si hay una lista guardada pero caducada (más
   de 6 h), se sirve al momento con su antigüedad («lista de hace 9 h; actualizando…») y la
   nueva la sustituye al llegar. Contrato: `/api/signals/today` acepta `vencida=aceptar`
   y devuelve la copia de `get_vencido` con `estado: "viejo"` y `antiguedad_segundos`, sin
   congelar instantáneas nuevas (una lista servida es la decisión de cuando se calculó,
   como ya hace la caché). Sin copia, 404 y la pantalla espera a la normal.
3. **Primera vez de todas** (sin ninguna lista): la primera pasada usa un presupuesto
   menor, para enseñar resultados en segundos, y las pasadas automáticas que ya existen
   (`MAX_PASADAS_AUTO`) completan el resto con la barra «312 de 502 empresas». Una lista
   parcial no congela instantáneas: la decisión del día sale de la primera que cubre el
   mercado sin datos viejos (revisión 14, `docs/DECISION_REPLAY.md`). Tampoco cubre el mercado una lista
   con empresas que las fuentes no pudieron dar (`fallidas`): las pasadas las
   reintentan hasta el tope, y la línea de progreso dice cuántas quedan sin analizar por
   un fallo y, en Explorar, que la decisión de hoy aún no se registra (revisión 15).
4. **La lista en memoria envejece.** El hook guarda cuándo se calculó cada lista, no su
   edad: pasadas 6 h (la vigencia de la caché del backend) se enseña como vieja, con su
   edad al día, aunque no venga de la copia caducada (revisión 14). La cabecera de
   Explorar («Calculado hace…») usa esa misma fecha y se repinta cada minuto, como la
   línea de progreso, el precio de cada stop y el «nada urgente» del repaso, que pasado
   un minuto lleva su edad (revisión 15).
5. **Lo comprobado en Inicio y en Mi cartera, también.** Con la página abierta desde las 9:35
   y KO caída por debajo de su límite, a las 14:05 seguía «Nada urgente». Pasado un minuto
   (`REVALIDAR_TRAS_MS`, lo que vive una cotización), «nada urgente», «ninguna necesita
   atención» y los precios de las alertas dicen cuándo se comprobaron («comprobado hace 3 h»).
   Al volver a la pestaña o a la ventana, la cartera y las alertas se piden solas si tienen más
   de un minuto; las tesis, si tienen más de 30, porque salen de cuentas trimestrales. El botón
   «Volver a comprobar» hace lo mismo a mano, en todos los bloques a la vista, y reintenta lo que
   falló. Lo que se ve sigue activo mientras llega lo nuevo (`revalidar` en
   `lib/useDato.ts`; `refrescar` es para cuando algo ha cambiado): si no, el clic con que se
   vuelve a la ventana caía en un botón que acababa de apagarse. Con la pantalla a la vista no
   se repite sola, porque cada comprobación gasta cuota de cotizaciones (`lib/alVolver.ts`).

## La IA

- Se mantienen los botones de IA que ya hay por pantalla (informe, «qué cambió», noticias,
  señales), con el mismo nombre en todas: «Explícamelo con IA».
- **Nuevo, opcional (fase D):** «Pregúntale a la IA» en Inicio. Endpoint
  `POST /api/ia/preguntar` que manda a Claude la pregunta junto con lo ya calculado del día
  (lista, cartera, mercado) y nada más; enseña el coste estimado antes de enviar
  (`CosteEstimado`) y la respuesta sale aparte con la etiqueta «IA». Sin clave, el bloque
  explica cómo añadirla en vez de desaparecer.

## Endpoints afectados

- `/api/signals/today`: parámetro nuevo `vencida` (arriba; el contrato, en `docs/MOTOR.md`).
- `/api/stocks/{s}/valuation/dcf` y `/api/stocks/{s}/valuation/defaults`: alias obsoletos
  durante una versión (3.3, hecho); la ficha pasa a `/api/valuation/{s}` y el módulo abre con
  `?simbolo=` (`rutaValoracion`, `components/valoracion/ruta.ts`; la redirección de
  `/valoracion` a `/avanzado/valoracion` debe conservar la consulta). El `dcf` de
  `/api/deep-dive/{s}` pasa a la forma del módulo (`escenarios`, `rango_global`, `entradas`).
- `/api/ia/preguntar`: nuevo, solo en la fase D.
- Ningún otro endpoint cambia: las pantallas nuevas reúnen los que ya existen.

## Tests y golden master

- **Golden master:** no cambia. No se toca ninguna regla, umbral ni cálculo; en 3.3 el
  golden `dcf_ficha` debe seguir dando igual.
- **Frontend:** se reescriben `Layout.test.tsx` (menú) y las pruebas que navegan por ruta
  (`cargas.test.tsx`, `VigilanciaPage.test.tsx`); un test por redirección; tests de Inicio
  (cada tarjeta carga sola, avisos, guía que se oculta y se recuerda), de Explorar
  (filtros por señal) y de la ficha (cada pestaña vieja encuentra su sitio). Los tests de
  los componentes que se reutilizan siguen valiendo.
- **Backend:** tests de `vencida=aceptar` en `test_today.py` (sirve la copia con su edad,
  no congela, 404 sin copia).
- **Capturas:** `frontend/scripts/capturas.ts` cambia sus rutas; se conservan las guardas
  (sin desbordes ni textos partidos a 390 px).

## Orden de trabajo

| Fase | Qué | Se puede revisar con |
|---|---|---|
| A | Menú nuevo, redirecciones, Inicio con las tarjetas que ya existen, carga sin bloqueo | Capturas de Inicio a tres anchos |
| B | Ficha en cuatro pestañas y frases en lenguaje claro con glosario | Capturas de la ficha |
| C | Explorar (lista, filtros, ETFs) y Mi cartera (3.1, 3.2) | Capturas y tests de redirección |
| D | «Pregúntale a la IA» y el DCF único (3.3) | Tests del endpoint y golden `dcf_ficha` |

## Decisiones para Victor (respondidas el 24 nov: sí a las cuatro)

1. ¿Apruebas el menú de tres entradas más «Herramientas avanzadas» y la ficha en cuatro
   pestañas? **Sí.**
2. ¿Se puede servir la lista anterior, con su antigüedad, mientras se recalcula? **Sí.**
3. «Pregúntale a la IA» libre (endpoint nuevo, gasta API): ¿sí, o bastan los botones de IA
   de cada pantalla? **Sí.**
4. El DCF único (3.3): ¿entra en este rediseño o después? **En este.**

## Avisos de compra y venta

Cada idea y cada posición dice UNA cosa que hacer (`frontend/src/lib/avisos.ts`, pintada por
`components/AvisoDeAccion.tsx`): comprar, comprar sin sitio («Buena idea, pero hoy no cabe en tu
cartera»), esperar, evitar, vender, reducir, mantener, sin comprobar (verbo «Revisar») o, desde
el 30 nov, revisar la tesis (`revisar_tesis`, también «Revisar»: una posición que sería «Mantener»
con su tesis vigente invalidada, con el motivo de la tesis; decisión de Victor). Verbo
grande con icono y color (nunca solo color), una frase y las cifras para actuar. Las frases salen
solo de lo que ya decide el motor (acción, niveles, traza, `cambiaria`, peso final, recortes y
repaso del stop): ninguna regla ni umbral nuevo. Sin precio nunca es «mantener»; tampoco, con
repaso o sin él, con un precio viejo o con la regla del stop sin evaluar: es «Revisar». «Para
vender» cuenta los mismos avisos que el panel, por construcción. Una empresa de la lista pide su
aviso a `avisoDeLaFila` (su fila, su tarjeta de idea, el recuento «sin sitio»): con su stop si ya
la tienes y su tamaño si está en la lista corta. Con `shortlist.sin_hueco_de_riesgo` (la cartera
que ya tienes supera sola el objetivo de volatilidad), las que califican fuera de la lista corta
tampoco caben: «Sin sitio», no «Comprar» (revisión 14).

Revisión 15: la bandera solo se afirma con la cartera medida sobre el capital; sin efectivo
anotado es `null` y las ideas dicen «Tamaño sin calcular… anota tu efectivo», nunca «vende algo
antes» (costuras H5). La ficha avisa con lo mismo que la tarjeta desde la que se llega: con el
repaso del stop de su posición (`repaso`, el de Inicio y Mi cartera) y con el tamaño de su coste
de oportunidad («No cabe» → «Sin sitio»; INDETERMINADO → sin tamaño), y no escribe «ni ha
llegado a tu stop» si el repaso lo da por perforado o sin comprobar (costuras H1 y H4). En
Inicio, la tarjeta de idea y «Tu cartera» leen el mismo repaso (costuras H3). La cabecera cuenta
como ideas de compra solo las que siguen siéndolo: una que ya tienes no (costuras H6). «Lo que NO
comprar» pide también `avisoDeLaFila` (costuras H7). Explorar agrupa aparte las posiciones del
mercado que una lista parcial aún no ha puntuado («Aún sin puntuar en…») y las que no se pudieron
puntuar («Sin puntuar en…», con su motivo): no son «de fuera» (costuras H2).

Dos cosas que el aviso no calla. Si no hay clave para el calendario de resultados
(`sin_calendario`), la compra lo advierte: podrían ser mañana. Si el calendario ha fallado, la
compra pasa a «Esperar» y lo dice (`aplazada_por_calendario`); Inicio y Explorar cuentan arriba
cuántas esperan, en vez de «hoy ninguna empresa cumple» (`comprasAplazadas`). Y de lo que ya no cotiza —comprado,
excluido o suspendido— dice «No ha vuelto a cotizar desde el…», no que fallaran las fuentes: si no
lo tienes, que hoy no se puede comprar; si lo tienes, «Revisar», o «Vender» con el stop perforado.

## Cómo quedó

| Pieza | Commit | Notas |
|---|---|---|
| Menú, rutas, redirecciones, Inicio, Explorar, Avanzado | `d4779c6`, `93bdc88`, `0705045`, `c837d14` | Rutas en `lib/rutas.ts`; las viejas redirigen con su consulta |
| Avisos de compra y venta | `5e1e03a` | En Explorar e Inicio |
| Carga sin bloqueo | `2b49c66` | `vencida=aceptar`, `useListaDiaria`, `ProgresoAnalisis`; el presupuesto de descargas cuenta también EDGAR |
| Mi cartera (3.1, 3.2) | `10ac2d2` | Posiciones · Riesgo · Tesis y vigilancia; se borran las cuatro páginas viejas |
| Un solo DCF (3.3) | `c5a9806` | Comparación de supuestos en `docs/VALORACION.md`, «Un solo DCF» |
| Pregúntale a la IA | `da31da5` | `POST /api/ia/preguntar` y `/coste` |
| Ficha en cuatro pestañas | `0fe65c2` | Pestañas viejas → nuevas en `lib/pestanasFicha.ts`; «Qué dice la app» con el mismo aviso que Inicio |

Explorar › Acciones, «Ideas de la app» (se titulaba «Hoy»): filtros Mejores ideas, Todas las que
califican, Vigilar, Evitar, Mi cartera y Todas; «Cómo se repartió el tamaño» y «Lo que NO comprar»,
plegados (el del tamaño se abre solo si hay un límite sin comprobar o una cartera sin valorar, y su
resumen lo dice). Controles de 44 px a 390 px.

Diferencia con el plan: Inicio no tiene «las 3 mejores ideas en ETFs» porque la app no tiene un
universo de ETFs que puntuar; la pestaña ETFs explica qué es un ETF y lleva al comparador con los
que escriba el usuario (`/explorar?tipo=etfs&simbolos=…`).
