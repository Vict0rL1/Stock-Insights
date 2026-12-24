"""`./start.sh`: liberar los puertos, instalar lo que cambió y esperar al backend.

Se ejecuta el script de verdad, entero, sobre una copia en un directorio temporal
con los puertos cambiados por dos libres y los logs en ese directorio: nunca toca
el 8000, el 5173 ni /tmp/bolsa-*.log de la app que tengas abierta. `npm` y el
«python» del .venv son falsos: apuntan con qué se les llamó y, cuando toca,
escuchan en su puerto. Todo en 127.0.0.1.
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    any(shutil.which(x) is None for x in ("bash", "lsof", "curl", "shasum")),
    reason="start.sh necesita bash, lsof, curl y shasum",
)

ORIGINAL = Path(__file__).resolve().parents[2] / "start.sh"

# Un servidor que responde 200 a todo tras `demora` segundos. Al recibir TERM lo
# apunta antes de salir: así se ve si le dieron la oportunidad de cerrar bien.
SERVIDOR = """
import http.server, os, signal, sys, time
puerto, demora, marca = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
def adios(*_):
    open(marca, "w").write("TERM")
    os._exit(0)
signal.signal(signal.SIGTERM, adios)
time.sleep(demora)
class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", puerto), H).serve_forever()
"""


def _vive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    estado = Path(f"/proc/{pid}/stat")  # un zombi ya no hace nada, aunque conteste a kill -0
    return not (estado.exists() and estado.read_text().rsplit(")", 1)[1].split()[0] == "Z")


def _espera(condicion, segundos=10.0) -> bool:
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        if condicion():
            return True
        time.sleep(0.05)
    return bool(condicion())


class Arranque:
    def __init__(self, tmp: Path):
        self.tmp, self.raiz = tmp, tmp / "app"
        with socket.socket() as a, socket.socket() as b:
            a.bind(("127.0.0.1", 0))
            b.bind(("127.0.0.1", 0))
            self.p_back, self.p_front = a.getsockname()[1], b.getsockname()[1]
        self.log_npm, self.log_back = tmp / "npm.log", tmp / "bolsa-backend.log"
        self.propios: list[subprocess.Popen] = []
        (self.raiz / "frontend").mkdir(parents=True)
        self.lock = self.raiz / "frontend" / "package-lock.json"
        self.lock.write_text('{"vite": "8.2.0"}')
        venv = self.raiz / "backend" / ".venv" / "bin"
        venv.mkdir(parents=True)
        (self.raiz / "backend" / "requirements.txt").write_text("")
        (self.raiz / ".env").write_text("")
        (tmp / "srv.py").write_text(SERVIDOR)
        falsos = tmp / "bin"
        falsos.mkdir()
        (falsos / "python3").symlink_to(sys.executable)
        self._guion(venv / "pip", "exit 0")
        self.backend()
        self.npm()
        self.env = {**os.environ, "PATH": f"{falsos}{os.pathsep}{os.environ['PATH']}"}

    @staticmethod
    def _guion(ruta: Path, cuerpo: str) -> None:
        ruta.write_text(f"#!/usr/bin/env bash\n{cuerpo}\n")
        ruta.chmod(0o755)

    def _servir(self, puerto: int, demora: float, marca: str) -> str:
        return f'exec "{sys.executable}" "{self.tmp}/srv.py" {puerto} {demora} "{self.tmp}/{marca}"'

    def backend(self, demora: float = 0, al_arrancar: str = "") -> None:
        """El «python» del .venv: con `-m uvicorn`, el servidor; con `app.db.copia`, nada."""
        self._guion(self.raiz / "backend" / ".venv" / "bin" / "python",
                    f'if [[ "$*" == *uvicorn* ]]; then echo $$ > "{self.tmp}/backend.pid"\n{al_arrancar}\n'
                    f'{self._servir(self.p_back, demora, "backend.term")}\nfi')

    def npm(self, instala: bool = True, dev: str = "exit 0") -> None:
        """Como el de verdad: `npm ci` borra node_modules antes de nada, y con los dos
        solo hay Vite si se pudo instalar (`instala`). `run dev` acaba solo si no se
        pide otra cosa, y entonces start.sh para lo demás y termina."""
        vite = "node_modules/.bin/vite"
        poner = f"mkdir -p node_modules/.bin; touch {vite}; chmod +x {vite}" if instala else "exit 1"
        self._guion(self.tmp / "bin" / "npm",
                    f'echo "$1" >> "{self.log_npm}"; echo "$*" >> "{self.log_npm}.todo"\n'
                    f'if [[ "$1" == ci ]]; then rm -rf node_modules; fi\n'
                    f'if [[ "$1" != run ]]; then mkdir -p node_modules; {poner}; exit 0; fi\n{dev}')

    def pid_backend(self) -> int:
        return int((self.tmp / "backend.pid").read_text())

    def lanzar(self, **cambios: str) -> subprocess.Popen:
        texto = ORIGINAL.read_text(encoding="utf-8")
        for viejo, nuevo in {"/tmp/bolsa-": f"{self.tmp}/bolsa-", "8000": str(self.p_back),
                             "5173": str(self.p_front), **cambios}.items():
            texto = texto.replace(viejo, nuevo)
        (self.raiz / "start.sh").write_text(texto, encoding="utf-8")
        p = subprocess.Popen(
            ["bash", str(self.raiz / "start.sh")], env=self.env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
            # Un HUP ignorado al nacer (pytest bajo `nohup`) no se podría ni capturar.
            preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL))
        self.propios.append(p)
        return p

    def correr(self, **cambios: str) -> tuple[int, str]:
        p = self.lanzar(**cambios)
        salida, _ = p.communicate(timeout=60)
        return p.returncode, salida

    def proceso(self, *args: str) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, *args])
        self.propios.append(p)
        return p

    def escucha(self, puerto: int) -> bool:
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1", puerto)) == 0

    def cerrar(self) -> None:
        for p in self.propios:
            if p.poll() is None:
                p.terminate()  # a start.sh le basta para parar los suyos
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            if p.stdout:
                p.stdout.close()
        # Lo que un fallo del script hubiera dejado vivo: son hijos de esta prueba.
        for f in self.tmp.glob("*.pid"):
            pid = int(f.read_text())
            if _vive(pid):
                os.kill(pid, signal.SIGKILL)


@pytest.fixture
def arranque(tmp_path):
    a = Arranque(tmp_path)
    yield a
    a.cerrar()


# --- Los puertos ocupados ------------------------------------------------------------


def test_libera_el_puerto_sin_matar_al_navegador_que_tiene_la_app_abierta(arranque):
    """Cerraste la terminal sin Ctrl+C: el servidor sigue ahí y la pestaña, conectada a
    él. `lsof -ti tcp:PUERTO` da los dos, y los dos recibían un `kill -9`."""
    a = arranque
    viejo = a.proceso(str(a.tmp / "srv.py"), str(a.p_front), "0", str(a.tmp / "viejo.term"))
    assert _espera(lambda: a.escucha(a.p_front))
    navegador = a.proceso("-c", f"import socket, time; s = socket.create_connection(('127.0.0.1', {a.p_front})); "
                                "print('conectado', flush=True); time.sleep(60)")
    lsof = lambda: subprocess.run(["lsof", "-nP", "-ti", f"tcp:{a.p_front}"], capture_output=True,  # noqa: E731
                                  text=True).stdout.split()
    assert _espera(lambda: str(navegador.pid) in lsof())
    codigo, salida = a.correr()
    assert codigo == 0, salida
    assert f"El puerto {a.p_front} está ocupado" in salida and f"{viejo.pid} " in salida
    assert viejo.wait(5) == 0 and (a.tmp / "viejo.term").read_text() == "TERM"  # TERM, no KILL
    assert navegador.poll() is None, "mató también al que solo estaba conectado"


def test_quien_no_atiende_al_term_se_mata_igual(arranque):
    a = arranque
    terco = a.proceso("-c", "import signal, socket, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                            f"s = socket.create_server(('127.0.0.1', {a.p_back})); time.sleep(60)")
    assert _espera(lambda: a.escucha(a.p_back))
    codigo, salida = a.correr()
    assert codigo == 0, salida
    assert terco.wait(5) == -signal.SIGKILL


def test_cerrar_la_ventana_de_la_terminal_para_los_dos_servidores(arranque):
    """HUP es lo que llega al cerrarla: start.sh moría y los servidores no."""
    a = arranque
    a.npm(dev=f'echo $$ > "{a.tmp}/frontend.pid"; {a._servir(a.p_front, 0, "frontend.term")}')
    p = a.lanzar()
    assert _espera(lambda: a.escucha(a.p_back) and a.escucha(a.p_front), 20)
    time.sleep(1)  # que haya pasado de la espera al bucle
    p.send_signal(signal.SIGHUP)
    p.wait(15)
    assert _espera(lambda: not a.escucha(a.p_back) and not a.escucha(a.p_front), 5)
    assert not _vive(a.pid_backend())


# --- Las dependencias de Node --------------------------------------------------------


def test_reinstala_las_dependencias_de_node_solo_si_cambio_el_lock(arranque):
    """El `npm audit fix` de Vite solo tocó package-lock.json: con mirar si existe
    node_modules, quien ya tenía la app seguía con la versión vulnerable."""
    a = arranque
    (a.raiz / "frontend" / "node_modules" / "vite").mkdir(parents=True)  # una instalación de antes
    llamadas = lambda: a.log_npm.read_text().split()  # noqa: E731
    codigo, salida = a.correr()
    assert codigo == 0 and llamadas() == ["install", "run"], salida
    a.correr()
    assert llamadas() == ["install", "run", "run"]  # nada nuevo que instalar
    a.lock.write_text('{"vite": "8.3.8"}')
    a.correr()
    assert llamadas() == ["install", "run", "run", "install", "run"]
    # Sin reescribir package-lock.json: el siguiente `git pull` se negaría a pisarlo.
    assert "install --no-save " in Path(f"{a.log_npm}.todo").read_text()


def test_una_primera_instalacion_de_node_que_falla_no_se_da_por_buena(arranque):
    a = arranque
    a.npm(instala=False)  # a medias, como un Ctrl+C o un corte de red: deja la carpeta
    codigo, salida = a.correr()
    assert codigo == 1 and "Falló la instalación de dependencias de Node" in salida and "conexión" in salida
    a.npm()
    codigo, salida = a.correr()
    assert codigo == 0 and a.log_npm.read_text().split() == ["install", "install", "run"], salida


def test_sin_conexion_arranca_con_las_dependencias_que_habia(arranque):
    """`npm ci` borraba node_modules y luego fallaba: una app que ayer arrancaba, hoy en
    el tren no. Se avisa, se sigue con lo anterior y se reintenta la próxima vez."""
    a = arranque
    a.correr()
    a.lock.write_text('{"vite": "8.3.8"}')
    a.npm(instala=False)
    codigo, salida = a.correr()
    assert codigo == 0 and (a.raiz / "frontend" / "node_modules" / ".bin" / "vite").exists(), salida
    assert "No pude actualizar las dependencias de Node" in salida and "Sigo con las que ya había" in salida
    a.npm()
    codigo, salida = a.correr()  # con conexión: se pone al día y deja de avisar
    assert "No pude actualizar" not in salida
    a.correr()
    assert a.log_npm.read_text().split() == ["install", "run", "install", "run", "install", "run", "run"]


# --- Esperar al backend --------------------------------------------------------------


def test_un_backend_que_no_responde_no_se_queda_vivo_y_solo(arranque):
    """Decía «no arrancó», salía con 1 y lo dejaba arrancando sin nadie que lo parara."""
    a = arranque
    a.backend(demora=30)
    codigo, salida = a.correr(**{"ESPERA_BACKEND=90": "ESPERA_BACKEND=2", "$(seq 1 40)": "$(seq 1 4)"})
    assert codigo == 1 and _espera(lambda: not _vive(a.pid_backend()), 3), "sigue vivo tras salir"
    assert "no ha respondido en 2 s" in salida
    assert "run" not in a.log_npm.read_text().split()  # sin backend no hay interfaz que arrancar


@pytest.mark.parametrize("linea", ["ERROR:    Application startup failed. Exiting.", "Process SpawnProcess-1:"])
def test_una_app_que_muere_al_arrancar_se_dice_al_momento(arranque, linea):
    """Con `--reload`, el proceso que lanza start.sh vigila los ficheros y sigue vivo
    aunque la app haya muerto (una migración que se niega, un import roto): esperar
    mientras viva eran 90 s para decir lo que el log ya dice."""
    a = arranque
    a.backend(demora=60, al_arrancar=f'echo "{linea}"; echo "RuntimeError: posiciones imposibles"')
    antes = time.monotonic()
    codigo, salida = a.correr()
    assert codigo == 1 and "El backend no arrancó" in salida and "posiciones imposibles" in salida
    assert time.monotonic() - antes < 60  # sin agotar los 90 s, también con la máquina cargada
    assert _espera(lambda: not _vive(a.pid_backend()), 5)


def test_sin_interfaz_no_dice_todo_listo(arranque):
    a = arranque
    codigo, salida = a.correr()  # el `npm run dev` falso acaba sin escuchar
    assert codigo == 0 and "Todo listo" not in salida
    assert "la interfaz todavía no responde" in salida and "El frontend se detuvo" in salida
