# De dónde salen los datos

Las fuentes, la caché, las divisas y los logos: qué se pide, a quién, cuánto se guarda y qué
pasa cuando falla.

## Las fuentes y sus límites

| Fuente | Uso | Tier gratuito |
|---|---|---|
| **SEC EDGAR** | Estados financieros, filings, insiders | **Gratis, sin key** — fuente prioritaria |
| **FRED** | Macro (tasas, curva, inflación, desempleo) y tipos de cambio | Gratis con key |
| Finnhub | Cotizaciones, perfil, fundamentales TTM, noticias, calendario, pares | ~60 llamadas/min |
| Twelve Data | Histórico de precios | 8/min y ~800 créditos/día |
| **Yahoo Finance** (yfinance) | **Única fuente** del precio y el momentum de la lista del día, las opciones, el histórico largo, los desdoblamientos y los ETF. Respaldo de la cotización, el histórico, el perfil, los múltiplos y los tipos de cambio | Sin key; no oficial, puede romperse |
| Anthropic (Claude) | La IA (`docs/IA.md`) | De pago, solo bajo demanda |

Notas: el endpoint de velas de Finnhub dejó de ser gratuito en 2024, por eso
el histórico viene de Twelve Data. IEX Cloud cerró en 2024; Polygon.io ahora
se llama Massive (no se usan).

**Yahoo, con datos reales** (24 dic 2026). Es la fuente que más se usa y la que más
sorpresas da. Lo que el proveedor (`providers/yfinance_provider.py`) ya tiene en cuenta:

- yfinance se traga los errores y contesta como si el símbolo no existiera, así que se le
  pide que los enseñe y se distingue «no existe» de «falló»;
- el cierre anterior sale de las barras diarias, no del precio fuera de horario;
- el P/S de quien cotiza en una moneda y publica en otra divide dos monedas, y falta;
- una clase de acción se escribe con guion («BRK-B») aquí y en la SEC, y con punto en
  Finnhub y Twelve Data (`app/simbolos.py`);
- el histórico viene reescrito con cada desdoblamiento, así que lo guardado antes y las
  cuentas de la SEC se llevan a la misma escala al leerlos (`app/desdoblamientos.py`);
- en la misma columna que los desdoblamientos apunta las escisiones (8 de los 18 del
  S&P 500 en el último año). Se reconocen porque el factor no es una proporción sencilla
  (`es_desdoblamiento`): ahí cambia la escala del precio, no el número de acciones. Por eso
  hay dos factores: `factor_desde` para un precio, un coste o un stop, y
  `factor_de_acciones_desde` para las acciones que tienes y para el BPA que una empresa
  publica;
- el cierre ajustado resta también los dividendos de después: Verizon cerró a 56,96 el 1
  mar 2019 y salía a 36,76. Cada barra trae los dos: `close`, el ajustado (velas,
  rendimiento, volatilidad), y `close_sin_dividendos` (los múltiplos, y medir cómo salió
  una decisión congelada);
- de una empresa comprada o excluida sigue contestando con su último cruce, que no es el
  precio de ahora: va como viejo y con `ya_no_cotiza` (el criterio, en
  `docs/PORTFOLIO_RISK.md`);
- de un fondo cuya composición no publica (GLD, BND) contesta una lista vacía: es una
  respuesta, y se dice. No haber podido leerla es un fallo, y no se guarda.

**La SEC, cómo se leen las cuentas** (`providers/edgar.py`; escrito sin poder contrastarlo
con EDGAR, ver `TODO.md`). Se sirven hasta ocho ejercicios y doce trimestres:

- **Cada cifra, la que se publicó primero y en el documento de su periodo.** Una
  reexpresión posterior no la cambia, y un dato que solo aparece como comparativo en el
  10-K de otro año no se usa: retrasaría la fecha en que se conoció el ejercicio.
- **Una etiqueta XBRL por partida:** la primera de la lista que llega al último periodo.
  Otra completa la historia solo si dan la misma cifra en todos los periodos que comparten;
  si no, los años de antes del cambio quedan sin ese dato.
- **El ejercicio se reconoce por su cierre menos diez días** (Johnson & Johnson cerró 2022
  el 1 ene 2023 y 2023 el 31 dic) y se llama como lo llama la empresa en sus tres últimos
  10-K (Home Depot: 2024, el que cerró el 2 feb 2025), igual que sus trimestres.
- **Las acciones, las de la portada del propio 10-K**, no la primera del año natural, que es
  la del anterior. Sin portada propia, la primera que llegue tras el cierre; nunca una de
  antes.
- **`LongTermDebt` incluye la parte que vence en un año**, que se suma aparte: se le resta,
  y su linaje en `fuentes` lo dice (`derivado`, `restado`).

`GET /api/stocks/{symbol}/financials` las sirve con el BPA y las acciones en la escala del
precio, y lo dice solo cuando pasa: `periods[].desdoblamiento` en cada ejercicio ajustado, o
`desdoblamientos_sin_comprobar` si Yahoo no contestó y van como se presentaron. Qué se hace
con ellas (la escala, los ratios sin lectura, el crecimiento que no se puede medir) está en
`docs/VALORACION.md`.

**El calendario** del panel de Mercado (`GET /api/market/calendar`) sirve los 120
resultados más próximos de los 14 días y `total`, cuántos hay antes de recortar
(la pantalla enseña 40 y dice «40 de N, los más próximos»). `tuyos` son los de tu cartera,
buscados en todo el calendario y con el símbolo como lo tienes anotado; `sin_cubrir`, las
tuyas de otra bolsa que no salen (SHOP.TO), de las que no se afirma que no presenten. Si el
calendario no responde, los cuatro son `null` y `error` dice por qué, y la pantalla lo
pinta como fallo, con «Reintentar»: con `events: []` un calendario caído se leía
«Ninguna empresa anuncia resultados en los próximos 14 días» (revisión 13).

**La curva de tipos y los datos macro** (`/api/market/yield-curve` y `/macro`) hacen lo
mismo: `error` si no se leyó ninguna serie de FRED, y `aviso` si faltan algunas o si es la
última copia guardada, con su antigüedad. Las series se piden desde el día 1 de un mes: con
el día exacto la clave de la caché cambiaba a diario y la copia de ayer no se encontraba.

## Cómo se minimiza el gasto de API

El coste es una restricción de diseño, no una optimización posterior:

| Palanca | Detalle |
|---|---|
| **EDGAR primero** | Una descarga de `companyfacts` (gratis, caché 24 h) alimenta ratios, crecimiento, DCF, Altman Z y Piotroski F. **También la puntuación diaria**: los múltiplos salen del último ejercicio publicado más el precio que la descarga de momentum ya trajo, así que puntuar las 502 del índice cuesta **cero llamadas de Finnhub**. Antes iban ahí y su tier de 60/min se agotaba en los primeros 60 símbolos, dejando el resto sin puntuar y secando la cuota que necesitan noticias y calendario. Los desdoblamientos con que se ajustan esas cuentas vienen en la descarga masiva; quien mira una sola empresa (la ficha, Valoración, el diario de decisiones) los pide aparte, una vez al día. |
| **TTL por tipo de dato** | Cotización 1 min · histórico 6 h (el largo, 7 días) · fundamentales/filings 24 h · desdoblamientos 24 h · calendario 12 h · cadena de opciones 1 h (sin horquillas no se guarda: `docs/OPCIONES.md`) · **pares 7 días · composición de ETFs 7 días**. La copia de los desdoblamientos deja además de valer cuando abre Nueva York (9:30 ET, `cache.CADUCA_AL_ABRIR`): la de ayer no trae el de hoy. Si no se consigue otra, se sirve marcada como vieja. |
| **Un fallo se recuerda** | El de una cotización, 1 min; el de los desdoblamientos, 15 (`cache.RECORDAR_FALLO`), haya o no una copia vieja que servir: con las fuentes caídas, los reintentos (tres por fuente, 3 s de espera por fuente) se pagan una vez, no en cada petición. Y quien pide muchos datos seguidos deja de insistir a una fuente que no contesta: tras tres fallos de EDGAR al puntuar un mercado (`app/cuentas_edgar.py`) o dos de FRED en el panel de Mercado (`cache.Pasada`), sigue con las copias guardadas y dice lo que no tiene copia (en el Multifactor, esas empresas quedan fuera del ranking: `docs/MOTOR.md`). |
| **Carga perezosa en la UI** | La vista de ticker solo pide datos de la pestaña abierta; el resto no gasta nada hasta que la abres. |
| **LLM bajo demanda** | La interpretación de una noticia solo se genera con botón explícito, con `max_tokens` acotado, y se guarda con hash del prompt: repetirla no vuelve a llamar al API. |
| **Screener acotado** | Evalúa el universo que le das (máx. 25 tickers) con fundamentales cacheados, en vez de fingir un barrido de mercado imposible con tiers gratuitos. |
| **Rate limiter multiventana** | Modela límites simultáneos (Twelve Data: 8/min *y* 800/día) y salta un proveedor sin cuota antes de gastar la llamada. |
| **Bloqueo por resultados** | Una sola llamada al calendario, cacheada 12 h, cubre el mercado entero: aplicar el filtro a 500 empresas cuesta lo mismo que a una. Entrar dos días antes de una presentación convierte una apuesta de factores en cara o cruz, así que la compra se **aplaza**, no se descarta. Si el calendario no se pudo consultar (Finnhub caído o sin clave), no se aplaza: la regla queda sin comprobar y la compra lo advierte. |
| **Cuota para quien mira** | Puntuar el mercado deja libre una de cada cuatro llamadas de cada fuente (`router.trabajo_de_fondo`): si no, abrir una ficha mientras tanto daba error en todo durante un minuto. |
| **Una descarga, no dos** | Dos pantallas que piden a la vez el mismo dato esperan a la misma descarga (`MarketDataService`), en vez de pagarla dos veces y chocar al guardarla. |
| **Contador visible** | Cada API muestra sus llamadas restantes en la barra lateral. |

## Arquitectura de datos

```
endpoint HTTP → MarketDataService → CacheStore (SQLite, TTL por tipo de dato)
                                  → DataRouter  (orden de fuentes por tipo,
                                                 rate limits, backoff, fallback)
                                  → DataProvider (edgar | fred | finnhub |
                                                  twelvedata | yfinance)
```

- **`DataProvider`** (`backend/app/providers/base.py`): interfaz común; cada
  API es una clase intercambiable. Si una API muere, se reemplaza una clase.
- **Caché primero** (`backend/app/cache/cache.py`): toda respuesta se guarda
  con timestamp y conserva su `source` original al servirse desde caché.
- **Router de fuentes** (`backend/app/providers/router.py`): orden por tipo de
  dato, salta proveedores sin key o sin cuota, reintenta con backoff
  exponencial y cae a la siguiente fuente ante rate limit. Que una fuente diga
  «no existe» no corta la cadena (Finnhub gratuito lo dice de toda la bolsa de
  Toronto): solo si lo dicen todas las consultadas es un 404. Si una dice que no y
  otra falló, es un fallo (502), y se sirve la última copia marcada como vieja.
- **Capa LLM** (`backend/app/llm/`): interfaz `LLMProvider` con implementación
  Anthropic; la app funciona igual sin `ANTHROPIC_API_KEY` (el endpoint
  devuelve 503 explicándolo).

### Decisiones de arquitectura

- **SQLite con migraciones Alembic** (`backend/migrations/versions/`, nunca
  destructivas): `init_db()` migra al arrancar, con una copia de la base antes
  de cada migración. App local de un solo usuario; la base vive en
  `backend/data/app.db` (gitignored).
- **Unidades normalizadas:** márgenes, ROE, crecimientos y yields se guardan
  como *fracción* (0.25 = 25 %) sin importar cómo los reporte cada API.
- **Las API keys nunca llegan al navegador:** el frontend habla solo con el
  backend local (proxy `/api` en Vite).
- **El precio ancla se captura al crear el escenario**, no al evaluarlo: sin
  ese ancla el registro de aciertos no podría existir. Tras un desdoblamiento, el
  ancla y los valores estimados se llevan a la escala de hoy y se dice
  (`aviso_escala`), igual que si no se pudo comprobar o solo se sabe hasta una
  fecha. Un escenario cuyo precio no se ha movido desde que se guardó no es un
  fallo: no entra en la tasa de aciertos ni en el error mediano.

## Divisas: sumar dólares con euros es la peor clase de error

La cartera sumaba `market_value` de todas las posiciones sin mirar la moneda.
Una posición canadiense y otra estadounidense se sumaban como si un dólar fuera
el otro, y eso no daba un aviso ni un hueco: daba **un número perfectamente
creíble y equivocado**, del que además cuelgan los pesos, la concentración y el
presupuesto de riesgo.

En una cartera de prueba con siete posiciones en USD, dos en CAD y una en JPY:

| | |
|---|---|
| Suma cruda (lo que hacía antes) | **102.440** |
| Total realmente convertido | **45.362** |

Más del doble. La posición japonesa contaba 56.000 ¥ como 56.000 $ — un 147 %
de más ella sola.

### La trampa está en la dirección, no en la conversión

FRED publica los tipos pero **sin dirección uniforme**:

    DEXCAUS  =  dólares canadienses por UN dólar estadounidense   (1,37)
    DEXUSEU  =  dólares estadounidenses por UN euro               (1,08)

Los dos son «el cambio con el dólar» y van en sentidos opuestos. Leer uno del
revés convierte 1,37 en 0,73 y la cartera sale casi al doble o casi a la mitad,
sin fallar ni avisar. Así que en `analysis/fx.py` la dirección va **escrita a
mano en cada entrada con el título literal de FRED al lado**, y hay un test que
lee ese título y comprueba que coincide con la dirección declarada: invertir una
sola entrada hace fallar cuatro tests.

Encima hay una segunda red: una banda de cordura por divisa. No valida el
mercado — detecta la inversión. Se aplica dos veces: al recibir la serie del
proveedor (`validacion.py`: fuera de banda es un fallo del proveedor, como un
NaN, así que no se guarda en caché y se prueba la siguiente fuente) y al convertir.

Desde el 30 nov (decisión de Victor; propuesta del revisor B6) la banda de cada
divisa es **su rango de 30 años** (`fx.RANGOS_30_ANOS`: el mínimo y el máximo de
la serie diaria de FRED desde 1996, redondeados hacia fuera, con la fecha de cada
extremo al lado) **ensanchado un 10 % por cada lado** (`fx.MARGEN_BANDA`). Antes
eran bandas puestas a ojo, tan anchas que no veían una inversión cerca de la
paridad: la libra a 0,75 por dólar, leída del revés, da 1,33, dentro de su vieja
banda (0,4–1,5); con la nueva (0,43–1,03) se rechaza, y también en su mínimo de
2022. El dólar canadiense a 1,37 del revés (0,73) sigue fuera (suelo 0,83).

| Divisa | Rango de 30 años (por dólar) | Banda | Zona ciega |
|---|---|---|---|
| CAD | 0,91–1,62 | 0,83–1,78 | 0,83–1,21 (2007–2014, y por poco en 2021) |
| EUR | 0,62–1,21 | 0,56–1,33 | 0,75–1,33 (**hoy**, ~0,86) |
| GBP | 0,47–0,94 | 0,43–1,03 | 0,97–1,03 (nunca en 30 años) |
| AUD | 0,90–2,08 | 0,82–2,29 | 0,82–1,22 (2007–2014) |
| CHF | 0,70–1,83 | 0,64–2,01 | 0,64–1,57 (**hoy**, ~0,80) |
| BRL | 0,95–6,30 | 0,86–6,93 | 0,86–1,16 (1996–1998) |
| las otras diez | en `fx.RANGOS_30_ANOS` | rango ±10 % | ninguna |

La **zona ciega** (`fx.zona_ciega`) son los tipos cuya inversa también cae en la
banda: ahí una serie del revés pasaría el detector. El euro y el franco viven hoy
dentro de la suya, porque en 30 años los dos han estado a un lado y al otro de la
paridad; ninguna banda que deje pasar su historia puede verlo. Se dice en vez de
esconderse: `./start.sh validar` añade al PASS del tipo «en la zona ciega de su
banda…», y la dirección la protege `SERIES`, escrita a mano y con su test.

Las cifras de la tabla se escribieron sin descargar la serie (la sesión no tenía
red): `./start.sh validar` las comprueba contra la serie real desde 1996
(`coherencia.rango_historico`; FAIL si un extremo real queda fuera, con el
extremo y su fecha). Un tipo real que saliera de la banda no se convierte —queda
fuera del total con su motivo, que dice que la banda se amplía a mano— antes que
convertir mal. Una divisa sin rango propio no tiene banda y se convierte como
antes las que no la tenían, sin detector, y la nota de la cartera lo dice («Sin
banda de cordura para…»); un NaN lo para `a_por_usd` aunque no haya banda.

**El tipo es el del momento del análisis.** `tipo_desde_observaciones`,
`inicio_de_ventana` y `_fx_completo` reciben `ahora` y solo usan las observaciones
que ya se conocían entonces (`fx.conocidos_en`, con `punto_en_el_tiempo.en_la_mano`
y la hora de la descarga): antes contaban desde `date.today()` y cogían la última de
la serie, así que un análisis a una fecha pasada (`contexto_cartera`, el efectivo de
Hoy) convertía con el tipo de hoy y servía la serie con los tipos de después
(decisión de Victor, 30 nov). En vivo, con la serie recién descargada, el tipo es la
misma observación —también la de hoy, si FRED ya la publicó— y la serie, la misma.

### Lo que no se puede convertir no se suma

Sin tipo, la posición queda **fuera del total** y se nombra en pantalla con su
motivo, en vez de convertirse a la par o sumarse a pelo. Un total parcial que se
sabe parcial sirve; uno que se cree completo, no. La divisa, por cierto, siempre
venía en la cotización y el portafolio se quedaba solo con el precio. Lo mismo una
cotización en peniques o centavos (GBX, ZAC, ILA): se ve, fuera del total, con el
motivo («son céntimos de GBP, no una moneda»), sin suponer que un penique es una libra.
Yahoo los escribe con minúscula («GBp» son peniques; «GBP», libras): todo código de
moneda que llega se lee con `fx.codigo`, nunca con un `upper()` a ciegas. La fila cuenta
como otra divisa (los importes llevan su código) y la curva y las cerradas dicen el
mismo motivo.

## Logos e icono: imágenes sin abrirle la puerta a nadie

Logo de cada empresa junto a su tícker en la ficha, la cartera, la watchlist y
la lista del día, más un icono propio de la app (que no tenía: `index.html` no
declaraba ninguno y el navegador pedía un `/favicon.ico` que daba 404).

### El logo pasa por tu backend, no por tu navegador

`<img src="https://cdn-de-un-tercero/AAPL.png">` habría sido una línea. El
precio de esa línea es que **tu navegador** le pide una imagen a un tercero cada
vez que abres un valor, con tu IP y tu referer, y ese tercero acaba con la lista
de qué acciones miras y cuándo. Toda la app está montada sobre lo contrario —el
navegador solo habla con `localhost`— y un adorno no es razón para romperlo.

Así que `GET /api/stocks/{symbol}/logo` lo descarga una vez, lo guarda en
`backend/data/logos/` (que ya está en .gitignore) y lo sirve. La red externa la
toca el servidor. La URL sale del perfil de Finnhub que **ya se pedía**: el
campo `logo` estaba en la respuesta y se tiraba, así que capturarlo no cuesta
ninguna llamada.

### Descargar una URL que te da un tercero es SSRF si no se acota

Esa URL es entrada no confiable y quien la descarga es un proceso dentro de tu
red. Sin límites, un `logo` apuntando a `http://169.254.169.254/` o a tu propio
`localhost:8000` convertiría el endpoint en una forma de leer desde dentro.
Cuatro defensas, en `backend/app/analysis/logos.py`, todas con test:

| Defensa | Por qué |
|---|---|
| **Solo https** | `file://` sería leer ficheros del servidor |
| **Nada de IPs privadas** | se resuelve el nombre y se rechazan loopback, enlace local, privadas y reservadas — y se exige que **todas** las direcciones del nombre sean públicas, no solo la primera |
| **Sin seguir redirecciones** | el destino de un 302 no pasa por ninguna comprobación |
| **Tamaño y tipo reales** | se corta por lo que LLEGA (un `Content-Length` mentido es gratis) y el formato se decide por los bytes de cabecera, no por el `Content-Type` |

Un detalle del último: `RIFF` también es WAV y AVI, así que para WebP hay que
mirar el byte 8. Hay un test con un WAV disfrazado.

### Cuando no hay logo, hay monograma

Es el caso NORMAL fuera de las grandes: la mayoría de las empresas no tienen
logo en ninguna fuente gratuita. Un hueco en blanco en una tabla se lee como
«esto está roto», no como «no hay imagen», así que se pinta un cuadro con las
dos iniciales. El color sale del propio tícker de forma determinista —AAPL es
siempre del mismo color— porque así funciona como identificador de un vistazo;
uno aleatorio sería solo ruido. Solo tonos 100/800, por la restricción de
paleta documentada en `index.css`.
