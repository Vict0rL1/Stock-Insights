"""Tesis, escenarios y registro de aciertos (Fase 5).

El núcleo del principio rector de la app: cada tesis se guarda con fecha,
supuestos y criterios de invalidación ("qué me haría cambiar de opinión"), y
cada escenario ancla el precio del día en que se creó. El registro de
aciertos compara después sin adornos.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import desdoblamientos
from app.analisis_empresa import puntos_de_la_tesis, tesis_vigente
from app.analysis.fundamentals import aviso_roic, derive_ratio_series, growth_summary
from app.analysis.thesis_watch import (
    CRECIMIENTOS,
    DIAS_NOTICIAS,
    METRICAS,
    OPERADORES,
    coherencia,
    copia_vieja,
    estado_de_la_tesis,
    instantanea,
    lecturas_de_unidad,
    unidad_de,
    vigilar,
)
from app.analysis.track_record import (
    PRECIOS_DE_UN_ESCENARIO,
    classify_scenario,
    days_elapsed,
    en_la_escala_de_hoy,
    track_record_summary,
)
from app.cache.cache import MarketDataService
from app.db.engine import get_session
from app.db.models import (
    Decision,
    Evaluation,
    Instrument,
    Position,
    Scenario,
    Thesis,
    ThesisTrigger,
    WatchlistItem,
)
from app.deps import get_service
from app.formato import plural
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.routers.portfolio import get_or_create_instrument
from app.simbolos import Simbolo, SimboloQuery, con_guion

router = APIRouter(prefix="/api/theses", tags=["theses"])


class ThesisCreate(BaseModel):
    symbol: Simbolo
    title: str = Field(min_length=1, max_length=256)
    body_md: str = Field(min_length=1)
    assumptions: dict | None = None
    invalidation_criteria: str | None = Field(
        None, description="Qué te haría cambiar de opinión"
    )


class ScenarioCreate(BaseModel):
    kind: str = Field(pattern="^(bear|base|bull)$")
    assumptions: dict
    value_low: float | None = None
    value_mid: float | None = None
    value_high: float | None = None


class EvaluationCreate(BaseModel):
    outcome_notes: str | None = None


def _price_of(service: MarketDataService, symbol: str) -> float | None:
    try:
        return service.get("quote", symbol=symbol).get("price")
    except (DataNotFoundError, AllProvidersFailedError):
        return None


class _Hoy:
    """El precio de hoy de cada símbolo y, si hace falta, sus desdoblamientos: una
    consulta de cada cosa por petición."""

    def __init__(self, service: MarketDataService):
        self.service = service
        self._precios: dict[str, float | None] = {}
        self._splits: dict[str, desdoblamientos.Consulta] = {}

    def precio(self, symbol: str) -> float | None:
        if symbol not in self._precios:
            self._precios[symbol] = _price_of(self.service, symbol)
        return self._precios[symbol]

    def en_su_escala(self, symbol: str, fila: dict, campos: tuple[str, ...], creado: datetime) -> dict:
        """`fila` con lo guardado en `creado` comparable con `precio` (`en_la_escala_de_hoy`)."""
        # Sin precio de hoy no hay nada que comparar; y lo guardado desde que abrió la última
        # sesión ya está en la escala de hoy: no se gasta la llamada. Por el día, lo escrito
        # a las 10:00 de Madrid el día de un 10×1 salía «−90 %» hasta medianoche.
        apertura = desdoblamientos.ultima_apertura(datetime.now(timezone.utc))
        if self.precio(symbol) is None or not desdoblamientos.abrio_despues(apertura, creado):
            return dict(fila)
        if symbol not in self._splits:
            self._splits[symbol] = desdoblamientos.consultar(self.service, symbol)
        c = self._splits[symbol]
        return en_la_escala_de_hoy(fila, campos, creado, splits=c.splits, al_dia=c.al_dia, hasta=c.hasta)


@router.post("")
def create_thesis(
    body: ThesisCreate,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    instrument = get_or_create_instrument(session, body.symbol, service)
    thesis = Thesis(
        instrument_id=instrument.id,
        title=body.title,
        body_md=body.body_md,
        assumptions=body.assumptions,
        invalidation_criteria=body.invalidation_criteria,
    )
    session.add(thesis)
    session.commit()
    return {"id": thesis.id, "symbol": instrument.symbol, "created_at": thesis.created_at.isoformat()}


@router.get("")
def list_theses(
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Todas las tesis con sus escenarios evaluados contra el precio actual."""
    rows = session.execute(
        select(Thesis, Instrument).join(Instrument, Thesis.instrument_id == Instrument.id)
    ).all()

    hoy = _Hoy(service)
    out = []
    for thesis, instrument in rows:
        price = hoy.precio(instrument.symbol)

        scenarios = session.execute(
            select(Scenario).where(Scenario.thesis_id == thesis.id)
        ).scalars().all()
        evaluated = []
        for scenario in scenarios:
            payload = {
                "id": scenario.id,
                "kind": scenario.kind,
                "assumptions": scenario.assumptions,
                "value_low": scenario.value_low,
                "value_mid": scenario.value_mid,
                "value_high": scenario.value_high,
                "price_at_creation": scenario.price_at_creation,
                "created_at": scenario.created_at.isoformat(),
                "days_elapsed": days_elapsed(scenario.created_at),
            }
            payload = hoy.en_su_escala(instrument.symbol, payload, PRECIOS_DE_UN_ESCENARIO, scenario.created_at)
            payload.update(classify_scenario(payload, price))
            evaluated.append(payload)

        out.append(
            {
                "id": thesis.id,
                "symbol": instrument.symbol,
                "title": thesis.title,
                "body_md": thesis.body_md,
                "assumptions": thesis.assumptions,
                "invalidation_criteria": thesis.invalidation_criteria,
                "created_at": thesis.created_at.isoformat(),
                "days_elapsed": days_elapsed(thesis.created_at),
                "current_price": price,
                "scenarios": evaluated,
            }
        )
    out.sort(key=lambda t: t["created_at"], reverse=True)
    return {"theses": out}


@router.delete("/{thesis_id}")
def delete_thesis(thesis_id: int, session: Session = Depends(get_session)):
    thesis = session.get(Thesis, thesis_id)
    if thesis is None:
        raise HTTPException(status_code=404, detail="Tesis no encontrada")
    for scenario in session.execute(
        select(Scenario).where(Scenario.thesis_id == thesis_id)
    ).scalars().all():
        session.delete(scenario)
    # Sus puntos se quitan con ella, con la misma fecha y el mismo rastro que
    # quitándolos uno a uno. Antes se quedaban huérfanos y vigentes: SQLite
    # reutiliza el id de la última fila borrada, y la tesis siguiente heredaba
    # en la vigilancia los puntos de la borrada (encontrado al aplicar la
    # decisión de Victor del 30 nov).
    ahora = datetime.now(timezone.utc)
    for punto in puntos_de_la_tesis(session, thesis_id):
        punto.borrado_en = ahora
    session.delete(thesis)
    session.commit()
    return {"deleted": thesis_id}


@router.post("/{thesis_id}/scenarios")
def add_scenario(
    thesis_id: int,
    body: ScenarioCreate,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Guarda un escenario anclando el precio de HOY.

    Sin ese ancla el registro de aciertos no puede evaluarse después, así que
    se captura en el momento de crear el escenario, no al evaluarlo.
    """
    thesis = session.get(Thesis, thesis_id)
    if thesis is None:
        raise HTTPException(status_code=404, detail="Tesis no encontrada")
    instrument = session.get(Instrument, thesis.instrument_id)
    price = _price_of(service, instrument.symbol) if instrument else None

    scenario = Scenario(
        thesis_id=thesis.id,
        instrument_id=thesis.instrument_id,
        kind=body.kind,
        assumptions=body.assumptions,
        value_low=body.value_low,
        value_mid=body.value_mid,
        value_high=body.value_high,
        price_at_creation=price,
    )
    session.add(scenario)
    session.commit()
    return {
        "id": scenario.id,
        "price_at_creation": price,
        "warning": None if price is not None else (
            "No se pudo anclar el precio actual: este escenario no será "
            "evaluable en el registro de aciertos."
        ),
    }


@router.post("/{thesis_id}/evaluate")
def evaluate_thesis(
    thesis_id: int,
    body: EvaluationCreate,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Registra una evaluación puntual de la tesis con el precio de hoy."""
    thesis = session.get(Thesis, thesis_id)
    if thesis is None:
        raise HTTPException(status_code=404, detail="Tesis no encontrada")
    instrument = session.get(Instrument, thesis.instrument_id)
    price = _price_of(service, instrument.symbol) if instrument else None

    evaluation = Evaluation(
        thesis_id=thesis.id,
        price_at_evaluation=price,
        outcome_notes=body.outcome_notes,
        evaluated_at=datetime.now(timezone.utc),
    )
    session.add(evaluation)
    session.commit()
    return {"id": evaluation.id, "price_at_evaluation": price}


@router.get("/track-record")
def get_track_record(
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Resumen honesto de cómo envejecieron todos los escenarios guardados."""
    rows = session.execute(
        select(Scenario, Instrument).join(Instrument, Scenario.instrument_id == Instrument.id)
    ).all()

    hoy = _Hoy(service)
    evaluated = []
    for scenario, instrument in rows:
        price = hoy.precio(instrument.symbol)
        fila = hoy.en_su_escala(
            instrument.symbol,
            {
                "scenario_id": scenario.id,
                "thesis_id": scenario.thesis_id,
                "symbol": instrument.symbol,
                "kind": scenario.kind,
                "created_at": scenario.created_at.isoformat(),
                "days_elapsed": days_elapsed(scenario.created_at),
                "price_at_creation": scenario.price_at_creation,
                "current_price": price,
                "value_mid": scenario.value_mid,
            },
            ("price_at_creation", "value_mid"),
            scenario.created_at,
        )
        evaluated.append({**fila, **classify_scenario(fila, price)})
    evaluated.sort(key=lambda e: e["created_at"], reverse=True)
    return {"scenarios": evaluated, "summary": track_record_summary(evaluated)}


# ---------------------------------------------------------------------------
# Vigilancia: los puntos de invalidación que la app SÍ puede mirar sola
# ---------------------------------------------------------------------------
#
# `invalidation_criteria` es texto libre y sirve para pensar, pero nadie lo
# vigila. Estos disparadores son la versión ejecutable, y existen porque la parte
# difícil de escribir «qué me haría cambiar de opinión» no es escribirlo: es
# acordarse de mirarlo dentro de ocho meses, cuando la empresa lleva un año
# subiendo y la tesis se ha convertido en identidad.


class TriggerCreate(BaseModel):
    kind: str = Field(pattern="^(metrica|crecimiento|noticia)$")
    descripcion: str = Field(min_length=1, description="Por qué esto invalidaría la tesis")
    config: dict


# Lo que la persona puede anotar en su diario de decisiones. «reforzar» y
# «descartar» no son acciones del motor y no tenían etiqueta (revisión de la Fase 1).
ACCIONES_REGISTRADAS = ("comprar", "vender", "reforzar", "reducir", "mantener", "descartar")


class DecisionCreate(BaseModel):
    symbol: Simbolo
    accion: str = Field(pattern=f"^({'|'.join(ACCIONES_REGISTRADAS)})$")
    # Obligatorio y sin valor por defecto: una decisión sin porqué no es un
    # registro, es una fila. El campo entero existe para esa frase.
    razonamiento: str = Field(min_length=10)
    thesis_id: int | None = None
    quantity: float | None = None


def _datos_para_vigilar(
    service: MarketDataService, symbol: str, con_noticias: bool
) -> dict:
    """Lo que hace falta para comprobar los disparadores AHORA, sin gastar de más.

    Los estados financieros son de EDGAR (gratis, cacheados 24 h). Las noticias
    solo se piden si alguna tesis tiene un disparador de ese tipo: pedirlas
    siempre gastaría cuota de Finnhub para nada en la mayoría de los casos.

    Es siempre en vivo, y su momento (`ahora`) es el de después de descargar: el
    de cuando los datos están en la mano. `thesis_watch` ya no lee el reloj, y
    este es el único sitio de la vigilancia que lo hace (decisión de Victor,
    30 nov). Con el del principio de la petición, un titular publicado mientras
    se descargaba quedaría fuera como «posterior».
    """
    from app import desdoblamientos

    # `noticias` empieza en None: si la descarga falla, el disparador de noticias
    # queda sin comprobar. Con `[]` el fallo se leía como «ningún titular».
    datos: dict = {"ratios": [], "crecimiento": {}, "noticias": None}
    try:
        financials = service.get("financials", symbol=symbol)
        periodos = financials.get("periods") or []
        if periodos:
            datos["ratios"] = derive_ratio_series(periodos)
            # El crecimiento del BPA, con todos los ejercicios en la misma escala.
            cuentas = desdoblamientos.cuentas_de_hoy(service, symbol, financials)
            datos["crecimiento"] = growth_summary(desdoblamientos.para_comparar(cuentas))
    except (DataNotFoundError, AllProvidersFailedError):
        pass
    payload = None
    if con_noticias:
        try:
            payload = service.get("news", symbol=symbol, days=DIAS_NOTICIAS)
            datos["noticias"] = payload.get("items") or []
            datos["noticias_obtenidas_en"] = payload.get("as_of")
        except (DataNotFoundError, AllProvidersFailedError):
            pass
    datos["ahora"] = datetime.now(timezone.utc)
    # Una copia vieja de la caché no cubre la ventana: se dice, para que
    # «ningún titular» no cuente como comprobado (revisión de M1).
    if payload is not None and payload.get("estado") == "viejo":
        datos["noticias_incompletas"] = copia_vieja(payload.get("antiguedad_segundos"), datos["ahora"])
    return datos


def _serializar_disparador(t: ThesisTrigger) -> dict:
    return {
        "id": t.id,
        "thesis_id": t.thesis_id,
        "kind": t.kind,
        "descripcion": t.descripcion,
        "config": t.config,
        "activo": t.activo,
        "created_at": t.created_at.isoformat(),
        "last_fired_at": t.last_fired_at.isoformat() if t.last_fired_at else None,
    }


@router.get("/vigilancia/metricas")
def metricas_vigilables():
    """Qué se puede vigilar. Solo lo que sale de estados financieros."""
    return {
        # `unidad`: «pct» se escribe en % y se guarda como fracción; «veces», tal
        # cual (un ratio corriente de 1,2 es 1,2, no un 1,2 %).
        # El ROIC con su impuesto supuesto dicho al elegirlo, no solo cuando salta
        # (M16; decisión de Victor, 30 nov).
        "metricas": [{"clave": k, "etiqueta": v[0], "alto_mejor": v[1], "unidad": unidad_de(k),
                      **({"aviso": aviso_roic()} if k == "roic" else {})}
                     for k, v in METRICAS.items()],
        "crecimientos": [{"clave": k, "etiqueta": v, "unidad": unidad_de(k)} for k, v in CRECIMIENTOS.items()],
        "operadores": [{"clave": k, "etiqueta": v[0]} for k, v in OPERADORES.items()],
        "nota": (
            "No se vigilan múltiplos ni precios: vigilar el P/E sería vigilar la "
            "cotización, y para eso están las alertas de precio. Un punto de "
            "invalidación habla del NEGOCIO."
        ),
    }


@router.post("/{thesis_id}/triggers")
def add_trigger(
    thesis_id: int,
    trigger: TriggerCreate,
    session: Session = Depends(get_session),
):
    """Añade un punto de invalidación vigilable a una tesis."""
    if session.get(Thesis, thesis_id) is None:
        raise HTTPException(status_code=404, detail="Tesis no encontrada")

    config = trigger.config or {}
    if trigger.kind in ("metrica", "crecimiento"):
        catalogo = METRICAS if trigger.kind == "metrica" else CRECIMIENTOS
        if config.get("metrica") not in catalogo:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Métrica no vigilable: {config.get('metrica')}. Consulta "
                    "/api/theses/vigilancia/metricas para ver las disponibles."
                ),
            )
        if config.get("op") not in OPERADORES:
            raise HTTPException(status_code=422, detail=f"Operador inválido: {config.get('op')}")
        if not isinstance(config.get("umbral"), (int, float)):
            raise HTTPException(status_code=422, detail="Falta el umbral numérico.")
        # La unidad en que está el umbral, guardada con el punto: los de antes no
        # la llevan y se leen de las dos formas, porque el formulario viejo
        # dividía también los ratios entre 100 (`thesis_watch._comprobar_umbral`).
        config = {**config, "unidad": unidad_de(config["metrica"])}
    elif not [p for p in (config.get("palabras") or []) if str(p).strip()]:
        raise HTTPException(
            status_code=422,
            detail="Un disparador de noticias necesita al menos una palabra que buscar.",
        )

    record = ThesisTrigger(
        thesis_id=thesis_id, kind=trigger.kind,
        descripcion=trigger.descripcion, config=config,
    )
    session.add(record)
    session.commit()
    return _serializar_disparador(record)


class UnidadConfirmada(BaseModel):
    lectura: str = Field(
        pattern="^(guardado|escrito)$",
        description=(
            "«guardado»: el umbral es el que hay guardado; «escrito»: lo guardado ×100, lo que escribiste "
            "en el formulario viejo, que dividía los ratios entre 100"
        ),
    )


@router.patch("/triggers/{trigger_id}/unidad")
def confirmar_unidad(trigger_id: int, body: UnidadConfirmada, session: Session = Depends(get_session)):
    """Confirma en qué unidad escribiste un punto viejo en «veces», sin borrarlo.

    Un punto sin `unidad` guardada se lee de las dos formas
    (`thesis_watch.lecturas_de_unidad`) y, si discrepan, queda sin comprobar.
    Antes la salida era quitarlo y crearlo de nuevo, y el nuevo nacía con la
    fecha de hoy: las reconstrucciones del pasado (`seccion_tesis` solo cuenta los
    puntos que ya existían) dejaban de verlo. Aquí se corrige EL MISMO punto: mismo
    id, mismo `created_at` y la tesis sin tocar (su `updated_at` la sacaría de
    esas reconstrucciones); se guarda la unidad, el umbral confirmado y lo que
    había, para que se sepa de dónde sale (decisión de Victor, 30 nov).
    """
    record = session.get(ThesisTrigger, trigger_id)
    # Uno quitado ya no se vigila: no hay unidad que confirmar.
    if record is None or record.borrado_en is not None:
        raise HTTPException(status_code=404, detail="Disparador no encontrado")
    config = dict(record.config or {})
    dudosa = lecturas_de_unidad(config) if record.kind == "metrica" else None
    if dudosa is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Este punto no tiene esa duda: ya guarda su unidad, se escribe en %, o su umbral ×100 no cabe "
                "en la métrica, así que se lee tal cual."
            ),
        )
    record.config = {
        **config,
        "umbral": dudosa[body.lectura],
        "unidad": "veces",
        "umbral_sin_unidad": config.get("umbral"),
        "unidad_confirmada_en": datetime.now(timezone.utc).isoformat(),
    }
    session.commit()
    return _serializar_disparador(record)


@router.delete("/triggers/{trigger_id}")
def delete_trigger(trigger_id: int, session: Session = Depends(get_session)):
    """Quita un punto de invalidación: deja de vigilarse desde ahora.

    No borra la fila: la marca con la fecha de la baja (`borrado_en`, migración
    0013). Borrarla sacaba el punto también de las reconstrucciones de cuando
    existía; así, el análisis de una fecha anterior lo sigue viendo
    (`analisis_empresa.puntos_de_la_tesis`; decisión de Victor, 30 nov).
    """
    record = session.get(ThesisTrigger, trigger_id)
    if record is None or record.borrado_en is not None:
        raise HTTPException(status_code=404, detail="Disparador no encontrado")
    record.borrado_en = datetime.now(timezone.utc)
    session.commit()
    return {"deleted": trigger_id}


@router.get("/vigilancia")
def vigilancia(
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Comprueba TODOS los puntos de invalidación de TODAS las tesis.

    Es la pantalla que justifica haber escrito los umbrales: la app se acuerda de
    mirarlos aunque tú no.
    """
    filas = session.execute(
        select(Thesis, Instrument).join(Instrument, Thesis.instrument_id == Instrument.id)
    ).all()

    salida, ahora = [], datetime.now(timezone.utc)
    total_saltan = 0
    # Cuál es la vigente de cada instrumento, la misma que lee la ficha: es la
    # que pone en «Revisar» el aviso de la posición (decisión de Victor, 30 nov).
    vigentes: dict[int, int | None] = {}
    for thesis, instrument in filas:
        if instrument.id not in vigentes:
            vigente = tesis_vigente(session, instrument.id, ahora)
            vigentes[instrument.id] = vigente.id if vigente else None
    for thesis, instrument in filas:
        vigente = vigentes.get(instrument.id) == thesis.id
        # Los de hoy: los quitados guardan su rastro, pero ya no se vigilan.
        disparadores = puntos_de_la_tesis(session, thesis.id)
        if not disparadores:
            salida.append(
                {
                    "thesis_id": thesis.id, "symbol": instrument.symbol,
                    "title": thesis.title,
                    "invalidation_criteria": thesis.invalidation_criteria,
                    "vigilancia": vigilar([], {}),
                    "estado": "sin_puntos",
                    "vigente": vigente,
                }
            )
            continue

        datos = _datos_para_vigilar(
            service, instrument.symbol,
            con_noticias=any(d.kind == "noticia" for d in disparadores),
        )
        resultado = vigilar([_serializar_disparador(d) for d in disparadores], datos)
        total_saltan += resultado["saltan"]

        # Se marca cuándo saltó cada uno, para poder distinguir «lleva meses
        # cruzado» de «acaba de cruzarse».
        por_id = {d["id"]: d for d in resultado["disparadores"]}
        for d in disparadores:
            if por_id.get(d.id, {}).get("salta"):
                d.last_fired_at = ahora
        session.commit()

        salida.append(
            {
                "thesis_id": thesis.id, "symbol": instrument.symbol,
                "title": thesis.title,
                "invalidation_criteria": thesis.invalidation_criteria,
                "days_elapsed": days_elapsed(thesis.created_at),
                "vigilancia": resultado,
                # El estado con la regla de la ficha (`thesis_watch.estado_de_la_tesis`).
                "estado": estado_de_la_tesis(resultado),
                "vigente": vigente,
            }
        )

    salida.sort(key=lambda t: -t["vigilancia"]["saltan"])
    sin_disparadores = [t["symbol"] for t in salida if t["vigilancia"]["total"] == 0]
    return {
        "tesis": salida,
        "total_saltan": total_saltan,
        "sin_disparadores": sin_disparadores,
        "nota": (
            f"{total_saltan} {plural(total_saltan, 'punto de invalidación cruzado', 'puntos de invalidación cruzados')}. "
            "Que salte uno no es "
            "una señal de venta: es que tú, cuando pensabas con más calma que ahora, "
            "dijiste que esto importaba. Toca releer la tesis, no vender."
            if total_saltan
            else "Ningún punto de invalidación cruzado en las tesis vigiladas."
        ),
        "aviso_sin_disparadores": (
            f"{len(sin_disparadores)} tesis sin ningún punto vigilable "
            f"({', '.join(sin_disparadores[:5])}): el texto libre no lo mira nadie."
            if sin_disparadores
            else None
        ),
    }


@router.get("/sin-tesis")
def sin_tesis(session: Session = Depends(get_session)):
    """Qué tienes en el libro sin una razón escrita.

    No se bloquea añadir una posición sin tesis —alguien puede estar anotando
    algo que ya tenía, y estorbar solo conseguiría que dejara de anotar—, pero sí
    se cuenta y se dice. Una posición sin tesis escrita no se puede revisar
    después: dentro de un año no vas a recordar el porqué, vas a recordar el
    resultado, y eso no sirve para aprender nada.
    """
    con_tesis = {
        symbol
        for (symbol,) in session.execute(
            select(Instrument.symbol).join(Thesis, Thesis.instrument_id == Instrument.id)
        ).all()
    }
    posiciones = [
        symbol
        for (symbol,) in session.execute(
            select(Instrument.symbol)
            .join(Position, Position.instrument_id == Instrument.id)
            .where(Position.closed_at.is_(None))
        ).all()
    ]
    vigiladas = [
        symbol
        for (symbol,) in session.execute(
            select(Instrument.symbol).join(
                WatchlistItem, WatchlistItem.instrument_id == Instrument.id
            )
        ).all()
    ]
    posiciones_sin = sorted(set(posiciones) - con_tesis)
    watchlist_sin = sorted(set(vigiladas) - con_tesis)

    return {
        "posiciones_sin_tesis": posiciones_sin,
        "watchlist_sin_tesis": watchlist_sin,
        "posiciones_totales": len(set(posiciones)),
        "watchlist_total": len(set(vigiladas)),
        "nota": (
            (
                f"{len(posiciones_sin)} {plural(len(posiciones_sin), 'posición abierta', 'posiciones abiertas')} sin tesis escrita "
                f"({', '.join(posiciones_sin[:6])}). Es dinero puesto sin una razón "
                "que puedas releer: dentro de un año recordarás el resultado, no el "
                "porqué."
                if posiciones_sin
                else "Todas tus posiciones abiertas tienen una tesis escrita."
            )
            + (
                f" En la watchlist hay {len(watchlist_sin)} sin tesis, que importa "
                "menos porque ahí no hay dinero — pero es el mejor momento para "
                "escribirla, antes de estar dentro."
                if watchlist_sin
                else ""
            )
        ),
    }


# ---------------------------------------------------------------------------
# Registro de decisiones
# ---------------------------------------------------------------------------


@router.post("/decisiones")
def registrar_decision(
    decision: DecisionCreate,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """Registra una decisión con el razonamiento DE ENTONCES y su contexto.

    El contexto es lo que hace útil el registro: precio, tesis vigente y qué
    disparadores estaban saltando en ese momento. Dentro de seis meses no vas a
    recordar lo que sabías, vas a recordar lo que pasó — y la memoria reescribe
    el pasado para que encaje.
    """
    symbol = decision.symbol  # `Simbolo`: ya recortado y en mayúsculas

    tesis = session.get(Thesis, decision.thesis_id) if decision.thesis_id else None
    if decision.thesis_id and tesis is None:
        raise HTTPException(status_code=404, detail="Tesis no encontrada")
    if tesis is not None:
        # Los puntos de la tesis se comprueban con las cuentas de `symbol`: con la de
        # otra empresa quedaba congelado «ya estaba cruzado: margen de AAA bajo 18 %»
        # con el margen de BBB, en un registro que no se puede corregir (24 dic).
        suya = session.get(Instrument, tesis.instrument_id)
        # «BRK.B» y «BRK-B» son la misma, escrita como Finnhub o como Yahoo.
        if suya is None or con_guion(suya.symbol) != con_guion(symbol):
            raise HTTPException(status_code=422, detail=(
                f"La tesis «{tesis.title}» es de {suya.symbol if suya else 'otra empresa'}, no de {symbol}: sus puntos se "
                f"comprobarían con las cuentas de {symbol}. Elige una tesis de {symbol} o registra la decisión sin "
                "enlazar ninguna (también si es otra clase de acción de la misma empresa, como GOOG y GOOGL)."
            ))
    precio = _price_of(service, symbol)

    vigilancia_actual = {"disparadores": [], "total": 0}
    if tesis is not None:
        disparadores = puntos_de_la_tesis(session, tesis.id)
        if disparadores:
            datos = _datos_para_vigilar(
                service, symbol,
                con_noticias=any(d.kind == "noticia" for d in disparadores),
            )
            vigilancia_actual = vigilar(
                [_serializar_disparador(d) for d in disparadores], datos
            )

    record = Decision(
        symbol=symbol,
        thesis_id=decision.thesis_id,
        accion=decision.accion,
        razonamiento=decision.razonamiento,
        price_at_decision=precio,
        quantity=decision.quantity,
        contexto=instantanea(
            precio,
            vigilancia_actual,
            {"id": tesis.id, "title": tesis.title,
             "created_at": tesis.created_at.isoformat()} if tesis else None,
        ),
    )
    session.add(record)
    session.commit()
    return _serializar_decision(record)


def _serializar_decision(d: Decision) -> dict:
    return {
        "id": d.id,
        "symbol": d.symbol,
        "thesis_id": d.thesis_id,
        "accion": d.accion,
        "razonamiento": d.razonamiento,
        "price_at_decision": d.price_at_decision,
        "quantity": d.quantity,
        "contexto": d.contexto,
        "created_at": d.created_at.isoformat(),
        "days_elapsed": days_elapsed(d.created_at),
    }


@router.get("/decisiones")
def listar_decisiones(
    symbol: SimboloQuery = None,
    session: Session = Depends(get_session),
    service: MarketDataService = Depends(get_service),
):
    """El diario de decisiones, de la más reciente a la más antigua.

    Cada una trae el precio de entonces y el de ahora. No para puntuar aciertos
    —eso es `track-record`— sino para que releer el razonamiento venga con el
    dato al lado, que es cuando duele y cuando se aprende.
    """
    consulta = select(Decision).order_by(Decision.created_at.desc())
    if symbol:
        consulta = consulta.where(Decision.symbol == symbol)
    filas = session.execute(consulta).scalars().all()

    hoy = _Hoy(service)
    salida = []
    for d in filas:
        actual = hoy.precio(d.symbol)
        # El precio de entonces, en la escala del de hoy; el congelado sigue tal cual
        # en la base y en `contexto.precio`.
        fila = hoy.en_su_escala(d.symbol, _serializar_decision(d), ("price_at_decision",), d.created_at)
        fila["precio_actual"] = actual
        fila["cambio_pct"] = (
            round((actual / fila["price_at_decision"] - 1) * 100, 2)
            if actual and fila["price_at_decision"]
            else None
        )
        salida.append(fila)

    return {
        "decisiones": salida,
        "coherencia": coherencia([_serializar_decision(d) for d in filas]),
        "nota": (
            "El precio de entonces y el de ahora van juntos a propósito: releer el "
            "razonamiento con el resultado delante es incómodo, y es exactamente "
            "por eso que sirve. Lo que NO se hace es puntuar el razonamiento por el "
            "resultado — una decisión correcta puede salir mal y una temeraria "
            "puede salir bien."
        ),
    }
