"""Un término por concepto (ítem 1.8): lo que `docs/GLOSARIO.md` prohíbe no
aparece en ningún texto para el usuario.

Se mira el texto del backend sobre el paquete de casos extremos, el diccionario
de etiquetas y las cadenas y el texto JSX del frontend (sin comentarios ni
identificadores: `eps_diluted` es un código, «EPS diluido» era una etiqueta).
La lista sale de la columna «Nunca» del glosario: para prohibir algo, se
escribe allí.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from app.etiquetas import ETIQUETAS

RAIZ = Path(__file__).resolve().parents[2]
GLOSARIO = RAIZ / "docs" / "GLOSARIO.md"
FRONTEND = RAIZ / "frontend" / "src"


def prohibidos() -> list[str]:
    salida = []
    for linea in GLOSARIO.read_text(encoding="utf-8").splitlines():
        celdas = [c.strip() for c in linea.strip().strip("|").split("|")]
        if len(celdas) == 4 and celdas[2] and celdas[2] not in ("Nunca", "---"):
            salida += [t.strip() for t in celdas[2].split(",") if t.strip()]
    return salida


def _patron(termino: str) -> re.Pattern:
    return re.compile(r"(?<![\w-])" + re.escape(termino) + r"(?![\w-])", re.IGNORECASE if termino.islower() else 0)


def _sin_comentarios(fuente: str) -> str:
    fuente = re.sub(r"/\*.*?\*/", "", fuente, flags=re.S)
    fuente = re.sub(r"\{/\*.*?\*/\}", "", fuente, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$|\s//.*$", "", fuente)


def test_el_glosario_prohibe_algo():
    assert {"EPS", "FCF yield", "stop loss", "free cash flow"} <= set(prohibidos())


@pytest.fixture(scope="module")
def textos_backend():
    from tests.fixtures.textos import recoger

    logging.disable(logging.WARNING)
    try:
        return recoger()
    finally:
        logging.disable(logging.NOTSET)


@pytest.mark.parametrize("termino", prohibidos())
def test_el_backend_no_lo_escribe(termino, textos_backend):
    p = _patron(termino)
    malos = [f"{origen}: «{t[:100]}»" for origen, t in textos_backend if p.search(t)]
    malos += [f"etiqueta de {c}: «{e}»" for c, e in ETIQUETAS.items() if p.search(e)]
    assert not malos, f"«{termino}» está prohibido por docs/GLOSARIO.md:\n  " + "\n  ".join(malos[:10])


@pytest.mark.parametrize("termino", prohibidos())
def test_el_frontend_no_lo_escribe(termino):
    p = _patron(termino)
    malos = []
    for f in sorted(FRONTEND.rglob("*.ts*")):
        if ".test." in f.name or f.name == "etiquetas.json":
            continue
        for i, linea in enumerate(_sin_comentarios(f.read_text(encoding="utf-8")).splitlines(), 1):
            if p.search(linea):
                malos.append(f"{f.relative_to(RAIZ)}: {linea.strip()[:100]}")
    assert not malos, f"«{termino}» está prohibido por docs/GLOSARIO.md:\n  " + "\n  ".join(malos[:10])


# --- Sectores (decisión de Victor, 30 nov) --------------------------------------
#
# Las dos tablas de «Sectores» del glosario (tres columnas: los parsers de arriba
# solo leen las de cuatro) y `SECTORES` de `app/etiquetas.py` dicen lo mismo: la
# tabla del código es la única que se usa, y esta es la que se lee.


def filas_de_sectores() -> dict[str, str]:
    """Sector (como lo trae la fuente) → término, de la sección «Sectores»."""
    seccion = GLOSARIO.read_text(encoding="utf-8").split("\n## Sectores", 1)[1].split("\n## ", 1)[0]
    salida = {}
    for linea in seccion.splitlines():
        if not linea.strip().startswith("|"):
            continue
        celdas = [c.strip() for c in linea.strip().strip("|").split("|")]
        if len(celdas) == 3 and not celdas[0].startswith("Sector ") and not set(celdas[0]) <= {"-"}:
            salida[celdas[0]] = celdas[1]
    return salida


def test_los_sectores_del_glosario_son_los_de_la_tabla_del_codigo():
    from app.etiquetas import SECTORES

    filas = filas_de_sectores()
    assert len(filas) >= 11, filas  # que un cambio de forma no lo deje sin mirar nada
    # Los nombres (las claves de ETF, en minúsculas, van con el mismo término: lo
    # comprueba `test_etiquetas`).
    assert filas == {k: v for k, v in SECTORES.items() if not k.islower()}


# --- Las definiciones de la ficha (`frontend/src/lib/glosario.ts`) -------------
#
# Lo que la ficha explica al tocar un término nombra su fila de aquí por el
# concepto: su término tiene que ser el de la tabla. Se mira desde aquí porque
# este test ya lee el documento y el frontend; Vite no deja leer `docs/` desde
# los tests del frontend.

GLOSARIO_FICHA = FRONTEND / "lib" / "glosario.ts"


def filas_del_glosario() -> dict[str, str]:
    """Concepto → término, de la tabla de `docs/GLOSARIO.md`."""
    salida = {}
    for linea in GLOSARIO.read_text(encoding="utf-8").splitlines():
        celdas = [c.strip() for c in linea.strip().strip("|").split("|")]
        if len(celdas) == 4 and celdas[0] not in ("Concepto", "") and not set(celdas[0]) <= {"-"}:
            salida[celdas[0]] = celdas[1]
    return salida


def entradas_de_la_ficha() -> list[tuple[str, str]]:
    """(término, concepto) de cada entrada de `glosario.ts`."""
    fuente = GLOSARIO_FICHA.read_text(encoding="utf-8")
    return re.findall(r"termino:\s*'([^']+)',\s*concepto:\s*'([^']+)'", fuente)


def test_la_ficha_explica_sus_terminos_con_las_palabras_del_glosario():
    filas = filas_del_glosario()
    entradas = entradas_de_la_ficha()
    # Si cambia la forma del fichero, que no pase sin mirar nada.
    assert len(entradas) >= 10, entradas
    malos = [
        f"«{t}» ({c}): " + (f"la tabla dice «{filas[c]}»" if c in filas else "no hay fila con ese concepto")
        for t, c in entradas
        if filas.get(c) != t
    ]
    assert not malos, "glosario.ts no sigue a docs/GLOSARIO.md:\n  " + "\n  ".join(malos)
