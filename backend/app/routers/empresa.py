"""La empresa como objeto de análisis repetido: qué dice hoy, qué dijo antes.

`GET /{symbol}/analisis` ejecuta el análisis completo (sin LLM), lo congela si
ha cambiado algo material y lo compara con el anterior. `GET /{symbol}/historial`
lista lo que el sistema dijo de esta empresa, de cualquier origen. El replay de
cada instantánea vive en `/api/snapshots/{id}/replay`.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import analisis_empresa
from app import snapshots as sn
from app.analysis import cambios as diff
from app.analysis.signal import FAVORABLE_MIN, UNFAVORABLE_MAX
from app.cache.cache import MarketDataService
from app.db.engine import get_session
from app.db.models import DecisionSnapshot
from app.db.models import LlmOutput
from app.deps import get_llm, get_service
from app.llm.base import LLMProvider, LLMUnavailableError
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.simbolos import SimboloRuta, validar_simbolo

router = APIRouter(prefix="/api/empresa", tags=["empresa"])




def analizar_y_congelar(
    symbol: str, service, session: Session, *, ahora: datetime | None = None,
    congelar: bool = True, con_pares: bool = True, tipo_impositivo: float | None = None,
) -> dict:
    """El caso de uso entero, independiente de la API: analizar, congelar y
    comparar con el último análisis comparable."""
    ahora = ahora or datetime.now(timezone.utc)
    analisis = analisis_empresa.analizar(symbol, service, session, ahora=ahora, con_pares=con_pares,
                                         tipo_impositivo=tipo_impositivo)
    instantanea, nueva = (None, False)
    sin_congelar = analisis_empresa.sin_ningun_dato(analisis) if congelar else None
    if congelar and sin_congelar is None:
        instantanea, nueva = sn.congelar_analisis(session, analisis, ahora)
    anterior = (
        sn.anterior_comparable(session, instantanea) if instantanea is not None
        else sn.anterior_comparable(session, analisis["symbol"], antes_de=ahora)
    )
    cambios = (
        {**diff.comparar((anterior.contexto or {}).get("analisis") or {}, analisis),
         "contra": {"id": anterior.id, "creado_en": sn.iso_utc(anterior.creado_en)}}
        if anterior is not None
        else {"primer_analisis": True,
              "nota": "Primer análisis comparable de esta empresa: no hay contra qué comparar."}
    )
    return {
        "cambios": cambios,
        "analisis": {k: v for k, v in analisis.items() if not k.startswith("_")},
        "instantanea": (
            {"id": instantanea.id, "nueva": nueva, "origen": instantanea.origen,
             "creado_en": sn.iso_utc(instantanea.creado_en)}
            if instantanea is not None else None
        ),
        # Por qué no se congeló aunque se pidiera; `None` si se congeló o no se pidió.
        "sin_congelar": sin_congelar,
        "anterior": (
            {"id": anterior.id, "creado_en": sn.iso_utc(anterior.creado_en), "accion": anterior.accion}
            if anterior is not None else None
        ),
    }


@router.get("/{symbol}/analisis")
def analisis(
    symbol: SimboloRuta,
    congelar: bool = Query(True, description="Guardar la instantánea si cambió algo material"),
    pares: bool = Query(True, description="Puntuar contra pares si no está en ninguna lista diaria"),
    tipo_impositivo: float | None = Query(None, ge=0, le=0.6, description="Tipo sobre plusvalías; sin él, impuestos DESCONOCIDOS"),
    service: MarketDataService = Depends(get_service),
    session: Session = Depends(get_session),
):
    from app.contexto_cartera import repaso_con_la_lista_guardada

    symbol = validar_simbolo(symbol)
    respuesta = analizar_y_congelar(symbol, service, session, congelar=congelar, con_pares=pares,
                                    tipo_impositivo=tipo_impositivo)
    # El repaso del stop de esta posición, el MISMO de Inicio, Mi cartera y
    # Explorar (el stop de cada lote, con la cotización y el cierre de la lista).
    # Con un lote viejo sin stop y coste 130, Inicio decía «KO bajó de tu límite
    # de pérdida», su «Revisar» llevaba aquí y la ficha decía «Mantener… ni ha
    # llegado a tu stop» con el mismo precio (revisión 15, costuras H1): si la
    # decisión y el repaso discrepan, la ficha avisa con el repaso. Fuera de
    # `analisis`: no se congela, es de ahora, como en Hoy.
    respuesta["repaso"] = repaso_con_la_lista_guardada(
        session, service, simbolos={respuesta["analisis"]["symbol"]})
    return respuesta


@router.get("/materialidad")
def materialidad():
    """Los umbrales de materialidad vigentes, con su versión."""
    return {"version": diff.version_materialidad(), "numericos": diff.MATERIALIDAD,
            "categoricos": diff.CATEGORICOS}


@router.get("/{symbol}/cambios/{snap_id}")
def cambios_entre(symbol: SimboloRuta, snap_id: int, contra: int | None = None, session: Session = Depends(get_session)):
    """El diff entre una instantánea y la anterior comparable (u otra concreta)."""
    symbol = validar_simbolo(symbol)
    snap = session.get(DecisionSnapshot, snap_id)
    if snap is None or snap.symbol != symbol:
        raise HTTPException(status_code=404, detail="Instantánea no encontrada")
    otra = session.get(DecisionSnapshot, contra) if contra else sn.anterior_comparable(session, snap)
    if otra is None:
        return {"primer_analisis": True}
    return {
        **diff.comparar((otra.contexto or {}).get("analisis") or {}, (snap.contexto or {}).get("analisis") or {}),
        "contra": {"id": otra.id, "creado_en": sn.iso_utc(otra.creado_en)},
    }


@router.post("/{symbol}/cambios/resumen-ia")
def resumen_ia(
    symbol: SimboloRuta,
    cambios: dict = Body(...),
    llm: LLMProvider | None = Depends(get_llm),
    session: Session = Depends(get_session),
):
    """Un resumen en prosa DEL DIFF ya calculado. Opcional y marcado como IA.

    El modelo no ve los datos de la empresa, solo el diff determinista: no
    puede añadir cifras que no estén en él, y lo que diga no sustituye a la
    explicación de las reglas, que es la primaria.
    """
    symbol = validar_simbolo(symbol)
    if llm is None:
        raise HTTPException(status_code=503, detail="Capa de IA no configurada: añade ANTHROPIC_API_KEY en .env")
    import json

    prompt = (
        f"Empresa: {symbol}. Este es el diff DETERMINISTA entre dos análisis (JSON). "
        "Resúmelo en 3-5 frases en español. Usa SOLO cifras que estén en el JSON. "
        "No recomiendes comprar ni vender, no predigas precios.\n\n"
        + json.dumps(cambios, ensure_ascii=False)[:12000]
    )
    try:
        r = llm.interpret(RESUMEN_SYSTEM, prompt)
    except LLMUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    session.add(LlmOutput(kind="resumen_cambios", content_md=r["content"], model=r["model"]))
    session.commit()
    return {
        "generado_por": "ia",
        "content_md": r["content"],
        "model": r["model"],
        "aviso": "Resumen generado por IA a partir del diff calculado. La explicación primaria es la de las reglas.",
    }


RESUMEN_SYSTEM = (
    "Resumes diffs ya calculados de un análisis financiero. No inventas cifras, no "
    "recomiendas, no predices. Si el diff no dice algo, no lo dices."
)


@router.get("/{symbol}/calidad")
def calidad(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    """Calidad de los beneficios: evidencias con regla, umbral, valor, periodo y fuente."""
    from app.analysis import calidad_beneficios

    symbol = validar_simbolo(symbol)
    # 404 solo si EDGAR no lo tiene; si no respondió, 502 (con `_traer` los dos
    # eran 404 y un EDGAR caído se leía como «no está en la SEC»; segunda
    # revisión del 2.1).
    try:
        financials = service.get("financials", symbol=symbol)
    except DataNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"Sin estados financieros de la SEC para {symbol}: {exc}") from exc
    except AllProvidersFailedError as exc:
        raise HTTPException(
            status_code=502, detail=f"No se pudieron descargar los estados financieros de EDGAR: {exc}"
        ) from exc
    if not financials or not financials.get("periods"):
        raise HTTPException(status_code=404, detail=f"Sin estados financieros de la SEC para {symbol}: sin ejercicios anuales")
    return {"symbol": symbol,
            **calidad_beneficios.analizar(financials["periods"], financials.get("quarters"), financials.get("as_of"))}


@router.get("/{symbol}/historial")
def historial(symbol: SimboloRuta, limite: int = Query(50, ge=1, le=500), session: Session = Depends(get_session)):
    """Todo lo que el sistema dijo de esta empresa, de la lista diaria y de los
    análisis, de lo más reciente a lo más antiguo."""
    symbol = validar_simbolo(symbol)
    filas = session.execute(
        select(DecisionSnapshot)
        .where(DecisionSnapshot.symbol == symbol)
        .order_by(DecisionSnapshot.creado_en.desc(), DecisionSnapshot.id.desc())
        .limit(limite)
    ).scalars().all()
    return {
        "symbol": symbol,
        "decisiones": [
            {
                "id": s.id, "fecha": s.fecha,
                "creado_en": sn.iso_utc(s.creado_en),
                "origen": s.origen, "accion": s.accion, "precio": s.precio,
                "moneda": s.moneda, "score": s.score, "reglas_version": s.reglas_version,
                "umbrales_puntuacion": sn.umbrales_de_puntuacion(s),
                "replay": (s.contexto or {}).get("esquema") == sn.ESQUEMA_ANALISIS,
            }
            for s in filas
        ],
        # Los de la lista diaria y la ficha: con ellos se escribe la puntuación de
        # cada fila sin dejarla en un umbral (0,3496 → «0,35» junto a una fila de
        # «Comprar» con 0,3504; revisión 8).
        "thresholds": {"favorable": FAVORABLE_MIN, "desfavorable": UNFAVORABLE_MAX},
        "reglas_version_actual": sn.version_de_reglas(),
    }
