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

cleanup() {
  printf '\n%sParando…%s\n' "$DIM" "$RESET"
  # uvicorn --reload y vite lanzan procesos hijos: se mata el grupo entero.
  [[ -n "$BACKEND_PID" ]] && kill -TERM -"$BACKEND_PID" 2>/dev/null
  [[ -n "$FRONTEND_PID" ]] && kill -TERM -"$FRONTEND_PID" 2>/dev/null
  sleep 0.5
  [[ -n "$BACKEND_PID" ]] && kill -KILL -"$BACKEND_PID" 2>/dev/null
  [[ -n "$FRONTEND_PID" ]] && kill -KILL -"$FRONTEND_PID" 2>/dev/null
  printf '%sListo.%s\n' "$GREEN" "$RESET"
  exit 0
}
trap cleanup INT TERM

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
for port in 8000 5173; do
  if lsof -ti tcp:"$port" >/dev/null 2>&1; then
    printf '%s⚠ El puerto %s está ocupado. Liberándolo…%s\n' "$YELLOW" "$port" "$RESET"
    lsof -ti tcp:"$port" | xargs kill -9 2>/dev/null
  fi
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

if [[ ! -d frontend/node_modules ]]; then
  step "Instalando dependencias de Node (tarda un par de minutos)…"
  (cd frontend && npm install --silent) || die "Falló npm install"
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
# Solo en 127.0.0.1: son tus posiciones y tu cartera, no se sirven a la red local.
(cd backend && exec .venv/bin/python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000) \
  > /tmp/bolsa-backend.log 2>&1 &
BACKEND_PID=$!

# Espera a que el backend responda antes de seguir.
for _ in $(seq 1 40); do
  if curl -sf http://localhost:8000/api/meta/health >/dev/null 2>&1; then break; fi
  sleep 0.5
done

if ! curl -sf http://localhost:8000/api/meta/health >/dev/null 2>&1; then
  printf '%s✗ El backend no arrancó. Últimas líneas del log:%s\n' "$RED" "$RESET"
  tail -20 /tmp/bolsa-backend.log
  exit 1
fi

step "Arrancando frontend…"
(cd frontend && exec npm run dev) > /tmp/bolsa-frontend.log 2>&1 &
FRONTEND_PID=$!

for _ in $(seq 1 40); do
  if curl -s http://localhost:5173 >/dev/null 2>&1; then break; fi
  sleep 0.5
done

printf '\n%s%s✓ Todo listo%s\n\n' "$GREEN" "$BOLD" "$RESET"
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
