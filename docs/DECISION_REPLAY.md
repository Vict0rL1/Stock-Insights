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

El análisis lleva algunas claves solo cuando aplican, y por eso `ESQUEMA` sigue en 2 (una
instantánea sin ellas se compara igual):

| Clave | Cuándo está |
|---|---|
| `desdoblamientos` | La acción se ha desdoblado alguna vez: los que se conocían al congelar |
| `fundamentales.nota_escala` | El BPA y las acciones no son los del filing tal cual, o no se sabe si deberían serlo |
| `fundamentales.desdoblamientos_sin_comprobar` | No se pudo consultar si hubo alguno: el BPA va como se presentó |
| `fundamentales.crecimiento_5a.motivos` | Al último ejercicio le falta una partida (o el BPA va sin escala), y sin ella no hay crecimiento que dar |
| `valoracion.pe.motivo`, `valoracion.pe.nota` | No hay PER, o lo hay sin haber podido comprobar que la acción que cotiza sea la de las cuentas (`docs/VALORACION.md`) |
| `mercado.precio.ya_no_cotiza` | El último cruce tiene más de diez días |
| `calendario_sin_consultar` | Por qué no se pudo mirar el calendario: `resultados_proximos` en `null` no quiere decir que no presente. Si fue un fallo, la compra va aplazada (`decision.aplazada_por_calendario`) |

**Cuándo se crea una instantánea nueva.** La lista diaria congela la *primera*
decisión del día (es un experimento de forward testing), y solo de una lista que
cubre el mercado entero (`complete`: nada pendiente y nada que las fuentes no
pudieran dar; las empresas que ninguna fuente tiene no lo impiden). Las pasadas
parciales del arranque (40 o 120 de 502, `useListaDiaria`) no congelan nada y lo
dicen en `instantaneas.sin_congelar`: puntuaban el segundo sector contra una
parte de sí mismo y lo que decían «evitar» era lo peor de 40, no de 502, y como
la primera instantánea del día gana, ninguna pasada posterior lo corregía
(revisión 14). Tampoco congela una lista con empresas que una fuente caída o sin
cuota no pudo dar, sus cuentas o su precio (`fallidas`, `router.fallo_de_las_fuentes`):
con EDGAR dando 503 y Finnhub sin cuota para un sector entero, la lista salía `complete`
y «evitar» salía de 442 empresas en vez de 502; FE quedaba congelado como «evitar»
y, al volver las fuentes el mismo día, la lista entera decía A (revisión 15, H1).
«No la tengo» no se arregla reintentando; una caída, sí. Un día sin lista
completa no tiene instantánea de la lista, y Explorar lo dice junto a la
cobertura parcial («La decisión de hoy aún no se registra en el historial…»).

**Un día decidido con datos viejos tampoco se guarda** (`signals._registrar_el_dia`): el
registro mide si la app acierta, y es mejor un hueco. Son tres casos, con la lista
completa y servida igual:

| Lo que falta | Por qué no vale para el registro |
|---|---|
| Las cuentas al día | EDGAR no contesta y se puntúa con la última copia, de hasta una semana (decisión de Victor, 25 dic). Igual si las viejas son las de Finnhub o Yahoo, de donde salen las canadienses que no están en EDGAR |
| El calendario de resultados | Todas las compras van aplazadas: el día constaba registrado sin ellas |
| Precios actuales | Yahoo no contesta y las compras de ese bloque no pasan de «Vigilar». Basta con un sector |

Se registra con la primera lista del día que se calcule con lo que faltaba, y mientras
tanto `sin_congelar` dice qué es. **Una o dos empresas sueltas** no son una fuente caída
(hacen falta tres, `FALLOS_SEGUIDOS`): el día se registra sin esas filas. Con una bastaba
para dejar sin registro el mercado entero los seis días que dura su copia.

**Agotar el tope propio de llamadas** tampoco es una caída: puntuar espera a que se
recupere, hasta 70 s por pasada (`app/cuota.py`), en vez de tirar de la copia de ayer.
Solo si la fuente venía contestando: una caída también agota el tope, con sus reintentos.

**Con el día ya registrado** la primera decisión de cada empresa gana, como siempre: sin
calendario entra lo que no depende de él, y con cuentas o precios viejos, solo una venta
tuya que salga de un precio de ahora (stop perforado o tendencia perdida).

El análisis de empresa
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

### Cómo se mide lo que pasó después

`scripts/evaluar_instantaneas.py` (una vez al día, por `cron`) mide solo **afirmaciones**
(comprar, vender, reducir, evitar): un «mantener» se congela para poder reconstruirlo,
pero no es una apuesta. Añade una fila de resultado por instantánea abierta; una cuenta
cerrada (stop, objetivo u horizonte) no se vuelve a medir.

- **Con el precio que se vio.** Los cierres van sin ajustar por dividendos y llevados a
  la escala del día de la instantánea con los desdoblamientos posteriores
  (`detalle.factor` y `detalle.desdoblamiento`). NFLX, congelada antes de su 10×1, se
  cerraba al día siguiente como «stop, −90 %»; y MO «tocaba» el stop por los dividendos
  cobrados después.
- **Solo con cierres terminados** (las 16:00 de Nueva York y 20 minutos; en cripto, el
  fin del día UTC). A las 10:00, 89,5 con el stop en 90 cerraba la cuenta aunque el día
  acabara en 96.
- **El horizonte se cierra cuando la serie llega hasta él**, no cuando llega el
  calendario: una copia de hace seis días no ve un desplome posterior.
- **Si las escalas no cuadran, no se mide**: cuando el precio congelado se separa más de
  1,4 veces de los cierres de esos días (`snapshots.ESCALA_MAXIMA`), el resultado es
  `sin_datos` con su motivo.

Pide como mucho un histórico al día por símbolo con instantánea abierta, y solo si la
copia guardada no llega al último cierre.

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

Los desdoblamientos sí entran todos, también los posteriores a `ahora`: el histórico de
precios viene ya reescrito con ellos, y llevar las cuentas a su misma escala no es mirar el
futuro. Y el perfil de hoy no dice nada de entonces, así que si la acción que cotiza es la
de las cuentas queda sin comprobar, con el aviso de que el perfil es de otra fecha.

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
  las reconstrucciones de cuando existía. Los quitados antes de la 0013 no dejaron rastro
  en la tesis; la regla que ya estuviera capturada en una expectativa sale en la lectura de
  un día pasado y no en la de hoy (`docs/EXPECTATION_TRACKING.md`).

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

Al añadir la traza se comprobó contra el motor que no la tenía con 60 000 casos
aleatorios: la acción, las razones, los niveles y los disparadores eran idénticos.

## Materialidad

`MATERIALIDAD` (en `cambios.py`) fija, por métrica, si el umbral es absoluto
(0,01 = 1 pp en una fracción) o relativo (0,03 = 3 %). Viaja versionado en cada
diff y se puede sobrescribir por llamada. La aparición o la pérdida de un dato se
enseñan siempre: perder un dato es un deterioro, no un «sin cambios».

**Un desdoblamiento no es un cambio.** El precio y el BPA del análisis anterior se
comparan en la escala de ahora: un 25×1 no es «el BPA cayó un 96 %». Cada BPA congelado va
en la escala del día en que se presentó, o en la del último desdoblamiento que aquel
análisis ya tenía aplicado, y las dos cosas están en la propia instantánea, también en las
antiguas. Si entre los dos análisis hay cuentas nuevas y no se pudo consultar si la acción
se desdobló, la fila del BPA es de tipo `no_comparable`, con su `nota`, y no se cuenta en
`materiales`. Un precio que se mueve más de 1,2 veces sin poder consultarlo se enseña y se
cuenta, con una `nota` que avisa de que puede ser un desdoblamiento.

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
ALTA. Un factor desconocido cuenta como débil. Sin poder consultar el calendario, el
de los resultados es «desconocido», y su regla no se cuenta otra vez entre las que
quedaron sin evaluar: un calendario caído es un punto débil, no dos.

El dimensionador la usa como entrada **declarada**: evidencia baja = mitad del
peso bruto, visible en `controles` y en los recortes (`FACTOR_EVIDENCIA_BAJA`,
dentro de la versión de reglas).
