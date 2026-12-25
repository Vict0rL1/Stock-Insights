# Historial: qué se hizo y por qué

El código cita este documento: un comentario que dice «ítem 1.7», «revisión 14», «A7», «M3» o
«decisión de Victor, 30 nov» se explica en su sección de aquí. No es una lista de tareas: lo que
queda por hacer está en `TODO.md`, y cómo funciona hoy cada cosa, en el README y en los demás
documentos de `docs/`.

**De dónde viene.** Hasta el 9 de octubre de 2026 la app vivía en la rama
`claude/stock-analysis-app-nt3ge9` del repositorio `Vict0rL1/Sport-Betting`, donde sigue archivada.
Se movió aquí con todo su historial. Los identificadores de commit de este documento son los de
este repositorio.

**Lo que ya no está.** Los planes e informes cerrados (el plan de correcciones, su informe por
fases, la revisión general del 8 de octubre, la auditoría y la lista del RC1) y sus capturas se
retiraron el 24 de diciembre de 2026: describían pantallas y fallos que ya no existen. Siguen en
git: `git show 7b571c1:docs/FIX_PLAN.md`, y lo mismo con `REVISION_GENERAL.md`,
`RELEASE_CANDIDATE_AUDIT.md`, `RC1_CHECKLIST.md` e `INFORME_CORRECCIONES.md`.

## Release Candidate 1 (septiembre): que falle de forma segura

Antes de intentar demostrar que el sistema gana dinero, hay que demostrar que
falla de forma segura: que un dato ausente, corrupto o viejo produce «no sé»
en vez de una recomendación. La auditoría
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

## Fase 0 — Red de seguridad

- [x] **0.1** Tests de frontend (Vitest + Testing Library + jsdom, `npm test`) — estado: hecho · commit: `1e9e4a2` · nota: vitest 5 + jsdom 30; tests junto al código (`*.test.tsx`), también pasan por `tsc -b`.
- [x] **0.2** Integración continua (`.github/workflows/ci.yml`) — estado: hecho · commit: `d46b1f7` · nota: ESLint nuevo (recomendado, pasa limpio); ruff laxo (E9/F63/F7/F82); `tsc -b` en vez de `tsc --noEmit` (el tsconfig raíz no comprueba nada); auditorías solo informan.
- [x] **0.3** Golden master del motor (`backend/tests/golden/`) — estado: hecho · commit: `3ddd015` · nota: 9 componentes, reloj congelado con time-machine; 12 umbrales con prueba de sensibilidad; regenerar solo con visto bueno (`python -m tests.golden.generar --escribir`). Ampliado en el commit de 0.5 (veredictos largos y Hoy con cartera), comprobado que lo anterior no cambió.
- [x] **0.4** Paquete de casos extremos (`backend/tests/fixtures/extremos/`) — estado: hecho · commit: `a3973f6` · nota: 8 empresas, 5 carteras, 3 listas diarias; `tests/test_extremos.py` comprueba que cada caso provoca su rareza.
- [x] **0.5** Tests contra fugas de texto (backend y frontend) — estado: hecho · commit: `ba517e1` · nota: trinquete con PENDIENTES por ítem (backend 11, frontend 19); respuestas reales exportadas para el frontend (`python -m tests.fixtures.exportar_frontend`).
- [x] **0.6** Capturas repetibles con un solo comando — estado: hecho · commit: `a93a3d7` · nota: `cd frontend && npm run capturas -- <salida>`; 5 escenarios, 85 capturas, reloj congelado en backend y navegador.
- [x] **0.7** Grabar y reproducir respuestas reales de proveedores — estado: hecho (falta grabar con claves: **necesita a Victor**) · commit: `8a5372c` · nota: `python scripts/validar_con_datos_reales.py --grabar`; los tests de contrato se saltan hasta que haya grabaciones; la tubería está probada sobre una red simulada.
- [x] **0.8** Copia de seguridad de la base en `start.sh` — estado: hecho · commit: `8701e16` (rehecho tras la revisión, ver R7) · nota: `app/db/copia.py` (API de copia de SQLite), 10 últimas en `copias/` junto a la base; la llaman `start.sh`, `migrar()` y un `alembic upgrade` a mano.
- [x] **0.9** Repaso rápido de seguridad — estado: hecho · commit: `f198031` · nota: tipo común de ticker en 46 parámetros (6 rutas no validaban); «/api/etfs/recomendar» estaba tapada por «/{symbol}» (arreglado); CORS e historial ya limpios; host 127.0.0.1 explícito; npm audit sin avisos.

## Fase 1 — Corrección y fallos visuales (P1)

- [x] **1.1** Tokens semánticos de color mínimos + `leerToken` + test de contraste — estado: hecho · commit: `ef04f2a` · nota: 14 tokens en `index.css`; `--text-muted` = #808eab (el #7c8aa8 del plan daba 4,37:1 sobre la superficie hundida); el test lee `index.css`; los rótulos `slate-400` existentes tienen el mismo 4,37:1 → para 2.13/4.1.
- [x] **1.2** V1 · colores del gráfico de precios — estado: hecho · commit: `684c955` · nota: velas, rejilla, ejes, separadores de panel, RSI, MACD, medias y leyenda desde tokens (`leerToken`); volumen al 35 % en la quinta parte de abajo; logo con `var(--info)`; minigráficos, curva y matriz ya iban por clases invertidas (verificado en capturas). Guarda: ningún hexadecimal en `src/`. Pendiente fuera de V1: etiquetas de eje que se pisan entre paneles.
- [x] **1.3** V9 · etiquetas de IA — estado: hecho · commit: `6ce3bdd` · nota: `components/ia/ContenidoIA.tsx` (etiqueta, bloque y botón con `--ai`/`--ai-bg`) sustituye 4 copias; también la píldora «IA activa». Hermanos: `text-amber-700` (3,45:1, 10 ficheros) → `amber-800`; `text-sky-950` dejaba invisible el coste antes de gastar en IA → `sky-900`. Guardas: fondos 50/100 y textos 700–950 solo si `index.css` los invierte; nada `violet-*` suelto. Test de render con IA presente.
- [x] **1.4** V3 · «undefined %» en el reparto del tamaño — estado: hecho · commit: `a5d58c1` · nota: estado vacío «Hoy no hay candidatas que dimensionar»; campos del reparto opcionales en `types.ts`; «Ya en cartera» ya no rellena con 0. Guarda: ESLint con tipos (`restrict-template-expressions`, sin nulos en plantillas), que destapó 3 hermanos (modelo de IA, errores seguidos de alertas, precio en la barra de valoración). Trinquete: fuera la fila de `undefined`.
- [x] **1.5** V11 · contradicción en «Deuda y solidez» — estado: hecho · commit: `4fa734e` · nota: la lectura solo miraba deuda/capital y cobertura; ahora «sin datos» solo si faltan los cuatro datos de la sección, y si no dice lo que hay y nombra lo que falta. Deuda parcial dicha como en la Ronda 2 (nota y marcador compartido con Salud).
- [x] **1.6** V18 · etiquetas de ventana fija (5A, 10A, TTM) — estado: hecho · commit: `82ca44a` · nota: el informe, Fundamentales y las dos valoraciones rotulaban «5A» una tasa calculada con los años que hubiera (uno en ACME); ahora `<Ventana>` dice la ventana real y la marca «parcial» si es corta, y la lectura del backend la nombra. Hermanos: el prompt del informe IA decía «CAGR 5A» con la ventana corta; la aceleración (5A frente a 3A) se calculaba con 3 años o menos, donde las dos tasas coinciden. Se quedan como están las cifras cuya ventana define el proveedor (`revenue_growth_5y`/`eps_growth_5y` de Finnhub, bono a 5 años de FRED). Guardas: tests de lectura y prompt en el backend; render del informe con la respuesta real de ACME.
- [x] **1.7** V4, V5, V8 · un solo sistema de formato (`formato.py` / `formato.ts`) — estado: hecho · commit: `b3bd991`, `050f43f` · nota: módulos gemelos con una tabla de casos compartida (pytest y Vitest dan la misma cadena; el backend redondea como ICU). Frontend migrado en `b3bd991` (V5 y V8 en pantalla); backend aquí: 256 formatos sueltos y las cifras crudas («EPS estimado 0.52», «≥ 0.7», «90.0») pasan por `formato.py`. Hermanos: rótulos «media 200 ± X %» escritos a mano (ahora salen de la constante); `eps_estimate` 0,0 descartado por *falsy*; «de hace 0 min» y «nuevas 0» con el dato ausente; «€» y «B$» en ETFs sin moneda; cifras crudas en el prompt del informe IA (un `None` llegaba tal cual); con dos divisas, importes sin código en la cartera. Guardas: tabla compartida; test AST (especificadores, `round()` y constantes decimales crudas, 3 internos con motivo); ESLint contra `toFixed`/`toLocaleString`/`Intl`; patrón `decimal_punto` en los dos trinquetes de fugas. Fuera del trinquete las 6 filas del 1.7.
- [x] **1.8** V6 · identificadores internos, diccionario de etiquetas y `docs/GLOSARIO.md` — estado: hecho · commit: `ed86332` · nota: un diccionario (`app/etiquetas.py`) con copia exportada al frontend y casos que demuestran que los dos etiquetan igual; fuera 11 diccionarios locales del frontend (dos `FAMILY_LABELS` idénticos entre ellos). Orígenes «analisis:14:35:00» → «análisis de las 14:35 UTC»; códigos desconocidos legibles y con aviso. Hermanos: «(modelo_interno)» dentro de frases de Expectativas; la regla anti-anticipación del replay en código; «net_debt» en un error; «EPS»/«Div. yield»/«Expense ratio» en pantalla. Guardas: exhaustiva (enums del backend + cada clave del paquete que emite códigos, clasificada como mostrada o interna); copia al día; etiquetas = tabla de materialidad de «Qué cambió»; glosario con columna «Nunca» que un test aplica a backend, frontend y diccionario. Fuera de los trinquetes las 11 + 37 filas del 1.8.
- [x] **1.9** V7 · gramática, plurales y concordancia — estado: hecho · commit: `ef3587e` · nota: `plural()` en `formato.py`/`formato.ts` (con casos en la tabla compartida); 21 frases del backend y 8 del frontend con su plural y el verbo y el adjetivo concordando («1 posición abierta no entra»). Los cuatro de la revisión: «una puntuación válida», «el punto salta si cae por debajo de 0,180», «El único punto de invalidación no se ha cruzado», «posición(es)». Hermanos: «1 de 3 puntos se han cruzado», «Ninguno de los 1 titulares», «1 no se pudieron comprobar», «undefined cambio(s)» si faltaba el recuento. Guardas: los cuatro casos (fallan con el código anterior); los trinquetes de fugas quedan VACÍOS en los dos lados.
- [x] **1.10** V13 · mensajes desfasados — estado: hecho · commit: `8bb03b3` · nota: la lista diaria y la de sectores, cuando no puntúan, cuentan los motivos reales de cada empresa (`unavailable` y pendientes) en vez de «Revisa que FINNHUB_API_KEY…» (la puntuación sale de EDGAR); README sin «sin Alembic por ahora». Hermano: el calendario del panel de mercado tragaba el error y pintaba «Sin eventos (¿falta FINNHUB_API_KEY?)»; ahora un fallo se dice como fallo. Barrido: el resto de menciones a Finnhub son ciertas (pares, calendario, consenso). Guardas: test de la API con todo fallando (falla con el mensaje anterior) y render del calendario con fallo y con lista vacía.
- [x] **1.11** Modelo de Claude configurable — estado: hecho · commit: `84fbf07` · nota: `CLAUDE_MODEL` (por defecto `claude-sonnet-5-5`; `claude-opus-5-5` como alternativa; `ANTHROPIC_MODEL` se sigue leyendo como alias para no ignorar un .env existente); fuera el `claude-opus-5` escrito en `config.py` y en el proveedor. Un 404 del API (`NotFoundError`) da «Modelo de Claude no válido: <id>. Revisa CLAUDE_MODEL en .env.» en interpretar y en extraer. Hermano: la estimación de coste de Resultados usaba la tarifa de Opus 5 fuera cual fuera el modelo; ahora va por modelo y, sin tarifa conocida, no se inventa. Documentado en README y `.env.example`. Guardas: tests de configuración, del 404 y de la tarifa.
- [x] **1.12** Límites de plausibilidad del tipo de cambio — estado: hecho · commit: `fdb6acf` · nota: las bandas ya existían (`fx.BANDAS_POR_USD`, Ronda 2) pero solo se miraban al convertir, con la serie ya en caché: una serie del revés se rechazaba en cada lectura sin probar otra fuente. Ahora `validacion.py` la rechaza al recibirla (`fx.comprobar_serie`, mediana de la serie, la MISMA banda: sin copiarla ni moverla), como un NaN. Bandas sin tocar (las del plan, 0,85–1,75 para CAD, son más estrechas que las vigentes y el plan prohíbe cambiar umbrales). Guardas: serie invertida rechazada, buena aceptada, dato raro suelto aceptado, serie no FX sin mirar, y el router pasa a la siguiente fuente (los dos clave fallan con el código anterior).
- [x] **1.13** Validación con datos reales — estado: hecho · commit: `d0bd168` · nota: `./start.sh validar` (no arranca servidores; pasa los argumentos al script) y `--informe`: `backend/data/validacion/validacion_AAAAMMDD.md` con cada PASS/FAIL/UNKNOWN, lo comparado y qué mirar a mano, más la lista manual del §13. **No se pudo correr con datos reales aquí** (el contenedor no tiene claves ni salida a los proveedores): queda para Victor, `./start.sh validar`. Comprobado de punta a punta contra una base temporal en modo `--solo-cache` (todo UNKNOWN con su motivo). Guardas: contenido y nombre del informe; `start.sh validar` con un python falso (argumentos y carpeta) y sin entorno.

## Fase 2 — Claridad y uso diario (P2)

- [x] **2.1** `<EstadoDato>` y estados de carga, vacío y error — estado: hecho (tres revisiones independientes, todas arregladas; capturas 1440/390 repetidas, 66 sin fallos) · commit: `d05312c`, `c9eea22`, `d238798`, `9b84525` y el de la tercera pasada (abajo) · nota: `lib/useDato.ts` (cargando/listo/error, reintento, sin respuestas viejas al cambiar de clave) y `components/EstadoDato.tsx` (`EstadoDato` con los cuatro estados del backend, antes `SourceBadge`; `BloqueDatos` y `ErrorDeCarga` con «Reintentar»). Todas las cargas al montar del frontend pasan por ahí: 23 manejadores de error que no miraban el error (fallo pintado como vacío o callado) y los estados ad hoc de unas 30 cargas. La ficha se pinta sin cotización. Tras la revisión: cada carga va atada a su clave (ni un render con los datos de otra), `refrescar()` recarga tras una acción sin vaciar la pantalla, y `ausenteSi404` + `BloqueDatos ausente` dicen un 404 («la fuente no lo tiene») como ausencia, sin «Reintentar». Guardas: ESLint marca un `.then`/`.catch` cuyo manejador no recibe el error, un `catch {}` sin parámetro y una promesa flotante; 73 tests de render en `d05312c` y 37 más en la revisión (todos fallan con el código anterior salvo las guardas rotuladas).
- [x] **2.12** V2 · diseño móvil — estado: hecho (adelantado por la auditoría del 19 oct, A7; detalle en su sección) · commit: el de A7 · nota: por debajo de 768 px la barra lateral es un cajón («Menú»); las capturas a 390 px fallan si una pantalla desborda en horizontal o parte un texto palabra a palabra, y ya no pulsan «a la fuerza».

## Fase 3 — Estructura (plan aprobado el 24 nov, `docs/PLAN_NAVEGACION.md`; hecha)

- [x] **3.1** Fusionar Portafolio y Cartera — estado: hecho · commit: `10ac2d2` · nota: «Mi cartera» con sub-pestañas Posiciones · Riesgo · Tesis y vigilancia (`?pestana=`); una sola exposición por sector y una sola concentración; las páginas viejas se borran y sus rutas redirigen.
- [x] **3.2** Fusionar Tesis y Vigilancia — estado: hecho · commit: `10ac2d2` · nota: sub-pestaña «Tesis y vigilancia» de Mi cartera (avisos, mis tesis, puntos de vigilancia, diario y lista de seguimiento). Pendiente: una tarjeta por tesis en vez de dos listas.
- [x] **3.3** Un solo DCF — estado: hecho · commit: `c5a9806` · nota: se queda el del módulo (`POST /api/valuation/{s}`), con su dominio en `app/analysis/valuation.py` (`cimientos`, `escenarios_por_defecto`, `escenarios_con_rango`, `rango_global`). La pestaña Valoración de la ficha es un resumen de esa respuesta (`ResumenDcf`: rango global y un rango por escenario, «si va mal», «escenario base», «si va bien») con «Abrir el análisis completo» → `/valoracion?simbolo=…` (`rutaValoracion`); el informe completo calcula su `dcf` con las mismas funciones (el tercer DCF de M5) y lo pinta con el mismo componente. Portado al módulo: «Tus entradas» (deuda neta, FCF, acciones, años; se abren solas ante un 422) y el marcador `DeudaParcial`; el informe ya lee la deuda parcial. Arreglados M4 (por acción o nada) y la inversión bajista/alcista con crecimiento negativo (M5). `/api/stocks/{s}/valuation/{defaults,dcf}` quedan como alias obsoletos una versión (OpenAPI `deprecated`, cabeceras `Deprecation` y `Link`). Comparación de supuestos en el README, «Un solo DCF». Golden: 11 igual (`dcf_ficha` y `dcf_modulo` incluidos); `umbrales.py` apunta a las constantes movidas.
- [x] **3.4** Jerarquía de rankings — estado: hecho · commit: `d4779c6` · nota: la decisión de compra sale de Explorar › Ideas de la app; Screener y Multifactor son «Con mis propios filtros» con el aviso «exploran; no deciden», y Señales vive en Herramientas avanzadas, que dice lo mismo. Sin cambios en la puntuación.


## Revisión independiente de la Fase 0

Veredicto del revisor: «no se puede cerrar tal cual»; ninguna violación cambia decisiones, pero
la red de seguridad tenía agujeros. Cada hallazgo, su arreglo y su commit:

| # | Hallazgo | Estado | Commit |
|---|---|---|---|
| R1 | El golden descartaba códigos con tildes o espacios (`limite: "posición"`, `faltan: ["puntuación"]`…) | hecho: se guardan; un texto sin clasificar es un error | `3ed65fd` |
| R2 | 14 umbrales (confianza, calidad) y los de `sizing` por defecto sin cubrir | hecho: inventario automático de 117 constantes, 95 cubiertas con prueba, 22 exentas con motivo | `3ed65fd` |
| R3 | `generar.py` y `exportar_frontend.py` con `setdefault(DATABASE_PATH)` | hecho: asignación | `3ed65fd` |
| R4 | El trinquete de fugas cuenta por token, no por sitio ni recuento | hecho: por sitio y con recuento (backend 30 filas, frontend 55); el frontend congela el reloj, exige un botón de replay por instantánea y pinta también cabecera, informe, valoración y portafolio | `99f0d3f` |
| R5 | El servidor de demostración inventa datos para VACIA y usa `or 0` | hecho: `ServicioPantallas` completa sin inventar; la demo solo inventa fuera del paquete | `9ac9d98` |
| R6 | `capturas.ts` sale con 0 ante fallos; `scripts/` fuera de ESLint y tsc | hecho: lista de fallos y código 1 (botón ausente o «Cargando…» a los 15 s cuentan); `tsconfig.scripts.json` y ESLint con globals de Node | `aabe25d` |
| R7 | La copia de la base se salta en silencio (`backend/.env`, espacios, otros caminos que migran) | hecho: una sola implementación en Python que resuelve la ruta como el backend; copia también `migrar()` y `alembic upgrade`; aviso si no hay base; adiós `copia_base.sh` | `aabe25d` |
| R8 | `?symbol=` vacío y con espacios pasó a 422 sin documentar; validadores duplicados; `client.ts` sin codificar | hecho: los tipos normalizan (vacío = sin filtro, recorte, mayúsculas, «A, B» en listas); un solo validador (`validar_simbolo`), adiós a 9 copias y 13 alias; 28 URLs codificadas y guarda; `related` con varios tickers → el primero | `fa3ea76` |
| R9 | Tests de contrato que pasan en vacío; unidades | hecho: datos obligatorios por empresa (falla si se grabó con claves caducadas); unidades por cociente (P/S, BPA, márgenes en fracción, capitalización); `null` grabado; grabación que cruza la medianoche se rechaza | `52a07c5` |
| R10 | Casos extremos que no son lo que dicen (`solo_cache_viejo`, `precio_nan`) | hecho: descripciones honestas (el rescate real lo prueba `test_e2e_ciclo`, escenario E); caso nuevo `precio_nan_sin_historico`; el paquete ya no importa de `test_scan` | `52a07c5` |
| R11 | Huecos de `test_seguridad.py` (símbolos buenos, rutas tapadas entre routers) | hecho: buenos por query, lista y cuerpo; vacío no es 422; solo 422 (no 404) para los malos; rutas tapadas con el orden real de registro | `fa3ea76` |
| R12 | `/api/etfs/recomendar` sin verificación visual; README dice POST | hecho: ETF ficticios en la demo y captura `22b_etfs_recomendar` (1440 y 390, verificada); README con GET | `aabe25d` |
| R13 | El tipo de cambio de la cartera usa la hora real | **necesita a Victor**: anotado abajo (arreglarlo cambia el replay) | — |

## Revisión independiente de la Fase 1

| # | Hallazgo | Estado | Commit |
|---|---|---|---|
| S1 | 23 porcentajes del frontend escritos `${fmtNum(x, 1)} %`, con espacio normal (el «%» puede caer solo en la línea siguiente); visto al preparar la revisión | hecho: `fmtPct(…, { enPuntos })`, con `signo` donde se pintaba el «+» a mano (adiós a un `?? 0` de signo). Hermano: la distancia de «qué la cambiaría» (`falta +3,00 )` sin unidad, espacio normal con ella). Guarda: regla de ESLint (plantillas, JSX y literales que empiezan por « %») y test de render. Hermano en el backend: `experiments.py` («Último 30 % …» con `int()`); la guarda AST ahora ve un «%» con espacio normal tras una interpolación | `0f8214c`, `2ef5b14` |
| S2 | Códigos en crudo con `replace(/_/g, ' ')` en cinco pantallas: «LOW VOLATILITY» (Cartera), «working capital over assets» (Altman Z), «cfo inicio» / «change receivables» / «cuentas por cobrar_anterior» (Calidad), «Realestate» (sectores de un ETF), «guidance al alza» (Señales); visto al comparar las capturas | hecho: los cinco con `etiqueta()`; 47 etiquetas nuevas; el diccionario se consulta antes de decidir si algo es código (la clave «cuentas por cobrar_anterior» está congelada en el golden y no se toca). Guardas: regla de ESLint contra `replace(/_/g…)` fuera de `etiquetas.ts` (ve los 5); el test exhaustivo cubre las claves de las entradas de calidad, los componentes de Altman, los eventos de noticias y los sectores de yfinance (falla sin las etiquetas) | `c9c9128` |
| S3 | Seis cifras compactas a mano (`fmtNum(x / 1e6, 1) + ' M'`) en Valoración, Qué cambió, Expectativas y Calidad: sin «mil M» y con espacio normal | hecho: `fmtCompacto`. (Con un dato ausente pintarían «0 M», pero el backend ya responde 422 antes; no llegaba a pasar.) Guarda: regla de ESLint contra dividir por un literal ≥ 100.000 fuera de `formato.ts` (ve los seis) | `11f0a66` |
| S4 | Recuentos sin `plural()` (revisor D1, C2, C7): «1 empresas cumplen», «aquí están las 1», «queda 1 puntos», «comprada hace 1 días», «1 minutos», «vez/veces», «1 operaciones seguidas», «0 de 1 parejas», «publicado hace None días» y «último trimestre (None)» en la confianza; en pantalla «+1 sobre 1 evaluables», «1 años», «1 empresas puntuadas», «1 observaciones», «hace 0 días» (Tesis) y «hace 10 min · hace 0 días» (Vigilancia); CAGR de BPA y FCF sin su ventana | hecho: `plural()` en los dos lados; «hoy» para 0 días; Tesis y Vigilancia con `fmtAntiguedad`; la ventana en los tres CAGR. Guardas: patrón `uno_plural` en los dos trinquetes de fugas (encontró «0 de 1 parejas» en el dimensionador, que nadie había visto) y test de los recuentos en `test_gramatica.py` (fallan sin el arreglo) | `a58f18e` |
| S5 | (revisor A1) El stop de una idea nueva salía «+12,8 %» en la tarjeta y «-12,8 %» en el disparador: `stop_pct` tiene dos convenios (distancia en una idea nueva; con signo sobre una posición) | hecho: `distanciaAlStop()` según `owned`; un stop perforado sigue positivo. Tipo documentado. Guarda: test | `4df87c0` |
| S6 | (revisor A2) El replay con 0 marcas decía «Sin información posterior: 0 marcas comprobadas»; lo sin fecha verificable no salía | hecho: «No se pudo comprobar…»; lo sin fecha se nombra y quita la garantía. Guarda: test de render | `503b1c3` |
| S7 | (revisor A3) Una cartera toda en CAD, o USD con una fila CAD sin tipo, salía sin códigos de moneda y con «no hay nada que convertir» | hecho: mezcla = alguna divisa distinta de la base en pantalla; nota y panel con el recuento real. Guarda: tests de fx y de pantalla. El paquete de casos extremos ya traía el caso (SHOP.TO) | `0446c6f` |
| S8 | (revisor A5, B3, D6, D7) «BPA» salía «Bpa» (la métrica que extrae la IA); «reforzar»/«descartar» sin etiqueta y en crudo en el desplegable; `codigo in ETIQUETAS` cierto para «toString»; diccionarios paralelos (fuentes de expectativas, tendencias, escenarios, márgenes, «deuda a largo plazo» frente a «deuda a largo») y `_anos` a mano | hecho: una sigla se deja («EPS» → «BPA», glosario); `ACCIONES_REGISTRADAS` con etiqueta y en el test exhaustivo; `Object.hasOwn`; los paralelos pasan por `etiqueta()` (la procedencia de cada fuente queda aparte); deuda «a corto/largo plazo» en todo el diccionario; `plural()`. `GLOBAL` de Calidad se queda: concuerda con «calidad» («DESCONOCIDA»). Guardas: tests de siglas (los dos gemelos, con paridad), del prototipo y del enum (fallan sin el arreglo) | `fc6ffbb` |
| S9 | (revisor A4, B7, B8) SMA 200 y RSI pintados con `--ai`, el color de lo generado por IA | hecho: token `--indicador`; contraste de `--text` sobre `--ai-bg`. Guarda: test que solo deja usar `--ai` a ContenidoIA y a la barra del API | `27f98be` |
| S10 | (revisor C1, C3, C4, C5, C8) «DATO VIEJO · hace 0 min» sin antigüedad; recuento de «Qué cambió» que desaparece; «Calculado —»; hora local sin rótulo junto a «14:35 UTC» en el replay; «zona None» y «None/9» en el prompt del informe | hecho: cada hueco se dice; el replay en UTC rotulado. Guarda: test de la insignia | `7500378` |
| S11 | (revisor C6, D2) «sin fundamentales o cuota agotada» para todo; «¿falta FRED_API_KEY?» ante cualquier fallo (y mientras cargaba); el 404 de modelo tragado al estimar el coste | hecho: motivo del router; estados de error y carga de FRED; «Modelo de Claude no válido» también al estimar. Guardas: tests | `98c3d7f` |
| S12 | (revisor A7, B1, B5) «Sharpe (0.83)», «alfa 0.05»; numpy y Decimal salían «—»; un instante futuro era «hace segundos»; `Intl.NumberFormat()` sin `new` escapaba a ESLint | hecho: `fmt_num`; `_cifra()` acepta numpy/Decimal; más de 5 min en el futuro = «con fecha futura» (gemelos y tabla); ESLint ve la llamada sin `new`. Guardas: tests y casos de tabla | `cbead9f` |
| S13 | (revisor D4) Ejes y cruz del gráfico en inglés («123.45», «1.2M», «12 Sep '26») | hecho: `LOCALIZACION` y volumen con `fmtCompacto`; fecha de barra diaria en UTC. Guarda: test | `6a02f81` |
| S14 | (revisor D3, D5) Unas 30 fechas ISO en pantalla y en frases del backend; la hora de una cotización sin la zona del mercado | hecho: `fmtFecha`/`fmt_fecha` en todas; ET para la hora del dato de mercado. Multifactor no: sus «desde–hasta» son ejercicios. Guarda: patrón `fecha_iso` en los dos trinquetes (14 sitios en pantalla y 7 frases del backend) y test del rótulo ET | `b1d2e2a` |
| — | (revisor A6) Los commits llevan `Co-Authored-By: Claude Opus 5.5`, y CLAUDE.md dice «sin identificadores de modelo en commits» | **decidido por Victor (2026-10-09)**: manda CLAUDE.md. Desde ese día los commits van sin identificador de modelo; los 147 anteriores no se reescriben (exigiría forzar `main`) | — |
| — | (revisor B6) Las bandas de tipo de cambio no ven una inversión cerca de la paridad (EUR del revés da 1,09 por dólar, dentro de 0,5–1,8; también GBP y CHF) | **hecho (decisión 12 de Victor, 30 nov)**: banda por divisa = rango de 30 años de FRED (`fx.RANGOS_30_ANOS`) ±10 % (`fx.MARGEN_BANDA`). GBP resuelto; EUR y CHF siguen en su `zona_ciega` (en 30 años han estado a los dos lados de la paridad) y `./start.sh validar` lo dice | — |
| — | (revisor B5) Un instante sin zona: el backend lo escribe en UTC y el frontend en la hora del navegador | **hecho (27 oct)**: los dos gemelos escriben UTC, con hora rotulada y sin ella (`fmtFecha` usaba la zona del navegador y el mismo instante daba dos días distintos); la hora de un dato de mercado, en ET | — |
| — | (revisor B1) La guarda AST no ve un float crudo en un subíndice o una variable local (`f"{est['sharpe']}"`), ni ESLint un `${x}` con un float | **límite conocido**: los tipos no se ven sin ejecutar; lo cubren los trinquetes de fugas (`decimal_punto`) sobre el paquete de casos extremos |  — |

## Hallazgos fuera de la lista (para decidir en su fase)

- **Resuelto (decisión 11 de Victor, 30 nov)**: ver «Sesión de decisiones». **`thesis_watch.evaluar_noticia` usa la hora real** (`datetime.now`) para la ventana de noticias, no el
  momento del análisis: un análisis a fecha pasada filtra las noticias de la tesis con la ventana de hoy.
  Posible fuga de «punto en el tiempo». Encontrado al montar el golden (que congela el reloj por esto).
  Tocarlo cambia decisiones del replay: requiere tu visto bueno. (Revisión del 9-oct: hoy es latente,
  porque el replay solo lee lo congelado y ningún camino con `ahora` pasado tiene tesis; y la raíz
  también está en el proveedor: `FinnhubProvider.get_news` pide `from/to` con `datetime.now`.)
- **Resuelto (decisión 11 de Victor, 30 nov)**: ver «Sesión de decisiones». **El tipo de cambio de la cartera también usa la hora real** (encontrado por el revisor de la Fase 0).
  `contexto_cartera` llama a `_fx_completo` (`routers/portfolio.py`) sin pasarle el momento del
  análisis; `fx.inicio_de_ventana()` y `fx.tipo_desde_observaciones()` usan `date.today()` y no
  descartan observaciones posteriores. Un análisis a fecha pasada (o un replay) convierte con el tipo de
  hoy, un dato del futuro respecto a esa fecha. Misma familia que el anterior; mismo motivo para no
  tocarlo sin visto bueno.
- **Sin cotización, la ficha entera desaparece** (destapado al dejar de inventar datos en la demo).
  `TickerPage` trata la cotización como imprescindible: si falta, enseña «No se encontró el símbolo» y
  ninguna pestaña, aunque EDGAR tenga estados financieros, análisis, calidad e historial. Ausente ≠ «no
  existe». **Resuelto en 2.1**: cabecera, «Precio no disponible…» y todas las pestañas.
- **`?? 0` en el frontend** (`grep -rn "?? 0" frontend/src`): la mayoría solo eligen un color por el
  signo, pero alguno puede pintar un 0 donde falta el dato. En 1.7 se arreglaron los que pintaban una
  cifra (tasa de acierto, minutos de un precio viejo, alertas nuevas). La revisión del 9-oct contó 26
  líneas y no son solo de color y orden: «Posiciones 0» y «+0,0 %» en Cartera, la prima de opciones,
  «0 seguidas» en Señales y «0 ideas» en Hoy pintan una cifra si falta el campo; y `?? 0.05` en
  `ValuationSection` rellena un 5 % de crecimiento sin decirlo. **Resuelto en 2.1** (y «Cuánto de tu
  cartera» en Hoy, que enseñaba el peso bruto como final si faltaba este); quedan los `?.length ?? 0`
  de condición u orden, inocuos.
- **Un fallo se pinta como «vacío»**: índices y sectores del panel de mercado hacen `() => setX([])` al
  fallar (curva y macro ya se arreglaron en S11; el calendario en 1.10). El mismo patrón, también como
  `() => setX(null)`, está en unas 15 cargas más; la peor, las alertas de Portafolio («Sin alertas
  configuradas» si la carga falla, un control de riesgo que se calla), y después el efectivo de Cartera,
  `sinTesis` de Vigilancia, Screener, Resultados, Valoración, Señales, Multifactor y las secciones de la
  ficha. **Resuelto en 2.1**, con guarda de ESLint.
- **Las posiciones cerradas salen sin moneda**: con dos divisas, su P&L realizado sale sin código. La
  API ya manda `currency` y `opened_at` en cada cerrada (`routers/portfolio.py`); lo que falta es el
  tipo `ClosedPosition` del frontend y pasar la moneda a `<Pnl>` (también en «Realizado (cerradas)»).
  No cambia el contrato. **Resuelto en 2.1.** Queda en el backend: `mezcla_de_divisas` solo mira las
  abiertas (el frontend lo compensa); que `/api/portfolio` cuente también las cerradas.
- **El texto de la IA sale con el Markdown en crudo** («\*\*Lectura…\*\*»): `content_md` se pinta con
  `whitespace-pre-wrap`, sin interpretar. Visto en las capturas `con_ia` del ítem 1.3. Para 2.x (o
  pedir texto plano al modelo).
- **El golden congela `levels.objetivo` / `objetivo_pct`** y la pantalla Hoy lo muestra. Choca con
  «sin precios objetivo» (§3). No lo causa esta fase; si una fase lo retira, el golden cambiará y habrá
  que explicarlo.

- **Los sectores de las acciones salen en inglés** («Health Care», «Information Technology»): son los
  nombres GICS del universo, un dato y no un código, así que 1.8 no los tocó; los de un ETF (claves de
  yfinance) ya salen en español. Decidir en 2.x (glosario) si se traducen y con qué nombres.
  **Resuelto (decisión 21 de Victor, 30 nov)**: ver «Sesión de decisiones».

## Revisión del 9-oct-2026 (tras la mudanza)

Siete lectores y un verificador por lector contrastaron README, PROGRESS, TODO y los documentos del
RC1 con el código. CI en verde (backend 1654 + 2 saltados por falta de grabaciones; frontend 160).
Lo que encontraron y adónde va:

| # | Hallazgo | Destino |
|---|---|---|
| M1 | Si falla la descarga de noticias, el disparador de noticias de la tesis cuenta 0 titulares como comprobados y la tesis sale «intacta» (UNKNOWN convertido en PASS) | hecho: `d86f3b8` (golden `tesis`, caso `vacios`, aprobado). Quedan hallazgos de su revisión, abajo |
| M2 | «Calibrada» sale con solo la probabilidad del modelo de factores, o con ventaja desconocida: Hoy dice «Reglas validadas contra el histórico» sin backtest de reglas | hecho: `c61a65d` (golden igual). Quedan hallazgos de su revisión, abajo |
| M3 | Hoy dimensiona sobre lo invertido aunque haya efectivo anotado (0008) y dice «la app no registra tu efectivo»; el coste de oportunidad sí lo usa | hecho: `88c391a` y, tras su revisión, `0a54bfd` (golden `hoy`: dos claves nuevas, ninguna cifra cambia) |
| M4 | La matriz de sensibilidad de la ficha pinta el valor total de la empresa como «valor/acción» si faltan las acciones (`valuation.py`, `value_per_share or equity_value`, hermano de P0-9) | hecho en 3.3 |
| M5 | Hay tres DCF, no dos: el «precargado» del informe (`deep_dive._dcf_defaults`) aplica un 3 % supuesto sin decirlo y no lee la deuda parcial; la ficha supone un 5 % en el frontend y sube a 0 % un crecimiento negativo medido; con crecimiento negativo, bajista y alcista se invierten | hecho en 3.3 (los tres leen el mismo DCF) |
| M6 | Opciones: volumen e interés abierto ausentes cuentan como 0 (`or 0`), sin marcar parcial | 2.1 o suelto |
| M7 | Las líneas de cron del README usan `/usr/bin/python3` (sin las dependencias del `.venv`: fallarían al importar) y dicen «horas en UTC» (cron usa la hora local) | corregir el README |
| M8 | README desfasado: sección «Tests» sin lint/Vitest/ruff, «ocho condiciones» del motor (faltan la banda de tendencia, resultados próximos, precio viejo, datos mínimos), yfinance como «solo respaldo» (es la única fuente de momentum, opciones, histórico largo y ETF), TTL del histórico (6 h, no 15 min), holdout fijo | 4.3 o antes |
| M9 | TODO.md sin tocar desde el 30-sep: casillas parcialmente hechas (ajuste por sector, eventos de noticias, riesgos cualitativos), errores (catalizadores sin eventos, tres juegos de WACC, migraciones 0001-0006) | actualizar con 4.3 |
| M10 | El backtest de reglas puntúa con un z-score global; Hoy, dentro de cada sector: el veredicto que enseña Hoy sale de otro sistema | hecho con la decisión 10 de Victor (30 nov): `factors.puntuar_sector`, la misma para los dos |
| M11 | El parser de EDGAR no lee 40-F, IFRS ni CAD: las canadienses del universo no tienen «los mismos datos que una estadounidense» (sin comprobar con datos reales) | para Victor (`./start.sh validar`) |
| M12 | `requirements.txt` solo con `>=`, sin lock: la CI instala lo último en cada push; `anthropic>=0.60` se queda corto para lo que usa el proveedor (`fallbacks`, `output_format`, `thinking`) y un SDK viejo fallaría con un 500 | 4.5 o suelto |
| M13 | `ubuntu-latest` pasa a Ubuntu 26 el 19-oct-2026; las acciones `@v4/@v5` corren en Node 20, obsoleto | vigilar el CI |
| M14 | `frontend/tsconfig.node.tsbuildinfo` está versionado aunque `.gitignore` lo ignora; `tsc -b` lo reescribe (hoy idéntico) | `git rm --cached` cuando se toque |
| M15 | Informe de validación (`coherencia.py`): «1 periodos», fechas ISO y listas de Python en crudo; los trinquetes no lo ven | suelto |
| M16 | Altman Z cuenta como negativo en la lectura conjunta del informe también en bancos; el aviso solo está en Salud. ROIC con el 21 % supuesto entra en Multifactor y en disparadores sin aviso | para Victor |
| M17 | El instante de una decisión congela «0 disparadores saltando» sin guardar los no comprobados | hecho con M1 (`d86f3b8`) |

**Revisión independiente de M1–M3** (confirmada por un segundo agente). Arreglado en `05f6032`,
con un test por punto que falla sin el arreglo:

- M1: el análisis vigila el punto de noticias con la lista completa y su resumen (la misma que
  Vigilancia), no con los 10 titulares recortados para la pantalla.
- M1: unas noticias viejas rescatadas de la caché ya no cuentan como comprobadas: sin coincidencia,
  el punto queda «sin comprobar» con «copia guardada hace X»; con coincidencia, salta igual.
- M1: «Qué cambió» dice por qué un punto deja de medirse («ya no se puede medir (las noticias no se
  pudieron descargar)…») y `sin_comprobar` / `sin_puntos` tienen etiqueta.
- M2: el backtest que califica las reglas es el último fiable de la misma clase de activo; el pie de
  Hoy dice lo mismo que las filas (calibrada, refutada o sin validar y por qué); el panel de Señales
  no pinta en verde ni en rojo un backtest no fiable; una media sin operaciones de ese lado es «—».
  El golden de `decide` gana 6 casos (`reglas|…`: calibrada, refutada, gana menos que a ciegas, sin
  referencia, no fiable y solo probabilidad del modelo); solo se añaden, ninguno existente cambia.
- M3: los textos que decían «la app no lleva saldo en efectivo» (curva de la cartera y README)
  ahora dicen que el efectivo anotado no entra en la curva.

**Sigue abierto, para Victor** (M3): Hoy se cachea 6 h con la cartera y el efectivo de cuando se
puntuó. Invalidar la caché al anotar efectivo dejaba la ficha sin puntuación (la toma de esa lista) y
recalcular el tamaño al servirla contradice lo congelado. ¿Recalcular y congelar de nuevo al servir,
o basta con «Actualizar»? (Revisión 13: sin tocar la caché, la lista guarda con qué cartera se calculó
y Hoy dice qué cambió desde entonces, `lista_desfasada`, y remite a «Actualizar».) **Decidido el 30
nov** (punto 8 de «Sesión de decisiones»): se recalcula al servir; hecho, y `lista_desfasada` retirada.

**Revisión independiente del 2.1** (`d05312c`, 3 bloques revisados y cada hallazgo verificado por
otro agente; 16 confirmados o matizados). Arreglados en `c9eea22` y `d238798`:

- Ficha: un símbolo que no existe en ninguna fuente (los tres 404) vuelve a decir «No se encontró el
  símbolo» y no abre pestañas: «Qué cambió» congelaba una instantánea inmutable de él. Las pestañas
  esperan a saber que existe, y la pestaña elegida es del símbolo (un render con la anterior abierta
  ya pedía el análisis del nuevo).
- Un 404 en Fundamentales, pares, Salud, riesgo, Valoración, Filings y Opciones es ausencia, no
  «No se pudo cargar…» con un «Reintentar» inútil (el motivo de la fuente llega desde la segunda
  revisión, abajo).
- Recargar tras una acción (Portafolio, alertas, watchlist, efectivo, Expectativas, Tesis,
  Vigilancia) y las descargas de Cartera y Contribución ya no vacían la pantalla; el botón dice
  «Descargando…».
- Tesis: una lista que no carga ya no sale «Sin tesis guardadas» (el error iba dentro del formulario
  cerrado); el registro se pedía dos veces al montar. Vigilancia: su carga principal pasa por
  `useDato`. Borrar tesis, «+ Escenario» y «quitar» un punto ya no fallan en silencio.
- Noticias: un feed general tardío ya no pisa el del símbolo filtrado; «sin ANTHROPIC_API_KEY» ya no
  se afirma cuando solo falló la consulta del estado de la IA. La barra lateral vuelve a pedir ese
  estado cada 30 s, se entera del que consigue otra pantalla y dice «últimas cifras» a la vista.
- Dato viejo que parecía fresco: watchlist, índices y sectores de Mercado, y cada ETF del comparador
  (antes solo la insignia del primero).
- Hoy: la respuesta de un mercado que ya no es el elegido se descarta (su aviso tapaba la lista
  buena y su «Reintentar» cargaba el otro mercado).
- Tests: el de `useDato` que no podía fallar (ahora lo caza quitar el descarte de respuestas
  tardías), el «+0,0 %» de Cartera que no existía, seis guardas rotuladas como tales, y tests para
  las acciones rechazadas de Portafolio.

**Segunda revisión del 2.1** (`c9eea22`, 4 bloques y verificación de cada hallazgo; 13 confirmados o
matizados). Arreglados en `9b84525`, con tests que fallan con el código anterior salvo las guardas
rotuladas:

- VACIA (captura `empresa_sin_datos`) volvía a perder las pestañas: la ficha pregunta a EDGAR antes de
  decir «No se encontró» (`d238798`), y si un símbolo ya no está en ninguna fuente pero tiene decisiones
  congeladas, las enseña (el historial es la única entrada a sus replays).
- El freno a las instantáneas de símbolos inexistentes estaba solo en la ficha: un 502 en una pieza
  abría las pestañas, y «Coste de oportunidad» en Cartera congelaba cualquier símbolo escrito. Ahora
  lo frena el backend (`analisis_empresa.sin_ningun_dato`): sin cotización, perfil, fundamentales ni
  estados no se congela, y la respuesta dice por qué (`sin_congelar`; `docs/DECISION_REPLAY.md`).
- El 404 enseñaba «'financials' no existe en ninguna fuente (edgar)», un código en crudo, y el test se
  inventaba el motivo: el router compone ahora el 404 con lo que dijo cada fuente («edgar: SHOP.TO no
  está registrado en la SEC…») y los tests usan los textos reales.
- Opciones: un fallo a mitad (vencimientos sin contratos, sin precio de la acción) salía como «no
  cotiza opciones»; ahora es un fallo (502). Calidad e Informe separan 404 (EDGAR no lo tiene) de 502
  (no respondió) y su 404 ya se dice como ausencia.
- El recorrido de la cartera no se volvía a pedir tras añadir o cerrar una posición (y el test lo
  exigía): vuelve a pedirse, sin vaciarse. `refrescar()` desde un error vuelve a «cargando» (en Cartera
  dejaba el error con «Reintentar» durante la descarga y permitía lanzar dos). Lo que se refresca se ve
  atenuado, con «Actualizando…», y no se puede pulsar (una tesis ya borrada seguía con su «Borrar»).
- StrictMode (`npm run dev`, el modo de uso): `useDato` y Hoy reutilizan la petición en curso; antes
  cada carga llegaba dos veces al backend, y Hoy lanzaba dos cadenas de pasadas (doble cuota). Hoy
  descarta por petición, no por mercado (S&P 500 → Canadá → S&P 500), y al volver a un símbolo la
  ficha ya no reabre «Qué cambió».
- Entradas de usuario: «+ Escenario» acepta «bajista/base/alcista», lee «12,5» y «1.250» con la
  convención de la app y dice lo que no entiende (antes 12 y 1,25 sin aviso, o nada); un umbral vacío
  ya no se guarda como 0 %. Borrar algo que ya no existía (404) no es un fallo.
- Textos: «IA apagada» (no «off»), las pestañas del formulario de disparador con `etiqueta()`, el
  fallo de red en español, y en Mercado «ninguna fuente dio precio» (no afirma una caída).
- Tests: el de `useDato` que comprobaba un «cargando» del reintento y no del cambio de clave, y los
  rótulos de guarda que faltaban (Informe 502, acciones rechazadas de Portafolio). Mutaciones de
  `useDato` (devolver la carga de otra clave, quitar el descarte, conservar un error, no reutilizar
  la petición): las cuatro las caza algún test.

**Tercera pasada** (`9b84525`, 3 bloques y verificación; 12 confirmados o matizados, varios en los
arreglos de la segunda). Arreglados en el commit «fix(2.1): tercera pasada…»:

- `useDato` guardaba para siempre la promesa reutilizada en StrictMode: /ticker/AAPL → /ticker →
  /ticker/AAPL enseñaba el precio de la primera visita como actual. Ahora solo reutiliza la que está
  en vuelo. `BloqueDatos` remonta su contenido al empezar y al acabar un refresco; tener el envoltorio
  siempre (`display: contents`) lo evitaba, pero quitaba los márgenes de `space-y-*` en 20 pantallas
  (lo destapó repetir las capturas), así que se acepta el remontaje y se quita su coste concreto:
  `CompanyLogo` recuerda los logos que fallaron y no los vuelve a pedir.
- La consulta de las decisiones guardadas de un símbolo no encontrado, si falla, se dice con
  «Reintentar».
- Cifras escritas a mano: `leerNumero` leía «0.125» como 125 (un grupo de miles no empieza por 0) y no
  aceptaba «.5»; Vigilancia ya no lo usa (su campo es numérico y el navegador lo normaliza: un umbral
  de tres decimales se multiplicaba por mil). Y llega a lo que guarda datos del usuario, que seguía con
  `parseFloat`: posición, stop, venta, alerta, efectivo y tipo impositivo («1.250,50» era 1,25 y
  «10.000» de efectivo eran 10). Lo que no se entiende se dice y no se envía.
- Backend: `sin_ningun_dato` decide con el análisis (sin volver a preguntar: en una caída eran ~20
  llamadas con esperas) y distingue «ninguna fuente lo tiene» de «no respondieron»;
  `./start.sh validar` contaba como TypeError un símbolo sin congelar (ahora UNKNOWN); una cadena de
  opciones sin precio se cacheaba una hora (ahora el validador la rechaza y un fallo no se cachea);
  el «not found» de Twelve Data llegaba en inglés a la pantalla.

Pendiente (baja, no regresión): un 429 de yfinance en la cadena de opciones se reintenta como
cualquier `ProviderError` (+2 peticiones); traducir los 429 de yfinance a `RateLimitError` sería una
mejora general. Los campos del DCF de la ficha (`ValuationSection`) siguen con `parseFloat`: no se
guardan, pero leerían «12,5» como 12. (Resuelto en la revisión 12: se escriben con `textoDeCampo` y
se leen con `leerNumero`, también los del módulo de Valoración.)

Queda para la fase 4.5: `@typescript-eslint/no-misused-promises` marca 29 manejadores `async` en
13 ficheros (la mayoría capturan dentro); activarla es revisarlos uno a uno. Tampoco se ve una
referencia a función que se trague el error (`.catch(ignorar)`): sin tipos no se distingue de
`.catch(setError)`.

**Notas de la migración del 2.1** (fuera de su alcance): `routers/options.py` aplana la cadena y tira
`estado`/`antiguedad_segundos` (una cadena vieja sale como normal); `CalidadSection` y `OptionsSection`
pintan códigos en mayúsculas sin `etiqueta()` (`BUENO`, `CONTANGO`…); Multifactor no enseña
`sin_puntuar`; el `DailyPrice` del frontend no declara `estado` (Hoy no dice «dato viejo» en la fila);
un replay pedido para un símbolo puede llegar tras cambiar de símbolo.

## Auditoría del 19-oct-2026 (sobre `main` d28a058)

Una auditoría externa con siete hallazgos; todos seguían en esta rama. Se arreglan en orden de
prioridad, cada uno con un test que falla con el código anterior.

| # | Hallazgo | Estado |
|---|---|---|
| A1 (P1) | El stop de la posición se redondeaba a dos decimales ANTES de compararlo: coste 0,005, stop 0,004 y precio 0,003 salía «mantener» (la regla preguntaba «0,003 ≤ 0»), con el stop a «−100 %» | hecho (abajo) |
| A2 (P1) | `oportunidad.efectivo_usd` convertía con el último tipo de la serie, aunque fuera posterior a la fecha de la decisión | hecho (abajo) |
| A3 (P2) | Una posición en peniques (GBX, ZAC, ILA) tumbaba `/api/portfolio` con un 500 | hecho (abajo) |
| A4 (P2) | Un efectivo anotado hoy con fecha atrasada aparecía en reconstrucciones de antes de anotarlo | hecho (abajo) |
| A5 (P2) | Una instantánea congelada posterior a la fecha pedida escondía la anterior válida | hecho (abajo) |
| A6 (P2) | El backend aceptaba cualquier cabecera `Host` | hecho (abajo) |
| A7 (P2) | En móvil la barra lateral fija se come la pantalla (es el 2.12) | hecho (abajo) |

**A1.** Se compara con el valor sin redondear (el stop guardado tal cual, el recalculado sin
`round`) y solo se redondea lo que se sirve, con `datos.redondear_precio`: dos decimales desde 1 (el
tick de siempre; las cifras de las acciones normales no cambian y el golden queda idéntico) y cuatro
cifras significativas por debajo. Lo mismo en los otros sitios que perdían la cifra: Yahoo servía el
último cierre con `round(x, 2)` (0,003 era 0 y el motor decía «sin precio»), los niveles de compra
(entrada 0,00–0,00, stop 0,00), el stop fijado al abrir (`round(…, 4)`: 0,00005 se guardaba como 0,
es decir «sin stop»), la cartera (`round(…, 2)` del stop) y las operaciones del backtest. Para
pintarlos, `fmt_precio`/`fmtPrecio` (gemelos, 18 casos en la tabla compartida) en Hoy, la ficha, la
cartera, tesis, vigilancia, historial y el gráfico. Hermano: un stop guardado con tres decimales
(92,004) también se redondeaba y un precio de 92,002 salía «mantener». Guardas: el caso de la
auditoría (vender, stop 0,004, distancia +33,3 %, disparador «0,004»), niveles positivos y ordenados
de 1e-8 a 1e5, stop recalculado bajo el coste, Yahoo, el stop guardado por la API y el render de Hoy
(9 de los 18 tests del backend y el de Hoy fallan con el código anterior; el resto son guardas de no
regresión para precios normales).

**A2.** El tipo es el último que ya se conocía en la fecha de la decisión (`pit.filtrar`; el del
mismo día de una decisión con hora no, salvo prueba), y viaja en el detalle con su fecha
(`tipo_por_usd`, `tipo_fecha`, `tipo_fresco`). Se distinguen los tres casos: ningún tipo
conocido a esa fecha (desconocido, con su motivo), uno de más de `fx.DIAS_FRESCO` días (se
convierte, estado `viejo`, y la nota de Hoy dice la fecha del tipo) y uno reciente. Nuevo
`pit.antiguedad_dias` para no restar fechas a mano. El test de la ficha con efectivo en CAD
usaba el reloj real con una serie anclada a `AHORA`: ahora usa `AHORA` (con el reloj real el
tipo tenía semanas, y eso ya se dice). Guardas: el caso de la auditoría (100 USD, no 86,67),
el tipo del mismo día, la serie que empieza después y el tipo viejo (fallan con el código
anterior); el tipo reciente sin aviso es guarda.

**A3.** El `fx.normalizar` suelto que reunía las monedas lanzaba `SinTipo` antes de llegar a
`convertir_cartera`, que ya sabía dejar la fila visible, fuera del total y con su motivo; ahora
pasa por `_moneda_segura`. Barrido: todas las rutas GET de la cartera con una posición en GBX
(solo `/api/portfolio` caía). Hermano: el contexto de cartera (ficha, riesgo, coste de
oportunidad) decía «moneda desconocida» de una moneda que se sabe en peniques; ahora da el
motivo real. Guardas: la cartera con GBX y USD (200, total solo con USD, ninguna serie de FRED
pedida) y el motivo del contexto (fallan con el código anterior).

**A4.** Una anotación cuenta en `ahora` solo si su saldo está fechado antes **y** se anotó antes
(`registrado_en`), las dos con `disponible_en(...) is True`: antes bastaba la fecha del saldo y
lo que no se podía probar (`None`) contaba como sabido. Vigencia definida: entre las que
cuentan manda el saldo más reciente (`as_of`), no la última fila; con el mismo `as_of`, la
anotada después corrige. Hermano: `GET /api/portfolio/efectivo` enseñaba la última fila
(`max(id)`), así que un saldo antiguo anotado después salía en pantalla como el de hoy mientras
los cálculos usaban otro; ahora usa la misma función. Las tres fixtures que modelan «anotado el
día de su saldo» (extremos, `test_e2e_evolucion`, coste de oportunidad) lo declaran en
`registrado_en`: con el reloj real quedaban anotadas después de su propio `ahora`. Golden igual.
Guardas: anotada con fecha atrasada, saldo antiguo anotado después, corrección del mismo día y
la pantalla coherente (los cuatro fallan con el código anterior).

**A5.** `_lectura_congelada` filtra por `disponible_en(creado_en, ahora) is True` antes de
coger la más reciente, como ya hacía `anterior_comparable`. Barrido de las otras consultas «la
más reciente» de instantáneas: `anterior_comparable` ya filtraba antes; el historial de la ficha
lista todas y el antiduplicado de `congelar_analisis` es del momento presente. Guarda: dos
lecturas reales (`analizar_y_congelar`) a dos fechas; la del medio ve la primera (falla con el
código anterior), después ve la segunda y antes de las dos, ninguna.

**A6.** `HostDeConfianza` en `main.py`, la más externa: una cabecera `Host` que no es de esta
máquina (`settings.allowed_hosts`, por defecto `localhost`, `127.0.0.1`, `[::1]`; `ALLOWED_HOSTS`
en `.env`) es un 400 con el motivo en `detail`, en español, antes de llegar a ninguna ruta. No es
el `TrustedHostMiddleware` de Starlette porque responde en inglés y en texto plano y su lector
de la cabecera es privado (`starlette._utils`); este compara sin distinguir mayúsculas. Los
tests añaden `testserver` en `conftest.py` (solo ahí); el golden y el exportador de fixtures,
que corren fuera de pytest, llaman con `base_url="http://localhost"`. Guardas: seis hosts ajenos
(dominio, con puerto, IP de la red, sufijo engañoso, vacío, `::1` sin corchetes) son 400 sin
llamar a ningún proveedor, cinco de esta máquina pasan y el valor por defecto no incluye
`testserver` (los siete primeros fallan con el código anterior). Golden y fixtures idénticos.

**A7 (ítem 2.12).** `Layout.tsx`: por debajo de `md` (768 px) una barra superior con el logo y
«Menú», que abre la navegación como cajón; se cierra al navegar (también a la misma pantalla),
con Escape (el foco vuelve a «Menú») y tocando fuera; desde `md`, la barra lateral de siempre.
Relleno del contenido 16 px en móvil (24 desde `md`). El criterio del plan se convirtió en guarda
de `npm run capturas`: a 390 px una pantalla falla si desborda en horizontal (dice qué elemento
lo empuja; lo que está dentro de un contenedor con scroll propio no cuenta) o si un texto de tres
o más palabras sale con una palabra por línea; y el clic de las acciones ya no es `force`. Con el
cajón, lo que quedaba: la leyenda del gráfico (32 px fuera; ahora `flex-wrap`), los selectores
de mercado y de vista de Hoy («Mejores ideas (5)» en tres líneas; ahora se desplazan en su marco
sin partir las etiquetas) y la cabecera de la tabla de Calidad («Días de cobro»). Dos capturas
nuevas, solo a 390: el menú abierto y la navegación desde él, con clics reales. Hermano,
regresión de A1: el `priceFormatter` global del gráfico con `fmtPrecio` formateaba también RSI y
MACD (valores bajo 1 con cuatro decimales), el eje se ensanchaba y el gráfico se desplazaba; ahora
cada serie lleva su formato (las de precio `fmtPrecio`, con el paso que dan sus decimales) y no
hay formateador global, que mandaba sobre el de cada serie (segunda revisión, abajo). Capturas: 68 sin fallos; a 1440, 24 idénticas y el resto con diferencias de antialiasing
salvo Calidad (relleno de columnas). Guardas: 5 tests del cajón en `Layout.test.tsx` (fallan con
el código anterior) y las dos guardas de las capturas. Queda como estaba el aviso de Vite por el
tamaño del paquete (~717 kB): es el 2.14 (rendimiento).

### Revisión del 2.12 y de A1–A6 (workflow, 23 oct)

Dos pistas en paralelo: las 35 capturas a 390 px, con un verificador por hallazgo (44
confirmados, muchos repetidos entre pantallas; 32 refutados como estéticos), y una revisión
adversarial del código de A1–A6 (abajo, cuando se verifique).

**Visual, arreglado.** La herramienta de capturas: a 390 px una página de más de 4000 px salía
recortada a la primera pantalla (`clip` sin `fullPage`), y tras pulsar un botón la cabecera fija
se pintaba a media página. Tablas que se apretaban o escondían columnas (Historial, Calibración
de expectativas, Características de la cartera, Calidad, Fundamentales, comparador de ETFs):
`lib/tablas.ts` (`TABLA_COMPACTA`, `COLUMNA_FIJA`) y `<MarcoTabla>`, una sola forma de hacerlo; en
Fundamentales y ETFs, sin `min-w` y con el rótulo fijo, de modo que las cifras se ven o asoman.
Rótulo y motivo pegados en «Valoración frente a su propia historia» («P/ESolo…»); fecha ISO en
Catalizadores (`fmtFecha`); la hora del Historial sin zona junto a un origen en UTC; los
selectores de Hoy saltan de línea en vez de recortar la opción activa; el «·» huérfano en «Lo que
NO comprar»; el «quitar» de Vigilancia tapaba el detalle (ahora va en el flujo); el porcentaje
del P&L de Portafolio se salía de su tarjeta; el botón de IA de Noticias dejaba media tarjeta al
titular; «Qué cambió» sin espacio antes de «(umbrales…)» y con el hash entero, valores que
perdían la alineación al bajar de línea y el botón de IA activo con el resumen ya a la vista
(cada toque gastaba API); los KPI de concentración en dos columnas; contraste de los títulos
del menú (1,9:1 → `slate-400`) y el significado del tachado de la barra de APIs a la vista; el
marcador de las filas desplegables de Calidad; la cabecera móvil centrada. Espacio duro: 18
literales del backend con «15 %» y espacio normal (en móvil, «15» / «% de crecimiento»), con
guarda AST en `test_formato.py`; el único exento, la etiqueta que entra en el hash de los
umbrales de «Qué cambió» (otro espacio sería otra versión). «ratio corriente ≥ 1.2» con punto
decimal en los presets del screener; «Desempleo EE. UU.» sin partir.

**Hermano serio, arreglado.** El formulario de Vigilancia lo pedía todo en % y dividía entre 100:
«ratio corriente < 1» se guardaba como 0,01 y el punto no saltaba nunca, un control de riesgo
desactivado en silencio. El catálogo dice ahora la `unidad` de cada métrica (`pct` o `veces`), el
formulario y la serie de la tarjeta la usan, el detalle sale en la unidad («21,0 % … 18,0 %», no
«0,210 … 0,180») y los puntos viejos en `veces` se leen de las dos formas (tercera revisión,
abajo). Dos tests ajustados a la cifra
nueva (`test_gramatica`, `test_thesis_watch`: la frase es la misma); el de opciones busca el «%»
con espacio duro. El recorte «Ideas nuevas al 0 %» se reconoce por una constante
(`sizing.RECORTE_SIN_HUECO_DE_RIESGO`) y no buscando el texto «0 %» suelto. Golden idéntico.

**Código, A1 (tres votos a favor), arreglado.** (1) Fail-unsafe: con el stop ya entero, Yahoo seguía
sirviendo el último cierre redondeado a dos decimales; un stop de 1,8165 con el cierre en 1,8155
se comparaba con 1,82 y salía «mantener». Ahora `_price_summary` sirve el cierre tal cual (la
pantalla lo escribe con `fmtPrecio`). (2) La traza de «¿Por qué?» y «¿Qué la cambiaría?» pintaba
los precios con `fmtNum(v, 2)`: el caso de la auditoría se leía «0,00 frente a 0,00»; ahora las
reglas de precio usan `fmtPrecio`. (3) Lo servido y lo escrito no coincidían en los empates de
medio céntimo (`round()` frente al formateador: stop 2,67 en la tarjeta, «2,68» en el disparador):
los textos escriben ahora el valor servido. Hacerlo al revés —servir con el redondeo del
formateador— cambiaba `decide` y `hoy` del golden, y eso es de Victor. (4) Los mensajes de stop
de la cartera («No se puede bajar el stop de 0 a 0») y (5) su minigráfico (32 ceros, plano y en
verde). (6) Las medias de `/history` a 4 decimales fijos (0 o el doble del precio por debajo de
0,0001). Golden idéntico; guardas en `test_precision_precios.py`, `DecisionExplicada.test.tsx`
(todas fallan con el código anterior).

**Segunda revisión (de `ea20bc9` y `eda2424`, verificada).** (1) Regresión de A7: el
`priceFormatter` global de lightweight-charts manda sobre el `priceFormat` de cada serie, así que
con `fmtNum(p, 2)` una acción de 0,003 volvía a tener todo el eje en «0,00»; se quita el global y
cada serie lleva el suyo (RSI a dos decimales, MACD como el precio si es menor que 1). (2) El
umbral sospechoso solo avisaba, y el punto seguía contando como «no cruzado»: la tesis salía
intacta con un control que el código sabía roto. Ahora queda sin comprobar (`medible: False`,
como un dato que falta) y dice qué haría («no saltaría nunca» o «saltaría siempre»); cero y
negativos siguen siendo umbrales legítimos (exento del golden por eso; el caso nuevo del golden,
para Victor). (3) El cajón: tocar el velo no devolvía el foco a «Menú», y abierto no era modal
(Mayús+Tab salía a la cabecera tapada); ahora la cabecera y el contenido quedan `inert` y el cajón
es un diálogo. (4) La lista de Hoy entre 768 y 1280 px apretaba el nombre hasta una letra por
línea: las barras de factores se ven desde `xl` y, debajo, al desplegar la fila; captura nueva a
820 × 1180 y vista «Todas» con sus guardas. (5) `fmtFecha` con hora y sin zona escribía la hora
local del navegador sin rótulo («16:35» en «Qué cambió» y «14:35 UTC» en el Historial para la
misma instantánea): ahora UTC rotulada, como el gemelo (caso nuevo en `formato.casos.json`); las
horas de las noticias, en ET. (6) Los KPI de Fundamentales a 390 px, en dos columnas. (7) Espacio
duro en los literales del frontend («IC 95 %», «0 %», «100 %»), con regla de ESLint. (8) Las
capturas fallan también si un contenedor con `overflow-x: hidden` recorta texto, y la guarda de
«palabra por línea» cuenta líneas de verdad (rectángulos del texto) y no parte por el espacio
duro. (9) Las tablas con scroll eran un `div` sin foco: con teclado no se llegaba a las columnas
de fuera; `<MarcoTabla>` (región con nombre, `tabIndex=0` y anillo de foco) es ahora la única
forma, en las 17 tablas, con guarda en `MarcoTabla.test.tsx`. Golden idéntico.

**Visual, no se toca (registrado).** El texto de la IA se pinta con el Markdown sin interpretar
(`BloqueIA`; los prompts piden Markdown): pide un renderizador seguro o texto plano, fuera del
2.12. Las 11 pestañas de la ficha en 5 filas en móvil: es el 2.6 (6 + «Más ▾»). En el gráfico,
el primer rótulo del eje de tiempo cortado y los rótulos de 70/30 del RSI sobre los ticks.

### Hermanos de A1–A6 (verificados, 23 oct)

De la revisión adversarial del código de A1–A6, los hallazgos con dos o tres votos a favor.

**A4.** Desde que manda el `as_of` más reciente, un saldo enviado solo con el día
(«2026-10-20») se guardaba como su medianoche y perdía siempre contra uno con hora anotado
antes ese día: el POST respondía 200 y seguían mandando los 10.000 de la mañana, el lado no
prudente. Un día suelto se lee como día (hoy, la hora del registro; uno pasado, su último
instante), un `as_of` unos minutos adelantado se recorta a ahora (la pantalla decía «Sin
efectivo anotado» esos minutos) y el POST dice si la anotación queda `vigente`.

**A3.** (1) yfinance da «GBp» para Londres y tres sitios lo pasaban a mayúsculas: «GBP», y la
posición se convertía como libras, cien veces su valor. Una sola lectura, `fx.codigo`, para la
cotización, el perfil y el instrumento. (2) Una fila en peniques no contaba como otra divisa:
la nota decía «Toda la cartera está en USD» y Riesgo, «moneda desconocida». (3) Dos lotes en
peniques del mismo símbolo: el primero salía dos veces y el segundo no se podía cerrar (las
filas sin convertir se reponían por símbolo; ahora por id). (4) La curva y las cerradas
también decían «moneda desconocida»; el aviso de la curva decía «por no tener histórico» de
cualquier excluida, y ahora dice el motivo de cada una. (5) El motivo pedía «Corrige la divisa
de la posición», que la app no permite: ahora dice que viene del proveedor y queda fuera.

**A2 y A5, en la cartera del contexto.** `contexto_cartera.construir`, reconstruido a una fecha:
(1) filtraba en SQL por `closed_at IS NULL`, y una posición abierta ese día y cerrada después
faltaba del capital y de los comparables mientras el mismo análisis la daba por abierta; (2)
pesaba cada posición con la cotización de hoy (ahora, el último cierre conocido entonces,
«viejo»); (3) convertía con el último tipo de la serie mientras el efectivo usaba el de
entonces: dos tipos para el mismo CAD en el mismo capital. **Encontrado de paso, en vivo:** una
cotización o unos fundamentales descargados durante el análisis llevan la hora de la descarga,
milisegundos después del `ahora` con que empezó, y `seccion_mercado` los tiraba como
«posteriores» (precio fresco de yfinance → se decidía con el cierre de ayer, «viejo»; los pares
sin señal). `pit.descargado_a_tiempo` les da un margen de 5 minutos (`MARGEN_DE_DESCARGA`); a una
reconstrucción del pasado no le cambia nada. Golden idéntico.

**A4, en otras tablas.** Los puntos de una tesis se cargaban sin mirar su `created_at` (y añadir
uno no toca `updated_at`): uno añadido el 15 de octubre cruzaba en la reconstrucción del 12 una
tesis que entonces no tenía puntos; y `resumen_para_analisis` filtraba los resultados para
saber si el evento estaba resuelto pero luego `evaluar` releía todo (el guidance anotado
después, las expectativas del evento siguiente). Ahora todo pasa por la fecha de registro.
Los dobles de los tests creaban los puntos con el reloj real y analizaban el 12 de septiembre:
se les da la fecha de su tesis. **Queda, para Victor:** un punto **borrado** después no se
puede reconstruir (no queda rastro de la baja); guardarla pide una migración (`borrado_en`).
*Resuelto (decisión 20 de Victor, 30 nov): migración 0013.*

**A6.** (1) El filtro de `Host` cerraba el DNS rebinding, pero no las peticiones simples de otra
web: con `Host: 127.0.0.1:8000`, el de verdad, un `<img>` hacia `/api/empresa/AAPL/analisis`
congelaba una instantánea inmutable y un POST sin cuerpo gastaba cuota (CORS solo impide leer
la respuesta). El mismo middleware rechaza con 403 un `Origin` que no es la interfaz ni el propio
backend, y sin `Origin`, un `Sec-Fetch-Site` de otro sitio. Las capturas sirven la interfaz en
otro puerto y se lo dicen al backend de demostración (`CORS_ORIGINS`). (2) `ALLOWED_HOSTS`
sustituía la lista y con `["mi-mac.local"]` el proxy de Vite (que llama como `localhost`)
recibía un 400 en todo; ahora se añade a los nombres de esta máquina. (3) `start.sh` decía
«Todo listo» con el backend respondiendo 400 (`curl -s`); ahora `curl -sf`.

**A1, los hermanos.** (1) Los umbrales de tendencia salían ya redondeados de `_umbral_entrar`
y `_umbral_salir`, y con ellos se medía la distancia: con la media en 1,0054 el umbral exacto es
1,0255 y el servido 1,03, así que «Qué la cambiaría» pedía «precio ≥ 1,03» con 1,0256, una
condición ya cumplida. Ahora se calcula con el exacto y solo se sirve redondeado. (2) Textos de
precio con decimales fijos: el motivo de una alerta («a 0,00, por debajo de 0,00»), el prompt
del análisis IA («Precio actual: 0,00»), el intervalo de comparables («da 0–0, y cotiza a 0»,
y servido con `round(x, 2)`), el rango de Valoración y su nota. Todos con `fmt_precio`. Golden
idéntico.

**A2 y A5, los últimos.** (1) El estado «viejo» del efectivo y el motivo «sin tipo de cambio a
esa fecha» se quedaban en `coste_oportunidad.efectivo`, que ninguna pantalla lee: la ficha daba
«Hay efectivo… no hace falta vender nada» con un tipo de hace tres semanas, y pedía «Anota tu
efectivo» con el efectivo anotado. El motor recibe `aviso_efectivo` y lo dice en el veredicto.
(2) El antiduplicado de `congelar_analisis` miraba la instantánea más reciente aunque fuera
posterior a `ahora`: con una del día siguiente en la base, cada análisis igual congelaba una
copia inmutable. Filtra como `_lectura_congelada`. **Queda, para Victor:** los lotes de posición
no guardan cuándo se anotaron (`opened_at` lo escribe el usuario), así que uno anotado hoy con
fecha atrasada entra en una reconstrucción anterior. Arreglarlo pide una columna
`registrado_en` en `positions` (migración) y decidir qué hacer con las filas viejas, sin fecha
de registro: exigirla como al efectivo las sacaría también del análisis de hoy. Golden idéntico.
*Resuelto (decisión 20 de Victor, 30 nov): migración 0012; las filas viejas, como hasta ahora y dicho.*

### Tercera revisión (de los hermanos de A1–A6, workflow, 27 oct)

Once revisores sobre los commits de la segunda revisión y de los hermanos, y tres lentes por
hallazgo (corrección, reproducción, impacto): 34 con dos o más votos, 1 descartado.

**El margen de descarga, una sola regla.** Lo introdujo `2f8d84b` solo en el análisis: al
congelar, la cotización aceptada con margen quedaba como «futura» y el replay retiraba el precio
con que se había decidido (completo=False, FAIL en `./start.sh validar`), en cada análisis en vivo
con cotización de yfinance o Twelve Data. Ahora `anomalias_temporales` aplica
`descargado_a_tiempo` a la cotización y a la puntuación de pares, y el desempate por `obtenido_en`
lleva el mismo margen (la barra o el filing de hoy descargados durante el análisis entraban solo
si venían de la caché). En `construir`, las cotizaciones se piden antes que el histórico largo,
sin cotización hoy se usa el cierre de entonces, el motivo dice cuándo la cotización es
posterior, y `_tipo_en` pasa el detector de inversión (un último punto de 13 en vez de 1,30
convertía a 10 USD sin aviso).

**Los puntos viejos en «veces», sin corte por valor.** El de la segunda revisión (≤ 0,1 → sin
comprobar) tenía tres fallos: un punto cruzado con las dos lecturas («cobertura < 10» guardado
como 0,1, con EBIT negativo) pasaba de CRUZADO a «sin medir», fail-unsafe; un umbral nuevo y
legítimo («Deuda/capital > 0,1») quedaba sin comprobar para siempre; y uno viejo de 0,15
seguía «no cruzado». Ahora los puntos nuevos guardan `unidad` al crearse, y uno viejo en `veces`
con el umbral por debajo de 1 (`LEGADO_MAX`, desde la cuarta revisión `TOPE_LEGADO` por métrica) se lee tal cual y ×100: si coinciden, ese es el
veredicto; si no, sin comprobar con lo que daría cada una. La nota de la tesis ya no atribuye
todo lo no comprobado a «falta de datos». Golden idéntico (su `D/E > 2` se lee tal cual).

**La tendencia de A1, hasta el final.** El «umbral exacto» de `9bebc3d` no llegaba a producción:
`_price_summary` servía la media de 200 sesiones redondeada (1,0054 → 1,01), y con ella decidía
el motor; ahora el motor recibe la entera y la ficha la sirve redondeada (golden idéntico). Una
condición a menos de 0,005 % del umbral se daba por cumplida (distancia redondeada a 0,0) y
«→ Comprar si:» quedaba vacío: ahora se decide con la misma comparación que la regla. «Vigilar»
decía «cotiza bajo su media» dentro de la banda, encima de ella, y pedía cerrar sobre la media sin
la banda; «mantener» decía «precio sobre su media» sin media. Los rangos del DCF, redondeados a
tres cifras significativas a propósito, salían con céntimos («147,00»): `fmt_valor_redondo`, gemelo
nuevo («147», «0,00347»). «Qué cambió» escribe los precios con `fmtPrecio`.

**Efectivo, peniques, origen y tesis.** (1) El antiduplicado filtraba por «ya existía en `ahora`»
y dos análisis solapados (el que empezó después congela antes) dejaban dos instantáneas
iguales; ahora compara con la última del mismo día. (2) «No cabe» con efectivo de tipo viejo no
lo avisaba; Hoy, con el efectivo anotado y sin tipo, pedía «Puedes anotarlo» y perdía el motivo.
(3) El «hoy» de un saldo solo con el día es el UTC; el de mañana en UTC (el hoy de quien está al
este) cuenta como hoy, y los mensajes lo dicen. (4) La fecha de apertura unos minutos adelantada
se recorta a ahora, como el efectivo. (5) Migración **0009**: vacía la moneda «GBP» que el código
anterior guardaba por «GBp»; con ella, una cerrada o una cotización sin moneda convertían
peniques como libras. (6) Con toda la cartera en peniques, Riesgo y la curva dicen el motivo
real. (7) El origen: `Sec-Fetch-Site: same-origin` pasa (la interfaz en otro puerto recibía 403
en todo POST), sin Fetch Metadata se mira el `Referer`, y el 403 dice cómo arreglarlo
(`CORS_ORIGINS`). (8) La ventana de noticias de la tesis acaba en el `ahora` del análisis, no en
el reloj de la máquina. (9) Test del filtro de puntos de `evaluar(…, ahora)`, que nada cubría.

**Frontend.** (1) El cajón abierto al pasar a ≥ md (girar el móvil) dejaba todo inerte sin
salida visible: se cierra al cruzar el punto de corte. (2) Pulsar la pantalla en la que ya estás,
o «Atrás», dejaba el foco en BODY: vuelve a «Menú». (3) `fmtFecha` sin hora usaba la zona del
navegador: ahora UTC, como el gemelo (caso nuevo y un test con otra zona). (4) El anillo de foco de
`MarcoTabla` se pinta por dentro (lo recortaba el `overflow-hidden` del ranking multifactor); el
mensaje del error también va en `MarcoTabla`, y la guarda mira los `.ts` y cualquier scroll
horizontal. (5) La guarda de «palabra por línea» ya no salta un elemento con un icono o un hijo
oculto. (6) La regla de ESLint del espacio duro ve también una cifra y su «%» separados por un
salto de línea. (7) En Hoy por debajo de 640 px, el puesto global va junto al símbolo. Capturas:
104 sin fallos.

### Cuarta revisión (de la tercera, workflow, 27 oct)

Revisores sobre `d790aa9`…`21a0b8b` y un barrido de hermanos, con las tres lentes: 22
confirmados, ninguno descartado. Cada arreglo lleva un test que falla sin él; golden idéntico.

**Lo alto.** (1) «Capturar expectativas» daba 500 con la caché fría: el calendario de Finnhub se
descarga durante la captura, llega fechado segundos después de `ahora` y `_guardar` comparaba sin
margen. Ahora `descargado_a_tiempo` e `informacion_hasta` como mucho `ahora`; fuera del margen, 422.
(2) En vivo, una posición sin cotización entraba en los pesos con el último cierre de la caché
(total 3000 frente a los 1000 de `/api/portfolio`): ese respaldo queda para las reconstrucciones.

**FX.** Un punto suelto fuera de banda convertía la serie de la candidata (volatilidad cien veces
mayor), la curva de valor y el P&L realizado: `fx.puntos_en_banda` lo trata como un día sin
publicar. El tipo de la fecha de la decisión sigue rechazándose con su motivo.

**Tesis.** La lectura ×100 de un punto sin `unidad` solo si cabe en la métrica (`TOPE_LEGADO`:
10 veces en D/E y ratio corriente, 30 en cobertura; antes un «D/E > 0,5» se leía también como 50 y
un CRUZADO quedaba sin comprobar); ×100 redondeado (0,07 × 100 ≠ 7 en coma flotante); el motivo y el
detalle con el umbral entero (0,005, no «0,01») y sin afirmar «anterior al arreglo»; con las dos
lecturas iguales, un aviso; la nota ya no dice «no se ha cruzado» de lo no comprobado; la exención
del inventario del golden decía que lo cubría el golden y lo cubre `test_thesis_watch`.

**Decisión y textos.** Los umbrales de la banda se sirven y se escriben hacia el lado en que la
frase es cierta (`redondear_precio(..., hacia=...)`: entrada hacia arriba, reducir hacia abajo);
el disparador con posición dice «Reducir si cierra en o por debajo de X (media 200 − 1 %)»; «Qué
cambió» escribe los precios con `fmt_precio` y el resultado con `etiqueta()`; un test pasa por
`seccion_mercado` (media entera al motor, redondeada a la ficha); el backtest de reglas entra con la
banda del motor y lo anota (`banda_tendencia_pct`); README y el estado vacío de Hoy nombran la banda.

**Instantáneas, fechas y origen.** El antiduplicado compara con la última congelada (`id`): una del
mismo día a una hora posterior y otra huella volvía a duplicar. La fecha de apertura de mañana en
UTC cuenta como hoy, como el efectivo. `.env.example` y el README ya no prometen «cualquier puerto»
con un nombre de `ALLOWED_HOSTS` por http (un test lo fija).

**Frontend.** Valores por acción con `fmtPrecio` (BPA del replay, DCF, valor estimado de las
tesis; la matriz con `fmtValorRedondo`), `fmtMetrica` compartido por el replay y «Qué cambió», y
ESLint contra `fmtNum` sobre un valor por acción. El anillo de `MarcoTabla` es una capa hermana por
encima de la columna fija (la tapaba en tres tablas); medido en Chromium con Tab, en reposo y
desplazada. Capturas: 104 sin fallos.

### Quinta revisión (de la cuarta, workflow, 28-30 oct)

Seis revisores sobre `5f6ddd3`…`f0d5757` y las tres lentes: 28 confirmados, 1 descartado. Cada
arreglo con un test que falla sin él; golden idéntico; capturas 104 sin fallos.

**Expectativas, apertura y FX.** Lo anotado a mano ya no recibe el margen de lo descargado ni
una fecha ilegible leída como «ahora» (422); el motivo de «escala dudosa» con fecha para una
persona y etiqueta; la fecha de apertura con otra zona se guarda en UTC; tests del filtro de
tipos fuera de banda en el P&L realizado y el coste, y del 422 de «próximos resultados».

**Tesis.** `escribir_cifras`: valor y umbrales con los decimales justos para que ninguna cifra
cambie de lado (2,997 frente a «< 3» decía «= 3»), y lejos del umbral los de siempre; el aviso de
la doble lectura llega a la ficha, a lo congelado y a «Qué cambió»; los deteriorados en la unidad
del punto (% para un margen); tests que fijan los topes de ratio corriente y cobertura.

**Decisión.** Umbrales de la banda sin ruido de coma flotante (14 × 1,02 ≠ 14,28) y redondeo hacia
un lado en decimal; el stop hacia abajo y «en o por debajo de» en todos sus textos; sin cifra de
la media, el disparador ya no escribe «—»; la distancia contra el umbral escrito; el estado vacío
de Hoy admite las «Vigilar» aplazadas; los ETF usan `decision._tendencia` (con la banda).

**Instantáneas y origen.** El antiduplicado coincide con la última por `id` o por `creado_en`;
README y `.env.example` dicen que Vite necesita `server.allowedHosts` para un nombre de
`ALLOWED_HOSTS`.

**Frontend.** BPA y precios de céntimos con `fmtPrecio` en estados financieros, Expectativas
(`fmtMetrica`), 52 semanas, calendario e informe profundo y cambio del día; ESLint más amplio; la
matriz del DCF con `fmt_cifras` (gemelo nuevo, tres cifras significativas); el anillo de
`MarcoTabla` como outline (con colores forzados el ring desaparecía).

**El efectivo con posiciones sin valorar (alta, con el visto bueno de Victor al golden).** Con
una posición abierta sin valorar (sin cotización en vivo, o con su tipo de cambio rechazado), la
ficha sumaba todo el efectivo a la parte valorada: con XYZ (~100.000 USD) sin precio y 1.000 de
efectivo, «Hay efectivo (100 %)… no hace falta vender nada» y el riesgo «sin cartera». Hoy no lo
hacía desde M3. Ahora no se suma (base `invertido_parcial`), el veredicto es INDETERMINADO y nombra
las posiciones, y el riesgo es desconocido. El golden de `analisis` cambia solo en `fx_invertido`
(COMPRAR_CON_EFECTIVO → INDETERMINADO), regenerado con su visto bueno.

### Sexta revisión (de la quinta, workflow, 31 oct)

Siete revisores sobre `2536bc3`…`b47bed2` y las tres lentes: 20 confirmados, 0 descartados. Cada
arreglo con un test que falla sin él; golden idéntico; capturas 104 sin fallos.

**Cifras frente al umbral.** `fmt_frente` / `fmtFrente` (gemelos con casos comunes) deciden los
decimales con lo que de verdad se escribe (con `round()`, 0,995 «era» 0,99 y salía «1,00» frente a
«< 1»); los usan la tesis, la serie de Vigilancia y el impacto en la tesis de Expectativas.

**Expectativas.** Sorpresa absoluta en la unidad de la fila y con signo; «parcial: sin resultado
para» con etiquetas; las horas con otra zona, en UTC; el 409 de un evento ya conocido con la fecha
para una persona; «escala dudosa» con cifras significativas («0 veces»).

**Decisión y cartera.** El stop recalculado y el tecleado, en la rejilla de precios (el tecleado,
hacia arriba); el cambio del día con los decimales del precio (ruido de float32 de Yahoo). Las
posiciones sin valorar se nombran siempre (veredicto, `aviso_cartera` y riesgo, que se mide sobre
la parte valorada y lo dice); la propia empresa sin valorar tiene el riesgo desconocido.

**Instantáneas.** El antiduplicado por `creado_en` solo mira las que ya existían en `ahora`: una
adelantada del mismo día se tragaba un cambio material. El aviso de un punto sin unidad se pinta
en el replay y en el registro de decisiones.

### Séptima revisión (de la sexta, workflow, 1 nov)

Cuatro revisores sobre `da9be69`…`2c5c6b1` y las tres lentes: 14 confirmados, 0 descartados; 13
arreglados en `a19d927` y `8621dc7` (golden idéntico, capturas 104 sin fallos). La puntuación se
escribe de su lado del umbral en el motor, «Qué cambió» y la traza (`fmt_frente` con signo); una
sola volatilidad para el stop (`vol_diaria_pct`) en la cartera, Hoy y la ficha; el antiduplicado
ignora las instantáneas futuras también por `id`; la serie de un punto de tesis no cambia de lado
al redondearla; la calidad de beneficios escribe cada valor de su lado de los umbrales; el aviso
de cartera parcial ya no afirma una dirección, no sale sin tamaño ni repite la lista; el riesgo
nombra también las posiciones sin histórico; y un tope sin aplicar llega al veredicto de la ficha.
Queda para Victor el decimocuarto: los stops guardados antes fuera de la rejilla (abiertas entre
el 30 sep y el 20 oct) siguen fuera; se arreglan leyéndolos en la rejilla o con una migración que
los normalice, y las dos cosas cambian lo que se compara.

### Octava revisión (de la séptima, workflow, 6 nov)

Cuatro revisores sobre `a19d927`…`4e25934` y las tres lentes: 17 confirmados (12 distintos), 0
descartados; los 12 arreglados en este commit (golden idéntico, capturas 104 sin fallos). La
puntuación se escribe frente a TODOS sus umbrales (`fmt_frente` acepta una lista) en la traza, «¿Qué
la cambiaría?», el historial, el replay y la fila de Hoy (`/historial` sirve los `thresholds`); una
distancia pendiente no se escribe como cero (precio en %, y la estabilidad de la confianza); la tabla
«Evolución» de la calidad de beneficios, frente a los umbrales de su regla, y el FCF/beneficio a la
vista cuando da el aviso; la volatilidad del stop de la cartera ya no caduca con la caché (al listar,
la copia vencida; al abrir, una descarga) y `stop_por_clase` dice cuándo es el punto medio de la clase;
el backtest de reglas mide la volatilidad con `vol_diaria_pct`; el aviso de cartera parcial es la misma
frase en Hoy y en la ficha (`sizing.aviso_cartera_parcial`), con su variante sin ninguna valorada;
sin parejas posibles no se avisa de «0 de 0» en la ficha ni en Hoy; y el estrés de Cartera dice qué
parte del dinero mide y qué posiciones deja fuera (sumando los lotes del mismo símbolo).
Queda para Victor: en `sizing` el control de correlación sigue con `aplicado: false` cuando no hay
ninguna pareja posible (se filtra al enseñarlo; cambiarlo allí cambia el golden de `sizing`), y los
backtests de reglas guardados se midieron con la volatilidad vieja (entre 0,1 puntos de stop y el punto
medio de la clase con 21–62 cierres): volver a ejecutarlos, junto con lo ya pendiente de la banda.

### Novena revisión (de la octava, tres revisores, 14 nov)

Tres revisores sobre `79a2f2d` (cifras, cartera, avisos), cada hallazgo reproducido antes de
arreglarlo: 15 confirmados, 14 arreglados en este commit (golden idéntico). Cifras: las condiciones
de puntuación se sirven sin redondear (0,1247 salía 0,12 en la traza y 0,13 en «¿Qué la cambiaría?», y
la confianza veía 0,05 donde había 0,0496); «Qué cambió» escribe la puntuación frente a todos sus
umbrales, en la explicación y en la fila; la fila de Hoy y la del historial usan los umbrales de su
propia decisión (`umbrales_puntuacion` por fila); Señales, frente a las fronteras de su etiqueta
(`label_thresholds`); cada evidencia de calidad, frente a los umbrales de su cifra; y la distancia al
stop ya no sale «0,0 %». Cartera: el estrés va en dólares y lee el mismo histórico que el stop (un año
vigente o caducado hace menos de un día; el largo, solo si se descargó hace menos de un día desde la
décima), y nombra cada
posición que deja fuera con su motivo; un lote con fecha de apertura atrasada mide su stop con lo
que se sabía entonces; un rescate `viejo` no vale para congelar un stop; un lote de coste 0 no tiene
stop. Avisos: la nota de la base no afirma una dirección con posiciones sin valorar (en ningún estado
del efectivo); Hoy sin candidatas no habla de un tamaño; el veredicto ya no pide anotar un efectivo
que no se sumaría ni cita una lista vacía.
Queda para Victor el decimoquinto: el stop por clase que se congela al abrir una posición sin
histórico se dice en la respuesta y en pantalla, pero no se guarda; después no se puede bajar al
medido. O se guarda su origen (migración, `positions.stop_origen`) o no se congela hasta poder
medirlo (cambia el control del RC1).

### Décima revisión (de la novena, workflow, 14 nov)

Cuatro revisores sobre `ca24ed8` y las tres lentes: 17 confirmados (13 distintos), 0 descartados;
los 13 arreglados en este commit (golden idéntico). Cartera: el histórico largo (7 días en la caché)
ya no pisa a una copia de un año más reciente ni mide el stop con datos de días, y el minigráfico lee
lo mismo; el estrés de crisis de `/riesgo` va en dólares, con una serie de cambio de veinte años; al
abrir con las fuentes caídas vale un rescate de horas; una apertura atrasada más de un año se mide con
el histórico largo; y el aviso tras abrir ya no promete «se puede subir». Cifras: «Qué cambió» sirve
los umbrales con que escribe la puntuación (`umbrales_puntuacion`) y la fila los usa; la IA recibe la
puntuación de su lado de la etiqueta; el objetivo y la distancia al coste no salen «0,0 %»; el informe
a fondo, la salud (Altman Z con sus `umbrales`) y el riesgo abierto escriben cada cifra frente a lo que
la clasifica. Avisos: con efectivo anotado sin tipo y posiciones sin valorar, la nota conserva el
motivo del tipo de cambio; y «la lista de abajo» solo sale si algo se revisaría, nombrándolo.

### Undécima revisión (de la décima, workflow, 14 nov)

Cuatro revisores sobre `12c2d02` y las tres lentes: 18 confirmados (15 distintos), 0 descartados;
los 15 arreglados (golden idéntico). Cartera: la serie de cambio empieza en una fecha fija antes de
2008 (`INICIO_FX_HISTORICO`), una sola ventana y una sola entrada de caché para todos: contada desde
hoy, en octubre de 2027 dejaba de cubrir 2008 y recortaba el episodio de toda la cartera sin decirlo;
una apertura atrasada de 9 a 11 meses usa el largo si el año no deja los 63 cierres del stop; el
riesgo abierto se suma y se compara sin redondear (tres de 2,004 % daban «6,0 %» sin aviso); las
opciones toman la realizada de la copia reciente, no de un largo de días; y hay test del largo de días
sin copia reciente. Cifras: el informe a fondo tiene una sola lista de fronteras por cifra
(`deep_dive.UMBRALES`, servida como `umbrales`) para la lectura, los riesgos, el veredicto, el prompt
de la IA (también el Altman Z) y las casillas, y escribe así el margen y el crecimiento; «Qué cambió»
escribe cada lado con los umbrales de su traza (`umbrales_puntuacion_antes` y `_ahora`); el screener
y los comparables (R² y el intervalo con sus dos decimales) escriben cada cifra frente a lo que la
decide. Avisos: «Esa posición abierta sin valorar» va pegada al paréntesis que la nombra, delante de
«Si no tuvieras nada…»; y el motivo del tipo de cambio va junto a «no se pudo pasar a dólares».

### Duodécima revisión (visual, workflow, 18–20 nov)

Una revisión distinta: no del diff, sino de la app en pantalla. 104 capturas a 1440, 820 y 390 px y
cinco recorridos grabados (backend de demostración), descritos por seis revisores y verificados por
otros seis: 102 observaciones confirmadas (7 altas, 29 medias, 66 bajas). Se arreglaron por temas,
cada uno en su worktree, con tests que fallan sin el arreglo; golden idéntico.

- **El stop perforado ya no se calla** (las 7 altas menos una). Hoy repasa el stop de TODAS las
  posiciones abiertas, también las de fuera del mercado barrido (`contexto_cartera.stops_de_la_cartera`,
  servido como `cartera` en `/api/signals/today`), con un panel rojo y «Para vender» que las cuenta; sin
  precio dice «sin comprobar», nunca «nada urgente». Una sola regla (`decision.stop_perforado`). El
  Portafolio tiene columna Stop (`positions[].stop_perforado`) y el riesgo abierto nombra la posición.
  Los recuentos de Hoy cuentan todas las abiertas. *Corregido en la revisión 13:* aquí decía que «cuadran
  con la cartera», y no era cierto: el repaso usaba el último cierre de la lista y no la cotización (KO
  a 112 con stop 116: perforada en el Portafolio, «por encima» en Hoy), daba `por_encima` con un precio
  viejo, tomaba el stop agregado de los lotes y no el de cada uno, y la lista cacheada con otra cartera
  dejaba fuera de «Mi cartera» lo abierto después de puntuar. Ahora el stop de cada lote es
  `portfolio.stop_del_lote` (el del Portafolio), el precio es la cotización con el cierre de la lista
  de reserva (fail-safe), un precio viejo por encima del stop es «sin comprobar», la cotización fallida
  se recuerda un minuto (`cache.RECORDAR_FALLO`) y Hoy sirve `lista_desfasada` (golden idéntico).
- **Pantalla:** las tablas con desplazamiento lo indican (`MarcoTabla`), las pestañas de la ficha caben
  en una fila en móvil, al navegar se vuelve arriba, el gráfico ya no se queda con la rueda; el Markdown
  de la IA se pinta (`MarkdownIA`, sin HTML del modelo) y sus botones se apagan con la IA apagada; los
  campos del DCF leen la coma decimal; 0,00 % ya no sale en verde (`signoLeido`).
- **Datos:** el screener separa «sin dato» de «no pasa»; ETFs avisa de los que descarta; el estrés del
  Portafolio puede medir 12 meses (y una peor ventana positiva sale con su signo); el informe a fondo dice
  qué no pudo comprobar; «Qué cambió» explica la caja «Sin datos» y enseña la tesis invalidada junto a la
  decisión; Expectativas avisa cuando el trimestre estimado no es el del real; Mercado y Salud fechan sus
  cifras.

**Pendiente de Victor (revisión 12):**
- Golden `tesis` y `analisis`: con cero titulares en la ventana de 14 días, el punto de noticias debería
  quedar «sin comprobar» (observación alta 050). Hoy cuenta como comprobado, como decidía un test escrito
  a propósito («una descarga buena sin titulares sí es una comprobación»). El arreglo está hecho y no se
  ha integrado porque cambia esos golden. *Aplicado el 30 nov (decisión 3).*
- Golden `dcf_ficha`: añadir `moneda` a los valores de partida del DCF para rotular FCF y deuda; sin él,
  los rótulos van sin moneda (no se supone).
- Reglas: si la postura del informe a fondo debe bajar con comprobaciones sin dato, si el DCF entra en
  ella, si el informe debe leer el último trimestre, y si una tesis invalidada debe cambiar la acción.
  *Aplicado el 30 nov (decisiones 4 y 5).*
- Que el tamaño sirva a qué ideas afecta cada recorte, de forma estructurada (hoy la tarjeta lo deduce
  del texto); cambia los golden `sizing` y `hoy`.
- Bajas sin tocar: sectores (*hechos el 1 dic, decisión 21*) y categorías en inglés, dos volatilidades con nombre parecido, empates en
  «más pegadas / más sueltas», colores repetidos en la leyenda del gráfico, rotulación de ETFs
  (solapamiento, AUM/Patrimonio) y textos internos como «versión de los umbrales d252a79».

### Decimotercera revisión (sobre `86dbd6a`, 21–23 nov)

Cuatro revisores sobre el commit de la revisión visual (stop y Hoy, backend, pantallas, costuras entre
backend y frontend); cada hallazgo verificado antes de arreglarlo. ~25 hallazgos, 16 distintos, todos
arreglados en tres worktrees con un test que falla sin el arreglo; golden idéntico (11 «igual»).

- **El repaso de stops de Hoy, igual que el Portafolio.** Ver la nota «Corregido en la revisión 13» de
  la duodécima: cotización con el cierre de la lista de reserva (perforado si cualquiera lo perfora),
  stop de cada lote (`portfolio.stop_del_lote`, extraído del Portafolio), precio viejo por encima del
  stop = «sin comprobar», fuente y antigüedad del precio en pantalla, fallo total de cotización
  recordado un minuto (`cache.RECORDAR_FALLO`; con las fuentes caídas eran 27 s por petición) y
  `lista_desfasada` con lo que cambió en la cartera desde que se puntuó la lista (la huella se queda en
  la caché, no viaja en la respuesta).
- **Estrés y opciones:** con el histórico largo vigente y la copia de un año más reciente, se empalman
  (`_cierres_empalmados`, reescalado en la costura) en vez de quedarse con uno; el motivo de «sin
  histórico» viaja por posición.
- **Informe a fondo:** el prompt de la IA recibe los umbrales sin comprobar; con el calendario o la SEC
  caídos, la lista de catalizadores dice qué fuente no respondió (`catalysts_sin_comprobar`) en vez de
  «Ninguno identificado».
- **Expectativas:** el modelo interno corregido en la revisión 12 es otra fuente
  (`app: modelo interno v2`): una fila v1 de otro trimestre es inmutable y bloqueaba la nueva. Una por
  métrica y trimestre (±45 días), y cada estimación que no se registra dice por qué; con fecha prevista
  pero sin trimestre que publicar, el motivo ya no dice «sin fecha prevista».
- **Mercado:** el calendario caído es `events: null` con su `error` (antes, una lista vacía = «no hay
  resultados»); la pantalla lo dice con «Reintentar» y cuenta «40 de N».
- **Qué cambió:** «Sin datos → Mantener» explica la acción por defecto con las reglas evaluadas; cada
  punto de tesis lleva `tesis_id` y `disparador_id`, y la pantalla agrupa el mismo punto que llegaba por
  el ejercicio y por el trimestre (y separa los de otra tesis).
- **Pantallas:** los campos del DCF que admiten negativos (FCF base, deuda neta, crecimientos) sin
  `inputMode="decimal"`, cuyo teclado de iOS no trae «-»; las pestañas de la ficha en una fila desde
  `xl`; el cambio del día de la cabecera con `signoLeido`; ceros neutros en Portafolio, Tesis y
  Vigilancia (y sin `?? 0` en Tesis); «(1A parcial)» sin partirse; Markdown de la IA (encabezado vacío,
  código, lista numerada interrumpida); Señales avisa de los símbolos que descarta por encima de 15.

**Pendiente de Victor (revisión 13):** lo de la revisión 12 sigue abierto (golden `tesis`/`analisis`
y `dcf_ficha`, reglas de la postura del informe, recortes del tamaño estructurados) y M3, que esta
revisión no cambia: la lista sigue cacheada 6 h, ahora diciendo qué cambió. Bajas sin tocar: el caso
de `_fin_objetivo` con un trimestre sin publicar entre el último conocido y el del evento, y que
«Atrás» no restaura el desplazamiento.

### Rediseño de la navegación (24 nov, `d4779c6`…`0fe65c2`)

Victor: «para un usuario inexperto le costaría identificar cómo utilizar la aplicación (…) hay
demasiadas pestañas (…) quiero un diseño más simple», y «que las alertas de compra y venta sean más
claras». Plan y maqueta en `docs/PLAN_NAVEGACION.md`, aprobados el mismo día. Seis piezas, cinco
de ellas en worktrees, cada una con tests que fallan sin el cambio; golden idéntico (11 «igual»).

- **Menú de 15 entradas a 3** (Inicio, Explorar acciones y ETFs, Mi cartera) más Herramientas
  avanzadas; barra inferior en el móvil; búsqueda por símbolo en todas las pantallas; rutas en
  `lib/rutas.ts` y las viejas redirigen con su consulta (y un test impide escribirlas a mano).
- **Inicio**: atención (stops, sin comprobar, alertas; un fallo de la cartera nunca es «nada
  urgente»), 3 ideas, tu cartera, mercado, «Pregúntale a la IA» y próximos resultados.
- **Avisos de compra y venta** (`lib/avisos.ts`, `AvisoDeAccion`): una acción por idea y por
  posición, con su frase y sus cifras; «Sin sitio» cuando la idea no cabe en la cartera.
- **Carga sin bloqueo**: la lista guardada al momento con su antigüedad (`vencida=aceptar`),
  `useListaDiaria` compartido entre pantallas y una primera pasada de 40 empresas. El presupuesto
  de descargas cuenta ahora también EDGAR.
- **Mi cartera** (3.1, 3.2), **un solo DCF** (3.3), **Pregúntale a la IA**
  (`POST /api/ia/preguntar`) y la **ficha en 4 pestañas** con «Qué dice la app» en una frase.

**Decidido por Victor (24 nov), tal como está implementado:**
- DCF con crecimiento medido negativo: los factores bajista y alcista se intercambian, de modo que
  el bajista es siempre el más bajo (antes crecía más que el alcista). Ningún golden lo toca.
- DCF con FCF ≤ 0 o sin acciones: el informe a fondo no lo precarga y el módulo sí lo valora, con
  rangos negativos (golden `dcf_modulo`, `fcf_negativo`). Se quedan así las dos vistas.
- «Pregúntale a la IA» pide el coste estimado (`count_tokens`, no genera texto) al abrir Inicio,
  para que las sugerencias envíen al tocarlas.

- El DCF inverso de las decisiones conserva sus propias constantes (`DESCUENTO_BASE` 9 % y
  `TERMINAL_BASE` 2,5 %, `app/analisis_empresa.py`), aunque hoy coincidan con el escenario base
  del módulo: unirlas ataría las decisiones a cualquier cambio de los supuestos del módulo.
- «Explícamelo con IA» en la ficha abre el informe completo y su narrativa; no hay un endpoint
  que explique la traza de la decisión.
- Inicio no tiene ETFs del día: no hay universo de ETFs que puntuar.
- Bajas: tesis y vigilancia siguen como dos listas; «PER» y «P/E» conviven en algunas pantallas;
  la primera lista de una instalación nueva cubre uno o dos sectores hasta que avanzan las pasadas.

### Decimocuarta revisión (del rediseño, sobre `4ca3352`, 24–25 nov)

Cuatro revisores sobre `fa287e2..4ca3352` (navegación e Inicio, carga e IA, DCF y ficha, cartera);
48 hallazgos reproducidos, arreglados en cuatro worktrees con un test que falla sin el arreglo
(`3aa2ae1`, `5c44517`, `4a861a7`, `1147f7f`). Golden idéntico (11 «igual») en todos; el H1 del DCF,
aparte, cambió `dcf_modulo` con el visto bueno de Victor.

- **Una sola verdad de cada posición.** Inicio decía «En orden» de una posición que Explorar mandaba
  vender: `/api/portfolio` sirve el repaso de Explorar (`repaso`, con la lista guardada) y Inicio y
  Mi cartera lo leen con `atencionDeCartera`, por símbolo. Con la lista caducada, su cierre ya no
  pasa por precio de ahora (`contexto_cartera.senales_para_el_stop`): sin cotización, «sin comprobar».
- **Nada dice «Comprar» si no se puede** (`avisoDeLaFila`): ni una idea comprada después de calcular
  la lista, ni las filas fuera de la lista corta cuando ninguna idea cabe
  (`shortlist.sin_hueco_de_riesgo`), ni un stop sin repasar («Revisar», no «Mantener»).
- **Instantáneas solo de listas completas.** Cada pasada parcial congelaba una lista a medias como la
  del día (`instantaneas.sin_congelar`; un día sin lista completa se queda sin foto). La lista de
  memoria envejece de verdad (vieja a las 6 h, la vigencia de la caché).
- **IA:** delimitador de la pregunta a prueba de cierres anidados; caché por huella de lo que se le
  manda (otra lista u otro día no aciertan); coste de cada intento a la tarifa de su modelo; la ficha
  de una lista vieja lo dice. Con Finnhub guardado no se vuelve a bajar EDGAR, y lo que ninguna fuente
  tiene se recuerda 24 h.
- **DCF:** EDGAR caído es 502 con «Reintentar», no «no existe»; suelo del crecimiento declarado
  (`CRECIMIENTO_MINIMO`, −50 %) y explicado, en vez de un 422 que abría «Tus entradas»; el 3 %
  supuesto no pierde su procedencia al recalcular; «Reducir» dice que el stop no se comprobó.
- **Ficha y móvil:** «Qué cambió» solo se abre con una pulsación (al volver con «atrás» congelaba dos
  veces); un término ya no se abre y cierra al tocarlo; objetivos táctiles de 44 px en Explorar e Inicio.

**Decidido por Victor (25 nov):** el DCF con FCF negativo enseñaba «Si va bien» por debajo de «Si va
mal» (H1 de la valoración). Aplicado: bajista y alcista intercambian sus supuestos, la amplitud y la
sensibilidad se miden sin signo (el orden de «el que más mueve» se invertía) y no hay factor si el
rango no es positivo; la ficha dice por qué «Si va mal» lleva el crecimiento alto. Cambió el golden
`dcf_modulo`, solo en sus 4 casos `fcf_negativo`, con su visto bueno.
Fuera a propósito: sin clave de Finnhub no se recuerda el «no hay datos» (al añadir la clave volverían);
un análisis congelado antiguo no se marca viejo por umbral (sería una regla nueva); y si en Explorar se
elige otro mercado, puede decir otra cosa de una posición que Inicio (el repaso usa el mercado por defecto).

### Decimoquinta revisión (de la decimocuarta, sobre `d2f2741`, 25 nov)

Cuatro revisores sobre `4ca3352..d2f2741` (cartera, carga e IA, DCF y ficha, y las costuras entre los
cuatro arreglos de la 14, que se habían hecho por separado); 25 hallazgos reproducidos, todos
arreglados en tres worktrees con un test que falla sin el arreglo (`05bb5c2`, `cec4f4f`, `7431d5e`).
Golden idéntico (11 «igual»). Antes, `554dc7c`: `npm audit fix` sin `--force` (vite, zod, undici,
minimatch; solo el lockfile) y el job `auditoria` del CI en verde.

- **Una fuente caída no completa la lista.** Los fallos de las fuentes iban a «sin datos» y la lista
  salía completa y congelaba decisiones inmutables tomadas sin ellos: ahora «la fuente falló» impide
  completar y congelar (y se reintenta, con el tope de pasadas), «la fuente no la tiene» no.
- **El stop, con una sola regla** (`contexto_cartera.estado_del_stop`) para el repaso y para cada
  fila: con una cotización, aunque sea vieja, el cierre de la lista no da «por encima»; un precio de
  antes de abrir un lote no cuenta para su stop; el agregado de varios lotes usa el stop más protector,
  también el recalculado de un lote sin stop guardado (en vivo), y la ficha avisa con el repaso de su
  símbolo. Inicio, Mi cartera, la fila y la ficha dicen lo mismo.
- **Lo que dice la regla, de lo que mira la regla:** Inicio y Mi cartera ya no dicen «la regla no manda
  vender» de posiciones fuera de la lista, compradas después o aún sin puntuar; sin efectivo anotado no
  es «Sin sitio», es «tamaño sin calcular» (`sin_hueco_de_riesgo` puede ser `null`).
- **DCF:** solo viajan los escenarios que tocaste (con un FCF de signo contrario, el bajista volvía a
  salir por encima); un 502 al recalcular no borra lo que se veía; el informe dice por qué no trae DCF
  con FCF ≤ 0; el 422 de dato que falta lo nombra en la cabecera `X-Dato-Que-Falta` (en el cuerpo
  cambiaba el golden). «Qué cambió» ya no se reabre al volver con «atrás».
- **Carga e IA:** la edad de la lista avanza y sale de una sola fuente; la pantalla dice si el día se
  queda sin instantánea; la caché de la IA ya no depende del «hace N min»; tarifas del modelo de
  respaldo (confirmadas en la tabla oficial) y el 502 de un rechazo dice lo que pudo cobrarse.

**Pendiente de Victor (revisión 15):**
- Sin ninguna cotización, el repaso da «por encima» con el último cierre de la lista
  (`tests/test_today.py:724`, regla de la revisión 13). Lo fail-safe sería «sin comprobar»; cambiaría lo
  que la app dice cada vez que fallan las fuentes de cotización.
- El agregado de varios lotes con alguno sin stop guardado decide ahora con el stop recalculado de ese
  lote (fail-safe, y quita la contradicción entre Inicio y la ficha). El golden no tiene ese caso; si se
  prefiere esperar, es el bloque de `posiciones_para_decidir(service=…)` en `7431d5e`.
- Fuera a propósito: `contexto_cartera` sigue importando de `routers/portfolio` (`stop_del_lote`,
  `_cotizacion`): ya era así; moverlo al dominio es de la Fase 4.

### Avisos por correo con la app cerrada (30 nov, pedido por Victor)

Victor eligió el canal (correo), qué avisar (stops y alertas de precio) y la frecuencia (cada cosa nueva y
un resumen diario tras el cierre). Sobre la vigilancia que ya existía para las alertas
(`scripts/revisar_alertas.py`, cron):

- **Correo** (`app/correo.py`): SMTP de la biblioteca estándar con la cuenta de Victor (contraseña de
  aplicación en `.env`, variables `CORREO_*`); nunca lanza, nunca manda la contraseña sin cifrar y no
  la escribe en ningún sitio (tests de cada uno). `notify.avisar` manda a escritorio y correo a la vez.
- **Stops** con el repaso de siempre (`contexto_cartera.repaso_con_la_lista_guardada`, movido del
  router sin cambiar su comportamiento): avisa al entrar en `perforado`, una vez, y tras tres pasadas
  `sin_comprobar`, con enfriamiento de 24 h. Lo avisado se guarda en `avisos_enviados` (migración
  0010, aditiva).
- **Horario en ET** (`app/avisos.py`): revisión completa en sesión (lunes a viernes, 9:30–16:20 ET);
  fuera de sesión no descarga nada. **Resumen diario** desde las 16:10 ET, una vez por día laborable,
  con una sección de lo que falló que nunca se omite.
- **`./start.sh vigilancia instalar | quitar | estado | probar`**: en macOS, un LaunchAgent cada
  15 min; en otros sistemas, la línea de cron. La tarjeta de vigilancia de Mi cartera dice si el
  correo está configurado y si salió el último.

Probado de punta a punta con un SMTP local sin cifrado (se niega a mandar la contraseña y lo dice) y
con una pasada completa sobre una base temporal. Sin probar aquí: un envío real y el LaunchAgent en
un Mac. Falta: festivos de EE. UU. (un festivo se revisa como un día normal) y el resumen de un día en
que el Mac durmió toda la tarde (se pierde).

### Sesión de decisiones (30 nov): todo lo recomendado, y fusionar

Victor: «sí a todo, y fusiona». Se fusiona la rama tal cual y cada decisión se aplica después, en PRs
pequeños; un cambio de golden aprobado aquí se regenera en su PR con este visto bueno.

**Reglas (cambian lo que la app dice):**
1. Stop sin ninguna cotización: «sin comprobar», citando el último cierre de la lista (deja de valer
   la regla de la revisión 13 y su `tests/test_today.py:724`). — **Hecho**: `estado_del_stop` solo da
   `por_encima` con una cotización; sin ninguna, «solo el último cierre de la lista, X el D: sin
   cotización de ahora» (sigue perforando). Un test por camino (Inicio y Mi cartera, la fila, la ficha,
   Explorar, los correos) en `tests/test_decisiones_30_nov.py`; la fila de Mi cartera escribe el cierre.
2. Varios lotes con alguno sin stop guardado: se mantiene el stop recalculado en el agregado.
3. Tesis sin titulares en 14 días: el punto de noticias queda «sin comprobar» (golden `tesis` y
   `analisis`). **Hecho**: motivo propio («la fuente respondió, pero sin ningún titular…»), distinto
   de la descarga fallida; el test escrito para lo contrario, cambiado.
4. Postura del informe a fondo: con comprobaciones clave sin dato no puede ser «constructiva»; el DCF
   no entra; sí lee el último trimestre. **Hecho**: `stance_motivo` y `stance_por_recuento`; el
   trimestre posterior al ejercicio solo resta (`trimestre_posterior`); el alcance lo dice todo.
5. Tesis invalidada: la posición pasa a «Revisar» (el motor de reglas no cambia). **Hecho**: aviso
   `revisar_tesis`, con una sola fuente (`/api/theses/vigilancia` sirve `estado` y `vigente` con la
   regla de la ficha) en Inicio, Mi cartera, Explorar y la ficha.
6. «Objetivo» fuera de la pantalla de Explorar (el motor lo conserva para el backtest). **Hecho**:
   también el disparador «Tomar beneficios en…» de «Cuándo actuar».
7. Stop por clase de una posición sin histórico: provisional, recalculado cuando haya histórico.
   — **Hecho**: `decision.stop_guardado` lo lee como no fijado (se recalcula con `stop_del_lote`) y
   `stop_provisional` lo marca en la fila, el repaso, la traza del motor, la creación y los correos;
   «Fijar stop» lo deja fijar por debajo. Migración 0011 (aditiva, `positions.stop_provisional`) para
   los nuevos; los ya guardados se deducen del valor (el punto medio exacto desde su coste).
8. M3: lo que depende de la cartera (tamaño y stops) se recalcula en cada visita; la puntuación
   sigue en caché. — **Hecho**: `signals.con_la_cartera_de_ahora` al servir la lista (también la
   caducada): decisiones de las posiciones y lista corta con su tamaño; el repaso de `/api/portfolio`
   y la IA leen las mismas decisiones. `lista_desfasada` y la huella, retiradas (contrato y frontend).
9. M16: Altman Z no se aplica a financieras; el ROIC con impuesto supuesto lleva su aviso en todas
   partes. **Hecho**: `aplica: false` y `no_aplica` en el informe y en Salud; `aviso_roic` en
   Multifactor y el aviso en los puntos de tesis de ROIC.
10. Backtests guardados con la regla o la volatilidad viejas: invalidados («sin calibrar») hasta
    volver a ejecutarlos; el backtest puntúa por sector, como la lista del día (M10). — **Hecho**:
    cada resultado guarda `version_metodo` (2) con la banda, el umbral, el filtro y los números
    del stop y del objetivo de su clase (`rule_backtest.marca_del_metodo`; mover `TOPES_STOP`,
    `STOP_VOLATILIDADES`, `CIERRES_VOL` o `RATIO_OBJETIVO` invalida lo medido con los de antes),
    y al leerlo `rule_backtest.vigencia` exige los de ahora;
    uno de otro método llega sin sus cifras (`leer_guardado`: ni `fiable`, ni esperanza, ni
    escenarios), con sus `diferencias` y lo que dijo entonces (`medido`). Ninguna fila se borra.
    La volatilidad vieja no dejó huella en lo guardado: solo la fecha (antes del 6 nov 20:30 UTC,
    commit 79a2f2d) lo prueba, y solo hacia atrás; por eso el criterio es la versión. El backtest y
    la lista llaman a `factors.puntuar_sector` (z-score dentro del sector y `MIN_SECTOR_SIZE`), con
    el sector del mercado (`markets.sectores_de`, `--mercado`) y los pares con datos en cada fecha.

**Correcciones técnicas:**
11. Tipo de cambio y noticias con el momento del análisis, no la hora real. — **Hecho**: el
    momento llega a toda la cadena y se filtra con `punto_en_el_tiempo` (`en_la_mano`,
    `en_ventana`, nuevos). Noticias: `evaluar_noticia(…, ahora=, obtenido_en=)` sin
    `datetime.now`; en una reconstrucción, `get_news(…, hasta=)` (Finnhub `to`); Vigilancia
    toma su momento después de descargar. Cambio: `tipo_desde_observaciones(moneda, puntos,
    ahora, obtenido_en)`, `inicio_de_ventana(ahora)`, `fx.conocidos_en`, `_fx_completo(…,
    ahora=)` en `contexto_cartera` y el efectivo. En vivo, igual (golden igual y tests en vivo).
12. Una banda de tipo de cambio por divisa (inversión cerca de la paridad). — **Hecho**:
    `fx.RANGOS_30_ANOS` (FRED desde 1996, redondeado hacia fuera, cada extremo con su fecha) y
    `fx.MARGEN_BANDA` (10 %); `fx.banda` y `fx.zona_ciega`. La libra del revés ya no pasa; el
    euro y el franco siguen en su zona ciega, dicha en `validar`. Sin rango propio, sin
    detector como antes y dicho en la nota de la cartera; un NaN lo para `a_por_usd`. Las
    cifras se escribieron sin red: `validar` las compara con la serie real
    (`coherencia.rango_historico`). Tests en `tests/test_momento_y_bandas_fx.py`.
13. Servir con el redondeo del formateador (golden `decide` y `hoy`). — **Hecho**:
    `datos.redondear_precio` redondea con `formato.redondear` (a la mitad hacia arriba sobre la cifra
    decimal); el stop de 90,615 se sirve 90,62, como se escribe. Sobra el apaño de la revisión de A1
    (los textos ya no escriben el servido por el redondeo; el stop de una posición se sigue
    escribiendo hacia abajo, por la regla de la revisión 5); un provisional guardado con `round()`
    se sigue reconociendo.
14. Umbral de la banda de tendencia sin ruido de coma flotante; aprobado que los ETF usen la banda
    del motor. — **Hecho**: media, banda y cierre en decimal (`decision._exacto`), sin la poda a nueve
    decimales, que movía el umbral bajo el céntimo; el backtest de reglas compara con
    `_tendencia`. Los ETF ya usaban la regla del motor: confirmado en el README. Golden igual.
15. Stops guardados fuera de la rejilla (30 sep–20 oct): leídos en la rejilla, del lado que protege.
    — **Hecho**: `decision.stop_en_rejilla` (hacia arriba; la misma regla del stop tecleado al abrir)
    en la comparación, en pantalla y en «Fijar stop», sin migración que reescriba datos.
16. Correlación con 0 parejas: «no aplica» (golden `sizing`). — **Hecho** (visto bueno del golden
    `sizing` y `analisis` el 1 dic): con una sola posición el control de correlación sale con
    `aplicado: null`, `no_aplica: true` y el motivo «No aplica: una sola posición, sin parejas que
    medir.»; `todos_los_limites_aplicados` no lo cuenta en contra y el registro no avisa. El coste de
    oportunidad deja de filtrarlo con `parejas_posibles` (lee `no_aplica`), y Explorar («Cómo se
    repartió el tamaño», plegado y sin rojo) y la ficha (el coste de oportunidad, también el de
    «Evaluar idea» y el de una instantánea) lo dicen; una respuesta de antes (`aplicado: false` con
    0 parejas) se lee igual (`limiteNoAplica`).
17. Recortes del tamaño estructurados y la banda en `thresholds` (golden `sizing` y `hoy`). —
    **Hecho**: `sizing.recortes_ideas` (`{texto, limite, ideas, todas}`, en el orden de `recortes`) y
    `thresholds.banda_tendencia_entrar_pct` / `_salir_pct`; la tarjeta (`recortesDe`) ya no busca el
    símbolo en el texto y el estado vacío de Explorar escribe «+ 2 %».
18. Moneda en los valores de partida del DCF (golden `dcf_ficha`). — **Hecho en `dcf_ficha`**: EDGAR
    declara la moneda de sus estados (`moneda: "USD"`, la única que lee) y los valores de partida la
    sirven. **Hecho en pantalla** (visto bueno del golden `dcf_modulo` el 1 dic): `entradas.moneda`
    en `POST /api/valuation/{s}` y en el `dcf` del informe a fondo (`null` sin declarar); rotula el
    FCF de partida y la deuda neta de «De dónde salen las entradas» del módulo y del pie de
    `ResumenDcf` (ficha e informe), que antes no los enseñaba. El servicio falso de los tests
    (`fakes_empresa`) declara la moneda como EDGAR.
19. Puntos viejos de tesis en «veces»: aprobados los topes de `TOPE_LEGADO` (10, 10, 30), confirmar
    la unidad sin borrar el punto y un caso en el golden. **Hecho**: `PATCH
    /api/theses/triggers/{id}/unidad` y su botón en Tesis y vigilancia; caso
    `puntos_viejos_en_veces` en el golden `tesis` (y `TOPE_LEGADO` pasa de exento a cubierto).
20. Aprobada la migración 0009; nuevas, aditivas: `registrado_en` en los lotes y el rastro de los
    puntos de tesis borrados. — **Hecho**: 0009 sin tocar. **0012** (`positions.registrado_en`,
    puesta por el código al anotar; las filas viejas, NULL): una reconstrucción solo cuenta los
    lotes comprados y anotados en su `ahora` (`contexto_cartera.lote_abierto_en`, una regla para
    decidir y para la cartera del contexto, antes dos copias); los de antes de la columna entran
    por su fecha de compra y la posición reconstruida lo dice (`lotes_sin_registro`,
    `aviso_registro`). **0013** (`thesis_triggers.borrado_en`): quitar un punto lo marca, no lo
    borra; todo el que lee puntos pasa por `analisis_empresa.puntos_de_la_tesis` (hoy, los no
    quitados; en `ahora`, `punto_en_el_tiempo.existia_en`). Encontrado de paso: borrar una tesis
    dejaba sus puntos huérfanos y vigentes, y la siguiente tesis heredaba el id (SQLite lo
    reutiliza) y los puntos; ahora se quitan con ella. Las dos migraciones solo se deshacen sin
    nada que perder (como 0004 y 0008).
21. Sectores en español. — **Hecho**: una tabla, `etiquetas.SECTORES` (los once GICS, los de Yahoo
    del perfil y las claves de ETF que ya estaban), con los términos de la sección «Sectores» de
    `docs/GLOSARIO.md` y un test que compara las dos; `nombre_de_sector` / `nombreDeSector` al
    escribirlos. El dato servido no cambia; sí los textos del backend que nombran un sector y los
    rótulos del tablero de mercado, que tenían su propia traducción.

**Aplicadas el 1 dic (20 y 21), en un worktree y sin commit.** Golden: los 11 componentes,
«igual» (el golden congela el reloj en `AHORA` y los lotes del paquete de extremos se anotan
entonces; los sectores solo están como clave, `sectores[].key` en `hoy` y `posiciones[].sector`
en `riesgo_cartera`, que no cambian). Fixtures del frontend: cambian `empresa_completa` y
`empresa_deuda_parcial`, solo el aviso del riesgo abierto («Consumer Staples» → «Consumo
básico»). Contratos: en una reconstrucción, `lotes_sin_registro` y `aviso_registro` en la posición
del análisis (`posiciones_para_decidir`) y en las del contexto de cartera; `DELETE
/api/theses/triggers/{id}` marca en vez de borrar (misma respuesta) y responde 404 a uno ya
quitado, como `PATCH …/unidad`; `DELETE /api/theses/{id}` quita sus puntos; `label` de
`/api/market/sectors` con los términos del glosario («Utilities» → «Servicios públicos»,
«Tecnología» → «Tecnología de la información», «Industriales» → «Industria», «Comunicaciones» →
«Servicios de comunicación»); los textos con un sector (`recortes` del tamaño, `avisos` del riesgo
abierto, `nota` de la exposición por sector, `aviso_sectores` y `motivo` del Multifactor), en
español; `etiquetas.json` exporta `sectores` y `casos_sector`; dentro, `pit.existia_en`,
`contexto_cartera.lote_abierto_en` y `sin_registro`, `analisis_empresa.puntos_de_la_tesis`,
`etiquetas.SECTORES` y `nombre_de_sector`. Tests en `tests/test_decisiones_30_nov_registro.py`,
`tests/test_decisiones_30_nov_sectores.py`, `test_etiquetas`, `test_glosario` y en el frontend
(`etiquetas.test.ts`, `MiCarteraPage.test.tsx`): todos fallan sin su cambio. Fuera: los prompts de
la IA siguen pasando el sector de la fuente; la industria de Finnhub del perfil (el sector de una
posición) no está en la tabla y sale tal cual; una posición o una tesis borrada y el stop subido con
«Fijar stop» siguen sin rastro para las reconstrucciones.

**Aplicadas el 30 nov (3, 4, 5, 6, 9 y 19), en un worktree y sin commit.** Golden: solo cambian
`tesis` (los casos `un_ejercicio` y `con_nan`, cuyo punto de noticias no tiene titulares en la
ventana, y el caso nuevo `puntos_viejos_en_veces`) y `analisis` (los seis casos con tesis y sin
titulares en la ventana: la tesis pasa de `intacta` a `sin_comprobar`, y con ella `faltan`, el
factor de completitud de la confianza y el atractivo del coste de oportunidad); los demás nueve
componentes, «igual». Contratos nuevos: `estado` y `vigente` en cada tesis de
`/api/theses/vigilancia`; `lecturas` en el resultado de un punto viejo en «veces»; `PATCH
/api/theses/triggers/{id}/unidad`; en el veredicto del informe, `stance_por_recuento`,
`stance_motivo`, `no_aplica` y `trimestre`; `aplica` y `motivo` en la Z de Altman (informe y
Salud); `aviso_roic` en Multifactor; `aviso` del ROIC en el catálogo de métricas vigilables. Fuera: el informe a fondo no usa el ROIC (no hay aviso que
poner); la confirmación de unidad solo vale para puntos de métrica en «veces» con la duda (409 si
no); y la tesis de una idea que no tienes no cambia su aviso.

**Aplicadas 11 y 12, en un worktree y sin commit.** Golden: los 11 componentes, «igual» (el
de `tesis` pasa el `ahora` que antes ponía el reloj congelado; en `umbrales.py`, las
mutaciones de `RANGOS_30_ANOS` y `MARGEN_BANDA` sustituyen a la de `BANDAS_POR_USD`).
Contratos: sin cambios en la API servida (solo la nota de la cartera, si alguna divisa no
tiene banda); dentro, `fx.BANDAS_POR_USD` desaparece y salen `RANGOS_30_ANOS`,
`MARGEN_BANDA`, `INICIO_RANGOS`, `banda`, `zona_ciega` y `conocidos_en`;
`tipo_desde_observaciones` e `inicio_de_ventana` piden `ahora`; `_fx_completo` y
`tipos_de_cambio`, también; `evaluar_noticia` pide `ahora` (y `obtenido_en`);
`get_news` acepta `hasta`; `validar` añade la fila `rango_historico:<moneda>`. Fuera: las
cifras de la tabla no se han contrastado con FRED (sin red; lo hace `validar`, tarea 22).

**Aplicadas el 1 dic (13, 14, 17 y 18), en un worktree y sin commit.** Golden, una decisión cada
vez: la 13 cambia `decide` (18 casos) y `hoy` (6), solo `levels.stop` en empates de medio céntimo,
un céntimo arriba (90,61 → 90,62; 117,73 → 117,74); la 14, nada; la 17, `sizing` (los 10 casos:
`recortes_ideas`) y `hoy` (`sizing.recortes_ideas` y las dos claves de la banda en `thresholds`);
la 18, `dcf_ficha` (los 5 casos `defaults`: `moneda: "USD"`; el servicio falso del golden declara la
moneda como EDGAR). Los otros siete componentes, «igual». Contratos nuevos: `recortes_ideas` en el
tamaño de la lista corta, la banda en `thresholds` de `/api/signals/today`, `moneda` en
`/api/stocks/{s}/valuation/defaults` y en el payload de `financials` de EDGAR; los niveles servidos
cambian un céntimo en los empates. Tests en `tests/test_decisiones_30_nov_cifras.py` y en el
frontend (`avisos`, `TodayPage`), todos fallan sin su cambio.

**Aplicada el 1 dic (10), en un worktree y sin commit.** Golden: los 11 componentes, «igual»
(el golden de `decide` pasa `reglas` sin `vigente`, y el juicio se hace al leer lo guardado; la
nueva constante `VERSION_METODO` va a `EXENTOS`, cubierta por `tests/test_backtest_vigente.py`).
Fixtures del frontend reexportadas: `hoy_completo` y `hoy_sin_candidatas` ganan `validacion_reglas`.
Contratos: `GET /api/signals/rule-backtest/estado?clase=` (nuevo); `validacion_reglas` en
`/api/signals/today`, y la confianza, los escenarios y el pie de cada fila leídos en cada visita
(`_con_las_reglas_de_ahora`), también en la lista servida de la caché; en `POST
/api/signals/rule-backtest`, `mercado` en la petición (por defecto `us_sp500`; 404 si no existe)
y, en la respuesta y lo guardado, `version_metodo`, `stop`, `puntuacion` (`sectores`,
`sin_sector`, `nota`), `mercado`, `sector` en cada operación y `descartes.sin_sector` /
`sector_pequeno` (el objetivo simulado es `RATIO_OBJETIVO`, hoy el mismo 2); lo
que devuelve `_stored_rule_backtest` lleva `vigente` y `guardado_en`; `confianza.evaluar` acepta
`reglas`; el script acepta `--mercado`. Pantalla: panel «¿Están validadas las reglas?» en
Herramientas avanzadas › Señales (motivo, diferencias y la orden), la fila de Explorar con el
porqué y el enlace, el factor «Reglas validadas con histórico» de la confianza de la ficha, el
resultado del botón con sus sectores, y el universo por defecto del botón con tres empresas de
cada sector. Fuera: el backtest del modelo (`run_walk_forward`, la
calibración de probabilidades) sigue con el z-score global; los pares del backtest son los de su
universo y no el sector entero del índice; el sector es el de hoy; y el momentum y los
fundamentales del backtest siguen saliendo de sus fuentes point-in-time, no de las de la lista.
Tarea 23 de Victor: volver a ejecutar el backtest (`scripts/run_rule_backtest.py`), mejor con
`--n 110` (10 por sector).

**Aplicadas el 1 dic (16 y 18 en pantalla), con el visto bueno de Victor del 1 dic al golden que
estaba detenido, en un worktree y sin commit.** Golden, una decisión cada vez:
- **16**: el control de correlación sin parejas posibles pasa de `aplicado: false` a `aplicado:
  null` con `no_aplica: true`, y con él `todos_los_limites_aplicados` de `false` a `true`, en
  `sizing` (casos `una` y `excede_posicion`) y en `analisis` (casos `completa|vacia`,
  `deuda_parcial|vacia`, `stop_perforado|vacia` y `completa|vacia|noticias_a_10_y_20_dias`), porque
  el coste de oportunidad de la ficha copia los controles del dimensionador. Nada más cambia (el
  motivo nuevo es prosa y no entra en el canon).
- **18 en pantalla**: `entradas.moneda: "USD"` en los 20 casos de `dcf_modulo` que valoran (los dos
  `sin_deuda` sin deuda tuya son un 422, sin `entradas`). Nada más cambia.

Los otros componentes, «igual». Contratos: en cada control del tamaño, `aplicado: null` y
`no_aplica: true` cuando no aplica (en `/api/signals/today`, en el coste de oportunidad de
`/api/empresa/{s}/analisis` y en las instantáneas nuevas); `entradas.moneda` en `POST
/api/valuation/{s}` y en `dcf.entradas` de `/api/deep-dive/{s}`. Tests en
`tests/test_decisiones_30_nov_cifras.py` y en el frontend (`avisos`, `TodayPage.explorar`,
`QueCambioSection`, `ValuationSection`, `DeepDiveSection`), todos fallan sin su cambio.

**Tareas de Victor:** 22, `./start.sh validar` con claves (de ahí sale M11: las canadienses que EDGAR
no lea dirán «sin datos comparables»); 23, volver a ejecutar el backtest tras el 10; 24, activar los
avisos por correo (`.env` y `./start.sh vigilancia instalar`, `probar`). Sin regla de permisos para
las etiquetas de git: las crea Victor en GitHub.

## Revisión a fondo del 24-dic-2026

Victor pidió revisar toda la aplicación, arreglar lo que hiciera falta, quitar los documentos que ya
no se usaban y mejorarla. Es la primera revisión hecha con **Yahoo de verdad**: hasta entonces todo se
había probado con datos fabricados. EDGAR, FRED, Finnhub y Twelve Data siguen sin comprobar.

**Cómo se hizo.** Nueve revisores, uno por zona, dieron 132 hallazgos; otros nueve los comprobaron uno
a uno (131 confirmados). Cada zona la arregló un agente con sus tests, otro intentó romper el parche y
se corrigió. Al juntar las nueve, cuatro revisores más miraron solo las costuras, y encontraron
dieciocho fallos que ningún parche tenía por separado. El golden no se movió en ningún momento.

PRs [11](https://github.com/Vict0rL1/Stock-Insights/pull/11) (Yahoo real, dependencias),
[12](https://github.com/Vict0rL1/Stock-Insights/pull/12) (escala por acción, documentos) y
[13](https://github.com/Vict0rL1/Stock-Insights/pull/13) (lo demás). El detalle de cada zona está en
su commit; los comentarios del código citan esta revisión como «24 dic».

**La causa que más fallos explica: la escala por acción.** Yahoo reescribe todo el histórico con cada
desdoblamiento, y lo guardado y las cuentas de la SEC siguen en la de antes. Diez NVDA compradas antes
del 10×1 salían con −64,6 %, «perforado» y «vende»; Booking, con un PER de 0,9 en vez de 23; una
decisión sobre NFLX se cerraba para siempre como «stop −90 %»; NVIDIA tenía en el backtest un PER de 2
en 2021. De ahí `app/desdoblamientos.py`, que ajusta al leer y no reescribe nada.

**La segunda: un fallo que se daba por una ausencia.** Yahoo racionando se leía «JPM no cotiza
opciones», «XIU.TO no es un ETF» o una lista del día completa sin 74 empresas, que además se congelaba.

**Por zonas**, lo que cambió para quien usa la app:
- *Motor*: lo que ya no cotiza (WBD, KVUE) se dice, en vez de dar su último cierre por el precio de hoy;
  fuera del NASDAQ 34 filas que no eran empresas vivas (warrants, preferentes, excluidas). Los backtests
  anteriores quedan sin calibrar: veían los desdoblamientos y los dividendos posteriores.
- *Valoración*: cada ejercicio con las acciones de su propio 10-K; un ADR no se valora por acción
  ordinaria; patrimonio y múltiplos negativos dejan de leerse como bajos; el DCF de un banco avisa.
- *Cartera*: fecha de compra, venta parcial y de otro día, borrar un error, sin dobles envíos; los fondos
  dentro de un ETF se abren un nivel; la correlación se empareja por fechas.
- *Tesis y expectativas*: solo se mide con cierres terminados; «Registrar resultados» antes del 10-Q ya no
  guarda el trimestre anterior; un 8-K se analiza por su comunicado y no por su portada.
- *Avisos*: una alerta gastada se puede rearmar, y el resumen dice los ratos en que nadie miró.
- *Opciones*: vencimientos elegidos por plazo y comparados entre los mismos («sube un 461 %» era el
  mensual entrando en la ventana); con el mercado cerrado se dice.
- *Pantallas*: de cuándo es la comprobación, buscar en Explorar desde cualquier vista, y «no está en el
  S&P 500» solo cuando es verdad.

**De las costuras**, dos que se veían mucho: una escisión multiplicaba tus acciones (cien Corteva, 666,5)
y «Crear alerta» se quedaba en «Creando…». `tests/test_costuras.py` y los de cada zona.

**Patrimonio negativo en la puntuación** (decisión de Victor, 24 dic). Se dejó fuera del PR 13 porque cambia
recomendaciones, y se aplicó en el [14](https://github.com/Vict0rL1/Stock-Insights/pull/14): ROE y
deuda/capital no puntúan con patrimonio negativo en la lista, el Multifactor ni los backtests
(`VERSION_METODO` 4 y `VERSION_CALIBRACION` 3). El golden sale igual, pero no tiene ningún caso así: no lo avala.

Lo que mueve costó tres mediciones, todas con datos de Yahoo. La primera decía 24 acciones y no llevaba los
intereses de la deuda; la segunda, 16, con Hilton en «comprar», pero tomaba de Yahoo unos ingresos de Hilton que
son menos de la mitad de los de su cuenta de resultados y se dejaba fuera a AutoZone. La buena, con las cuentas
anuales de las 502 empresas: 17 cambian, y de las 31 con patrimonio negativo suben Verisign, SBA y TransDigm y
bajan HP, Iron Mountain y Wynn. Se midió también que restara (contarla como la peor deuda/capital de su sector):
cambian 29, y las 31 pasan de tener 2 en «evitar» a 9 (quitándolos, 3). Lo aprobado era quitarlos.

Tras fusionarlo, tres revisores no encontraron ningún camino por el que siguiera puntuando, pero sí que un
backtest de cripto idéntico al de ahora caducaba por el ROE, y que uno sin versión no decía qué le faltaba.

**Con el calendario de resultados caído, la compra se aplaza** (decisión de Victor, 24 dic). El PR 13 dejó de
decir «no presenta» cuando no se había podido mirar, pero seguía en «Comprar» con un aviso. Ahora un fallo de
Finnhub aplaza la compra y la falta de clave solo avisa. La lista y la ficha preguntaban cada una por su lado,
sin distinguir las dos cosas: ahora es `app/calendario.py`. De paso: la lista guardada se corrige sola cuando el
calendario vuelve (un fallo de un minuto la dejaba sin compras seis horas), un 200 de Finnhub sin el calendario
cuenta como fallo y no como «nadie presenta», y «Qué cambió» ya no achaca el paso de «Comprar» a «Vigilar» a
una instantánea sin traza. El golden sale igual: ningún caso tiene el calendario caído.

Cuatro revisores lo intentaron romper antes de subirlo y encontraron dieciséis fallos, todos reproducidos. Los que
más importaban: con Finnhub colgado, abrir la lista guardada tardaba 33 s; con la cuota casi gastada, la pantalla
enseñaba las compras y el registro del día se guardaba sin ellas; la IA podía decir «Comprar» de una acción que
Explorar tenía aplazada; y sin red, el calendario tapaba el aviso de que el precio era viejo.

Una segunda ronda miró solo esos arreglos y encontró ocho más: la lista esperaba 2 s y los reintentos duran 3, así
que con una clave rechazada decía siempre «Finnhub está tardando en contestar»; y con el calendario caído por la
tarde, un día ya registrado decía que no lo estaba y una venta nueva no entraba. Cuatro salían de lo mismo, no
recordar bien lo último que se supo: ahora hay una sola memoria, que apunta el resultado de cualquier consulta.

**Con EDGAR caído, el día no se guarda en el historial** (decisión de Victor, 25 dic). La lista se puntúa entonces
con la última copia de las cuentas, de hasta una semana, y se congelaba como la decisión del día. Se sirve igual,
pero ya no cuenta para medir si la app acierta. Al mirarlo salió el mismo hueco con los precios: rescatados de la
caché, sus compras no pasan de «Vigilar» y el día constaba registrado sin ellas. Las tres causas (cuentas, precios,
calendario) se deciden ahora en un sitio, `signals._registrar_el_dia`.

Dos revisores lo intentaron romper antes de subirlo. La primera versión se habría pasado de estricta: una sola
empresa que EDGAR no diera dejaba seis días sin registro, y agotar el tope de llamadas que se pone la propia app,
con EDGAR contestando a todo, contaba como una caída. Ahora hacen falta tres empresas y puntuar espera su turno
(`app/cuota.py`). Y se quedaba corta: las cuentas viejas de Finnhub o Yahoo no contaban.

**Tres avisos que se callaban** (decisión de Victor, 25 dic). Los tres salieron de la revisión del 24 y
esperaban su sí:

- *Tesis con patrimonio negativo.* «Deuda/capital > 3» quedaba sin comprobar cuando la empresa pasaba a deber
  más de lo que tiene, y la posición perdía el «Revisar». Ahora está cruzado. Solo ese ratio y solo hacia
  arriba: en un ROE sin lectura el signo no dice si es mejor.
- *Correo de una alerta que salta con la app abierta.* La gastaba la pantalla y la vigilancia ya no avisaba. Se
  descartó que la app no la gastara, porque sin vigilancia programada no quedaría cuándo saltó, y también una
  marca de «ya avisada», que obligaba a rellenar las de antes para no mandar el correo de las de octubre: se
  guarda lo que falta por avisar, con el precio de ese momento.
- *Ratos sin vigilar de los stops.* El resumen los decía de las alertas y no de los stops, que son los que
  mandan vender.

## Informe del repaso de seguridad (0.9)

| Punto | Estado | Detalle |
|---|---|---|
| `.env` en `.gitignore` y `.env.example` sin claves | Ya estaba bien | Corregida la pista de `DATABASE_PATH` (relativa a `backend/`). |
| Ninguna clave en el historial de git | Ya estaba bien | Nunca se versionó un `.env`; ningún patrón de clave en `git log -p`. |
| uvicorn solo en 127.0.0.1 | Ya estaba bien (por defecto) | Ahora explícito en `start.sh`, con guarda. |
| CORS solo el Vite local | Ya estaba bien | `localhost:5173` y `127.0.0.1:5173`, sin credenciales. |
| Tickers validados en la frontera | **Arreglado** | 6 rutas sin validar (2 llegaban al proveedor); patrón endurecido (empieza por letra o número). |
| Rutas tapadas | **Arreglado** (encontrado de paso) | `/api/etfs/recomendar` nunca llegó a su manejador. |
| Dependencias | **Arreglado** | `npm audit fix` (nanoid, source-map-js); `pip-audit` sin avisos. |
