# Análisis Bursátil

Aplicación web **local** de investigación y decisión sobre acciones y ETFs: precios,
fundamentales, valoración por escenarios, cartera, tesis y un **motor de decisión que dice qué
comprar, a qué precio, con qué límite de pérdida y cuándo vender**. Herramienta personal: **no
predice precios y no ejecuta órdenes**.

- **Empezar:** [Ponerla en marcha](#ponerla-en-marcha) · [Las pantallas](#las-pantallas)
- **Entenderla:** [Principios](#principios-de-diseño) · [Documentos](#documentos)
- **Cambiarla:** [Desarrollo](#desarrollo), `CLAUDE.md` (convenciones) y `TODO.md` (lo que falta)

## Ponerla en marcha

Hace falta Python 3.11 o posterior y Node 22. Una sola terminal, un solo comando:

```bash
./start.sh
```

La primera vez crea el entorno de Python, instala las dependencias y genera `.env` a partir de
la plantilla (un par de minutos); después arranca en segundos. Abre http://localhost:5173.
`Ctrl+C`, o cerrar la terminal, apaga los dos procesos. Los registros quedan en
`/tmp/bolsa-backend.log` y `/tmp/bolsa-frontend.log`, y la documentación interactiva de la API en
http://localhost:8000/docs.

Tras actualizar el código, reinstala solo las dependencias que hayan cambiado, de Python y de Node
(sin conexión, las de Node se quedan como estaban y avisa). Si el puerto 8000 o el 5173 están
ocupados, cierra el programa que escuche en ellos y dice cuál es. Espera al backend hasta 90 s; si
no arranca, enseña el final de su registro y no lo deja a medias.

### Las claves

Funciona sin ninguna: Yahoo Finance da precios, múltiplos, gráficos, opciones y tipos de cambio.
Con estas, gratuitas salvo la última, funciona de verdad. Van en `.env` (`open -e .env` en macOS),
que está fuera de git; las instrucciones de cada una están dentro:

| Clave | Qué añade |
|---|---|
| `EDGAR_USER_AGENT` | Tu nombre y tu correo, que es lo que pide la SEC. Sin ella no hay cuentas, ni valoración, ni una lista del día completa. **La primera que hay que poner.** |
| `FINNHUB_API_KEY` | Noticias, calendario de resultados (sin él la app no sabe quién presenta esta semana, y lo advierte al recomendar una compra), empresas comparables y cotizaciones en directo. |
| `FRED_API_KEY` | Curva de tipos y datos macro, y los tipos de cambio oficiales. |
| `TWELVEDATA_API_KEY` | Otra fuente del histórico de precios. |
| `ANTHROPIC_API_KEY` | La IA (de pago, solo cuando la pides). Ver `docs/IA.md`. |

### La base de datos

`backend/data/app.db` son tus posiciones, tus tesis y tus decisiones. Se migra sola al arrancar
(migraciones Alembic, ninguna borra datos) y, si no puede, la app no arranca y dice por qué. Antes
de cada arranque y de cada migración se guarda una copia en `backend/data/copias/` (las 10
últimas); a mano, `cd backend && .venv/bin/python -m app.db.copia`.

### Lo que corre solo (opcional)

```bash
./start.sh vigilancia instalar   # avisa por correo de stops y alertas con la app cerrada
./start.sh vigilancia probar     # un correo y una notificación de prueba
./start.sh vigilancia estado     # y `quitar` para dejarlo
```

En macOS lo programa con launchd; en Linux te da la línea de cron. El correo se configura en
`.env` (`CORREO_*`). Los detalles, en `docs/AVISOS.md`.

Aparte, para medir con el tiempo si las decisiones congeladas acertaron, una pasada diaria tras el
cierre:

```cron
30 22 * * 1-5  cd /ruta/al/repo/backend && .venv/bin/python scripts/evaluar_instantaneas.py >> ~/.instantaneas.log 2>&1
```

La hora es la de tu máquina, y conviene que caiga tras el cierre de Nueva York. Si corre antes no
pasa nada: la barra de ese día se deja para la pasada siguiente.

### Solo atiende a esta máquina

El backend escucha en 127.0.0.1, rechaza cualquier cabecera `Host` que no sea de esta máquina (un
400: es la defensa contra *DNS rebinding*) y las peticiones que llegan de otra web abierta en el
mismo navegador (un 403). Para abrir la app con otro nombre, `ALLOWED_HOSTS` y `CORS_ORIGINS` en
`.env.example` explican qué poner, también en Vite.

## Las pantallas

| Dónde | Qué hay |
|---|---|
| **Inicio** | El día de un vistazo: si algo de tu cartera necesita atención, las ideas del día, el mercado y los próximos resultados. |
| **Explorar acciones y ETFs** | La lista del día entera (S&P 500, NASDAQ, Canadá, cripto), cada empresa puntuada frente a las de su sector y resuelta en una acción concreta. «Con mis propios filtros» abre el screener y el multifactor, que exploran y no deciden. ETFs: coste, tendencia y cuánto se repiten entre sí. |
| **Ficha de una empresa** | *Resumen*: qué dice la app y por qué, en lenguaje claro. *Números*: gráfico, fundamentales, salud, calidad de beneficios. *Valoración*: un rango por escenario. *Novedades*: qué cambió, resultados frente a lo esperado, documentos de la SEC. *Más detalle*: el informe completo, las opciones y cada decisión congelada con su reconstrucción. |
| **Mi cartera** | *Posiciones* con su límite de pérdida, el recorrido y las alertas. *Riesgo*: riesgo abierto, contribución de cada posición, concentración, estrés y coste de oportunidad. *Tesis y vigilancia*: por qué compraste y qué te haría cambiar de idea. |
| **Herramientas avanzadas** | Mercado completo, señales y backtests, valoración con tus supuestos, análisis de reportes y noticias. |

## Principios de diseño

No negociables; el código y los tests los hacen cumplir.

- **Ausente no es cero.** Un dato que falta se enseña como «—» y se dice; no se rellena con cero
  ni con un supuesto callado. «No se pudo comprobar» es su propio estado y nunca cuenta como que
  está bien. Un control de riesgo, ante la duda, avisa.
- **Una señal es una regla, no una opinión.** Comprar, vigilar, mantener, reducir y vender salen de
  condiciones escritas en `analysis/decision.py`, con sus umbrales a la vista: se puede leer por
  qué dijo lo que dijo y discutirlo.
- **Toda cifra lleva fuente y fecha**, y dice si viene de la caché y desde cuándo.
- **Sin predicciones puntuales.** La valoración es un rango por escenario con sus supuestos; nunca
  un precio objetivo.
- **Lo calculado y lo generado por IA van separados** y etiquetados.
- **Analizar y dimensionar son dos preguntas.** `decision.py` mira una empresa; cuánto comprar
  depende de todo lo que ya tienes, y lo decide `sizing.py`. Ocho posiciones al 1 % son un 8 % en
  riesgo a la vez, y si cinco son del mismo sector cuentan como una apuesta grande.
- **Lo que se decidió queda escrito.** Cada decisión se congela con lo que se sabía entonces y no
  se puede modificar: es lo que permite medir después si acertaba.

## Documentos

| Documento | De qué trata |
|---|---|
| `docs/MOTOR.md` | La lista del día, las reglas, el tamaño, el screener y los backtests |
| `docs/CARTERA.md` | Tesis, anotar compras y ventas, recorrido, concentración y estrés |
| `docs/PORTFOLIO_RISK.md` | Contribución al riesgo y coste de oportunidad |
| `docs/VALORACION.md` | El informe completo, el DCF, el DCF inverso y los comparables |
| `docs/OPCIONES.md` | Qué miden las señales de opciones y qué no |
| `docs/IA.md` | Qué hace Claude, qué cuesta y cómo se activa |
| `docs/DATOS.md` | Las fuentes, la caché, las cuotas y las divisas |
| `docs/AVISOS.md` | La vigilancia con la app cerrada |
| `docs/DECISION_REPLAY.md` | Instantáneas, «Qué cambió» y reconstrucción de una decisión |
| `docs/EXPECTATION_TRACKING.md` | Lo que se esperaba frente a lo que salió |
| `docs/PLAN_NAVEGACION.md` · `docs/INTERFAZ.md` | El menú y las pantallas · colores, gráficos, formularios y errores |
| `docs/GLOSARIO.md` | Un término por concepto (lo comprueba un test) |
| `docs/HISTORIAL.md` | Qué se hizo y por qué; lo citan los comentarios del código |

## Desarrollo

Python 3.11+ con FastAPI, SQLAlchemy sobre SQLite y pandas; React 19 con Vite, TypeScript,
Tailwind 4 y `lightweight-charts`. Lo mismo que bloquea el CI:

```bash
cd backend && ruff check . && python -m pytest -q -p no:cacheprovider
cd frontend && npx tsc -b && npm run lint && npm test && npm run build
```

Las reglas de decisión tienen además un *golden master* (`backend/tests/golden/`): un cambio que
mueva una decisión no pasa sin que se vea.

**Capturas.** Todas las pantallas a 1440, 820 y 390 px con datos ficticios y el reloj congelado;
falla si algo se desborda, se recorta o no carga. La primera vez, `npx playwright install chromium`.

```bash
cd frontend && npm run capturas -- /ruta/de/salida [--escenarios con_ia] [--solo 08_]
```

**Datos reales.** Los tests usan datos fabricados. Esto comprueba, con tus claves y sin necesitar
una verdad externa, que los reales cuadren entre sí: los cuatro trimestres con el año, la escala
del consenso, el tipo de cambio, la cotización con el último cierre y que reconstruir una decisión
dé lo mismo. Cada fila sale PASS, FAIL o UNKNOWN, y deja un informe en `backend/data/validacion/`.

```bash
./start.sh validar                         # AAPL MSFT JPM, CAD y EUR
./start.sh validar NVDA KO --monedas CAD
```

<details>
<summary>Arranque manual, en dos terminales</summary>

```bash
cp .env.example .env
cd backend && python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && uvicorn app.main:app --reload    # puerto 8000

cd frontend && npm install && npm run dev                           # puerto 5173
```

El detalle del registro se ajusta con `APP_LOG_LEVEL` (INFO por defecto).

</details>
