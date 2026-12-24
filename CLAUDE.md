# CLAUDE.md

App personal de análisis de acciones. Backend FastAPI + SQLite (`backend/`),
frontend React + Vite + TypeScript + Tailwind 4 (`frontend/`). Todo en español:
código nuevo, comentarios, mensajes de error, textos de UI, docs y commits.

## Antes de tocar nada

- **Nunca** commitear `.env` (lleva las API keys; está en `.gitignore`).
- **Nunca** borrar ni reiniciar `backend/data/app.db`: son los datos del usuario
  (posiciones, tesis, instantáneas inmutables). Nunca sugerir `git clean -fdx`,
  que borra las dos cosas.
- Los tests **no tocan** la base real: `tests/conftest.py` apunta
  `DATABASE_PATH` a un temporal antes de importar `app`. Mantenerlo así.
- Ramas: trabajar en la rama asignada a la sesión, no empujar a otras y no
  abrir PR salvo que se pida. Commits pequeños que expliquen el porqué; sin
  identificadores de modelo en commits ni en el código.
- Para matar servidores de desarrollo, por PID y excluyendo la propia shell
  (`$$`): un `pkill -f` con un patrón amplio mata la shell que lo ejecuta.

## Principios (en el README, «Principios de diseño»)

- **Ausente ≠ cero.** Un dato que falta viaja como `None` y se dice; nunca se
  rellena con 0, con un supuesto no declarado ni con `x or valor` (un 0,0 real es
  *falsy*: usar `is None`). Si se cuenta algo como cero, se marca (`parcial`).
- **UNKNOWN / STALE / ERROR nunca se convierten en PASS.** «No se pudo
  comprobar» es su propio estado.
- **Controles de riesgo fail-safe.** Ante la duda, avisar: un stop perforado no
  se calla por falta de un dato.
- Una señal es una regla escrita (`analysis/decision.py`); toda cifra lleva
  fuente y fecha; sin precios objetivo ni predicciones puntuales; lo calculado y
  lo generado por IA van separados y etiquetados.

## Convenciones que el código ya sigue

- **Fechas con zona, siempre.** UTC en el backend; SQLite pierde la zona al
  guardar, así que se sirve con `snapshots.iso_utc`.
- **Cifras para una persona:** solo con `app/formato.py` / `src/lib/formato.ts`
  (`fmt_num`, `fmt_pct`, `fmt_dinero`, `fmt_precio`, `fmt_valor_redondo`, `fmt_cifras`, `fmt_frente`, `fmt_compacto`, `fmt_fecha`, `fmt_antiguedad`),
  gemelos probados contra la misma tabla (`formato.casos.json`). Nada de `{x:.1f}`
  ni `toFixed`: un test y ESLint lo impiden. Con varias monedas, cada importe lleva
  su código. Un precio por acción o un nivel, con `fmt_precio` (y `datos.redondear_precio` si se
  sirve redondeado; con `hacia` si es el umbral de «en o por encima/debajo de»): con dos decimales fijos, una acción de 0,003 tenía el stop en 0. Las fechas, igual: nunca ISO en pantalla (patrón `fecha_iso` de las
  fugas); la hora de un dato de mercado, en ET (`ZONA_MERCADO`).
- **Códigos para una persona:** con `etiqueta()` (`app/etiquetas.py`, el único
  diccionario; el frontend usa su copia exportada con `python -m app.etiquetas`).
  Nunca un código en crudo, tampoco con `replace(/_/g, ' ')` (ESLint). Un código
  nuevo necesita etiqueta (test exhaustivo);
  las palabras siguen `docs/GLOSARIO.md` («BPA», nunca «EPS»), también con test.
- **Punto en el tiempo:** toda reconstrucción del pasado pregunta a
  `app/punto_en_el_tiempo.py` (`disponible_en`, `barra_disponible`, `filtrar`; lo que se
  descarga durante el propio cálculo, `descargado_a_tiempo`).
  No comparar fechas a mano. Un dato fechado por día el mismo día de una
  decisión con hora no está disponible salvo prueba (`obtenido_en`).
- **Escala por acción:** el histórico de precios viene reescrito con cada desdoblamiento; lo
  guardado por acción (coste, stop, alerta, precio congelado) y el BPA y las acciones de EDGAR, no.
  Se llevan a la escala de hoy AL LEERLOS con `app/desdoblamientos.py`, sin reescribir nada. No
  cruzar un precio con una cifra por acción sin pasar por ahí: las posiciones, con
  `contexto_cartera.leer_lotes`; las cuentas, con `cuentas_de_hoy`. Una escisión viene en la misma
  lista y no cambia tus acciones (`factor_de_acciones_desde`). `Consulta.al_dia` a False es «no se
  sabe», aunque haya copia.
- **El motor de decisión** es una lista de reglas con prioridad; su traza
  (`reglas`, `cambiaria`) ES la explicación. No crear sistemas de explicación
  paralelos. El tamaño se decide en `analysis/sizing.py`, no en `decision.py`.
- **Una sola versión de cada cosa:** si algo existe a medias, se mejora; no se
  crea otro módulo paralelo. Varios lotes del mismo símbolo se agregan con
  `contexto_cartera.posiciones_para_decidir`.
- **Lógica de dominio pura** (en `app/analysis/` y módulos de `app/`),
  independiente de los routers y de la UI; los routers solo ensamblan.
- **Base de datos:** migraciones Alembic en `backend/migrations/versions/`,
  nunca destructivas; `init_db()` migra al arrancar. `decision_snapshots` y
  `expectations` son inmutables (eventos ORM + triggers): una corrección es una
  fila nueva.
- Los comentarios explican por qué existe el código y qué fallo evita, citando
  el caso. Mantener esa densidad y ese tono.

## Comandos

Lo mismo que bloquea el CI (`.github/workflows/ci.yml`, Python 3.11 y Node 22):

```bash
cd backend && ruff check . && python -m pytest -q -p no:cacheprovider   # ruff va aparte de requirements
cd frontend && npx tsc -b && npm run lint && npm test && npm run build  # tipos, ESLint, Vitest, build
./start.sh validar                                        # coherencia con datos reales e informe (necesita claves)
```

`tsc -b`, nunca `tsc --noEmit`: el tsconfig raíz solo tiene referencias y `--noEmit` no comprueba
nada. Golden master: `python -m tests.golden.generar --escribir` solo con visto bueno de Victor.
Capturas: `cd frontend && npm run capturas -- <salida>` (con un Chromium ya instalado, `CHROMIUM=<ruta>`).

Dobles de prueba: `session_factory` (SQLite en memoria) y
`tests/fakes_empresa.py` (`ServicioFalso`, `periodo`, `trimestre`, `barras`).
Un test nuevo debe fallar sin el arreglo: comprobarlo.

Verificación en navegador: Playwright está instalado globalmente; cargarlo con
`createRequire` desde `npm root -g` y servir la app con un servicio falso
inyectado, nunca con datos del usuario.

## Documentación

Un documento por tema, sin duplicar: el README es la puerta (arrancar, pantallas, principios y el
índice), `docs/*.md` explica cómo funciona cada parte, `TODO.md` lo que falta y los límites, y
`docs/HISTORIAL.md` qué se hizo y por qué. Los comentarios del código citan ese historial («ítem
1.7», «revisión 14», «A7», «decisión de Victor, 30 nov»): al cerrar un trabajo, su entrada va ahí.
Un plan o un informe que ya se cumplió no se guarda como documento: lo que siga valiendo pasa al
documento de su tema, lo demás queda en git. Si un cambio altera una regla, un umbral o un contrato
de la API, se actualiza el documento que lo describe en el mismo commit.
