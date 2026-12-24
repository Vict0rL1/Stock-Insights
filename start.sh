#!/usr/bin/env bash
#
# Arranca backend y frontend juntos en una sola terminal.
#
#   ./start.sh
#   ./start.sh validar      # coherencia con datos reales; informe en backend/data/validacion/
#   ./start.sh vigilancia instalar | quitar | estado | probar
#                           # avisos por correo con la app cerrada (stops, alertas, resumen)
#
# Ctrl+C para en el mismo comando los dos procesos. En la primera ejecución
# crea el entorno virtual e instala dependencias; después arranca directo.

set -uo pipefail
cd "$(dirname "$0")"

# Control de trabajos: hace que cada proceso en segundo plano tenga su propio
# grupo, para poder matarlo con sus hijos de una vez. uvicorn --reload y vite
# lanzan subprocesos que si no quedan huérfanos ocupando los puertos.
# (macOS no trae `setsid`, así que esta es la vía portable.)
set -m

BOLD=$'\033[1m'; DIM=$'\033[2m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'
RED=$'\033[31m'; BLUE=$'\033[34m'; RESET=$'\033[0m'

BACKEND_PID=""
FRONTEND_PID=""

parar_servidores() {
  # uvicorn --reload y vite lanzan procesos hijos: se mata el grupo entero.
  [[ -n "$BACKEND_PID" ]] && kill -TERM -"$BACKEND_PID" 2>/dev/null
  [[ -n "$FRONTEND_PID" ]] && kill -TERM -"$FRONTEND_PID" 2>/dev/null
  sleep 0.5
  [[ -n "$BACKEND_PID" ]] && kill -KILL -"$BACKEND_PID" 2>/dev/null
  [[ -n "$FRONTEND_PID" ]] && kill -KILL -"$FRONTEND_PID" 2>/dev/null
}

cleanup() {
  printf '\n%sParando…%s\n' "$DIM" "$RESET"
  parar_servidores
  printf '%sListo.%s\n' "$GREEN" "$RESET"
  exit 0
}
# HUP es cerrar la ventana de la terminal: sin él, start.sh moría y los dos
# servidores seguían vivos ocupando los puertos.
trap cleanup INT TERM HUP

die() { printf '%s✗ %s%s\n' "$RED" "$1" "$RESET" >&2; exit 1; }
step() { printf '%s▸ %s%s\n' "$BLUE" "$1" "$RESET"; }

# --- ./start.sh vigilancia: avisos por correo con la app cerrada ---------------
# Va antes de las comprobaciones de npm: no arranca nada, solo programa (o dice
# cómo programar) scripts/revisar_alertas.py cada 15 minutos con el python del
# .venv. El comando decide solo qué toca según la hora de Nueva York, así que se
# programa a todas horas sin pensar en zonas horarias ni en el cambio de hora.
#
#   instalar  macOS: un LaunchAgent (~/Library/LaunchAgents), cada 900 s, con el
#             log en ~/Library/Logs; lo carga con launchctl. Otros: la línea de cron.
#   quitar    macOS: lo descarga y lo borra. Otros: cómo quitar la línea.
#   estado    si está instalado, la última pasada y si el correo está configurado.
#   probar    un correo y una notificación de prueba, y si llegaron a enviarse.
if [[ "${1:-}" == "vigilancia" ]]; then
  ACCION="${2:-estado}"
  RAIZ="$PWD"
  PY="$RAIZ/backend/.venv/bin/python"
  ETIQUETA="local.stock-insights.vigilancia"
  PLIST="$HOME/Library/LaunchAgents/$ETIQUETA.plist"
  LOG_MAC="$HOME/Library/Logs/stock-insights-vigilancia.log"
  LOG_OTRO="$HOME/.stock-insights-vigilancia.log"
  SISTEMA="$(uname -s)"
  DOMINIO="gui/$(id -u)"
  [[ -x "$PY" ]] || die "Primero arranca la app una vez con ./start.sh: crea el entorno de Python."
  # Un & o un < en la ruta del repo rompería el XML del LaunchAgent.
  xml() { local s="$1"; s="${s//&/&amp;}"; s="${s//</&lt;}"; s="${s//>/&gt;}"; printf '%s' "$s"; }

  case "$ACCION" in
    instalar)
      if [[ "$SISTEMA" == "Darwin" ]]; then
        mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG_MAC")" || die "No pude crear ~/Library/LaunchAgents"
        cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$ETIQUETA</string>
  <key>ProgramArguments</key>
  <array>
    <string>$(xml "$PY")</string>
    <string>$(xml "$RAIZ/backend/scripts/revisar_alertas.py")</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$(xml "$RAIZ/backend")</string>
  <key>StartInterval</key>
  <integer>900</integer>
  <key>RunAtLoad</key>
  <true/>
  <key>ProcessType</key>
  <string>Background</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PYTHONIOENCODING</key>
    <string>utf-8</string>
  </dict>
  <key>StandardOutPath</key>
  <string>$(xml "$LOG_MAC")</string>
  <key>StandardErrorPath</key>
  <string>$(xml "$LOG_MAC")</string>
</dict>
</plist>
EOF
        # Si ya estaba cargado, se descarga antes: así `instalar` también actualiza.
        launchctl bootout "$DOMINIO/$ETIQUETA" >/dev/null 2>&1
        if ! launchctl bootstrap "$DOMINIO" "$PLIST" 2>/dev/null; then
          launchctl load -w "$PLIST" || die "launchctl no pudo cargar $PLIST"
        fi
        printf '%s✓ Vigilancia instalada%s: cada 15 min, también con la app cerrada.\n' "$GREEN" "$RESET"
        printf '  %s\n  Log: %s\n' "$PLIST" "$LOG_MAC"
        case "$RAIZ" in
          "$HOME/Documents"*|"$HOME/Desktop"*|"$HOME/Downloads"*)
            printf '%s⚠ El repo está en Documentos, Escritorio o Descargas.%s macOS puede no dejar a launchd\n' "$YELLOW" "$RESET"
            printf '  leerlo: si el log dice «Operation not permitted», muévelo a otra carpeta (p. ej. ~/Proyectos)\n'
            printf '  o da «Acceso total al disco» a %s.\n' "$PY" ;;
        esac
      else
        printf 'En este sistema no se instala solo. Añade esta línea con %scrontab -e%s:\n\n' "$BOLD" "$RESET"
        printf "*/15 * * * * cd '%s' && '%s' scripts/revisar_alertas.py >> \"\$HOME/.stock-insights-vigilancia.log\" 2>&1\n\n" \
          "$RAIZ/backend" "$PY"
        printf 'Cada 15 minutos, a todas horas: el comando decide solo qué toca según la hora de Nueva York.\n'
        printf 'El aviso del escritorio sale solo si tienes tu sesión abierta; el correo, siempre.\n'
        printf 'Log: %s\n' "$LOG_OTRO"
      fi
      printf 'Para comprobar el correo: %s./start.sh vigilancia probar%s\n' "$BOLD" "$RESET"
      exit 0 ;;
    quitar)
      if [[ "$SISTEMA" == "Darwin" ]]; then
        launchctl bootout "$DOMINIO/$ETIQUETA" >/dev/null 2>&1 || launchctl unload "$PLIST" >/dev/null 2>&1
        rm -f "$PLIST"
        printf '%s✓ Vigilancia quitada.%s El log sigue en %s.\n' "$GREEN" "$RESET" "$LOG_MAC"
      else
        printf 'Quita con %scrontab -e%s la línea que llama a scripts/revisar_alertas.py.\n' "$BOLD" "$RESET"
      fi
      exit 0 ;;
    estado)
      if [[ "$SISTEMA" == "Darwin" ]]; then
        if [[ -f "$PLIST" ]]; then
          if launchctl print "$DOMINIO/$ETIQUETA" >/dev/null 2>&1; then
            printf '%s✓ Programada%s con launchd, cada 15 min (%s).\n' "$GREEN" "$RESET" "$PLIST"
          else
            printf '%s⚠ Instalada pero no cargada%s: vuelve a ejecutar ./start.sh vigilancia instalar.\n' "$YELLOW" "$RESET"
          fi
          printf '  Log: %s\n' "$LOG_MAC"
        else
          printf '%s✗ No está programada.%s Para programarla: ./start.sh vigilancia instalar\n' "$YELLOW" "$RESET"
        fi
      else
        printf 'Programación: en este sistema, con cron (./start.sh vigilancia instalar da la línea).\n'
      fi
      (cd backend && exec .venv/bin/python scripts/revisar_alertas.py --estado)
      exit $? ;;
    probar)
      step "Mandando un correo y una notificación de prueba…"
      (cd backend && exec .venv/bin/python scripts/revisar_alertas.py --probar)
      exit $? ;;
    *)
      die "Uso: ./start.sh vigilancia instalar | quitar | estado | probar" ;;
  esac
fi

# --- Comprobaciones previas -------------------------------------------------

command -v python3 >/dev/null || die "No encuentro python3. Instálalo desde python.org"
command -v npm >/dev/null || die "No encuentro npm. Instala Node.js desde nodejs.org"

PY_MINOR=$(python3 -c 'import sys; print(sys.version_info[1])')
if (( PY_MINOR < 11 )); then
  die "Necesitas Python 3.11+. Tienes 3.$PY_MINOR — instálalo desde python.org"
fi

# --- ./start.sh validar: coherencia con datos reales, sin arrancar nada ------
# Corre scripts/validar_con_datos_reales.py con tus claves y tu caché y deja el
# informe en backend/data/validacion/validacion_AAAAMMDD.md. Los argumentos que
# sigan se le pasan tal cual (./start.sh validar NVDA KO --monedas CAD).
if [[ "${1:-}" == "validar" ]]; then
  shift
  [[ -x backend/.venv/bin/python ]] \
    || die "Primero arranca la app una vez con ./start.sh: crea el entorno de Python."
  [[ -f .env ]] || die "No hay .env con tus claves: cópialo de .env.example y rellénalo."
  step "Validando con datos reales (usa tu caché y la cuota de cada proveedor)…"
  (cd backend && exec .venv/bin/python scripts/validar_con_datos_reales.py --informe "$@")
  exit $?
fi

if [[ ! -f .env ]]; then
  printf '%s⚠ No hay archivo .env.%s Creándolo desde la plantilla…\n' "$YELLOW" "$RESET"
  cp .env.example .env
  printf '  Edítalo con tus API keys:  %sopen -e %s/.env%s\n\n' "$BOLD" "$PWD" "$RESET"
fi

# Puertos ocupados por una ejecución anterior que no se cerró bien.
#
# Solo quien ESCUCHA. `lsof -ti tcp:PUERTO` a secas lista también a los clientes, y
# con `kill -9` caía el proceso de red del navegador que tenía la app abierta. Y
# primero TERM: el que escucha puede ser un backend a medio escribir en la base.
quien_escucha() { lsof -nP -ti tcp:"$1" -sTCP:LISTEN 2>/dev/null; }

vive_alguno() {
  local pid
  for pid in "$@"; do kill -0 "$pid" 2>/dev/null && return 0; done
  return 1
}

liberar_puerto() {
  local port="$1" pids pid  # $pids sin comillas a propósito: un PID por palabra
  pids=$(quien_escucha "$port")
  [[ -z "$pids" ]] && return 0
  printf '%s⚠ El puerto %s está ocupado. Liberándolo…%s\n' "$YELLOW" "$port" "$RESET"
  # Qué se va a cerrar: puede ser otro programa que use el mismo puerto.
  for pid in $pids; do
    printf '%s  %s %s%s\n' "$DIM" "$pid" "$(ps -o command= -p "$pid" 2>/dev/null | cut -c1-90)" "$RESET"
  done
  kill -TERM $pids 2>/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    vive_alguno $pids || break
    sleep 0.3
  done
  if vive_alguno $pids; then kill -KILL $pids 2>/dev/null; sleep 0.3; fi
  # Si no se pudo (es de otro usuario, por ejemplo), seguir acabaría en «Todo listo»
  # contra un servidor que no es este.
  [[ -z "$(quien_escucha "$port")" ]] || die "No pude liberar el puerto $port: cierra el programa que lo usa."
}

for port in 8000 5173; do
  liberar_puerto "$port"
done

# --- Backend ----------------------------------------------------------------

if [[ ! -d backend/.venv ]]; then
  step "Primera ejecución: creando el entorno de Python (tarda un par de minutos)…"
  python3 -m venv backend/.venv || die "No pude crear el entorno virtual"
fi

# Instala dependencias solo si requirements.txt cambió desde la última vez.
REQ_STAMP=backend/.venv/.requirements-hash
REQ_HASH=$(shasum backend/requirements.txt | cut -d' ' -f1)
if [[ ! -f $REQ_STAMP || $(cat "$REQ_STAMP") != "$REQ_HASH" ]]; then
  step "Instalando dependencias de Python…"
  backend/.venv/bin/pip install --quiet --upgrade pip
  backend/.venv/bin/pip install --quiet -r backend/requirements.txt \
    || die "Falló la instalación de dependencias de Python"
  echo "$REQ_HASH" > "$REQ_STAMP"
fi

# Lo mismo con las de Node y package-lock.json. Mirando solo si existía
# node_modules, el arreglo de seguridad de Vite (8.2.0 → 8.3.8) no llegaba nunca a
# quien ya tenía la app instalada, y una instalación cortada a medias se daba por
# buena. La huella se quita antes de empezar y solo vuelve si acaba bien.
#
# `npm install` y no `npm ci`: los dos instalan lo que dice el lock, pero `npm ci`
# empieza borrando node_modules, y sin conexión dejaba sin arrancar una app que
# funcionaba. Con --no-save tampoco reescribe el lock (un `git pull` se negaría a
# seguir). Un solo reintento: con los de serie, sin red, son 70 segundos en cada
# arranque.
LOCK_STAMP=frontend/node_modules/.lock-hash
LOCK_HASH=$(shasum frontend/package-lock.json | cut -d' ' -f1)
if [[ ! -f $LOCK_STAMP || $(cat "$LOCK_STAMP") != "$LOCK_HASH" ]]; then
  step "Instalando dependencias de Node (la primera vez tarda un par de minutos)…"
  rm -f "$LOCK_STAMP"
  if (cd frontend && npm install --no-save --prefer-offline --fetch-retries=1 --no-audit --no-fund --loglevel=error); then
    echo "$LOCK_HASH" > "$LOCK_STAMP"
  elif [[ -x frontend/node_modules/.bin/vite ]]; then
    printf '%s⚠ No pude actualizar las dependencias de Node (¿sin conexión?).%s Sigo con las que ya había;\n' "$YELLOW" "$RESET"
    printf '  si la interfaz falla, puede ser por eso. Vuelve a ejecutar ./start.sh con conexión.\n'
  else
    die "Falló la instalación de dependencias de Node. La primera vez hace falta conexión: vuelve a ejecutar ./start.sh con ella."
  fi
fi

# --- Copia de seguridad de la base -------------------------------------------
# El backend migra la base al arrancar. Antes, una copia con fecha en
# copias/, junto a la base (se guardan las 10 últimas). Si la copia falla, no
# se arranca: migrar sin red de seguridad es justo lo que esto evita.
#
# La ruta la resuelve el propio backend (`app.config.settings`): la misma base
# que va a abrir, venga de DATABASE_PATH, de backend/.env o de .env, con
# espacios o sin ellos. Resolverla aquí con grep era copiar otra base.

COPIA=$(cd backend && .venv/bin/python -m app.db.copia) \
  || die "No pude copiar la base antes de migrar. No arranco sin copia."
[[ -n "$COPIA" ]] && printf '%s  Copia de la base: %s%s\n' "$DIM" "$COPIA" "$RESET"

# --- Arranque ---------------------------------------------------------------

step "Arrancando backend…"
# El log, vacío desde ya: `backend_caido` lo lee, y no puede encontrar el fallo de ayer.
: > /tmp/bolsa-backend.log
# Solo en 127.0.0.1: son tus posiciones y tu cartera, no se sirven a la red local.
(cd backend && exec .venv/bin/python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000) \
  > /tmp/bolsa-backend.log 2>&1 &
BACKEND_PID=$!

# ¿Se ha caído ya? No basta con mirar $BACKEND_PID: con --reload, ese es el proceso
# que vigila los ficheros, y sigue vivo aunque la app haya muerto al arrancar (una
# migración que se niega a seguir, un import que falla). Eso lo dice el log.
backend_caido() {
  ! kill -0 "$BACKEND_PID" 2>/dev/null \
    || grep -q -e 'Application startup failed' -e '^Process SpawnProcess' /tmp/bolsa-backend.log 2>/dev/null
}

# Espera a que el backend responda antes de seguir: mientras siga arrancando, hasta
# 90 s. Con 20 s fijos, una migración grande o un disco lento acababan en «no
# arrancó» con un log sin errores, y el backend se quedaba solo ocupando el puerto.
ESPERA_BACKEND=90
BACKEND_LISTO=""
for i in $(seq 1 $((ESPERA_BACKEND * 2))); do
  if curl -sf http://localhost:8000/api/meta/health -m 5 >/dev/null 2>&1; then BACKEND_LISTO=1; break; fi
  if backend_caido; then break; fi
  if (( i == 20 )); then printf '%s  Sigue arrancando (la primera vez puede tardar)…%s\n' "$DIM" "$RESET"; fi
  sleep 0.5
done

if [[ -z "$BACKEND_LISTO" ]]; then
  if backend_caido; then CAIDO=1; else CAIDO=""; fi
  parar_servidores  # con `exit 1` a secas seguía vivo, solo, ocupando el puerto
  if [[ -n "$CAIDO" ]]; then
    printf '%s✗ El backend no arrancó. Últimas líneas del log:%s\n' "$RED" "$RESET"
  else
    printf '%s✗ El backend no ha respondido en %s s y lo paro. Últimas líneas del log:%s\n' "$RED" "$ESPERA_BACKEND" "$RESET"
  fi
  tail -20 /tmp/bolsa-backend.log
  exit 1
fi

step "Arrancando frontend…"
(cd frontend && exec npm run dev) > /tmp/bolsa-frontend.log 2>&1 &
FRONTEND_PID=$!

FRONTEND_LISTO=""
for _ in $(seq 1 40); do
  if curl -s http://localhost:5173 >/dev/null 2>&1; then FRONTEND_LISTO=1; break; fi
  if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then break; fi
  sleep 0.5
done

if [[ -n "$FRONTEND_LISTO" ]]; then
  printf '\n%s%s✓ Todo listo%s\n\n' "$GREEN" "$BOLD" "$RESET"
else
  # Si se ha caído, el bucle de abajo lo dice con su log y para lo demás.
  printf '\n%s⚠ El backend está listo, pero la interfaz todavía no responde: mira su log.%s\n\n' "$YELLOW" "$RESET"
fi
printf '  App:       %shttp://localhost:5173%s\n' "$BOLD" "$RESET"
printf '  API docs:  %shttp://localhost:8000/docs%s\n\n' "$DIM" "$RESET"
printf '  Logs:      %stail -f /tmp/bolsa-backend.log%s\n' "$DIM" "$RESET"
printf '             %stail -f /tmp/bolsa-frontend.log%s\n\n' "$DIM" "$RESET"
printf '  %sCtrl+C para parar los dos.%s\n\n' "$DIM" "$RESET"

# Si cualquiera de los dos muere por su cuenta, avisa y para el otro.
while true; do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    printf '%s✗ El backend se detuvo. Últimas líneas:%s\n' "$RED" "$RESET"
    tail -20 /tmp/bolsa-backend.log
    cleanup
  fi
  if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
    printf '%s✗ El frontend se detuvo. Últimas líneas:%s\n' "$RED" "$RESET"
    tail -20 /tmp/bolsa-frontend.log
    cleanup
  fi
  sleep 2
done
