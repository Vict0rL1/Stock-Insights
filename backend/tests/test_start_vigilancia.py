"""`./start.sh vigilancia instalar | quitar | estado | probar`, sin tocar tu Mac.

Como los de `./start.sh validar` (test_coherencia): una copia de start.sh en un
directorio temporal con un «python» falso que solo dice con qué se le llamó, un
HOME temporal (el LaunchAgent se escribe ahí, nunca en el tuyo) y en el PATH un
`launchctl` falso que apunta cada llamada y un `uname` que dice el sistema.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path

import pytest

ETIQUETA = "local.stock-insights.vigilancia"


@pytest.fixture
def entorno(tmp_path):
    raiz = tmp_path / "mi repo & cía"  # con espacio y «&»: el XML tiene que aguantarlo
    (raiz / "backend").mkdir(parents=True)
    (raiz / "start.sh").write_text((Path(__file__).resolve().parents[2] / "start.sh").read_text())
    python = raiz / "backend" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text('#!/usr/bin/env bash\necho "cwd=$(basename "$PWD") args=$*"\n')
    python.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    falsos = tmp_path / "bin"
    falsos.mkdir()
    registro = tmp_path / "launchctl.log"
    launchctl = falsos / "launchctl"
    # `print` dice «cargado» si el plist existe; el resto, se apunta y vale.
    launchctl.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$*" >> "{registro}"\n'
        'if [[ "$1" == "print" ]]; then [[ -f "$HOME/Library/LaunchAgents/' + ETIQUETA + '.plist" ]]; exit $?; fi\n'
        "exit 0\n"
    )
    launchctl.chmod(0o755)

    def correr(*args, sistema="Darwin"):
        uname = falsos / "uname"
        uname.write_text(f"#!/usr/bin/env bash\necho {sistema}\n")
        uname.chmod(0o755)
        env = {**os.environ, "HOME": str(home), "PATH": f"{falsos}{os.pathsep}{os.environ['PATH']}"}
        r = subprocess.run(["bash", str(raiz / "start.sh"), "vigilancia", *args],
                           capture_output=True, text=True, timeout=30, env=env)
        llamadas = registro.read_text().splitlines() if registro.exists() else []
        return r, llamadas

    return raiz, home, correr


def test_instalar_en_macos_escribe_el_launchagent_y_lo_carga(entorno):
    raiz, home, correr = entorno
    r, llamadas = correr("instalar")
    assert r.returncode == 0, r.stderr
    plist = home / "Library" / "LaunchAgents" / f"{ETIQUETA}.plist"
    datos = plistlib.loads(plist.read_bytes())  # XML válido, con la ruta escapada
    assert datos["Label"] == ETIQUETA
    assert datos["ProgramArguments"] == [str(raiz / "backend" / ".venv" / "bin" / "python"),
                                         str(raiz / "backend" / "scripts" / "revisar_alertas.py")]
    assert datos["WorkingDirectory"] == str(raiz / "backend")
    assert datos["StartInterval"] == 900 and datos["RunAtLoad"] is True
    log = str(home / "Library" / "Logs" / "stock-insights-vigilancia.log")
    assert datos["StandardOutPath"] == datos["StandardErrorPath"] == log
    uid = os.getuid()
    assert llamadas == [f"bootout gui/{uid}/{ETIQUETA}", f"bootstrap gui/{uid} {plist}"]
    assert "Vigilancia instalada" in r.stdout and "uvicorn" not in r.stdout + r.stderr


def test_quitar_lo_descarga_y_lo_borra(entorno):
    _, home, correr = entorno
    correr("instalar")
    r, llamadas = correr("quitar")
    assert r.returncode == 0
    assert not (home / "Library" / "LaunchAgents" / f"{ETIQUETA}.plist").exists()
    assert llamadas[-1] == f"bootout gui/{os.getuid()}/{ETIQUETA}"


def test_estado_dice_si_esta_programada_y_pregunta_al_comando(entorno):
    _, _, correr = entorno
    r, _ = correr("estado")
    assert "No está programada" in r.stdout
    assert "cwd=backend args=scripts/revisar_alertas.py --estado" in r.stdout
    correr("instalar")
    r, llamadas = correr("estado")
    assert "Programada con launchd" in r.stdout.replace("\x1b[32m", "").replace("\x1b[0m", "")
    assert f"print gui/{os.getuid()}/{ETIQUETA}" in llamadas
    assert "cwd=backend args=scripts/revisar_alertas.py --estado" in r.stdout


def test_probar_manda_la_prueba_con_el_python_del_entorno(entorno):
    _, _, correr = entorno
    r, llamadas = correr("probar")
    assert r.returncode == 0
    assert "cwd=backend args=scripts/revisar_alertas.py --probar" in r.stdout
    assert llamadas == []


def test_en_linux_instalar_da_la_linea_de_cron_y_no_instala_nada(entorno):
    raiz, home, correr = entorno
    r, llamadas = correr("instalar", sistema="Linux")
    assert r.returncode == 0
    linea = next(l for l in r.stdout.splitlines() if l.startswith("*/15 * * * *"))
    assert (f"cd '{raiz / 'backend'}' && '{raiz / 'backend' / '.venv' / 'bin' / 'python'}' "
            "scripts/revisar_alertas.py >> \"$HOME/.stock-insights-vigilancia.log\" 2>&1") in linea
    assert llamadas == [] and not (home / "Library").exists()


def test_sin_entorno_de_python_lo_dice(entorno):
    raiz, _, correr = entorno
    (raiz / "backend" / ".venv" / "bin" / "python").unlink()
    r, _ = correr("instalar")
    assert r.returncode == 1 and "Primero arranca la app una vez" in r.stderr


def test_una_accion_desconocida_dice_el_uso(entorno):
    _, _, correr = entorno
    r, _ = correr("borrar")
    assert r.returncode == 1 and "instalar | quitar | estado | probar" in r.stderr
