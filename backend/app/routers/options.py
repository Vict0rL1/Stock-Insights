"""Señales del mercado de opciones, servidas AL LADO del fundamental.

## Por qué esto no devuelve un score

El endpoint devuelve cuatro bloques separados y ninguno se suma a los demás ni
al análisis fundamental. Es una decisión, no una omisión: lo que hace útil a
este panel es que puede contradecir al fundamental —una empresa barata con la
volatilidad implícita disparada está diciendo dos cosas a la vez— y un número
único promedia esa contradicción hasta borrarla, justo cuando es lo más
informativo que hay en pantalla.

## De dónde sale cada cosa

- **Cadena de opciones** — yfinance, acotada a los vencimientos que contestan a
  algo (`options.elegir_vencimientos`). Con el mercado cerrado Yahoo la manda sin
  horquillas: se dice, y se enseña la última buena si la hay.
- **Precios** — el histórico largo que ya se descarga para el estrés de cartera,
  reutilizado aquí sin gastar una llamada más.
- **Fechas de resultados** — el calendario de Finnhub, hacia atrás para medir
  los movimientos reales y hacia adelante para el implícito.
- **La base histórica** — `options_snapshots`, que este mismo endpoint alimenta.
  Sin ella no hay «respecto a su media», y se dice en vez de comparar contra un
  umbral universal que no significa nada por empresa.
"""

from __future__ import annotations

import threading
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app import avisos
from app.analysis import options as opt
from app.avisos import dia_et
from app.cache.cache import MarketDataService
from app.datos import Estado
from app.db.engine import get_session
from app.db.models import OptionsSnapshot
from app.deps import get_service
from app.formato import ZONA_MERCADO, fmt_fecha, plural
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.simbolos import SimboloRuta, misma_empresa, validar_simbolo

router = APIRouter(prefix="/api/options", tags=["options"])


# Cuántos trimestres hacia atrás se miran para el movimiento real en resultados.
# Ocho son dos años: suficiente para una mediana y poco para que la empresa de
# entonces siga siendo esta.
TRIMESTRES_ATRAS = 8
# Cuánto histórico de precios hace falta alrededor de esos resultados.
DIAS_HISTORICO = 900

# Yahoo ha mandado la cadena de un símbolo sin horquillas: se recuerda y no se le vuelve a
# pedir hasta que pueda haber cambiado. Como esa cadena no se guarda, cada visita con el
# mercado cerrado pedía otra vez las siete peticiones —35 en cinco visitas, donde antes
# eran 7 por hora—, y desde España toda la mañana es mercado cerrado (revisión del 24 dic).
RECHAZO = "opciones_sin_horquillas"
# En sesión no se sabe cuándo volverán: se prueba otra vez a los pocos minutos.
ESPERA_EN_SESION = timedelta(minutes=10)


def _ahora() -> datetime:
    """El reloj de la ruta, en un solo sitio: lo que se dice depende del horario de la
    bolsa, y los tests lo fijan aquí."""
    return datetime.now(timezone.utc)


def _cierres(
    service: MarketDataService, symbol: str
) -> tuple[list[tuple[date, float]], list[tuple[date, float]]]:
    """(todos los cierres, los recientes) YA cacheados, sin descargar nada.

    El estrés de cartera ya baja veinte años por posición y los guarda una
    semana. Volver a pedirlos aquí sería pagar dos veces por el mismo dato, así
    que si no están se trabaja sin ellos y se dice qué se pierde.

    Los recientes, que dan la volatilidad realizada de 30 días (comparada con
    la IV de HOY y guardada en la instantánea), salen del mismo lector que la
    Cartera: nunca una copia de días. El largo vive 7 días y se leía primero:
    con la copia de un año de hace 7 h al lado, la realizada salía de cierres
    de hace 6 días y la prima, inflada en 9 puntos, quedaba guardada
    (revisión 11). El largo solo aporta lo anterior a los recientes, para los
    movimientos en resultados de hace dos años; sin recientes no hay realizada.
    El empalme es el del estrés del Portafolio (`_cierres_empalmados`), uno solo.
    """
    from app.routers.portfolio import _cierres_empalmados

    todos, recientes, _ = _cierres_empalmados(service, symbol)
    return todos, recientes


def _fechas_de_resultados(
    service: MarketDataService, symbol: str, hoy: date
) -> tuple[list[date], str | None]:
    """Los resultados pasados y los próximos, y por qué faltan si faltan.

    El calendario de Finnhub cubre pasado y futuro en el mismo endpoint, así que
    una ventana que abarque ambos lados sale por una sola llamada.
    """
    desde = (hoy - timedelta(days=DIAS_HISTORICO)).isoformat()
    hasta = (hoy + timedelta(days=120)).isoformat()
    try:
        payload = service.get("earnings_calendar", start=desde, end=hasta)
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        return [], str(exc)[:200]

    fechas = []
    for ev in payload.get("events") or []:
        if not misma_empresa(ev.get("symbol"), symbol):
            continue
        try:
            f = date.fromisoformat(str(ev.get("date"))[:10])
        except (TypeError, ValueError):
            continue
        fechas.append(f)
    return sorted(fechas), None


def _pasados_y_proximo(fechas: list[date], dia: date) -> tuple[list[date], date | None]:
    """Los pasados (para el movimiento real) y el próximo (para el implícito), vistos
    desde `dia`."""
    return [f for f in fechas if f < dia][-TRIMESTRES_ATRAS:], min((f for f in fechas if f >= dia), default=None)


def _ultima_copia(service: MarketDataService, params: dict) -> dict | None:
    """La cadena guardada, vigente o vieja, sin preguntar a nadie."""
    copia = service.cache.get("options_chain", params)
    if copia is not None:
        return copia
    leer_vencida = getattr(service.cache, "get_vencido", None)
    copia = leer_vencida("options_chain", params) if leer_vencida is not None else None
    return {**copia, "estado": Estado.VIEJO.value} if copia is not None else None


# Uno por símbolo: la pantalla de desarrollo monta cada sección dos veces, y la segunda
# petición, llegada mientras la primera pregunta, volvía a pedir una cadena que se iba a
# rechazar igual (lo rechazado no se guarda, así que el cerrojo de la caché no la evita).
_cerrojos: dict[str, threading.Lock] = {}


def _cadena(
    service: MarketDataService, symbol: str, vencimientos: int, proxima: date | None, ahora: datetime
) -> tuple[dict | None, bool]:
    """(la cadena, si Yahoo no da horquillas ahora). Sin horquillas, la cadena es la
    última buena que haya guardada, o None.

    La fecha de los próximos resultados va con «_», fuera de la clave de la copia: dentro,
    la mañana después de publicar (la fecha ya es otra) y con el calendario caído no se
    encontraba la última buena, que estaba ahí, y se decía solo «mercado cerrado»
    (revisión del 24 dic).
    """
    params = {"symbol": symbol, "max_expiraciones": vencimientos}
    with _cerrojos.setdefault(symbol, threading.Lock()):
        rechazo = service.cache.get(RECHAZO, {"symbol": symbol})
        if rechazo is not None and ahora < datetime.fromisoformat(rechazo["hasta"]):
            cadena, sin_horquillas = _ultima_copia(service, params), True
        else:
            cadena, sin_horquillas = _pedir_cadena(service, params, proxima)
            if sin_horquillas:
                en_sesion = avisos.horario(ahora)["en_sesion"]
                hasta = ahora + ESPERA_EN_SESION if en_sesion else avisos.proxima_apertura(ahora)
                service.cache.set(RECHAZO, {"symbol": symbol}, {"hasta": hasta.astimezone(timezone.utc).isoformat()})
    # Hasta esta revisión se guardaba también la cadena de ceros: esa copia no es una
    # lectura buena, y no se enseña como «la última que las traía».
    if cadena is not None and opt.sin_horquillas(cadena.get("contratos") or []):
        return None, True
    return cadena, sin_horquillas


def _pedir_cadena(service: MarketDataService, params: dict, proxima: date | None) -> tuple[dict | None, bool]:
    resultados = proxima.isoformat() if proxima else None
    try:
        cadena = service.get("options_chain", **params, _resultados=resultados)
    except AllProvidersFailedError as exc:
        if opt.SIN_HORQUILLAS not in str(exc):
            raise
        return None, True
    if cadena.get("estado") == Estado.VIEJO.value or not opt.falta_el_de_resultados(cadena, proxima):
        return cadena, opt.SIN_HORQUILLAS in (cadena.get("aviso") or "")
    # Una copia de hace un rato, leída sin saber la fecha. La que la sabe se guarda aparte;
    # si no llega, la que hay sigue siendo buena y el panel dice qué vencimiento le falta.
    try:
        otra = service.get("options_chain", **params, resultados=resultados)
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        return cadena, opt.SIN_HORQUILLAS in str(exc)
    if otra.get("estado") == Estado.VIEJO.value:
        return cadena, opt.SIN_HORQUILLAS in (otra.get("aviso") or "")
    return otra, False


def _base_historica(session: Session, symbol: str, hoy: date) -> dict:
    """Lo que este endpoint ha ido guardando de esta empresa, SIN el día de hoy.

    Es lo que convierte «IV del 45 %» en «IV en el percentil 90 DE ESTA
    EMPRESA», que es la única versión de la frase que sirve para decidir algo.

    Hoy se excluye a propósito. La instantánea del día se escribe al final de
    cada consulta, así que a partir de la segunda del día la fila de hoy ya
    estaría dentro: la media se compararía consigo misma —efecto pequeño— y la
    variación de open interest daría 0 % siempre, que no es un efecto pequeño
    sino la señal entera apagada.
    """
    filas = (
        session.execute(
            select(OptionsSnapshot)
            .where(OptionsSnapshot.symbol == symbol, OptionsSnapshot.fecha < hoy.isoformat())
            .order_by(OptionsSnapshot.fecha)
        )
        .scalars()
        .all()
    )
    # Las de antes de la migración 0014 no dicen a qué plazo era su implícita ni qué
    # vencimientos sumaban: no se sabe si son comparables, así que no se comparan.
    comparables = [f for f in filas if f.por_vencimiento]
    return {
        "prima": [f.prima for f in comparables if f.prima is not None],
        "lecturas": [{"fecha": f.fecha, "por_vencimiento": f.por_vencimiento} for f in comparables],
        "desde": comparables[0].fecha if comparables else None,
        "n": len(comparables),
        "sin_detalle": len(filas) - len(comparables),
    }


def _guardar_instantanea(session: Session, symbol: str, panel: dict, hoy: date, pedidos: list[str]) -> None:
    """Una fila por símbolo y día, para que la base crezca sola.

    Se sobrescribe la del día en curso en vez de añadir: abrir el panel diez
    veces en una tarde no debe pesar diez veces en la media, que es como se
    fabrica una «media» que en realidad describe una sola sesión.

    Pero nunca a peor: Yahoo solo da la foto de ahora, y lo medido por la mañana no se
    puede volver a pedir. Con cinco de los seis vencimientos en 429 por la tarde, la fila
    pasaba de una implícita del 30 % y 118.000 contratos a None y 14.000, y los cinco
    dejaban de ser comunes en las diez lecturas siguientes (revisión del 24 dic).
    `pedidos` son los vencimientos que se han intentado leer.
    """
    prima = panel.get("prima_de_riesgo") or {}
    iv30 = panel.get("iv_30d") or {}
    act = panel.get("actividad") or {}
    # A otro plazo no es la IV a 30 días: guardada como tal, los percentiles mezclaban
    # la de 15 días de una semana con la de 30 de otra (revisión del 24 dic).
    a_30 = iv30.get("dias") == opt.TENOR_REFERENCIA
    # Crear la fila si falta, y luego leerla: con «mirar y luego insertar», dos peticiones a
    # la vez del primer panel del día (la pantalla de desarrollo monta la sección dos veces)
    # veían las dos que no estaba, y la segunda moría con un 500 teniendo el panel hecho:
    # 15 de 40 aperturas. Escribir primero, además, las pone en fila.
    session.execute(
        insert(OptionsSnapshot)
        .values(symbol=symbol, fecha=hoy.isoformat())
        .on_conflict_do_nothing(index_elements=["symbol", "fecha"])
    )
    fila = session.execute(
        select(OptionsSnapshot).where(OptionsSnapshot.symbol == symbol, OptionsSnapshot.fecha == hoy.isoformat())
    ).scalar_one()

    antes, ahora = fila.por_vencimiento or {}, act.get("por_vencimiento") or {}
    fila.por_vencimiento = {**antes, **ahora}
    # Si ha fallado uno que ya se tenía, el resto de la fila describe mejor el día tal como
    # está: con los de 29 y 36 días en 429, la de 30 saldría de interpolar entre 4 y 113.
    if not any(v in antes and v not in ahora for v in pedidos):
        fila.spot = panel.get("spot")
        fila.skew_25d = _sin_perder((panel.get("skew") or {}).get("skew"), fila.skew_25d)
        fila.volumen_total = (act.get("volumen_calls") or 0) + (act.get("volumen_puts") or 0)
        fila.oi_total = (act.get("oi_calls") or 0) + (act.get("oi_puts") or 0)
        iv, resta = (iv30.get("iv"), prima.get("prima")) if a_30 else (None, None)
        se_pierde = (fila.iv_30d is not None and iv is None) or (fila.prima is not None and resta is None)
        # Las tres juntas o ninguna: la prima es la resta de las otras dos. Lo guardado hoy
        # por la versión anterior (sin desglose) no se conserva: no dice a qué plazo era.
        if not se_pierde or not antes:
            fila.iv_30d, fila.rv_30d, fila.prima = iv, prima.get("rv"), resta
    session.commit()


def _sin_perder(nuevo: float | None, medido: float | None) -> float | None:
    """Lo nuevo, salvo que falte: una lectura sin el dato no borra el que ya se midió."""
    return medido if nuevo is None else nuevo


def _aviso_de_copia(cadena: dict, sin_horquillas: bool, en_sesion: bool) -> str:
    cuando = fmt_fecha(cadena.get("as_of"), hora=True, zona=ZONA_MERCADO)
    if not sin_horquillas:
        return f"No se ha podido actualizar la cadena: esto es la última copia, del {cuando}."
    if en_sesion:
        # Sin decir que está cerrado, que a esta hora no se sabe (`motivo_sin_horquillas`).
        return (
            f"{opt.SIN_HORQUILLAS} ahora mismo en casi ningún contrato, y esto es la última lectura que "
            f"las traía, del {cuando}. Prueba otra vez dentro de unos minutos."
        )
    return (
        f"Mercado cerrado: {opt.SIN_HORQUILLAS} ahora, y esto es la última lectura "
        f"que las traía, del {cuando}. La siguiente, con el mercado abierto: de lunes a viernes, "
        "entre las 9:30 y las 16:00 ET."
    )


def _nota_de_la_base(base: dict) -> str:
    n, viejas = base["n"], base["sin_detalle"]
    nota = (
        f"{n} {plural(n, 'lectura guardada', 'lecturas guardadas')} desde el {fmt_fecha(base['desde'])}. Los juicios "
        "de «alto» o «inusual» se hacen contra esta historia, no contra un "
        "umbral universal: un 40\u00a0% de IV es tranquilidad en una "
        "biotecnológica y pánico en una eléctrica."
        if n
        else f"Primera lectura{' comparable' if viejas else ''} de esta empresa. Los percentiles aparecerán "
        "según se vaya consultando: no hay forma de saber si lo de hoy es "
        "mucho sin saber qué es lo normal aquí."
    )
    if viejas:
        nota += (
            f" Hay {viejas} más {plural(viejas, 'antigua que no cuenta', 'antiguas que no cuentan')}: "
            f"{plural(viejas, 'se guardó', 'se guardaron')} sin apuntar a qué plazo era la implícita ni qué "
            "vencimientos sumaba."
        )
    return nota


@router.get("/{symbol}")
def señales_de_opciones(
    symbol: SimboloRuta,
    vencimientos: int = Query(6, ge=2, le=12),
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Las cuatro señales de opciones de una empresa, cada una con su cobertura.

    Prima de riesgo (implícita contra realizada), skew y estructura temporal,
    movimiento esperado antes de resultados contra el real de esta empresa, y
    actividad inusual. Separadas, sin score, y al lado del fundamental.
    """
    symbol = validar_simbolo(symbol)
    # El calendario, antes que la cadena: con la fecha de los próximos resultados se
    # pide el primer vencimiento posterior, que es de donde sale el movimiento esperado.
    ahora = _ahora()
    en_sesion = avisos.horario(ahora)["en_sesion"]
    fechas, fallo_calendario = _fechas_de_resultados(service, symbol, dia_et(ahora))
    _, proxima = _pasados_y_proximo(fechas, dia_et(ahora))

    try:
        cadena, sin_horquillas = _cadena(service, symbol, vencimientos, proxima, ahora)
    except DataNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=(
                f"{symbol} no cotiza opciones, o no hay cadena disponible: {exc}. "
                "Muchas empresas pequeñas y casi todas las no estadounidenses no "
                "tienen mercado de opciones."
            ),
        ) from exc
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if cadena is None:
        # De noche y sin copia que enseñar. No es un fallo que «Reintentar» arregle: es
        # el horario, y se dice.
        return {"symbol": symbol, "disponible": False, "nota": opt.motivo_sin_horquillas(en_sesion)}

    # Las fuentes han fallado y esto es la última copia buena: se dice de cuándo es, y
    # todo lo demás se mira desde su día. También los resultados: en la copia de ayer, los
    # que se publicaron anoche son los próximos, y lo que se pagaba por ellos es justo lo
    # que esa lectura cuenta.
    vieja = cadena.get("estado") == Estado.VIEJO.value
    hoy = dia_et(datetime.fromisoformat(cadena["as_of"]) if cadena.get("as_of") else ahora)
    pasadas, proxima = _pasados_y_proximo(fechas, hoy)

    spot = cadena.get("spot")
    if not spot:
        raise HTTPException(
            status_code=502,
            detail="La cadena llegó sin precio de la acción; sin él no hay nada relativo.",
        )

    # A tipos de Python: el analizador trabaja con `date`, no con cadenas.
    contratos = []
    for c in cadena.get("contratos") or []:
        try:
            venc = date.fromisoformat(c["vencimiento"])
        except (TypeError, ValueError, KeyError):
            continue
        cruce = None
        if c.get("ultimo_cruce"):
            try:
                cruce = date.fromisoformat(c["ultimo_cruce"])
            except ValueError:
                cruce = None
        if c.get("strike") is None or c.get("iv") is None:
            continue
        contratos.append({**c, "vencimiento": venc, "ultimo_cruce": cruce})

    por_vencimiento: dict[date, list[dict]] = {}
    for c in contratos:
        por_vencimiento.setdefault(c["vencimiento"], []).append(c)

    cierres, recientes = _cierres(service, symbol)
    base = _base_historica(session, symbol, hoy)

    listadas = cadena.get("expiraciones_listadas")
    panel = opt.panel(
        por_vencimiento,
        float(spot),
        cierres,
        cierres_rv=recientes,
        fechas_resultados=pasadas,
        proxima_resultados=proxima,
        listados=[date.fromisoformat(v) for v in listadas] if listadas else None,
        base=base,
        hoy=hoy,
        en_sesion=en_sesion,
    )

    # La copia vieja ya se guardó el día en que se leyó.
    if panel.get("disponible") and not vieja:
        pedidos = (cadena.get("expiraciones") or []) + (cadena.get("vencimientos_fallidos") or [])
        _guardar_instantanea(session, symbol, panel, hoy, pedidos)

    return {
        **panel,
        "symbol": symbol,
        "fuente": cadena.get("source"),
        "cacheado": cadena.get("cached", False),
        "as_of": cadena.get("as_of"),
        "aviso_copia": _aviso_de_copia(cadena, sin_horquillas, en_sesion) if vieja else None,
        "vencimientos_leidos": cadena.get("expiraciones"),
        "vencimientos_totales": cadena.get("expiraciones_totales"),
        "vencimientos_fallidos": cadena.get("vencimientos_fallidos") or [],
        "base_historica": {
            "n": base["n"],
            "desde": base["desde"],
            "nota": _nota_de_la_base(base),
        },
        "sin_precios": not cierres,
        "fallo_calendario": fallo_calendario,
        "nota_precios": (
            None
            if cierres
            else "Sin histórico de precios en caché no hay volatilidad realizada ni "
            "movimientos pasados en resultados. Ábrelo en Cartera o en la ficha del "
            "valor y vuelve."
        ),
    }
