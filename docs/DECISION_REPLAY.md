# Decision Replay, «Qué cambió» y atribución

Tres preguntas comparten la misma pieza: **¿qué sabía el sistema cuando decidió?**,
**¿qué cambió desde la última vez?** y **¿por qué decidió esto?** Las tres se
contestan con un documento congelado, versionado y comparable: el análisis de
empresa.

## Las piezas

| Pieza | Archivo | Qué hace |
|---|---|---|
| Regla común anti-anticipación | `backend/app/punto_en_el_tiempo.py` | `disponible_en(publicado, decision, obtenido_en)` → True / False / None; lo descargado durante el propio cálculo cuenta hasta `MARGEN_DE_DESCARGA` después: la cotización y la puntuación de pares (`descargado_a_tiempo`, fechadas al descargarlas) y el desempate por `obtenido_en` (la barra o el filing de hoy). Lo que trae una respuesta descargada (un titular, una observación de FRED), con `en_la_mano` (sin fecha, solo si la respuesta se descargó a tiempo), y una ventana que acaba en la decisión, con `en_ventana` (30 nov). Lo que se puede quitar (un punto de tesis), con `existia_en` (creado ya y sin quitar todavía). El análisis, la congelación (`anomalias_temporales`) y el replay usan la misma regla |
| Análisis de empresa | `backend/app/analisis_empresa.py` | Reúne precio, EDGAR con linaje, DCF inverso, tesis, noticias, señal, posición, decisión, riesgo, calidad, expectativas, confianza y coste de oportunidad |
| Traza de reglas | `backend/app/analysis/decision.py` | Cada decisión trae `reglas` (resultado, valor, umbral, papel) y `cambiaria` |
| Congelar y reproducir | `backend/app/snapshots.py` | `congelar_analisis`, `anterior_comparable`, `reproducir` |
| Diff material | `backend/app/analysis/cambios.py` | `comparar(anterior, actual)` con `MATERIALIDAD` |
| Confianza por evidencia | `backend/app/analysis/confianza.py` | 10 factores, regla de agregación escrita |
| API | `backend/app/routers/empresa.py`, `routers/snapshots.py` | `GET /api/empresa/{s}/analisis` (su `cambios.decision` sirve `umbrales_puntuacion_antes` y `umbrales_puntuacion_ahora`, los de cada traza, para escribir cada lado de la puntuación), `/historial` (con los `thresholds` de la puntuación y, en cada fila, los `umbrales_puntuacion` de su propia traza, para escribirla de su lado), `/cambios/{id}`, `/materialidad`; `GET /api/snapshots/{id}/replay` |

## El registro: `DecisionSnapshot`, el mismo de siempre

No hay tabla nueva. El análisis se congela en `decision_snapshots` —inmutable por
ORM, triggers de SQLite (migración 0004) y huella SHA-256— con:

- `origen = "analisis:HH:MM:SS"` (la lista diaria sigue siendo `hoy:<mercado>`);
- `contexto = {esquema: 2, analisis, reglas, huella_material}`.

**Cuándo se crea una instantánea nueva.** La lista diaria congela la *primera*
decisión del día (es un experimento de forward testing), y solo de una lista que
cubre el mercado entero (`complete`: nada pendiente y nada que las fuentes no
pudieran dar; las empresas que ninguna fuente tiene no lo impiden). Las pasadas
parciales del arranque (40 o 120 de 502, `useListaDiaria`) no congelan nada y lo
dicen en `instantaneas.sin_congelar`: puntuaban el segundo sector contra una
parte de sí mismo y lo que decían «evitar» era lo peor de 40, no de 502, y como
la primera instantánea del día gana, ninguna pasada posterior lo corregía
(revisión 14). Tampoco congela una lista con empresas que una fuente caída o sin
cuota no pudo dar (`fallidas`, `signals._fallo_de_las_fuentes`): con EDGAR dando
503 y Finnhub sin cuota para un sector entero, la lista salía `complete` y
«evitar» salía de 442 empresas en vez de 502; FE quedaba congelado como «evitar»
y, al volver las fuentes el mismo día, la lista entera decía A (revisión 15, H1).
«No la tengo» no se arregla reintentando; una caída, sí. Un día sin lista
completa no tiene instantánea de la lista, y Explorar lo dice junto a la
cobertura parcial («La decisión de hoy aún no se registra en el historial…»). El análisis de empresa
se congela cuando cambia algo **material**: otra acción, otro resultado en alguna
regla, un filing nuevo, la tesis editada, otro estado de calidad, de riesgo o de
expectativas. Si solo se movió el precio, no: diez aperturas de la misma empresa
en una tarde no son diez decisiones. Al día siguiente siempre hay instantánea del día.

**Cuándo NO se congela aunque se pida.** Si el análisis no tiene precio (ni
cotización ni último cierre) ni estados financieros —un error de tecleo, «AAPLL»,
o una caída de todas las fuentes—, se devuelve pero no se guarda: una instantánea
es inmutable, y la de algo que quizá no existe no se podría borrar nunca. Se
decide con lo que el análisis ya trae, sin volver a preguntar a las fuentes
(`analisis_empresa.sin_ningun_dato`). La respuesta lo dice en `sin_congelar`
(`None` si se congeló o no se pidió), distinguiendo «ninguna fuente lo tiene» de
«no respondieron». Basta el precio o los estados para que se congele (VACIA, solo
con estados de EDGAR, se congela). `./start.sh validar` lo cuenta como UNKNOWN.

`evaluar_instantaneas.py` sigue midiendo solo **afirmaciones** (comprar, vender,
reducir, evitar): un «mantener» se congela para poder reconstruirlo, pero no es
una apuesta.

## La regla anti-anticipación

```
information_available_at <= decision_timestamp
```

En el replay (`proteccion_anticipacion.regla`) la API la da en palabras, porque
se enseña en pantalla: «cada dato estaba disponible antes del momento de la
decisión».

Un solo helper, usado por el análisis, el replay, las expectativas y el backtest.
Tres respuestas:

- **True / False** cuando se puede decidir;
- **None** cuando no se puede probar: un dato sin fecha, o un dato fechado por
  DÍA (EDGAR) el mismo día de una decisión con hora. Un 8-K «del 12» pudo llegar
  a las 21:00; a las 14:35 no se conocía. Solo cuenta si el sistema lo obtuvo
  antes (`obtenido_en`).

Las barras diarias pasan por `barra_disponible`: el cierre de un día no existe
hasta la tarde, así que la barra del mismo día de una decisión con hora solo
entra si el histórico se descargó antes (en vivo, sí; en un análisis a una fecha
pasada, no).

Cada sección del análisis la aplica: un análisis a una fecha pasada no ve
cotizaciones, ejercicios o trimestres publicados después, tesis creadas o
editadas después (si se editó, su texto de entonces es **desconocido**: no se
enseña el de hoy), posiciones abiertas después, señales de listas posteriores ni
backtests ejecutados después. Y de los anteriores, solo uno que midió las reglas de
ahora (`rule_backtest.vigencia`, decisión de Victor del 30 nov): uno medido con la
regla anterior no calibra, ni en vivo ni en un análisis a una fecha pasada.

Desde el 30 nov (decisión de Victor), tampoco **titulares** ni **tipos de cambio**
posteriores, que eran los dos sitios que aún leían el reloj de la máquina:

- Las noticias se piden con `hasta` (el día del análisis; Finnhub `to`) cuando el
  análisis es de una fecha pasada, y la tesis las mira en los 14 días que acaban en
  `ahora` (`punto_en_el_tiempo.en_ventana`). Antes la fuente devolvía los 14 días de
  hoy, todos posteriores: se tiraban, y el punto de noticias de la tesis se quedaba
  sin un titular que mirar. Un titular sin fecha solo cuenta si la lista se descargó a
  tiempo (`en_la_mano`): en vivo sí, en una reconstrucción no.
- El tipo de cambio y su serie (`fx.tipo_desde_observaciones`, `fx.conocidos_en`,
  `_fx_completo(…, ahora=)`) usan solo las observaciones de FRED que ya se conocían en
  `ahora`; la del mismo día, solo si la serie se descargó antes. Antes, `contexto_cartera`
  pedía la serie sin el momento y la servía hasta hoy.

En vivo nada cambia: la petición de noticias es la misma (sin `hasta`, la misma
entrada de caché) y el tipo, la misma observación. El golden, que congela el reloj,
sale igual.

Y desde la decisión 20 de Victor (30 nov), lo que dependía de lo que tú anotas o quitas:

- **Lotes anotados después** (migración 0012). Un lote cuenta en `ahora` si estaba
  comprado (`opened_at`, que escribes tú) **y anotado** (`registrado_en`, que pone la app)
  y sin cerrar: `contexto_cartera.lote_abierto_en`, la misma regla para la posición que
  decide y para la cartera del riesgo y del coste de oportunidad. Antes bastaba la fecha de
  compra, y un lote anotado hoy con fecha de hace un mes entraba en la reconstrucción de
  ayer. Los anotados antes de la columna (NULL) entran como antes, por su fecha de compra,
  y la reconstrucción lo dice en la posición: `lotes_sin_registro` y `aviso_registro`
  (solo al reconstruir; sin la clave, la posición es la de siempre).
- **Puntos de tesis quitados** (migración 0013). Quitar uno lo marca con su fecha
  (`borrado_en`) en vez de borrar la fila; la tesis, las expectativas y el registro leen sus
  puntos con `analisis_empresa.puntos_de_la_tesis`: los creados ya y sin quitar todavía en
  `ahora` (`punto_en_el_tiempo.existia_en`). Antes un punto quitado desaparecía también de
  las reconstrucciones de cuando existía. Los quitados antes de la 0013 no dejaron rastro.

Queda sin rastro lo que se sigue borrando o editando en su sitio: una posición borrada, una
tesis borrada (sus puntos sí quedan marcados) y el stop subido con «Fijar stop», que una
reconstrucción lee con el valor de hoy.

## El replay

`reproducir(snap)` solo lee la instantánea:

1. Recorre `marcas` (cada dato fechado del documento: qué es, cuándo se publicó,
   cuándo se obtuvo) y **retira** lo fechado después de la decisión, listándolo.
2. Declara `no_congelado` (secciones que no existían en esa versión del esquema)
   e `incompletas` (secciones que entonces eran desconocidas). Nunca rellena con
   datos de hoy.
3. Comprueba la huella.

Una instantánea de la lista diaria (esquema 1) se reproduce también, pero dice que
solo congeló la señal, el precio y el tamaño.

## La atribución: la traza del propio motor

`decide()` no suma puntos: es una lista de reglas con prioridad y la primera que
se cumple decide. Por eso la atribución es su traza, no un segundo sistema:

```
comprar → vigilar
«Precio ≥ media de 200 sesiones + 2 %»: cumple (110.00 frente a 101.14) → no cumple (99.00 frente a 100.66)
papel: puntuacion_favorable  decide → a_favor   (sigue cumpliendo; ya no basta)
```

Una decisión «Sin datos» tiene una traza de una sola regla («Precio y puntuación
válidos») y el resto no se evalúa, así que el cruce no tiene con qué comparar. La
explicación dice entonces qué faltaba (su `faltan`) y, si ahora sí hay datos, las
reglas que deciden y antes no se evaluaron:

```
sin_datos → vigilar
Antes no había una puntuación válida («Precio y puntuación válidos»: no cumple) y el motor no podía decidir. Ahora la acción sale de sus reglas:
«Puntuación ≥ +0,35»: no se evaluaba → cumple (+0,60 frente a +0,35).
«Precio ≥ media de 200 sesiones + 2 %»: no se evaluaba → no cumple (92,00 frente a 96,68).
```

Con posición y ninguna regla de venta cumplida no hay ninguna que decida (todas
son `evaluada`) y la acción es la de por defecto, «Mantener». La explicación
acababa entonces en «Ahora la acción sale de sus reglas:» sin nada detrás
(revisión 13); ahora dice que no se cumple ninguna y enseña las evaluadas, con su
resultado. Si alguna quedó «desconocido» (sin stop, sin media de 200 sesiones),
no se escribe «no se cumple ninguna», sino que ninguna se cumple con lo que se
pudo comprobar:

```
sin_datos → mantener
Antes no había una puntuación válida (…) y el motor no podía decidir. Ahora decide el motor, no se cumple ninguna de sus reglas y queda la acción por defecto:
«Puntuación ≤ -0,35»: no se evaluaba → no cumple (+0,10 frente a -0,35).
«Precio en o bajo el stop de la posición»: no se evaluaba → no cumple (110,00 frente a 80,00).
«Precio ≤ media de 200 sesiones − 1 %»: no se evaluaba → no cumple (110,00 frente a 99,00).
```

`cambiaria` lista, para cada acción alternativa, las condiciones con su umbral y
la distancia actual (en puntos o en %). Sale de los mismos umbrales que deciden.

Se comprobó contra la versión anterior del motor con 60 000 casos aleatorios: la
acción, las razones, los niveles y los disparadores son idénticos.

## Materialidad

`MATERIALIDAD` (en `cambios.py`) fija, por métrica, si el umbral es absoluto
(0,01 = 1 pp en una fracción) o relativo (0,03 = 3 %). Viaja versionado en cada
diff y se puede sobrescribir por llamada. La aparición o la pérdida de un dato se
enseñan siempre: perder un dato es un deterioro, no un «sin cambios».

La tesis se lee en cuatro listas —confirmados, deteriorados, invalidaciones,
riesgos nuevos— y, si entre los dos análisis se resolvió un evento de resultados,
incorpora su impacto en la tesis marcado como **trimestral**: la vigilancia de la
tesis mira ratios anuales y un trimestre que cruza el umbral llega antes por ahí.

El resumen en prosa por IA es opcional (`POST /api/empresa/{s}/cambios/resumen-ia`),
recibe solo el diff y va marcado como generado por IA.

## Confianza por evidencia

No es convicción: mide si hay base para decidir. Diez factores (completitud,
frescura del precio y de los fundamentales, contraste entre proveedores,
histórico, sensibilidad de la valoración al WACC, distancia a los umbrales,
reglas sin evaluar, resultados inminentes, validación de las reglas). Regla:
algún crítico → BAJA; ≥3 débiles o desconocidos → BAJA; 1–2 → MEDIA; ninguno →
ALTA. Un factor desconocido cuenta como débil.

El dimensionador la usa como entrada **declarada**: evidencia baja = mitad del
peso bruto, visible en `controles` y en los recortes (`FACTOR_EVIDENCIA_BAJA`,
dentro de la versión de reglas).
