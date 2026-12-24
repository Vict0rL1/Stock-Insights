"""Análisis automático de reportes trimestrales (10-Q, 10-K, 8-K).

## Qué se puede analizar de verdad, y qué no

Las **transcripciones de earnings calls no están disponibles** con las fuentes
gratuitas de esta app. El endpoint de transcripciones de Finnhub es de pago y la
SEC no las publica: la llamada es un acto voluntario de la empresa, no un
documento registrado. Así que no se analizan, y se dice, en vez de sustituirlas
en silencio por otra cosa y dejar que el rótulo «earnings call» sugiera algo que
no ha pasado.

Lo que sí llega, gratis y completo, desde EDGAR:

- **10-Q y 10-K** — el MD&A es donde la dirección explica el trimestre con sus
  propias palabras, y los factores de riesgo son la lista que sus abogados
  consideran material. Es el mismo lenguaje de la dirección que se compara entre
  trimestres.
- **8-K** — el comunicado de resultados viaja como anexo (EX-99.1) y suele traer
  el guidance con cifras, que en el 10-Q solo aparece en prosa. Se lee el anexo, que
  se busca en el índice del filing: el documento principal es una portada sin cifras.

## Reglas de la casa que este módulo respeta

- **El LLM nunca se llama solo.** Cada análisis es un botón que alguien pulsa, y
  antes de pulsarlo se enseña cuántos tokens va a costar.
- **Se extrae, no se recomienda.** El esquema no tiene dónde poner una
  recomendación (ver `llm/earnings_llm.py`).
- **Todo enlaza a su fuente.** Cada análisis guarda el número de acceso de la SEC
  y la URL del documento, y cada dato dentro lleva la cita que lo respalda,
  verificada contra el texto original.
"""

from __future__ import annotations


from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.filing_text import (
    anexo_de_resultados,
    cabe_en_presupuesto,
    es_de_resultados,
    extraer_secciones,
    indice_del_filing,
)
from app.cache.cache import MarketDataService
from app.db.engine import get_session
from app.db.models import EarningsAnalysis
from app.deps import get_llm, get_service
from app.llm.base import LLMProvider, LLMUnavailableError
# La tarifa y la cuenta, compartidas con «Pregúntale a la IA» (`llm/coste.py`).
from app.llm.coste import coste_estimado as _coste_estimado
from app.llm.earnings_llm import (
    SYSTEM,
    AnalisisTrimestre,
    Comparacion,
    hash_documento,
    prompt_comparacion,
    prompt_extraccion,
    variaciones_numericas,
    verificar_citas,
)
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.simbolos import SimboloRuta, validar_simbolo

router = APIRouter(prefix="/api/earnings", tags=["earnings"])


# Formularios que traen lenguaje de la dirección. El 10-K entra porque el cuarto
# trimestre no tiene 10-Q: la comparación se rompería justo una vez al año.
FORMULARIOS = ("10-Q", "10-K", "8-K")


class AnalizarRequest(BaseModel):
    accession_no: str | None = Field(
        None, description="Filing concreto; por defecto, el más reciente sin analizar"
    )
    comparar: bool = Field(True, description="Comparar con el reporte anterior ya analizado")


class CompararRequest(BaseModel):
    accession_no: str = Field(description="Reporte ya analizado que se compara con el anterior")


DISCLAIMER = (
    "Extraído por IA de un documento registrado en la SEC, enlazado arriba. "
    "Son hechos y cambios citados del documento, NO una recomendación: el "
    "esquema de salida no tiene ningún campo donde quepa una. Cada dato "
    "lleva la cita que lo respalda y esa cita se ha buscado en el texto "
    "original; las que no aparecieron están marcadas."
)
NOTA_COMPARACION = (
    "La comparación se hace sobre los dos JSON extraídos, no sobre los dos "
    "documentos: es más barata y, sobre todo, auditable — sus entradas "
    "están guardadas y se pueden volver a leer. Las variaciones numéricas "
    "las calcula el código, no el modelo."
)


def _exigir_ia(llm: LLMProvider | None) -> LLMProvider:
    """La IA, o un 503 que dice que falta, antes de descargar nada de EDGAR.

    Sin `ANTHROPIC_API_KEY`, `get_llm` da None y «Ver qué costaría» respondía
    «Error HTTP 500» (`None.contar_tokens`), igual que «Analizar» (revisión 12,
    visual). El coste tampoco se puede dar sin ella: los tokens los cuenta el
    API y la tarifa es la del modelo configurado. La lista de reportes y el
    historial de los ya analizados no la necesitan y siguen funcionando.
    """
    if llm is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "Capa de IA no configurada: añade ANTHROPIC_API_KEY en .env. Sin ella no se "
                "analiza ningún reporte ni se estima su coste; la lista de reportes de la SEC "
                "y los ya analizados se consultan igual."
            ),
        )
    return llm


def _filings_de_resultados(service: MarketDataService, symbol: str) -> list[dict]:
    """Los filings con lenguaje de la dirección, del más reciente al más viejo."""
    try:
        payload = service.get("filings", symbol=symbol)
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        raise HTTPException(
            status_code=404,
            detail=(
                f"No hay filings de la SEC para {symbol}: {exc}. Las empresas no "
                "estadounidenses y los ETFs no presentan 10-Q."
            ),
        ) from None
    filings = [f for f in payload.get("filings") or [] if f.get("type") in FORMULARIOS and es_de_resultados(f)]
    return sorted(filings, key=lambda f: f.get("filed_at") or "", reverse=True)


def _descargar(service: MarketDataService, url: str) -> dict:
    try:
        return service.get("filing_document", url=url)
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        raise HTTPException(
            status_code=502, detail=f"No se pudo descargar el documento: {exc}"
        ) from None


def _con_su_comunicado(service: MarketDataService, filing: dict) -> dict:
    """El 8-K apuntando a su comunicado de resultados. Se analizaba la portada: se
    pagaba la llamada por unas líneas sin cifras y la pantalla concluía que la empresa
    no da previsiones (24 dic)."""
    indice = indice_del_filing(filing)
    anexo = anexo_de_resultados(_descargar(service, indice)["html"], indice)
    if anexo is None:
        raise HTTPException(status_code=422, detail=(
            "No se encontró el comunicado de resultados (anexo EX-99.1) de este 8-K, y su documento principal es "
            f"solo la portada: no se analiza. Sus documentos están en {indice} por si quieres leerlos a mano."
        ))
    return {**filing, "url": anexo}


def _preparar(service: MarketDataService, symbol: str, filing: dict) -> dict:
    """Descarga el documento y localiza sus secciones. Sin llamar al modelo.

    Devuelve `filing` con la URL del documento que se leyó: en un 8-K, la del anexo."""
    if filing["type"] == "8-K":
        filing = _con_su_comunicado(service, filing)
    doc = _descargar(service, filing["url"])
    secciones = extraer_secciones(doc["html"], filing["type"])
    if not secciones["secciones"]:
        raise HTTPException(
            status_code=422,
            detail=(
                f"No se localizó ninguna sección analizable en este {filing['type']}. "
                f"Faltan: {', '.join(secciones['faltan']) or 'todas'}. El documento "
                "está en {url} por si quieres leerlo a mano.".format(url=filing["url"])
            ),
        )
    return {"documento": doc, "secciones": secciones, "filing": filing}


COMUNICADO = "comunicado"


def se_leyo_su_comunicado(r: EarningsAnalysis) -> bool:
    """¿Se analizó este reporte por su contenido? Un 8-K, solo si consta que se leyó el anexo.

    Hasta el 24 dic se analizaba la portada de cualquier 8-K, también el de un cese, que
    por ser el más reciente era el que se ofrecía. Como «trimestre anterior», una portada
    sin previsiones ni riesgos hace que todo parezca nuevo, y se paga la llamada. Se mira
    lo guardado y no la lista de EDGAR: esa trae solo los 40 últimos, sin los de otros
    asuntos, y lo que no estaba en ella pasaba por bueno."""
    return r.form_type != "8-K" or (r.verificacion or {}).get("documento") == COMUNICADO


def _guardar(session: Session, **campos) -> EarningsAnalysis:
    """Un filing se analiza una vez: la SEC no reescribe documentos.

    Si ya existe un análisis de ese número de acceso se actualiza en vez de
    duplicarse, para que la serie temporal tenga una fila por trimestre.
    """
    existente = session.execute(
        select(EarningsAnalysis).where(
            EarningsAnalysis.accession_no == campos["accession_no"],
            EarningsAnalysis.kind == campos["kind"],
        )
    ).scalar_one_or_none()
    if existente is not None:
        for k, v in campos.items():
            setattr(existente, k, v)
        session.commit()
        return existente
    registro = EarningsAnalysis(**campos)
    session.add(registro)
    session.commit()
    return registro


def _serializar(r: EarningsAnalysis) -> dict:
    return {
        "id": r.id,
        "symbol": r.symbol,
        "kind": r.kind,
        "form_type": r.form_type,
        "accession_no": r.accession_no,
        "source_url": r.source_url,
        "filed_at": r.filed_at,
        "datos": r.datos,
        "verificacion": r.verificacion,
        "model": r.model,
        "usage": r.usage,
        "created_at": r.created_at.isoformat(),
        "generado_por": "ia",
    }


def _referencia(r: EarningsAnalysis) -> dict:
    """Lo justo para nombrar y enlazar otro reporte."""
    return {
        "accession_no": r.accession_no,
        "form_type": r.form_type,
        "filed_at": r.filed_at,
        "source_url": r.source_url,
    }


def _serializar_comparacion(r: EarningsAnalysis) -> dict:
    """Una comparación, recién hecha o guardada, con la misma forma.

    Contra qué reporte se hizo va guardado en `datos`: solo lo decía la respuesta
    de «Analizar», y el historial la servía sin él, así que la pantalla no podía
    volver a pintarla (24 dic). Una de antes de guardarlo sale con
    `contra: null`: volver a deducirlo hoy nombraría un reporte que quizá se
    analizó después.
    """
    datos = dict(r.datos or {})
    contra = datos.pop("contra", None)
    return {"disponible": True, **_serializar(r), "datos": datos, "contra": contra, "nota": NOTA_COMPARACION}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/{symbol}/disponibles")
def listar_disponibles(
    symbol: SimboloRuta,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
    limite: int = Query(8, ge=1, le=20),
):
    """Qué reportes hay, cuáles están ya analizados y qué NO se puede analizar."""
    symbol = validar_simbolo(symbol)
    filings = _filings_de_resultados(service, symbol)[:limite]
    # Un 8-K analizado por su portada (así se hacía) no está analizado: sin esto no se
    # podría volver a pedir, porque el botón desaparece.
    analizados = {
        r.accession_no
        for r in session.execute(
            select(EarningsAnalysis).where(
                EarningsAnalysis.symbol == symbol,
                EarningsAnalysis.kind == "extraccion",
            )
        ).scalars()
        if se_leyo_su_comunicado(r)
    }
    return {
        "symbol": symbol,
        "filings": [{**f, "analizado": f["accession_no"] in analizados} for f in filings],
        "limitacion_transcripciones": (
            "Las transcripciones de earnings calls NO se analizan: el endpoint de "
            "transcripciones de Finnhub es de pago y la SEC no las publica, porque "
            "la llamada es un acto voluntario de la empresa y no un documento "
            "registrado. Lo que sí se analiza es el lenguaje de la dirección en el "
            "MD&A del 10-Q/10-K y el guidance del comunicado de resultados (el "
            "anexo EX-99.1 del 8-K), gratis desde EDGAR."
        ),
    }


@router.get("/{symbol}/coste")
def estimar_coste(
    symbol: SimboloRuta,
    accession_no: str | None = None,
    service: MarketDataService = Depends(get_service),
    llm: LLMProvider | None = Depends(get_llm),
):
    """Cuánto costaría analizar este reporte. Sin llamar al modelo.

    Existe porque el LLM de esta app se llama solo cuando alguien lo pide, y
    pedirlo a ciegas no es pedirlo: un 10-Q largo cuesta bastante más que uno
    corto y eso hay que saberlo antes, no en la factura.
    """
    symbol = validar_simbolo(symbol)
    llm = _exigir_ia(llm)
    filings = _filings_de_resultados(service, symbol)
    filing = _elegir(filings, accession_no)
    preparado = _preparar(service, symbol, filing)
    filing, secciones = preparado["filing"], preparado["secciones"]
    presupuesto = cabe_en_presupuesto(secciones["caracteres_totales"])

    prompt = prompt_extraccion(
        symbol, filing["type"], filing["filed_at"], filing["url"], secciones["secciones"]
    )
    return {
        "symbol": symbol,
        "filing": filing,
        "secciones": {
            k: {"etiqueta": v["etiqueta"], "caracteres": v["caracteres"]}
            for k, v in secciones["secciones"].items()
        },
        "secciones_ausentes": secciones["faltan"],
        "presupuesto": presupuesto,
        "coste": _estimar(llm, prompt),
    }


def _estimar(llm: LLMProvider, prompt: str) -> dict:
    try:
        return _coste_estimado(llm.contar_tokens(SYSTEM, prompt), llm.model)
    except LLMUnavailableError as exc:
        return _coste_estimado(None, llm.model, motivo=str(exc))


def _elegir(filings: list[dict], accession_no: str | None) -> dict:
    if not filings:
        raise HTTPException(
            status_code=404, detail="No hay reportes trimestrales para esta empresa"
        )
    if accession_no is None:
        return filings[0]
    for f in filings:
        if f["accession_no"] == accession_no:
            return f
    raise HTTPException(status_code=404, detail=f"Filing no encontrado: {accession_no}")


@router.post("/{symbol}/analizar")
def analizar(
    symbol: SimboloRuta,
    request: AnalizarRequest = Body(default_factory=AnalizarRequest),
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
    llm: LLMProvider | None = Depends(get_llm),
):
    """Extrae guidance, riesgos y temas de un reporte, y lo compara con el anterior.

    Dos llamadas al modelo como mucho: una lee el documento, otra compara los dos
    JSON (no los dos documentos). La segunda cuesta una fracción de la primera y
    es auditable, porque sus entradas quedan guardadas.
    """
    symbol = validar_simbolo(symbol)
    llm = _exigir_ia(llm)
    filings = _filings_de_resultados(service, symbol)
    filing = _elegir(filings, request.accession_no)
    preparado = _preparar(service, symbol, filing)
    filing, secciones = preparado["filing"], preparado["secciones"]

    presupuesto = cabe_en_presupuesto(secciones["caracteres_totales"])
    if not presupuesto["cabe"]:
        raise HTTPException(
            status_code=413,
            detail=(
                presupuesto["nota"]
                + " Analiza el 8-K del mismo trimestre, que es mucho más corto y "
                "suele traer el guidance con cifras."
            ),
        )

    texto_fuente = "\n\n".join(
        s["texto"] for s in secciones["secciones"].values()
    )
    prompt = prompt_extraccion(
        symbol, filing["type"], filing["filed_at"], filing["url"], secciones["secciones"]
    )

    try:
        resultado = llm.extract(SYSTEM, prompt, AnalisisTrimestre)
    except LLMUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None

    datos = resultado["data"]
    verificacion = verificar_citas(datos, texto_fuente)
    if filing["type"] == "8-K":
        verificacion["documento"] = COMUNICADO  # `se_leyo_su_comunicado`

    registro = _guardar(
        session,
        symbol=symbol,
        kind="extraccion",
        form_type=filing["type"],
        accession_no=filing["accession_no"],
        source_url=filing["url"],
        filed_at=filing["filed_at"],
        doc_hash=hash_documento(texto_fuente),
        datos=datos,
        verificacion=verificacion,
        model=resultado["model"],
        usage=resultado.get("usage"),
    )

    salida = {
        "extraccion": _serializar(registro),
        "secciones_analizadas": list(secciones["secciones"]),
        "secciones_ausentes": secciones["faltan"],
        "comparacion": None,
        "disclaimer": DISCLAIMER,
    }

    if request.comparar:
        salida["comparacion"] = _comparar_con_anterior(session, llm, symbol, registro)
    return salida


# Con qué se compara cada formulario. El 8-K y el 10-Q de un mismo trimestre salen
# con días de diferencia: el 10-Q se comparaba con el 8-K de la víspera bajo el rótulo
# «Trimestre anterior» y todos los temas y riesgos parecían nuevos (24 dic). El 10-K
# hace de 10-Q del cuarto trimestre.
COMPARABLES = {"8-K": ("8-K",), "10-Q": ("10-Q", "10-K"), "10-K": ("10-Q", "10-K")}


def _anterior_comparable(session: Session, symbol: str, actual: EarningsAnalysis) -> EarningsAnalysis | None:
    """El reporte analizado inmediatamente anterior del mismo tipo, si lo hay. De un 8-K
    del que solo se leyó la portada, ninguno: se pagaba la llamada para que «desaparecieran»
    todas las previsiones y los riesgos."""
    if not se_leyo_su_comunicado(actual):
        return None
    anteriores = session.execute(
        select(EarningsAnalysis)
        .where(
            EarningsAnalysis.symbol == symbol,
            EarningsAnalysis.kind == "extraccion",
            EarningsAnalysis.filed_at < actual.filed_at,
            EarningsAnalysis.form_type.in_(COMPARABLES.get(actual.form_type, (actual.form_type,))),
        )
        .order_by(EarningsAnalysis.filed_at.desc())
    ).scalars()
    return next((r for r in anteriores if se_leyo_su_comunicado(r)), None)


# Decía «Analiza el reporte previo y la comparación aparecerá sola», y no aparecía:
# el previo, al analizarlo después, solo se compara con el suyo (24 dic).
SIN_ANTERIOR = (
    "No hay ningún trimestre anterior analizado con el que comparar "
    "(un 8-K se compara con otro 8-K; un 10-Q o un 10-K, entre sí). "
    "Analiza el reporte previo y pulsa después «Comparar con el anterior» en este: "
    "el primer trimestre de una serie no tiene contra qué compararse, y "
    "fingir un cambio necesita dos puntos."
)
SOLO_LA_PORTADA = (
    "De este 8-K solo se leyó la portada (se analizó antes de que la app buscara el comunicado de "
    "resultados), así que no hay nada que comparar. Si es de resultados, vuelve a analizarlo."
)


def _sin_comparacion(actual: EarningsAnalysis) -> str:
    return SIN_ANTERIOR if se_leyo_su_comunicado(actual) else SOLO_LA_PORTADA


def _prompt_de_comparacion(anterior: EarningsAnalysis, actual: EarningsAnalysis) -> str:
    return prompt_comparacion(
        anterior.datos,
        actual.datos,
        {"tipo": anterior.form_type, "fecha": anterior.filed_at},
        {"tipo": actual.form_type, "fecha": actual.filed_at},
    )


def _comparar_con_anterior(
    session: Session, llm: LLMProvider, symbol: str, actual: EarningsAnalysis
) -> dict:
    """Compara con el reporte analizado inmediatamente anterior, si lo hay.

    No descarga ni relee nada: sus entradas son las dos extracciones guardadas.
    """
    anterior = _anterior_comparable(session, symbol, actual)
    if anterior is None:
        return {"disponible": False, "nota": _sin_comparacion(actual)}

    try:
        resultado = llm.extract(SYSTEM, _prompt_de_comparacion(anterior, actual), Comparacion)
    except LLMUnavailableError as exc:
        return {"disponible": False, "nota": f"No se pudo comparar: {exc}"}

    datos = dict(resultado["data"])
    # La aritmética la hace Python: cuando los dos trimestres dan cifras para la
    # misma métrica, la variación no se le pregunta a nadie.
    datos["variaciones_calculadas"] = variaciones_numericas(anterior.datos, actual.datos)
    datos["contra"] = _referencia(anterior)

    registro = _guardar(
        session,
        symbol=symbol,
        kind="comparacion",
        form_type=actual.form_type,
        accession_no=actual.accession_no,
        source_url=actual.source_url,
        filed_at=actual.filed_at,
        doc_hash=actual.doc_hash,
        datos=datos,
        verificacion=None,
        model=resultado["model"],
        usage=resultado.get("usage"),
    )
    return _serializar_comparacion(registro)


def _ya_analizado(session: Session, symbol: str, accession_no: str) -> EarningsAnalysis:
    analisis = session.execute(
        select(EarningsAnalysis).where(
            EarningsAnalysis.symbol == symbol,
            EarningsAnalysis.kind == "extraccion",
            EarningsAnalysis.accession_no == accession_no,
        )
    ).scalar_one_or_none()
    if analisis is None:
        raise HTTPException(
            status_code=404,
            detail=f"El reporte {accession_no} no está analizado: analízalo antes de compararlo.",
        )
    return analisis


@router.get("/{symbol}/comparar")
def coste_de_comparar(
    symbol: SimboloRuta,
    accession_no: str,
    session: Session = Depends(get_session),
    llm: LLMProvider | None = Depends(get_llm),
):
    """Con qué reporte se compararía este y cuánto costaría. Sin llamar al modelo:
    como en `/coste`, se ve antes de gastarlo."""
    symbol = validar_simbolo(symbol)
    llm = _exigir_ia(llm)
    actual = _ya_analizado(session, symbol, accession_no)
    anterior = _anterior_comparable(session, symbol, actual)
    if anterior is None:
        raise HTTPException(status_code=409, detail=_sin_comparacion(actual))
    return {
        "symbol": symbol,
        "actual": _referencia(actual),
        "contra": _referencia(anterior),
        "coste": _estimar(llm, _prompt_de_comparacion(anterior, actual)),
    }


@router.post("/{symbol}/comparar")
def comparar(
    symbol: SimboloRuta,
    request: CompararRequest,
    session: Session = Depends(get_session),
    llm: LLMProvider | None = Depends(get_llm),
):
    """Compara un reporte YA analizado con el anterior, sin releerlo ni repagarlo.

    `analizar` solo compara el recién analizado hacia atrás. Quien empezaba por
    el último —el primero de la lista— pagaba los dos y no podía pedir nunca lo
    que cambió de uno a otro: la única vía era volver a analizar el nuevo, que
    repite la llamada cara (24 dic). Una llamada al modelo.
    """
    symbol = validar_simbolo(symbol)
    llm = _exigir_ia(llm)
    actual = _ya_analizado(session, symbol, request.accession_no)
    return _comparar_con_anterior(session, llm, symbol, actual)


@router.get("/{symbol}")
def historial(symbol: SimboloRuta, session: Session = Depends(get_session)):
    """Todos los trimestres analizados, del más reciente al más antiguo.

    Misma forma cada trimestre: es lo que convierte una lista de análisis sueltos
    en una serie que se puede leer de arriba abajo.
    """
    symbol = validar_simbolo(symbol)
    filas = session.execute(
        select(EarningsAnalysis)
        .where(EarningsAnalysis.symbol == symbol)
        .order_by(EarningsAnalysis.filed_at.desc(), EarningsAnalysis.id.desc())
    ).scalars().all()

    # Una comparación vale mientras valga el texto con que se hizo: al releer un 8-K por su
    # comunicado, la que se hizo con la portada seguía saliendo debajo del análisis bueno.
    leido = {r.accession_no: r.doc_hash for r in filas if r.kind == "extraccion" and se_leyo_su_comunicado(r)}
    extracciones = []
    for r in filas:
        if r.kind == "extraccion":
            # Con cuál se puede comparar: la pantalla lo ofrece si no es el de la
            # comparación que ya tiene.
            anterior = _anterior_comparable(session, symbol, r)
            extracciones.append({**_serializar(r), "comparable_con": _referencia(anterior) if anterior else None,
                                 # Como en `/disponibles`: el de una portada se puede volver a analizar.
                                 "analizado": se_leyo_su_comunicado(r)})
    return {
        "symbol": symbol,
        "extracciones": extracciones,
        "comparaciones": [_serializar_comparacion(r) for r in filas
                          if r.kind == "comparacion" and leido.get(r.accession_no) == r.doc_hash],
        "trimestres": len(extracciones),
        "serie_guidance": _serie_guidance(extracciones),
        "nota": (
            "Cada trimestre tiene exactamente los mismos campos, que es lo que "
            "permite leerlos como una serie en vez de como análisis sueltos."
            if extracciones
            else "Todavía no hay ningún reporte analizado para esta empresa."
        ),
        "disclaimer": DISCLAIMER,
    }


def _serie_guidance(extracciones: list[dict]) -> list[dict]:
    """El guidance de cada métrica a lo largo del tiempo, listo para una tabla.

    Es el motivo de que el esquema sea fijo: con campos que cambian cada
    trimestre esto no se puede construir, y sin esto un análisis por trimestre no
    es una serie, son informes sueltos que hay que leer uno a uno.
    """
    por_metrica: dict[tuple[str, str], list[dict]] = {}
    for e in reversed(extracciones):  # cronológico
        for g in (e["datos"].get("guidance") or []):
            clave = (g.get("metrica", "").strip(), g.get("periodo", "").strip())
            if not clave[0]:
                continue
            por_metrica.setdefault(clave, []).append(
                {
                    "filed_at": e["filed_at"],
                    "form_type": e["form_type"],
                    "source_url": e["source_url"],
                    "valor_bajo": g.get("valor_bajo"),
                    "valor_alto": g.get("valor_alto"),
                    "unidad": g.get("unidad"),
                    "texto_literal": g.get("texto_literal"),
                    "cita_verificada": g.get("cita_verificada"),
                }
            )
    return [
        {"metrica": m, "periodo": p, "puntos": puntos}
        for (m, p), puntos in sorted(por_metrica.items())
        if len(puntos) >= 1
    ]
