"""Mide cómo salieron las decisiones congeladas. Para `cron`, una vez al día.

    .venv/bin/python scripts/evaluar_instantaneas.py

Para cada instantánea aún abierta, compara su precio con los cierres
POSTERIORES y añade una fila de resultado: stop, objetivo, horizonte cumplido,
o sigue abierta. Nunca modifica una instantánea ni un resultado anterior — la
base lo impide de todas formas.

Solo cuentan los cierres terminados: si corre antes de que cierre Nueva York (16:00
ET, y 20 minutos de margen), la barra de hoy se deja para la pasada siguiente. La
hora del cron es la de la máquina: las 22:30 de Madrid caen siempre tras ese cierre.

Coste: como mucho un histórico al día por símbolo con instantánea abierta (la copia
de 7 días vale solo si llega al último cierre). Si no se consigue uno nuevo se mide
con la copia hasta donde llega, y no se cierra ninguna cuenta por horizonte. Con
`--solo-cache` no descarga nada.

    30 22 * * 1-5  cd /ruta/al/repo/backend && .venv/bin/python scripts/evaluar_instantaneas.py >> ~/.instantaneas.log 2>&1

Con el Python del entorno de la app (`backend/.venv`), no con `/usr/bin/python3`: ese
no tiene las dependencias. Lanzado así se vuelve a lanzar con el bueno, porque la
línea que daba el README lo usaba y fallaba cada noche sin que nadie lo viera.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
_VENV = RAIZ / ".venv"
if (importlib.util.find_spec("sqlalchemy") is None and (_VENV / "bin" / "python").exists()
        and Path(sys.prefix).resolve() != _VENV.resolve()):
    os.execv(_VENV / "bin" / "python", [str(_VENV / "bin" / "python"), __file__, *sys.argv[1:]])

sys.path.insert(0, str(RAIZ))

from sqlalchemy import select  # noqa: E402

from app import punto_en_el_tiempo as pit  # noqa: E402
from app import snapshots as sn  # noqa: E402
from app.db.engine import SessionLocal, init_db  # noqa: E402
from app.db.models import DecisionOutcome, DecisionSnapshot  # noqa: E402
from app.deps import get_service  # noqa: E402
from app.providers.base import DataNotFoundError  # noqa: E402
from app.providers.router import AllProvidersFailedError  # noqa: E402
from app.registro import configurar as configurar_registro  # noqa: E402
from app.registro import log  # noqa: E402


def _serie(service, symbol: str, solo_cache: bool, ahora: datetime) -> dict:
    """La serie con que se mide un símbolo (`snapshots.serie_para_medir`), de una copia
    que llegue al último cierre si se puede conseguir."""
    cripto = sn.es_cripto(symbol)
    desde = pit.cierre_de_la_barra(pit.ultima_sesion_cerrada(ahora, cripto), cripto)
    try:
        if solo_cache:
            return sn.serie_para_medir(service.cache.get("price_history_long", {"symbol": symbol}), symbol)
        copia = service.get("price_history_long", symbol=symbol, _descargado_desde=desde)
        if sn.serie_para_medir(copia, symbol)["motivo"] and copia.get("cached"):
            # Al día pero sin lo que hace falta: la guardó una versión de la app que
            # no descargaba el cierre cotizado. Una nueva sí lo trae.
            copia = service.get("price_history_long", symbol=symbol, _descargado_desde=ahora)
        return sn.serie_para_medir(copia, symbol)
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        log("dato").warning("sin histórico para %s: %s", symbol, exc)
        return sn.serie_para_medir(None, symbol)


def evaluar(solo_cache: bool = False, ahora: datetime | None = None) -> dict:
    configurar_registro()
    init_db()
    service = get_service()
    ahora = ahora or datetime.now(timezone.utc)
    cuenta = {"evaluadas": 0, "sin_datos": 0, "cerradas_ahora": 0, "ya_cerradas": 0}

    with SessionLocal() as session:
        cerradas = set(
            session.execute(
                select(DecisionOutcome.snapshot_id).where(DecisionOutcome.estado.in_(sn.CERRADOS))
            ).scalars()
        )
        # Solo las AFIRMACIONES (comprar, vender, reducir, evitar). Un análisis
        # de empresa también congela «mantener» o «sin acción» para poder
        # reconstruirlo, pero eso no es una apuesta que medir: contarla
        # mezclaría el forward testing con el diario de lecturas.
        pendientes = [
            s for s in session.execute(
                select(DecisionSnapshot).where(DecisionSnapshot.accion.in_(sn.ACCIONES_CONGELADAS))
            ).scalars()
            if s.id not in cerradas
        ]
        cuenta["ya_cerradas"] = len(cerradas)
        historicos: dict[str, dict] = {}
        for snap in pendientes:
            if snap.symbol not in historicos:
                historicos[snap.symbol] = _serie(service, snap.symbol, solo_cache, ahora)
            serie = historicos[snap.symbol]
            r = sn.evaluar_resultado(snap, serie["cierres"], ahora.date(), splits=serie["splits"],
                                     completa_hasta=serie["completa_hasta"], motivo=serie["motivo"])
            if sn.registrar_resultado(session, snap, r, ahora) is not None:
                cuenta["evaluadas"] += 1
                cuenta["sin_datos"] += r["estado"] == "sin_datos"
                cuenta["cerradas_ahora"] += r["estado"] in sn.CERRADOS
        session.commit()
    return cuenta


def main() -> int:
    p = argparse.ArgumentParser(description="Mide cómo salieron las decisiones congeladas.")
    p.add_argument("--solo-cache", action="store_true", help="no descarga históricos")
    args = p.parse_args()
    cuenta = evaluar(solo_cache=args.solo_cache)
    print(json.dumps({"cuando": datetime.now(timezone.utc).isoformat(), **cuenta}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
