# Valoración e informe de una empresa

El informe completo y el módulo de valoración: rangos con sus supuestos, nunca un precio
objetivo.

## El informe completo

En la ficha, **Más detalle (avanzado) › Informe completo**.

Deep dive por empresa que reúne negocio, crecimiento, márgenes, deuda, caja,
valoración, riesgos, catalizadores y una lectura conjunta. **Todo se calcula a
partir de datos** (EDGAR + precios cacheados); la narrativa en prosa es un
botón aparte, opcional, y va etiquetada como IA.

La pieza que no existía en ningún otro sitio de la app es **valoración frente
a su propia historia**: series de P/E, P/B y rentabilidad por FCF reconstruidas mes a mes
con disciplina point-in-time (cada punto usa el ejercicio que ya estaba
publicado en esa fecha), y el percentil donde cae el múltiplo actual dentro de
su propio rango. Responde a "¿está cara o barata frente a sí
misma?", que suele informar más que compararla con el mercado. Cada múltiplo dice
desde cuándo hay historia (`desde` y `hasta`, «15 observaciones desde el 22 oct
2025») y `years_covered` es lo medido, no lo pedido: EDGAR da como mucho ocho
ejercicios, y una empresa con quince meses en bolsa se rotulaba «10 años».

Los precios de esa serie son los que hubo, sin restarles los dividendos repartidos
después, como en los backtests (`close_sin_dividendos`; `docs/MOTOR.md`,
«Point-in-time de verdad»): con ellos restados, Verizon parecía hoy cara frente a su
historia (percentil 89; con el cierre de verdad, 62). Si Yahoo solo dejó en la caché
los ajustados, `caveats` lo avisa.

Va con dos advertencias que el módulo no esconde: los múltiplos usan el BPA
anual publicado (no TTM trimestral), así que la serie es más rugosa que la de
un terminal profesional; y **cotizar barato frente a su historia no implica
estar infravalorada** — una empresa en declive estructural se abarata de forma
permanente. Esa es la trampa de valor clásica, y la app la nombra.

**El crecimiento de hoy acaba en el último ejercicio.** Si ese ejercicio no trae una
partida, no hay crecimiento de esa partida y `motivos` dice por qué
(`fundamentals.growth_summary`, el mismo para el DCF y los puntos de tesis): medido
hasta el último que la tuviera, unos ingresos sin leer desde 2020 daban «crecimiento
fuerte» a favor. Los años se cuentan por las fechas de cierre, no por posiciones.

**Un ratio con el denominador negativo no tiene lectura, y eso es peor que un ratio
alto, no un dato que falta.** Con el patrimonio neto en cero o por debajo, el ROE y la
deuda/capital van sin cifra, y con el capital invertido (patrimonio más deuda menos
efectivo) en cero o por debajo, el ROIC (`sin_lectura` en cada ejercicio de
`fundamentals.derive_ratio_series`, con el motivo; la clave solo existe cuando pasa).
McDonald's, con 40 mil M de deuda y −1,8 mil M de patrimonio, salía «Deuda/capital
−22,33 (bajo)» y sin riesgos. En el informe es un riesgo alto, «Patrimonio negativo»,
la casilla dice por qué va vacía (`deuda_capital_motivo`) y no se nombra como «falta».
Con un solo ejercicio así tampoco hay tendencia del endeudamiento: los años que quedan
se saltan justo el peor. La puntuación de la lista del día aún no lo hace
(`docs/MOTOR.md`).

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
decisión (`docs/MOTOR.md`), con sus reglas y sus niveles.

## Las cuentas y el precio: la misma escala y la misma acción

Un PER o un valor por acción divide dos cifras de sitios distintos, y puede fallar de
dos maneras sin que nada lo delate.

**La escala.** El precio viene ajustado por los desdoblamientos y EDGAR da el BPA y las
acciones como se presentaron. Se llevan a la escala del precio al leerlos, con los
desdoblamientos de Yahoo (`desdoblamientos.cuentas_de_hoy`), contando desde el día en
que se presentó cada cifra, y las acciones de cada ejercicio salen de su propio 10-K
(`docs/DATOS.md`): con las del anterior, el DCF de Netflix (10×1 en noviembre de 2025)
salía entre 224 y 1.020 con el precio en 64,75; son 22,7–104. Cuando se ha ajustado algo
se dice: `nota_escala` en `GET /api/stocks/{s}/financials`, al final de `nota_supuestos`
en el módulo («…la acción se desdobló 25×1 el 6 abr 2026») y en `caveats` del informe. La
ficha y el informe la pintan junto al rango (`aviso_acciones`) y bajo las cifras clave.

Tras una **escisión** posterior a las cuentas, el beneficio y la caja del filing aún incluyen
lo que se separó: se da el valor con un aviso que lo dice, y la capitalización se contrasta con
las acciones que se presentaron, no con las llevadas a la escala del precio.

**La acción.** Un ADR reúne varias acciones ordinarias, y las del filing son las
ordinarias: PDD (1 = 4) salía con un PER de 38, y es 10. `valuation.base_de_acciones`
contrasta el precio por las acciones del filing con la capitalización del perfil, en la
misma moneda:

| Contraste | Qué se da |
|---|---|
| Se separan 1,5 veces como mucho (`MARGEN_DE_CAPITALIZACION`) | Todo. En ese margen caben un año de recompras o de ampliaciones |
| Se separan más: un ADR, otra clase de acción o una ampliación grande | Ni PER, ni rentabilidad por FCF, ni DCF, ni múltiplos históricos, y el motivo lleva las dos cifras. En el módulo es un 422, y con las acciones que escribas tú, en la escala del precio, sí valora |
| No se puede contrastar: el perfil no llegó, es de otra fecha, no trae la capitalización o la da en otra moneda | Todo, con un aviso que dice cuál de las causas fue. «No se pudo comprobar» no es «cuadra» |
| No se sabe si la acción se ha desdoblado (Yahoo no contestó, o solo queda una lista de antes de la última apertura) | Nada por acción, salvo que la capitalización cuadre con un margen de 1,2 (`SALTO_DE_ACCIONES`, que no deja pasar un 3×2): entonces vale el último ejercicio. Los anteriores no, así que tampoco hay múltiplos históricos, ni crecimiento del BPA, ni la señal «sin nuevas acciones» de Piotroski |

Con tus acciones no se contrasta nada: mandan las tuyas. En qué moneda da Finnhub la
capitalización de un ADR está sin comprobar: si no es en dólares, saldrá con el aviso, no
sin PER.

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

La búsqueda va de una caída del 50 % a un crecimiento del 60 % anual, y un descuento
que se sale dice por qué lado (`texto` en su punto: «más del 60 %», «una caída de más
del 50 %»). La nota y el resumen nombran qué descuentos se midieron y qué pide el resto:
a 120 veces el FCF se leía «46 %–58 % según la tasa que uses» cuando al 10, 11 y 12 % ni
un 60 % anual basta. «En todo el rango» se dice solo si es verdad, y la frontera con el
histórico (`wacc_de_cruce`) puede caer en un descuento sin solución por arriba.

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
es lo honesto. Se sirve cortado en cero: por debajo la muestra no pone límite, y se
escribe «hasta 34,66» en vez de «−0,34–34,66» (tampoco hay un precio negativo). El
ajuste y su R² no cambian. Cuatro guardianes lo protegen:

- **Muy pocos pares** (< 5) → no se regresa, se cae a los cuartiles crudos y se
  declara que NO están ajustados.
- **R² bajo** (< 0,30) → el ajuste no sostiene una conclusión y se dice.
- **Colinealidad** → el que más falta hacía. En un sector real las empresas buenas
  suelen crecer, así que crecimiento y calidad van de la mano; `inv()` no falla en
  ese caso, **devuelve basura**. Se comprueba el índice de condición de Belsley
  sobre las columnas escaladas, y por encima de 30 se rehúsa a ajustar.
- **Un múltiplo negativo** → si el ajuste es fiable pero el intervalo entero queda bajo
  cero, no hay `precio_implicito`, y la nota dice por qué: el objetivo se parece demasiado
  poco a sus pares. No se cae a los cuartiles crudos, que quedan para cuando el ajuste no
  es fiable: achacárselo a un ajuste con R² de 0,99 cambiaba la acción de lado.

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
| Sin acciones | 422, también si las del filing no son las de la acción que cotiza (arriba) | Valor total de la empresa en vez de por acción, también en la matriz «valor/acción» (M4) | No se precargaba |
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
  del cuerpo (`base_fcf`, `net_debt` o `shares_outstanding`, también cuando las del
  filing no son las de la acción que cotiza); el `detail` no cambia.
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
  positivo, sin FCF, sin acciones o con las de otra acción el informe no lo precarga (Victor decidió que se
  quede así), pero ya no calla: `{"disponible": false, "motivo": …}`, y el informe lo
  pinta con el enlace al módulo (`rutaValoracion`), que sí lo valora. Antes era
  `null` y la sección desaparecía.
- En la ficha, la pulsación de «Qué cambió» vale para la visita, no solo para el
  símbolo: buscar la misma empresa desde su ficha y volver «atrás» a
  `?pestana=novedades` ya no lo monta ni congela otra vez.

**El DCF de un banco avisa** (`aviso_financiera`, junto al rango en el módulo, en la
ficha y en el `dcf` del informe; solo cuando pasa). El flujo operativo de una financiera
mueve préstamos, depósitos y reservas, no caja libre, y Capital One salía «379 – 1.270»
con el precio en 170,83, tan seguro como cualquier otra. No basta con el sector: Visa y
Mastercard también lo son y su DCF tiene sentido. Lo que las separa es el balance, que en
un banco o una aseguradora no distingue el activo corriente
(`valuation.aviso_de_financiera`). No bloquea ni cambia el cálculo, y con tu propio FCF
de partida no sale. La rentabilidad por FCF, la conversión a caja y el DCF inverso de la
ficha siguen sin avisarlo.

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
son alias obsoletos durante una versión**: responden lo de siempre, con las acciones en
la escala del precio (el golden `dcf_ficha` lo congela) y, desde el 30 nov, los valores de partida llevan `moneda`,
la de los estados financieros (EDGAR la declara: solo lee hechos en USD), para
rotular el FCF y la deuda con su código; sin ella, `null` y no se supone, van marcados `deprecated` en OpenAPI y con las cabeceras
`Deprecation: true` y `Link: </api/valuation/{s}>; rel="successor-version"`, y su
aritmética es la de `app/analysis/valuation.py`. Se retiran en la siguiente. El
frontend ya no los llama. El `dcf` de `/api/deep-dive/{s}` cambió de forma: era
`{scenarios: {bear, base, bull}, …}` con un valor por escenario y ahora es
`{escenarios, rango_global, entradas}`, la misma forma que el módulo.
