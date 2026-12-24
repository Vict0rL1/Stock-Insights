"""ETFs: composición, solapamiento y comparador (Fase 4).

Coste de API: la composición se cachea 7 días (los ETFs rebalancean con muy
poca frecuencia), así que comparar los mismos ETFs repetidamente es gratis
después de la primera vez.
"""

from __future__ import annotations


from fastapi import APIRouter, Depends, HTTPException

from app import descarga_masiva
from app.analysis.etf import abrir_fondos, posibles_fondos, se_llama_fondo, solapamiento
from app.analysis.etf_picks import recomendar
from app.cache.cache import MarketDataService
from app.datos import Estado
from app.deps import get_service
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.simbolos import ListaSimbolosQuery, SimboloRuta, validar_simbolo

router = APIRouter(prefix="/api/etfs", tags=["etfs"])


def _composicion_sin_leer(etf: dict) -> bool:
    """Una copia de antes del 24 dic, cuando un 429 al leer la composición se guardaba
    siete días como dato, con este texto. Desde entonces ese fallo es un error y no
    llega aquí: una lista vacía es que Yahoo no la publica, traiga texto o no (de GLD y
    BND contesta la lista vacía, sin error)."""
    return str(etf.get("composicion_error") or "").startswith("no se pudo leer")


def _motivo_sin_publicar(a: dict, b: dict) -> str | None:
    """Que Yahoo no publica la composición de alguno, si es eso; si no, None.

    `overlap_weight` solo ve dos listas de posiciones, y de una vacía decía «no se ha
    podido leer la composición»: del oro de GLD o los bonos de BND es que Yahoo no la
    publica, y volver a intentarlo no la traerá (revisión del 24 dic)."""
    vacios = [e for e in (a, b) if not e.get("top_holdings")]
    if not vacios or any(_composicion_sin_leer(e) for e in vacios):
        return None
    return (
        f"Yahoo no publica la composición de {' ni la de '.join(e['symbol'] for e in vacios)}: no se sabe cuánto "
        "se solapan. No es 0\u00a0%, es desconocido."
    )


def _fetch_etf(service: MarketDataService, symbol: str) -> dict:
    try:
        etf = service.get("etf_data", symbol=symbol)
        if etf.get("estado") == Estado.VALIDO.value and _composicion_sin_leer(etf):
            # SPY se quedaba una semana sin composición. La copia solo se cambia por una
            # buena, no se tira antes (`cache.invalidate`): su coste y su patrimonio sí
            # llegaron, y con Yahoo aún racionando se perderían.
            try:
                nueva = service.router.fetch("etf_data", symbol=symbol)
            except AllProvidersFailedError:
                return etf
            service.cache.set("etf_data", {"symbol": symbol}, nueva)
            return service.get("etf_data", symbol=symbol)
        return etf
    except DataNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def composicion_abierta(service, etf: dict, *, descargar: bool = True) -> list[dict]:
    """Los mayores holdings de un ETF con los fondos que lleva dentro abiertos un
    nivel (`analysis.etf.abrir_fondos`). La composición se guarda siete días, así que
    abrir VOO dentro de VFV.TO cuesta una llamada a la semana. Sin `descargar`, solo
    con lo guardado."""
    lista = etf.get("top_holdings") or []
    nombres = {h["symbol"]: h for h in lista if h.get("symbol")}
    cache = getattr(service, "cache", None)
    dentro: dict[str, list[dict] | None] = {}
    for symbol in posibles_fondos(lista):
        try:
            payload = (service.get("etf_data", symbol=symbol) if descargar
                       else cache.get("etf_data", {"symbol": symbol}) if cache else None)
        except DataNotFoundError:
            continue  # una empresa
        except AllProvidersFailedError:
            payload = None
        if payload is None and not se_llama_fondo(nombres[symbol]):
            continue  # no se pudo mirar, y nada dice que sea un fondo
        dentro[symbol] = (payload or {}).get("top_holdings") or None
    return abrir_fondos(lista, dentro)


def _solapamientos(service, etfs: list[dict]) -> list[dict]:
    """Todos los pares, con el porqué cuando no se sabe. Los holdings que se enseñan de
    cada uno siguen siendo los suyos."""
    abiertos = [{**e, "abiertos": composicion_abierta(service, e)} for e in etfs] if len(etfs) > 1 else []
    salida = []
    for i, a in enumerate(abiertos):
        for b in abiertos[i + 1:]:
            r = solapamiento(a, b)
            if r["overlap_weight"] is None:
                r["motivo"] = _motivo_sin_publicar(a, b) or r["motivo"]
            salida.append({"a": a["symbol"], "b": b["symbol"], **r})
    return salida


@router.get("/compare/side-by-side")
def compare_etfs(
    symbols: ListaSimbolosQuery,
    service: MarketDataService = Depends(get_service),
):
    """Comparador lado a lado + matriz de solapamiento entre todos los pares."""
    requested = symbols.split(",")[:4]  # `ListaSimbolosQuery`: ya validados y en mayúsculas
    if len(requested) < 1:
        raise HTTPException(status_code=422, detail="Indica al menos un ETF")

    etfs = []
    errors = {}
    for symbol in requested:
        try:
            etfs.append(_fetch_etf(service, symbol))
        except HTTPException as exc:
            errors[symbol] = exc.detail

    overlaps = _solapamientos(service, etfs)
    # Los desconocidos van al final: no son «0 %», pero tampoco se pueden ordenar.
    overlaps.sort(
        key=lambda o: (o["overlap_weight"] is not None, o["overlap_weight"] or 0.0),
        reverse=True,
    )

    return {
        "etfs": etfs,
        "overlaps": overlaps,
        "errors": errors,
        "note": (
            "El solapamiento es una cota inferior: se calcula solo sobre los "
            "mayores holdings publicados. Dos ETFs con poco solapamiento aparente "
            "pueden compartir mucho más en la cola de la cartera."
        ),
    }

@router.get("/recomendar")
def recomendar_etfs(
    symbols: ListaSimbolosQuery,
    service: MarketDataService = Depends(get_service),
):
    """Cuál de estos ETFs está mejor construido, y cuáles se repiten entre sí.

    Criterios propios del activo, no el modelo de factores de las acciones: un
    ETF no tiene P/E ni ROE propios, y los que se le calculan son medias de sus
    posiciones — un z-score de valor ahí produciría un ranking con aspecto
    riguroso y sin significado.
    """
    requested = symbols.split(",")[:6]  # `ListaSimbolosQuery`: ya validados y en mayúsculas
    if len(requested) < 1:
        raise HTTPException(status_code=422, detail="Indica al menos un ETF")

    etfs, errors, alguna_fallo = [], {}, False
    for symbol in requested:
        try:
            etfs.append(_fetch_etf(service, symbol))
        except HTTPException as exc:
            errors[symbol] = exc.detail
            alguna_fallo = alguna_fallo or exc.status_code == 502

    if not etfs:
        # Con el motivo de cada uno: un 429 al pedir solo QQQ se leía como un símbolo
        # mal escrito. Y 502 si falló la fuente: no es que esté mal pedido.
        raise HTTPException(
            status_code=502 if alguna_fallo else 422,
            detail="No se pudo leer ninguno de los ETFs indicados. "
                   + " ".join(f"{s}: {str(motivo).rstrip('.')}." for s, motivo in errors.items()),
        )

    # La tendencia sale del mismo sitio que en la lista diaria: una sola
    # descarga masiva para todos, sin llamadas por símbolo.
    precios = descarga_masiva.leer(service, [e["symbol"] for e in etfs])["precios"]

    resultado = recomendar(etfs, precios, _solapamientos(service, etfs))
    return {
        **resultado,
        "errors": errors,
        "aviso_solapamiento": (
            "El solapamiento es una cota inferior: se calcula solo sobre los "
            "mayores holdings publicados, así que dos ETFs que parecen distintos "
            "pueden compartir mucho más en la cola de la cartera."
        ),
    }


# La ruta con parámetro va AL FINAL: Starlette prueba las rutas por orden de
# declaración y «/{symbol}» se quedaba con «/recomendar» (tratada como el ticker
# RECOMENDAR). El botón «Analizar y recomendar» nunca llegó a su manejador.
@router.get("/{symbol}")
def get_etf(symbol: SimboloRuta, service: MarketDataService = Depends(get_service)):
    """Composición, expense ratio, AUM y desglose sectorial."""
    payload = _fetch_etf(service, validar_simbolo(symbol))
    payload["coverage_note"] = (
        "La fuente gratuita publica solo los mayores holdings; el desglose no "
        "suma 100\u00a0% y no es la cartera completa."
    )
    return payload
