"""Modelos ORM — esquema completo aprobado en la fase de diseño.

Las tablas de fases futuras (tesis, escenarios, screener, etc.) se definen ya
para que el esquema sea estable desde el inicio; las fases posteriores las
llenan. Toda fila que provenga de una API externa guarda `source` y
`fetched_at`: ninguna cifra circula sin origen ni fecha.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import event
from sqlalchemy.orm import Mapped, mapped_column

from app.db.engine import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Infraestructura de datos
# ---------------------------------------------------------------------------

class ApiCache(Base):
    """Caché genérico de respuestas de APIs externas, con TTL."""

    __tablename__ = "api_cache"
    __table_args__ = (
        UniqueConstraint("provider", "endpoint", "params_hash", name="uq_cache_key"),
        Index("ix_cache_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    endpoint: Mapped[str] = mapped_column(String(128))
    params_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ApiCallLog(Base):
    """Registro de cada llamada real a una API externa.

    Alimenta el contador visible de llamadas restantes por proveedor y el
    control de rate limit del router de fuentes.
    """

    __tablename__ = "api_call_log"
    __table_args__ = (Index("ix_call_log_provider_time", "provider", "called_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    endpoint: Mapped[str] = mapped_column(String(128))
    called_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok | error | rate_limited


# ---------------------------------------------------------------------------
# Mercado y fundamentales
# ---------------------------------------------------------------------------

class Instrument(Base):
    __tablename__ = "instruments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(8), default="stock")  # stock | etf
    exchange: Mapped[str | None] = mapped_column(String(32))
    sector: Mapped[str | None] = mapped_column(String(64))
    industry: Mapped[str | None] = mapped_column(String(64))
    currency: Mapped[str | None] = mapped_column(String(8))
    last_refreshed: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- Del diseño inicial, sin uso -------------------------------------------------
# De `PriceBar` a `EtfHolding`, y `Evaluation` más abajo: nada las lee, y salvo
# `Evaluation` (`POST /api/theses/{id}/evaluate`) nada las escribe. Los precios, los
# filings, las noticias y la composición de los ETF viven en `api_cache`. No se borran
# porque las migraciones no son destructivas.


class PriceBar(Base):
    __tablename__ = "price_bars"
    __table_args__ = (
        UniqueConstraint("instrument_id", "interval", "ts", name="uq_bar"),
        Index("ix_bars_lookup", "instrument_id", "interval", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    interval: Mapped[str] = mapped_column(String(8))  # 1day, 1week, 1month, 1h...
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FundamentalsSnapshot(Base):
    __tablename__ = "fundamentals_snapshots"
    __table_args__ = (Index("ix_fund_lookup", "instrument_id", "as_of"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period: Mapped[str] = mapped_column(String(16), default="ttm")  # ttm | annual | quarterly
    data: Mapped[dict] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(32))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Filing(Base):
    __tablename__ = "filings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    type: Mapped[str] = mapped_column(String(16))  # 10-K, 10-Q, 8-K, 3, 4, 5
    filed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accession_no: Mapped[str] = mapped_column(String(32), unique=True)
    url: Mapped[str] = mapped_column(String(512))
    summary: Mapped[str | None] = mapped_column(Text)


class InsiderTransaction(Base):
    __tablename__ = "insider_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    filer: Mapped[str] = mapped_column(String(128))
    role: Mapped[str | None] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(8))  # buy | sell
    shares: Mapped[float | None] = mapped_column(Float)
    price: Mapped[float | None] = mapped_column(Float)
    filed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(32), default="edgar")


class NewsItem(Base):
    __tablename__ = "news_items"
    __table_args__ = (Index("ix_news_published", "published_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    headline: Mapped[str] = mapped_column(String(512))
    summary: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str] = mapped_column(String(1024))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(64))
    sentiment: Mapped[float | None] = mapped_column(Float)  # puntuación de la API, no nuestra
    tickers: Mapped[list | None] = mapped_column(JSON)


class MacroSeries(Base):
    __tablename__ = "macro_series"
    __table_args__ = (UniqueConstraint("series_id", "ts", name="uq_macro_point"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[str] = mapped_column(String(32), index=True)  # id FRED, p.ej. DGS10
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value: Mapped[float | None] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EtfHolding(Base):
    __tablename__ = "etf_holdings"
    __table_args__ = (Index("ix_holdings_etf", "etf_instrument_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    etf_instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    holding_symbol: Mapped[str] = mapped_column(String(16))
    holding_name: Mapped[str | None] = mapped_column(String(128))
    weight: Mapped[float | None] = mapped_column(Float)  # fracción 0-1
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(32))


# ---------------------------------------------------------------------------
# Trabajo del usuario: watchlist, portafolio, tesis, registro de aciertos
# ---------------------------------------------------------------------------

class Watchlist(Base):
    __tablename__ = "watchlists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (
        UniqueConstraint("watchlist_id", "instrument_id", name="uq_watchlist_item"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    watchlist_id: Mapped[int] = mapped_column(ForeignKey("watchlists.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    notes: Mapped[str | None] = mapped_column(Text)


class Position(Base):
    __tablename__ = "positions"
    # Desde la migración 0002. Una posición con cantidad ≤ 0 o coste negativo
    # no describe nada real, y cada cálculo que la toca produce basura sin avisar.
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_positions_cantidad_positiva"),
        CheckConstraint("cost_basis >= 0", name="ck_positions_coste_no_negativo"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    quantity: Mapped[float] = mapped_column(Float)
    cost_basis: Mapped[float] = mapped_column(Float)  # por acción, en moneda del instrumento
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    realized_pnl: Mapped[float | None] = mapped_column(Float)
    # Desde la migración 0005: el stop se FIJA al abrir, en la moneda del
    # instrumento. Antes se recalculaba cada día con la volatilidad actual, y en
    # una caída la volatilidad lo alejaba solo: un precio que ya había perforado
    # el stop del día de compra seguía «por encima del stop». NULL = posición
    # anterior a este cambio, cuyo stop se recalcula y se avisa de ello.
    stop: Mapped[float | None] = mapped_column(Float)
    # Desde la migración 0011 (decisión de Victor, 30 nov): True si `stop` es el
    # punto medio de su clase porque al abrir no había histórico con que medirlo.
    # Ese stop es provisional, no fijado: se recalcula desde el coste con la regla
    # de siempre (`decision.stop_guardado`). False: fijado (medido, tecleado o con
    # «Fijar stop»). NULL: guardado antes de la columna; se deduce del valor.
    stop_provisional: Mapped[bool | None] = mapped_column(Boolean)
    # Desde la migración 0012 (decisión de Victor, 30 nov): cuándo se ANOTÓ el
    # lote en la app, que no es `opened_at` (la fecha de compra, que escribe el
    # usuario y puede ser de hace un mes). Sin esto, un lote anotado hoy con
    # fecha atrasada entraba en las reconstrucciones de ayer, cuando la app aún
    # no sabía nada de él (`contexto_cartera.lote_abierto_en`). Lo pone el
    # código, nunca el usuario. NULL: anotado antes de la columna; se trata como
    # antes (solo por su fecha de compra) y la reconstrucción lo dice.
    registrado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # price | event
    condition: Mapped[dict] = mapped_column(JSON)  # p.ej. {"op": "lt", "price": 150}
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Desde la migración 0003. Sin esto, «la alerta no ha saltado» no se podía
    # distinguir de «la alerta lleva tres días sin poder comprobarse».
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_result: Mapped[str | None] = mapped_column(String(24))  # estado de alertas.evaluar
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_errors: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Desde la 0015. Saltó con la app abierta y la vigilancia aún no lo ha avisado:
    # {motivo, fuente, fecha} de ese momento (`vigilancia.dejar_avisos_pendientes`).
    aviso_pendiente: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class Thesis(Base):
    __tablename__ = "theses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    title: Mapped[str] = mapped_column(String(256))
    body_md: Mapped[str] = mapped_column(Text)
    assumptions: Mapped[dict | None] = mapped_column(JSON)
    invalidation_criteria: Mapped[str | None] = mapped_column(Text)  # qué me haría cambiar de opinión
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Scenario(Base):
    """Escenario bajista/base/alcista con supuestos explícitos y editables.

    Guarda el precio al momento de creación: es la base del registro de
    aciertos — sin ese ancla no se puede evaluar cómo envejeció.
    """

    __tablename__ = "scenarios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thesis_id: Mapped[int | None] = mapped_column(ForeignKey("theses.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # bear | base | bull
    assumptions: Mapped[dict] = mapped_column(JSON)  # crecimiento, WACC, tasa terminal...
    value_low: Mapped[float | None] = mapped_column(Float)
    value_mid: Mapped[float | None] = mapped_column(Float)
    value_high: Mapped[float | None] = mapped_column(Float)
    price_at_creation: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ThesisTrigger(Base):
    """Un punto de invalidación que la app PUEDE vigilar sola.

    `Thesis.invalidation_criteria` es texto libre y sirve para pensar, pero nadie
    lo vigila: «si los márgenes se deterioran» no es comprobable. Esto es la
    versión ejecutable — métrica, operador y umbral— para que el sistema pueda
    mirarla cada vez que hay datos nuevos.

    Las dos formas conviven a propósito. El texto captura el matiz que ningún
    umbral recoge; el disparador captura lo que se puede automatizar. Obligar a
    que todo fuera numérico dejaría fuera la mitad de las razones por las que uno
    cambia de opinión.
    """

    __tablename__ = "thesis_triggers"
    __table_args__ = (Index("ix_trigger_thesis", "thesis_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thesis_id: Mapped[int] = mapped_column(ForeignKey("theses.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # metrica | crecimiento | noticia
    descripcion: Mapped[str] = mapped_column(Text)  # por qué esto invalida la tesis
    # metrica/crecimiento: {"metrica": "operating_margin", "op": "lt", "umbral": 0.18}
    # noticia:            {"palabras": ["recall", "investigación"]}
    config: Mapped[dict] = mapped_column(JSON)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Cuándo saltó por última vez, para no repetir el mismo aviso cada carga.
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Desde la migración 0013 (decisión de Victor, 30 nov): cuándo se quitó. Un
    # punto quitado ya no se borra: borrar la fila lo sacaba también de las
    # reconstrucciones de cuando existía, y el análisis del 12 de una tesis que
    # entonces tenía un punto de «demanda» salía sin él. NULL: sigue vigente. Hoy
    # no cuenta en ningún sitio; en el pasado, entre `created_at` y esto
    # (`analisis_empresa.puntos_de_la_tesis`).
    borrado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Decision(Base):
    """Una decisión tomada, con el razonamiento DE ENTONCES.

    El valor entero de esto está en la última parte. Reconstruir seis meses
    después por qué compraste algo es imposible: la memoria reescribe el pasado
    para que encaje con lo que pasó después, y uno acaba recordando que «siempre
    tuvo dudas» sobre lo que salió mal.

    Por eso se guarda también `contexto`: el precio, los disparadores que estaban
    saltando y la tesis vigente en ese momento. No es lo que recuerdas que sabías
    — es lo que la app te estaba enseñando cuando decidiste.
    """

    __tablename__ = "decisions"
    __table_args__ = (Index("ix_decision_symbol_date", "symbol", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    thesis_id: Mapped[int | None] = mapped_column(ForeignKey("theses.id"))
    accion: Mapped[str] = mapped_column(String(16))  # comprar|vender|reforzar|reducir|mantener|descartar
    razonamiento: Mapped[str] = mapped_column(Text)  # obligatorio: sin porqué no hay registro
    price_at_decision: Mapped[float | None] = mapped_column(Float)
    quantity: Mapped[float | None] = mapped_column(Float)
    contexto: Mapped[dict | None] = mapped_column(JSON)  # lo que la app enseñaba entonces
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Evaluation(Base):
    """Registro de aciertos: compara periódicamente escenario vs. realidad."""

    __tablename__ = "evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scenario_id: Mapped[int | None] = mapped_column(ForeignKey("scenarios.id"))
    thesis_id: Mapped[int | None] = mapped_column(ForeignKey("theses.id"))
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    price_at_evaluation: Mapped[float | None] = mapped_column(Float)
    outcome_notes: Mapped[str | None] = mapped_column(Text)


class ScreenerPreset(Base):
    __tablename__ = "screener_presets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    logic_md: Mapped[str | None] = mapped_column(Text)  # cada preset documenta su lógica
    filters: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LlmOutput(Base):
    """Todo lo generado por LLM queda registrado y marcado como IA."""

    __tablename__ = "llm_outputs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))  # news_summary | thesis_note | ...
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id"))
    prompt_hash: Mapped[str | None] = mapped_column(String(64))
    content_md: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EarningsAnalysis(Base):
    """Un reporte trimestral extraído, con su fuente y su verificación.

    Se guarda por `accession_no` —el identificador que la SEC da a cada filing y
    que no se reutiliza jamás— para que el análisis quede atado al documento
    exacto del que salió. Un análisis de resultados sin su documento es una
    opinión anónima; con él, cualquiera puede ir a comprobarlo.

    `datos` guarda la extracción completa con la MISMA forma cada trimestre: es
    lo que permite comparar en el tiempo en vez de leer prosa distinta cada vez.
    """

    __tablename__ = "earnings_analyses"
    __table_args__ = (
        UniqueConstraint("accession_no", "kind", name="uq_earnings_filing"),
        Index("ix_earnings_symbol_date", "symbol", "filed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="extraccion")  # extraccion | comparacion
    form_type: Mapped[str] = mapped_column(String(16))  # 10-Q | 10-K | 8-K
    accession_no: Mapped[str] = mapped_column(String(32))
    source_url: Mapped[str] = mapped_column(String(512))
    filed_at: Mapped[str] = mapped_column(String(16))  # ISO date tal como la da EDGAR
    doc_hash: Mapped[str] = mapped_column(String(32))  # versión exacta del texto analizado
    datos: Mapped[dict] = mapped_column(JSON)
    verificacion: Mapped[dict | None] = mapped_column(JSON)
    model: Mapped[str] = mapped_column(String(64))
    usage: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Experiment(Base):
    """Cada estrategia probada, con su hipótesis y su resultado.

    Existe para poder contar. El Sharpe deflactado necesita saber cuántas veces
    se miró, y sin registro esa cuenta es una estimación sentimental y siempre a
    la baja: las variantes descartadas se olvidan a los dos días. Un experimento
    que no se escribe no deja de haber ocurrido — solo deja de descontarse.
    """

    __tablename__ = "experiments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    hipotesis: Mapped[str] = mapped_column(Text)
    estrategia: Mapped[str] = mapped_column(String(64), index=True)
    parametros: Mapped[dict] = mapped_column(JSON)
    periodo_desde: Mapped[str] = mapped_column(String(10))
    periodo_hasta: Mapped[str] = mapped_column(String(10))
    universo: Mapped[dict] = mapped_column(JSON)
    resultado: Mapped[dict] = mapped_column(JSON)
    # Sharpe por periodo (no anualizado): es la unidad que usa el DSR.
    sharpe: Mapped[float | None] = mapped_column(Float)
    # Un experimento sobre el holdout se marca para siempre. La cuenta de
    # aperturas es el dato que impide fingir que solo se miró una vez.
    uso_holdout: Mapped[bool] = mapped_column(Boolean, default=False)
    notas: Mapped[str | None] = mapped_column(Text)


class OptionsSnapshot(Base):
    """Una lectura del mercado de opciones de una empresa, guardada por día.

    Existe por una razón concreta: la cadena gratuita es una FOTO. Trae la IV,
    el volumen y el open interest de ahora mismo y ninguna historia, así que
    «volumen inusual respecto a su media» y «prima de riesgo alta para esta
    empresa» son literalmente incalculables el primer día — no hay media contra
    la que comparar.

    La alternativa habitual es comparar contra un umbral universal («IV alta si
    pasa del 40 %»), que es peor que no comparar: un 40 % es tranquilidad en una
    biotecnológica y pánico en una eléctrica. Guardando una lectura por día, la
    base se construye sola y el juicio pasa a ser contra la propia historia de
    la empresa, que es la única comparación que significa algo.

    Una fila por símbolo y día: consultar el panel diez veces en una tarde no
    debe pesar diez veces en la media.

    `iv_30d` y `prima` van a None si la implícita de ese día no era a 30 días. Las
    filas anteriores a la migración 0014 no lo garantizan (la de AAPL podía ser de 15)
    ni dicen qué vencimientos sumaban: tienen `por_vencimiento` a NULL, se conservan y
    no entran en ninguna comparación.
    """

    __tablename__ = "options_snapshots"
    __table_args__ = (
        UniqueConstraint("symbol", "fecha", name="uq_options_snapshot_dia"),
        Index("ix_options_symbol_fecha", "symbol", "fecha"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    fecha: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    spot: Mapped[float | None] = mapped_column(Float)
    iv_30d: Mapped[float | None] = mapped_column(Float)
    rv_30d: Mapped[float | None] = mapped_column(Float)
    # IV menos realizada. Se guarda calculada porque es lo que se percentiliza,
    # y recomputarla luego exigiría el histórico de precios de aquel día.
    prima: Mapped[float | None] = mapped_column(Float)
    skew_25d: Mapped[float | None] = mapped_column(Float)
    volumen_total: Mapped[int | None] = mapped_column(Integer)
    oi_total: Mapped[int | None] = mapped_column(Integer)
    # {vencimiento: {oi, volumen}} (`options.por_vencimiento`). Los totales de arriba
    # suman cada día unos vencimientos distintos, y comparados entre sí decían «+461 %»
    # porque había entrado el mensual.
    por_vencimiento: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


# ---------------------------------------------------------------------------
# Instantáneas de decisión (RC1, fases 11 y 15)
# ---------------------------------------------------------------------------


class DecisionSnapshot(Base):
    """Lo que el MOTOR decidió, congelado en el momento. Nunca se modifica.

    `Decision` guarda lo que TÚ decidiste, con tu razonamiento. Esto guarda lo
    que el sistema dijo, con todo lo que vio: la señal entera, el precio con su
    fuente y su fecha, las reglas activadas, lo que faltaba, el tamaño y qué
    límites de riesgo se pudieron comprobar. Con eso se puede contestar «¿por
    qué el sistema dijo esto el 12 de septiembre?» sin depender de cómo esté la
    base de datos hoy — que es la condición para medir el sistema fuera del
    backtest.

    Inmutable por dos vías: un evento del ORM impide actualizar desde la app, y
    un trigger de SQLite (migración 0004) impide actualizar o borrar desde
    cualquier otro sitio. El resultado posterior va en `DecisionOutcome`, en
    filas nuevas: si se reescribiera la instantánea con lo que pasó después, el
    registro dejaría de medir lo que el sistema sabía.
    """

    __tablename__ = "decision_snapshots"
    __table_args__ = (
        UniqueConstraint("symbol", "fecha", "origen", name="uq_snapshot_simbolo_dia"),
        Index("ix_snapshot_fecha", "fecha"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    fecha: Mapped[str] = mapped_column(String(10))  # AAAA-MM-DD en UTC
    origen: Mapped[str] = mapped_column(String(32))  # p. ej. "hoy:sp500"
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    accion: Mapped[str] = mapped_column(String(16))
    score: Mapped[float | None] = mapped_column(Float)
    precio: Mapped[float | None] = mapped_column(Float)
    moneda: Mapped[str | None] = mapped_column(String(8))
    stop: Mapped[float | None] = mapped_column(Float)
    objetivo: Mapped[float | None] = mapped_column(Float)
    peso_bruto_pct: Mapped[float | None] = mapped_column(Float)
    peso_final_pct: Mapped[float | None] = mapped_column(Float)
    horizonte_dias: Mapped[int] = mapped_column(Integer)
    reglas_version: Mapped[str] = mapped_column(String(16))
    contexto: Mapped[dict] = mapped_column(JSON)
    # SHA-256 del contexto canónico: si alguien lo toca por fuera, se nota.
    huella: Mapped[str] = mapped_column(String(64))


class DecisionOutcome(Base):
    """Cómo salió una instantánea, medido después. Solo se añaden filas."""

    __tablename__ = "decision_outcomes"
    __table_args__ = (Index("ix_outcome_snapshot", "snapshot_id", "evaluado_en"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("decision_snapshots.id"))
    evaluado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    dias: Mapped[int] = mapped_column(Integer)
    precio: Mapped[float | None] = mapped_column(Float)
    retorno_pct: Mapped[float | None] = mapped_column(Float)
    estado: Mapped[str] = mapped_column(String(16))  # abierta|stop|objetivo|horizonte|sin_datos
    detalle: Mapped[dict | None] = mapped_column(JSON)


@event.listens_for(DecisionSnapshot, "before_update")
def _snapshot_inmutable(mapper, connection, target):
    raise ValueError(
        "Una instantánea de decisión no se modifica: medir el sistema exige saber "
        "qué sabía EN SU MOMENTO. Lo que pasó después va en DecisionOutcome."
    )


@event.listens_for(DecisionSnapshot, "before_delete")
def _snapshot_sin_borrado(mapper, connection, target):
    raise ValueError("Una instantánea de decisión no se borra: es el registro del sistema.")


class HoldoutCorte(Base):
    """La fecha a partir de la cual empieza el holdout. Se fija UNA vez.

    Antes el holdout era «el último 30 % de la ventana que pidas», y con otra
    ventana el corte caía en otro sitio: parte del holdout de una ejecución era
    desarrollo en la siguiente. Una sola fila, escrita la primera vez que se
    parte un periodo, y leída siempre después.
    """

    __tablename__ = "holdout_corte"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    corte: Mapped[str] = mapped_column(String(10))  # AAAA-MM-DD: primer día del holdout
    definido_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    motivo: Mapped[str] = mapped_column(Text)


# ---------------------------------------------------------------------------
# Expectativas frente a resultados (migración 0007)
# ---------------------------------------------------------------------------

TIPOS_DE_EVENTO = ("earnings", "investor_day", "guidance_update", "regulatorio", "lanzamiento", "otro")
TIPOS_DE_FUENTE = ("consenso", "guidance", "modelo_interno", "reglas", "usuario")


class CatalystEvent(Base):
    """Un acontecimiento sobre el que el sistema tenía expectativas.

    Resultados trimestrales primero; la misma forma sirve para un investor day,
    una actualización de guidance, una decisión regulatoria o un lanzamiento.
    """

    __tablename__ = "catalyst_events"
    __table_args__ = (
        UniqueConstraint("symbol", "tipo", "periodo", name="uq_evento_periodo"),
        CheckConstraint(
            "tipo IN ('earnings','investor_day','guidance_update','regulatorio','lanzamiento','otro')",
            name="ck_evento_tipo",
        ),
        Index("ix_evento_symbol_fecha", "symbol", "fecha_prevista"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16))
    tipo: Mapped[str] = mapped_column(String(24))
    periodo: Mapped[str | None] = mapped_column(String(16))      # «2026-Q3»
    periodo_fin: Mapped[str | None] = mapped_column(String(10))  # cierre del trimestre, si se sabe
    fecha_prevista: Mapped[str | None] = mapped_column(String(10))  # cuándo se publica
    descripcion: Mapped[str | None] = mapped_column(Text)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Expectation(Base):
    """Lo que se esperaba de una métrica ANTES del evento, y de quién.

    Consenso, guidance de la dirección, modelo interno, reglas de la tesis y
    lo que anote el usuario son fuentes distintas y viajan separadas: mezclar el
    consenso con una estimación propia sería medir la calibración de nadie.

    Inmutable (ORM + triggers): una expectativa que se puede reescribir después
    del resultado ya no mide lo que se esperaba.
    """

    __tablename__ = "expectations"
    __table_args__ = (
        UniqueConstraint("event_id", "metrica", "fuente_tipo", "fuente", name="uq_expectativa"),
        CheckConstraint(
            "fuente_tipo IN ('consenso','guidance','modelo_interno','reglas','usuario')",
            name="ck_expectativa_fuente",
        ),
        CheckConstraint(
            "valor IS NOT NULL OR bajo IS NOT NULL OR alto IS NOT NULL",
            name="ck_expectativa_con_cifra",
        ),
        Index("ix_expectativa_evento", "event_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("catalyst_events.id"))
    metrica: Mapped[str] = mapped_column(String(48))
    fuente_tipo: Mapped[str] = mapped_column(String(16))
    fuente: Mapped[str] = mapped_column(String(96))
    valor: Mapped[float | None] = mapped_column(Float)
    bajo: Mapped[float | None] = mapped_column(Float)
    alto: Mapped[float | None] = mapped_column(Float)
    operador: Mapped[str | None] = mapped_column(String(4))  # gte|lte|gt|lt para umbrales de la tesis
    unidad: Mapped[str | None] = mapped_column(String(24))
    # Cuándo era cierta la información de la fuente, y cuándo la registró el
    # sistema. Solo la SEGUNDA prueba que la expectativa es anterior al evento.
    informacion_hasta: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    registrado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    detalle: Mapped[dict | None] = mapped_column(JSON)


class EventActual(Base):
    """Lo que de verdad salió, con su documento. Solo se añaden filas."""

    __tablename__ = "event_actuals"
    __table_args__ = (
        UniqueConstraint("event_id", "metrica", "fuente", name="uq_resultado_real"),
        Index("ix_real_evento", "event_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("catalyst_events.id"))
    metrica: Mapped[str] = mapped_column(String(48))
    valor: Mapped[float | None] = mapped_column(Float)
    unidad: Mapped[str | None] = mapped_column(String(24))
    fuente: Mapped[str] = mapped_column(String(96))
    publicado: Mapped[str] = mapped_column(String(25))  # fecha (o instante) de publicación
    registrado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    detalle: Mapped[dict | None] = mapped_column(JSON)


@event.listens_for(Expectation, "before_update")
def _expectativa_inmutable(mapper, connection, target):
    raise ValueError("Una expectativa no se modifica: medir la calibración exige saber qué se esperaba ANTES.")


@event.listens_for(Expectation, "before_delete")
def _expectativa_sin_borrado(mapper, connection, target):
    raise ValueError("Una expectativa no se borra: borrar las que fallaron es la forma clásica de calibrarse bien.")


@event.listens_for(EventActual, "before_update")
def _real_inmutable(mapper, connection, target):
    raise ValueError("Un resultado real no se modifica: una reexpresión es una fila nueva con su fecha.")


# ---------------------------------------------------------------------------
# Efectivo (migración 0008)
# ---------------------------------------------------------------------------


class CashBalance(Base):
    """El efectivo disponible, anotado por el usuario con su fecha.

    La app no conoce tu cuenta: sin este dato, «¿hace falta vender algo para
    comprar esto?» no tiene respuesta. Se guarda la historia (cada anotación es
    una fila) y manda el saldo más reciente de cada moneda ya anotado
    (`oportunidad._ultimas_anotaciones`); no anotada = DESCONOCIDO, no 0.
    """

    __tablename__ = "cash_balances"
    __table_args__ = (
        CheckConstraint("importe >= 0", name="ck_efectivo_no_negativo"),
        Index("ix_efectivo_moneda_fecha", "moneda", "as_of"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    moneda: Mapped[str] = mapped_column(String(8))
    importe: Mapped[float] = mapped_column(Float)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    registrado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    nota: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------------------
# Avisos de la vigilancia con la app cerrada (migración 0010)
# ---------------------------------------------------------------------------


class AvisoEnviado(Base):
    """Lo que la vigilancia ya avisó, para no repetirlo y saber cuándo rearmarlo.

    El comando corre cada quince minutos en un proceso nuevo: lo que no se guarde
    aquí se olvida entre pasadas, y un stop perforado avisaría cada quince minutos
    hasta que silenciaras el correo — la única forma segura de no enterarse del
    siguiente. Una fila por cosa vigilada (`tipo`, `clave`):

    - `stop`, el símbolo: el estado del último repaso, el stop con que se avisó
      «perforado» (`stop`; vacío = armado), las revisiones seguidas `sin_comprobar`
      (`seguidas`) y cuándo se avisó del atasco (`atasco_avisado_en`).
    - `resumen`, el día en ET («2026-11-30»): cuándo se intentó (`avisado_en`), los
      intentos y el resultado en `detalle`.
    - `dia`, el día en ET: las pasadas de ese día, las que fallaron, los avisos que no
      se pudieron enviar y cuándo se pudo mirar cada alerta y cada stop (`detalle`),
      para que el resumen lo diga.

    No es un registro inmutable como las instantáneas: es estado de trabajo, y se
    actualiza en su sitio.
    """

    __tablename__ = "avisos_enviados"
    __table_args__ = (UniqueConstraint("tipo", "clave", name="uq_aviso_tipo_clave"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(16))
    clave: Mapped[str] = mapped_column(String(32))
    estado: Mapped[str | None] = mapped_column(String(24))
    stop: Mapped[float | None] = mapped_column(Float)
    avisado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seguidas: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    atasco_avisado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detalle: Mapped[dict | None] = mapped_column(JSON)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
