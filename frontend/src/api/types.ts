// Tipos espejo de backend/app/schemas/market.py.
// Regla de la app: toda cifra llega con fuente, fecha y estado de caché.

export interface Sourced {
  source: string
  as_of: string
  cached: boolean
  fetched_at: string | null
  /** Los cuatro estados de `app/datos.py`. `viejo` = todas las fuentes fallaron
   *  y se sirve la última copia; `desconocido` y `error` los pinta `EstadoDato`. */
  estado?: 'valido' | 'viejo' | 'desconocido' | 'error'
  /** Por qué es viejo, si lo es. */
  aviso?: string | null
  antiguedad_segundos?: number | null
}

export interface Quote extends Sourced {
  symbol: string
  price: number
  change: number | null
  change_pct: number | null
  prev_close: number | null
  day_high: number | null
  day_low: number | null
  day_open: number | null
  currency: string | null
  freshness: 'live' | 'delayed' | 'prev_close'
}

export interface Bar {
  ts: string
  open: number
  high: number
  low: number
  close: number
  volume: number | null
}

export interface MacdSeries {
  macd: (number | null)[]
  signal: (number | null)[]
  histogram: (number | null)[]
}

export interface IndicatorBundle {
  sma20: (number | null)[]
  sma50: (number | null)[]
  sma200: (number | null)[]
  rsi14: (number | null)[]
  macd: MacdSeries
}

export type HistoryRange = '1M' | '3M' | '6M' | 'YTD' | '1Y' | '5Y' | '10Y'

export interface History extends Sourced {
  symbol: string
  interval: string
  range: HistoryRange
  currency: string | null
  bars: Bar[]
  indicators: IndicatorBundle
}

export interface Profile extends Sourced {
  symbol: string
  name: string | null
  exchange: string | null
  sector: string | null
  industry: string | null
  market_cap: number | null
  currency: string | null
  country: string | null
  ipo: string | null
  website: string | null
}

export interface Fundamentals extends Sourced {
  symbol: string
  period: string
  metrics: Record<string, number | null>
}

export interface ProviderUsage {
  provider: string
  configured: boolean
  limit: number
  window_seconds: number
  used: number
  remaining: number
}

export interface LlmStatus {
  configured: boolean
  model: string | null
}

// ---- Fase 2 ----

export interface FinancialPeriod {
  fiscal_year: string
  end_date?: string
  revenue?: number | null
  gross_profit?: number | null
  operating_income?: number | null
  net_income?: number | null
  eps_diluted?: number | null
  cfo?: number | null
  capex?: number | null
  total_assets?: number | null
  total_liabilities?: number | null
  equity?: number | null
  shares_outstanding?: number | null
  [key: string]: string | number | null | undefined
}

export interface RatioPeriod {
  fiscal_year: string
  /** Por qué ROE, ROIC o deuda/capital van sin cifra teniendo los datos: patrimonio
   *  o capital invertido no positivo. Ausente si no pasa. */
  sin_lectura?: Record<string, string>
  [key: string]: string | number | null | undefined | Record<string, string>
}

export interface Financials extends Sourced {
  symbol: string
  entity?: string | null
  periods: FinancialPeriod[]
  ratios: RatioPeriod[]
  growth: {
    years: number
    revenue_cagr: number | null
    eps_cagr: number | null
    fcf_cagr: number | null
  }
  /** La acción se desdobló después de presentar las cuentas: el BPA de la tabla va en
   *  la escala del precio de hoy, no como en el filing (o no se pudo comprobar). */
  nota_escala?: string
}

export interface AltmanZ {
  score: number | null
  zone: string | null
  /** `false` en una financiera (bancos, aseguradoras…): la fórmula no se aplica,
   *  sin puntuación ni zona, con su `motivo` (M16; decisión de Victor, 30 nov).
   *  Ausente en respuestas de antes. */
  aplica?: boolean
  motivo?: string
  /** Las fronteras de las zonas (riesgo, segura): con ellas se escribe la cifra de su lado. */
  umbrales?: number[]
  components: Record<string, number | null>
  note: string
}

export interface PiotroskiSignal {
  name: string
  passed: boolean | null
  detail: string
}

export interface Health extends Sourced {
  symbol: string
  altman_z: AltmanZ
  piotroski_f: {
    score: number | null
    max_possible: number
    signals: PiotroskiSignal[]
    fiscal_years?: string[]
  }
  interest_coverage: number | null
  net_debt: number | null
  deuda_parcial?: string[] | null
  fcf: number | null
  fiscal_year?: string
  market_cap_used: number | null
}

export interface PeersResponse extends Sourced {
  symbol: string
  peers: { symbol: string; metrics: Record<string, number | null>; source: string }[]
  percentiles: Record<string, number | null>
  comparison_keys: string[]
  note: string
}

/** La ventana medida de beta, volatilidad y drawdown: era «1Y (barras
 *  diarias)», fijo y en inglés, tuviera la serie lo que tuviera (revisión 12,
 *  visual). `parcial`: menos sesiones que las `pedidas` (un año, 252). */
export interface VentanaRiesgo {
  sesiones: number
  pedidas: number
  desde: string | null
  hasta: string | null
  parcial: boolean
}

export interface RiskResponse extends Sourced {
  symbol: string
  ventana: VentanaRiesgo
  beta_vs_spy: number | null
  annualized_volatility: number | null
  max_drawdown: { max_drawdown: number; peak: string; trough: string } | null
}

export interface FilingEntry {
  type: string
  filed_at: string
  accession_no: string
  url: string
}

export interface FilingsResponse extends Sourced {
  symbol: string
  filings: FilingEntry[]
  insider_filings: FilingEntry[]
}

export interface IndexEntry {
  symbol: string
  label: string
  quote: Quote | null
}

export interface SectorEntry {
  symbol: string
  label: string
  change_pct: number | null
  quote: Quote | null
}

export interface YieldCurve {
  curve: { tenor: string; series_id: string; value: number | null; ts: string | null }[]
  spread_10y_2y: number | null
  spread_series: { ts: string; value: number | null }[]
  note: string
  /** Por qué no hay ninguna cifra (FRED caído, sin clave): un 200 con `error`. */
  error?: string | null
  /** Qué plazos no se leyeron, o que es la última copia guardada. */
  aviso?: string | null
}

/** `/api/market/macro`; `error` y `aviso`, como en la curva. */
export interface Macro {
  indicators: MacroIndicator[]
  error?: string | null
  aviso?: string | null
}

export interface MacroIndicator {
  series_id: string
  label: string
  value: number | null
  ts: string | null
}

export interface NewsItem {
  headline: string
  summary: string | null
  url: string
  published_at: string | null
  source: string | null
  related: string | null
}

export interface NewsFeed extends Sourced {
  symbol: string | null
  items: NewsItem[]
}

export interface Interpretation {
  generated_by: 'llm'
  content_md: string
  model: string
  created_at: string | null
  cached: boolean
  disclaimer: string
}

// ---- Fase 4 ----

export interface EtfHolding {
  symbol: string
  name: string | null
  weight: number | null
}

export interface EtfData extends Sourced {
  symbol: string
  name: string | null
  category: string | null
  expense_ratio: number | null
  aum: number | null
  dividend_yield: number | null
  currency: string | null
  top_holdings: EtfHolding[]
  sector_weights: Record<string, number>
  /** Por qué no hay composición («Yahoo no publica la composición de este fondo»). */
  composicion_error?: string | null
  coverage_note?: string
}

export interface EtfOverlap {
  a: string
  b: string
  /** `null` = no hay composición de alguno de los dos. NO es 0 %: es desconocido. */
  overlap_weight: number | null
  desconocido?: boolean
  motivo?: string | null
  shared_count: number | null
  common_holdings: {
    symbol: string
    weight_a: number | null
    weight_b: number | null
    min_weight: number | null
  }[]
  /** Compartidas sin peso publicado: cuentan como compartidas y no suman. */
  pesos_desconocidos?: string[]
  note: string
}

export interface EtfComparison {
  etfs: EtfData[]
  overlaps: EtfOverlap[]
  errors: Record<string, string>
  note: string
}

export interface FilterSpec {
  op: 'gte' | 'lte'
  value: number
}

export interface ScreenerPreset {
  id?: number
  name: string
  logic_md: string | null
  filters: Record<string, FilterSpec>
  created_at?: string
}

export interface ScreenCheck {
  metric: string
  op: 'gte' | 'lte'
  value: number
  actual: number | null
  /** Solo true si se comprobó y cumple: un dato ausente nunca aprueba. */
  passed: boolean
  /** «sin_dato» no es un suspenso: falta el dato (revisión 12, visual). */
  estado: 'pasa' | 'no_pasa' | 'sin_dato'
  /** Un múltiplo negativo frente a un máximo: hay cifra, pero no se puede comparar. */
  motivo?: string
}

export interface ScreenRow {
  symbol: string
  passes: boolean
  /** «no_pasa» si suspende algún filtro con dato; «sin_comprobar» si no
   *  suspende ninguno pero le falta el dato de alguno. */
  estado: 'pasa' | 'no_pasa' | 'sin_comprobar'
  checks: ScreenCheck[]
  metrics: Record<string, number | null>
  source: string
  cached: boolean
}

export interface ScreenResult {
  results: ScreenRow[]
  unavailable: { symbol: string; reason: string }[]
  passed: number
  no_pasan: number
  sin_comprobar: number
  evaluated: number
  note: string
}

// ---- Fase 5 ----

export interface WatchlistItem {
  id: number
  symbol: string
  name: string | null
  sector: string | null
  notes: string | null
  added_at: string
  quote: Quote | null
  /** Un año de precio en 32 puntos, de lo ya cacheado. null si no hay. */
  spark: number[] | null
}

export interface PortfolioPosition {
  id: number
  symbol: string
  name: string | null
  sector: string
  opened_at: string
  quantity: number
  cost_basis: number
  invested: number
  price: number | null
  market_value: number | null
  unrealized_pnl: number | null
  unrealized_pct: number | null
  spark: number[] | null
  currency: string | null
  /** Importe ya convertido a la divisa base. null = no se pudo convertir. */
  market_value_base: number | null
  invested_base: number | null
  /** Motivo por el que quedó fuera de los totales, si quedó fuera. */
  sin_convertir?: string
  /** Stop en la moneda del instrumento. */
  stop?: number | null
  /** true = fijado al abrir; false = recalculado (posición anterior al RC1, o
   *  de stop provisional). */
  stop_fijado_al_abrir?: boolean
  /** Recalculado sin histórico: el punto medio de su clase, no un stop medido. */
  stop_por_clase?: boolean
  /** Abierta sin histórico con que medir su volatilidad: su stop (el punto medio
   *  de su clase) es provisional, no fijado, y se recalcula cuando hay histórico
   *  (decisión del 30 nov). Ausente en una respuesta anterior. */
  stop_provisional?: boolean
  /** Con la regla del motor (precio en o por debajo del stop). null = sin
   *  precio o sin stop: no se sabe. */
  stop_perforado?: boolean | null
  /** El precio que perfora el stop de este lote cuando no es el de la fila: el
   *  último cierre de la lista con la cotización por encima (fail-safe, los
   *  mismos precios que el repaso de su símbolo). */
  stop_perforado_por?: PrecioDelStop | null
  /** El estado del stop de ESTE lote con la misma regla que el repaso de su
   *  símbolo (`contexto_cartera.estado_del_stop`): la fila y la línea de Mi
   *  cartera salen del mismo cálculo. Ausente en una respuesta anterior. */
  stop_estado?: StopDePosicion['estado']
  /** Por qué no se pudo comprobar, si `stop_estado` es `sin_comprobar`. */
  stop_motivo?: string | null
  /** El precio que decide `stop_estado` (puede ser el último cierre de la lista). */
  stop_precio?: PrecioDelStop | null
  /** Ganancia/pérdida en la base causada solo por el tipo de cambio. */
  efecto_divisa_base?: number | null
  /** «se desdobló 10×1 el 10 jun 2024», si pasó después de comprarla: las acciones,
   *  el coste y el stop de la fila van ya en la escala de hoy. */
  desdoblamiento?: string | null
  /** No se pudo comprobar si hubo otro: la fila podría no ir en la escala del precio. */
  desdoblamientos_sin_comprobar?: boolean
  /** `viejo` = precio rescatado de caché porque todas las fuentes fallaron. */
  precio_estado?: 'valido' | 'viejo' | 'desconocido'
  precio_antiguedad_segundos?: number | null
  /** El aviso de que ya no cotiza, con la fecha de su último precio. Ausente si es
   *  viejo porque fallaron las fuentes. */
  precio_ya_no_cotiza?: string
}

/** Lo que se manda al anotar una compra. */
export interface PosicionNueva {
  symbol: string
  quantity: number
  cost_basis: number
  /** «AAAA-MM-DD»; ausente, ahora. */
  opened_at?: string
  /** Repetir la que el servidor rechazó por igual a otra recién anotada. */
  confirmar_duplicado?: boolean
}

export interface PosicionCreada {
  id: number
  symbol: string
  thesis_id?: number | null
  stop_por_clase?: boolean
  stop_provisional?: boolean
  /** Lo tecleado estaba en la escala de antes de un desdoblamiento y se guardó en
   *  la de hoy: qué se anotó y por qué. */
  aviso_desdoblamiento?: string | null
}

export interface VentaAnotada {
  id: number
  realized_pnl: number
  /** Acciones del lote que siguen abiertas: 0 si se cerró entero. */
  restante?: number
  /** Como al anotar una compra, si se vendió antes de un desdoblamiento. También
   *  cuando no se pudo comprobar si lo hubo. */
  aviso_desdoblamiento?: string | null
}

export interface DivisasDeCartera {
  base: string
  mezcla_de_divisas: boolean
  monedas: Record<string, number>
  sin_convertir: { id?: number | null; symbol?: string; moneda?: string | null; motivo: string }[]
  /** `fuente`: ya escrita para la pantalla («FRED DEXCAUS», «Yahoo Finance»). */
  tipos_usados: Record<string, { por_usd: number; fecha: string | null; serie: string; fuente: string }>
  /** Ganancia (+) o pérdida (−) en la base causada solo por el tipo de cambio desde la compra. */
  efecto_divisa_base?: number | null
  /** Posiciones cuyo coste se convirtió al tipo de hoy por no haber serie hasta su compra. */
  coste_al_tipo_de_hoy?: string[]
  nota: string
}

export interface ClosedPosition {
  id: number
  symbol: string
  quantity: number
  cost_basis: number
  /** En la moneda de la posición (`currency`), no en la base. */
  realized_pnl: number | null
  opened_at: string
  closed_at: string
  /** La API la manda desde el RC1; el tipo no la tenía y el P&L realizado salía sin
   *  código con dos divisas (ítem 2.1). `null` = desconocida, no se supone dólar. */
  currency: string | null
  /** El realizado convertido a la base, si se pudo convertir. */
  realized_pnl_base?: number | null
  /** Por qué no se puede convertir aunque se sepa la moneda (en céntimos, GBX):
   *  antes salía «moneda desconocida» (revisión de A3). */
  sin_convertir?: string | null
}

export interface Allocation {
  label: string
  market_value: number
  weight: number
}

/** Qué le habría pasado a ESTA composición en el peor tramo del histórico.
 *  No son escenarios inventados: son tus pesos de hoy aplicados al pasado. */
export interface Estres {
  suficiente: boolean
  nota?: string
  max_drawdown_pct?: number
  drawdown_desde?: string
  drawdown_hasta?: string
  peor_ventana_pct?: number | null
  peor_ventana_meses?: number
  peor_ventana_desde?: string | null
  peor_ventana_hasta?: string | null
  /** Por qué la peor ventana viene vacía: el histórico no llega. */
  peor_ventana_nota?: string | null
  cobertura?: string
  años_cubiertos?: number
  aviso_cobertura?: string
  /** Fracción del dinero que entra en el estrés (0–1); el resto no tiene histórico. */
  cobertura_peso?: number | null
  /** Las posiciones que se quedan fuera, por nombre. */
  sin_historico?: string[]
  aviso_sin_historico?: string | null
}

/** El estado de cada posición POR SÍMBOLO, el mismo que Explorar: el repaso del
 *  stop (`contexto_cartera.stops_de_la_cartera`) con la lista guardada del
 *  mercado de Inicio, y las filas de esa lista de lo que sigue abierto. Se lee
 *  con `avisosDeCartera(repaso.senales, repaso)` (`cartera/atencion.ts`). */
export interface RepasoDeCartera extends StopsDeCartera {
  senales: DailySignal[]
  /** De qué lista salen el cierre de reserva y las decisiones; `null` = no había
   *  ninguna guardada: solo la cotización, sin la decisión de la lista. */
  lista: {
    mercado: string
    as_of: string | null
    estado: 'valido' | 'viejo'
    antiguedad_segundos: number | null
    /** `false` = parcial (una pasada a medias): las posiciones del mercado aún sin
     *  puntuar van `pendiente`. Ausente o `null`: no se sabe. */
    completa?: boolean | null
    puntuadas?: number | null
    pedidas?: number | null
  } | null
}

export interface Portfolio {
  divisas?: DivisasDeCartera
  /** Ausente (respuesta antigua) es como un `error`: no se sabe nada de ningún stop. */
  repaso?: RepasoDeCartera
  risk_budget: RiskBudget
  estres: Estres
  positions: PortfolioPosition[]
  closed_positions: ClosedPosition[]
  summary: {
    total_invested: number
    total_market_value: number | null
    unrealized_pnl: number | null
    unrealized_pct: number | null
    /** En la base; `null` si ninguna cerrada se pudo convertir. */
    realized_pnl: number | null
    /** Cerradas que no entran en el realizado por moneda o tipo desconocidos. */
    realizado_sin_convertir?: string[]
    /** Posiciones valoradas con un precio viejo: entran en el total, avisando. */
    precios_viejos?: string[]
    /** Las que ya no cotizan, con su último precio: entran en el total, avisando. */
    ya_no_cotizan?: string[]
    priced_positions: number
    total_positions: number
    /** Ninguna rentabilidad viaja sola: esta es la caída que la acompaña. */
    max_drawdown_esperado_pct: number | null
    peor_ventana_pct?: number | null
    aviso_cobertura: string
  }
  allocation_by_position: Allocation[]
  allocation_by_sector: Allocation[]
  concentration_warnings: string[]
  note: string
}

export interface PriceAlert {
  id: number
  symbol: string
  kind: string
  condition: { op?: string; price?: number }
  active: boolean
  current_price: number | null
  /** Tri-estado: `null` es «no se ha podido comprobar», que no es `false`. */
  triggered: boolean | null
  estado: 'ok' | 'sin_precio' | 'error' | 'condicion_invalida' | 'desactivada'
  motivo: string
  /** Cuándo saltó. Una alerta salta UNA vez: con esto puesto ya no vigila, se cumpla
   *  hoy la condición o no, hasta que se vuelve a pedir. */
  triggered_at: string | null
  /** Cuándo se comprobó por última vez (cron o pestaña). */
  last_evaluated_at?: string | null
  last_error?: string | null
  /** Revisiones seguidas sin poder comprobarla. */
  consecutive_errors?: number
}

/** Si alguien revisa las alertas cuando la app está cerrada, y desde cuándo. */
export interface Vigilancia {
  activa: boolean
  nunca: boolean
  nota: string
  cuando?: string
  hace?: string
  /** Si la última pasada revisó (en sesión) o solo pasó fuera del horario de mercado. */
  completa?: boolean
  ultima_completa?: string | null
  revisadas?: number | null
  nuevas?: number | null
  /** De las revisadas, las que ya saltaron y no vuelven a avisar. */
  ya_saltadas?: number | null
  no_evaluables?: number | null
  /** Por qué la última revisión no pudo con NINGUNA alerta; los recuentos van
   *  entonces en `null`. */
  error_alertas?: string | null
  /** El repaso de stops de la última revisión (el mismo de `/api/portfolio`). */
  stops?: VigilanciaStops | null
  /** `null` con una marca de antes de los avisos por correo. */
  correo?: VigilanciaCorreo | null
}

/** `null` en los recuentos si el repaso reventó: no se sabe, y `error` lo dice. */
export interface VigilanciaStops {
  posiciones: number | null
  perforadas: number | null
  sin_comprobar: number | null
  error: string | null
}

/** Si la última pasada tenía el correo configurado (sin secretos: solo qué
 *  variables de .env faltan) y qué pasó con el último que intentó mandar. */
export interface VigilanciaCorreo {
  configurado: boolean
  falta: string[]
  /** `true` salió, `false` sin configurar o falló, `null` aún no ha hecho falta mandar ninguno. */
  ok: boolean | null
  nota: string
  ultimo: { cuando: string; que: string; enviado: boolean; motivo: string | null } | null
}

export interface ScenarioRecord {
  id: number
  kind: 'bear' | 'base' | 'bull'
  assumptions: Record<string, number | string>
  value_low: number | null
  value_mid: number | null
  value_high: number | null
  price_at_creation: number | null
  created_at: string
  days_elapsed: number
  direction: string | null
  outcome: 'acertado' | 'fallido' | null
  price_change_pct: number | null
  implied_upside_pct: number | null
  estimate_error_pct?: number | null
  reason: string | null
  /** Los precios de entonces van en la escala de hoy tras un desdoblamiento, o no se
   *  pudo comprobar si lo hubo. */
  aviso_escala?: string
}

export interface ThesisRecord {
  id: number
  symbol: string
  title: string
  body_md: string
  assumptions: Record<string, unknown> | null
  invalidation_criteria: string | null
  created_at: string
  days_elapsed: number
  current_price: number | null
  scenarios: ScenarioRecord[]
}

export interface TrackRecordEntry extends ScenarioRecord {
  scenario_id: number
  thesis_id: number | null
  symbol: string
  current_price: number | null
}

export interface TrackRecord {
  scenarios: TrackRecordEntry[]
  summary: {
    total: number
    evaluable: number
    hits: number
    misses: number
    hit_rate: number | null
    median_estimate_error_pct: number | null
    note: string
  }
}

// ---- Motor de señales cuantitativas ----

export interface NewsEvent {
  headline: string | null
  category: string
  confidence: string
  rationale: string | null
  weight: number
  model: string
}

export interface QuantSignal {
  symbol: string
  rank?: number
  score: number | null
  label: string
  coverage: number
  contributions: Record<string, number>
  families: Record<string, number | null>
  horizon: string
  probability: number | null
  probability_ci: [number, number] | null
  probability_note: string | null
  sample_size: number
  computed_by: string
  context: { name?: string | null; sector?: string | null; source?: string }
  events: NewsEvent[]
}

export interface SignalResponse {
  signals: QuantSignal[]
  /** Las fronteras de la etiqueta (muy favorable, favorable, neutral, desfavorable). */
  label_thresholds?: number[]
  unavailable: { symbol: string; reason: string }[]
  calibrated: boolean
  weights: Record<string, number>
  universe_size: number
  note: string
  disclaimer: string
}

export interface UniverseInfo {
  key: string
  name: string
  description: string
  size: number
  symbols: string[]
}

export interface ScanResponse {
  universe_key: string
  /** Las fronteras de la etiqueta (muy favorable, favorable, neutral, desfavorable). */
  label_thresholds?: number[]
  universe_name: string
  universe_description: string
  top: QuantSignal[]
  all_ranked: { symbol: string; score: number | null; label: string; rank?: number }[]
  scored: number
  requested: number
  unavailable: { symbol: string; reason: string }[]
  calibrated: boolean
  momentum_source: string | null
  momentum_coverage: number
  weights: Record<string, number>
  note: string
  disclaimer: string
}

/** Precio y serie derivados de la descarga masiva que ya hacía el momentum. */
export interface DailyPrice {
  last: number
  /** Variación frente al cierre anterior, en %. */
  change_pct: number | null
  low_52w: number
  high_52w: number
  /** Posición dentro del rango anual: 0 = mínimo, 1 = máximo. */
  range_position: number | null
  spark: number[]
  points: number
  source: string | null
  /** Cuándo se descargó. */
  as_of: string | null
  /** De qué día es el último cierre (AAAA-MM-DD). Ausente en una lista guardada antes. */
  fecha_cierre?: string | null
  /** Si ese día había acabado al descargarlo. Si no, no es un cierre, sino el precio
   *  de ese momento (`as_of`); ausente o null, no se sabe. */
  sesion_cerrada?: boolean | null
}

export type DecisionAction =
  | 'comprar'
  | 'vigilar'
  | 'mantener'
  | 'reducir'
  | 'vender'
  | 'evitar'
  | 'ninguna'
  | 'sin_datos'

export interface DecisionLevels {
  /** Nulos sobre una posición abierta: ya la tienes, no hay nada que entrar. */
  entrada_desde: number | null
  entrada_hasta: number | null
  stop: number
  /** OJO, dos convenios (el golden congela los dos): en una idea nueva es la
   *  DISTANCIA hasta el stop, siempre positiva (12,8 = un 12,8 % por debajo);
   *  sobre una posición (`owned`) va con signo desde el precio de hoy, y positiva
   *  = ya perforado. Para enseñarla, `distanciaAlStop()` (TodayPage). */
  stop_pct: number
  objetivo: number
  objetivo_pct: number
  ratio: number
  /** Peso BRUTO: lo que este stop permite mirando esta empresa sola. NO es
   *  el peso final — ese depende de toda la cartera y lo decide el sizer. */
  peso_bruto_pct: number | null
  /** Sobre una posición: si el stop es el fijado al abrirla (true) o uno
   *  recalculado con la volatilidad de hoy (false, posiciones antiguas). */
  stop_fijado_al_abrir?: boolean
  /** Sobre una posición: su stop es provisional (abierta sin histórico); solo si lo es. */
  stop_provisional?: boolean
}

/** Qué hacer, a qué precio y con qué salida. Reglas mecánicas, no opinión. */
export interface Decision {
  action: DecisionAction
  label: string
  reasons: string[]
  levels: DecisionLevels | null
  /** Percentiles reales del histórico simulado, no supuestos. */
  escenarios: {
    bajista: number
    base: number
    alcista: number
    n: number
    nota: string
  } | null
  triggers: string[]
  /** `refutada` = las reglas se probaron contra histórico y perdieron dinero. */
  confidence: 'calibrada' | 'refutada' | 'sin_calibrar' | 'ninguna'
  /** Si ya tienes la empresa en cartera: cambia la pregunta a sostener o soltar. */
  owned: boolean
  pnl_pct?: number | null
  /** La traza del motor: qué reglas se evaluaron y cuál decidió. */
  reglas?: ReglaTraza[]
  /** Qué tendría que pasar para que la acción fuera otra, con los mismos umbrales. */
  cambiaria?: AlternativaDecision[]
  /** En la cola de la lista diaria la traza no viaja: está en la ficha. */
  traza_en_ficha?: boolean
  /** No se pudo consultar el calendario de resultados: la regla de los próximos 7
   *  días está sin comprobar. Ausente si se consultó. */
  sin_calendario?: boolean
  /** Cumple las reglas de compra y va en «Vigilar» solo porque el calendario de
   *  resultados ha fallado. Viaja también sin traza. Sin clave no se aplaza: se avisa. */
  aplazada_por_calendario?: boolean
  /** Cuándo fue el último precio de algo que ya no cotiza (comprada, excluida).
   *  Ausente si cotiza, o si el precio es viejo porque fallaron las fuentes. */
  ya_no_cotiza_desde?: string
}

export interface ReglaTraza {
  id: string
  regla: string
  resultado: 'cumple' | 'no_cumple' | 'desconocido'
  efecto: string | null
  /** decide · bloquea · a_favor · modifica · informa · evaluada */
  papel: string
  datos: { valor?: number | null; umbral?: number | null; [k: string]: unknown }
}

export interface CondicionDecision {
  regla: string
  condicion: string
  actual: number | string | null
  umbral: number | null
  distancia: number | null
  unidad: string | null
  nota?: string
}

export interface AlternativaDecision {
  hacia: string
  requiere: 'todas' | 'alguna'
  condiciones: CondicionDecision[]
}

/** Señal de la lista diaria: como QuantSignal, más su sector y su precio. */
export interface DailySignal extends Omit<QuantSignal, 'score' | 'context'> {
  score: number // en /today las no puntuables se descartan: nunca es null
  sector_rank: number | null
  price: DailyPrice | null
  decision: Decision
  context: {
    name?: string | null
    sector?: string | null
    sector_key?: string
    sector_name?: string
    source?: string
  }
}

export interface DailySectorMeta {
  key: string
  name: string
  requested: number
  scored: number
  pending: number
  /** Las del sector que las fuentes no pudieron dar en esta pasada. Ausente en una respuesta antigua. */
  fallidas?: number
  usable: boolean
}

export interface MarketInfo {
  key: string
  name: string
  description: string
  companies: number
  sectors: number
}

export interface UniversesMeta {
  retrieved_at: string
  markets: Record<string, { source: string; companies: number }>
}

export interface Conviction {
  valor: number
  acuerdo: number
  factores_a_favor: string[]
  factores_en_contra: string[]
  eficiencia_riesgo: number
  puesto?: number
  resumen?: string
}

/** Las pocas que comprar y las pocas que evitar. Un umbral dice quién califica;
 *  esto dice cuáles pocas. */
export interface Sizing {
  /** Lo que se AÑADE a cada posición, no su peso final. */
  pesos: Record<string, number>
  // Sin candidatas, el dimensionador devuelve solo pesos, recortes, controles y
  // la nota: no hay reparto que contar. Estos campos faltan entonces, y antes se
  // declaraban obligatorios: la pantalla pintaba «undefined %» (V3).
  invertido_pct?: number
  /** Lo que las posiciones abiertas ya ocupan: los topes lo cuentan. */
  ya_invertido_pct?: number
  invertido_total_pct?: number
  liquidez_pct?: number
  vol_estimada_pct?: number | null
  /** Volatilidad de la cartera actual sola, sin las ideas nuevas. */
  vol_cartera_actual_pct?: number | null
  objetivo_vol_pct?: number
  escala_aplicada?: number
  clusters: string[][]
  cartera_actual?: Record<string, number>
  recortes: string[]
  /** Los mismos recortes, en el mismo orden, con las ideas a que afecta cada uno
   *  (decisión de Victor, 30 nov): la tarjeta lo deducía buscando el símbolo en
   *  el texto. Ausente en una respuesta de antes: no se atribuye ninguno. */
  recortes_ideas?: RecorteDelTamano[]
  /** Posiciones abiertas que este barrido no pudo valorar. */
  aviso_cartera?: string
  /** Cada límite de riesgo, con si se pudo aplicar de verdad o no. */
  controles?: ControlDeRiesgo[]
  /** Todos los que aplican: el que no aplica no cuenta en contra. */
  todos_los_limites_aplicados?: boolean
  nota: string
  /** Sobre qué se midieron los pesos de lo que ya tienes: `capital` (posiciones
   *  más el efectivo anotado) o, sin efectivo o sin sumarlo, sobre lo invertido
   *  (`invertido`, `invertido_parcial`, `invertido_sin_cambio`): entonces un 0 %
   *  es una conclusión del supuesto, no del dato. Ausente: no se sabe. */
  base_cartera?: string
}

/** Un recorte del dimensionador y a qué ideas afecta (`sizing.recortes_ideas`). */
export interface RecorteDelTamano {
  texto: string
  /** El límite que recortó, como en `ControlDeRiesgo.limite`. */
  limite: 'evidencia' | 'posición' | 'sector' | 'correlación' | 'volatilidad'
  /** Las ideas dimensionadas que recorta. */
  ideas: string[]
  /** Vale para cualquier idea nueva, también las que no se dimensionaron (la
   *  volatilidad de la cartera entera: «Ideas nuevas al 0 %…»). */
  todas: boolean
}

export interface ControlDeRiesgo {
  limite: 'posición' | 'sector' | 'correlación' | 'volatilidad'
  /** `true`, aplicado; `false`, sin comprobar (se avisa); `null`, no aplica
   *  (`no_aplica`): el de correlación con una sola posición, sin parejas que
   *  medir (decisión de Victor, 30 nov). */
  aplicado: boolean | null
  /** Solo cuando no aplica; ausente en los demás. Una respuesta de antes lo
   *  decía con `aplicado: false` y `parejas_posibles: 0` (`limiteNoAplica`). */
  no_aplica?: boolean
  motivo: string | null
  /** Solo el de correlación. 0: una sola posición, no hay nada que comprobar. */
  parejas_medidas?: number
  parejas_posibles?: number
}

export interface Shortlist {
  /** El tamaño se decide sobre el conjunto, no idea por idea. */
  sizing: Sizing
  ideas: (DailySignal & { conviction: Conviction; peso_final_pct: number | null })[]
  evitar: (DailySignal & { conviction: Conviction })[]
  candidatas: number
  descartadas_por_sector: number
  nota: string
  /** La cartera que ya tienes supera sola el objetivo de volatilidad: no cabe
   *  NINGUNA idea nueva, esté o no en la lista corta («Ideas nuevas al 0 %» del
   *  dimensionador). Solo con la cartera medida sobre el capital
   *  (`sizing.base_cartera: capital`); sin efectivo anotado, o sin sumarlo, es
   *  `null`: «no cabe» sería una conclusión del supuesto de estar invertido al
   *  100 %. Ausente en una respuesta anterior: no se sabe. */
  sin_hueco_de_riesgo?: boolean | null
}

export interface TodayResponse {
  shortlist: Shortlist
  asset_class?: 'accion' | 'cripto' | 'etf'
  /** Sin fundamentales, la puntuación sale solo de momentum. */
  solo_momentum?: boolean
  as_of: string
  market_key: string
  market_name: string
  market_description: string
  /** TODAS las puntuadas, de mejor a peor — incluida la franja neutral. */
  signals: DailySignal[]
  counts: { favorables: number; neutrales: number; desfavorables: number }
  /** Fronteras de los cubos; vienen del backend para no duplicarlas aquí. Con
   *  la banda de tendencia del motor, en puntos (2 = 2 %), para escribirla con su
   *  cifra (decisión de Victor, 30 nov); ausente en una lista guardada antes. */
  thresholds: {
    favorable: number
    desfavorable: number
    banda_tendencia_entrar_pct?: number
    banda_tendencia_salir_pct?: number
  }
  sectors: DailySectorMeta[]
  scored: number
  requested: number
  /** Cuántas quedan por descargar: los tiers gratuitos limitan cada pasada. */
  pending: number
  /** Cuántas quedaron sin datos por un FALLO de las fuentes (caídas, sin cuota),
   *  no porque ninguna las tenga: se reintentan, y con alguna la lista no está
   *  completa (revisión 15, H1). Ausente en una respuesta antigua: no es «ninguna». */
  fallidas?: number
  /** Nada pendiente ni fallido: la lista cubre el mercado. */
  complete: boolean
  /** Cuántas van con la última copia de sus cuentas porque EDGAR no responde. */
  cuentas_viejas?: number
  /** Por qué no se sabe quién presenta resultados. Ausente si se consultó. */
  calendario_sin_consultar?: string
  fetched_now: number
  data_meta: UniversesMeta | Record<string, never>
  /** Las que no se pudieron puntuar. Sin `name` en una lista guardada de antes: quien
   *  busca por nombre no puede decir que no esté. */
  unavailable: { symbol: string; name?: string | null; reason: string }[]
  calibrated: boolean
  momentum_source: string | null
  note: string
  disclaimer: string
  cached?: boolean
  fetched_at?: string
  /** El stop de CADA posición abierta, también de las que no están en este
   *  mercado. Se repasa en cada petición, fuera de la caché de la lista. Sin
   *  él (respuesta antigua) no se sabe y no se dice «nada urgente». */
  cartera?: StopsDeCartera
  /** Solo en la copia caducada que se sirve al momento (`vencida=aceptar`):
   *  `viejo`. La lista es de cuando se calculó; el repaso (`cartera`), de ahora. */
  estado?: 'viejo'
  /** Con `estado: viejo`, cuántos segundos tiene la copia; null = no se sabe. */
  antiguedad_segundos?: number | null
  /** Si esta lista dejó registrada la decisión del día (`signals._today`). Ausente
   *  en una respuesta antigua. */
  instantaneas?: InstantaneasDeLista
  /** Qué se puede decir de las reglas y por qué, leído en cada visita como la
   *  confianza de cada fila (decisión de Victor, 30 nov). Ausente en una
   *  respuesta antigua. */
  validacion_reglas?: EstadoReglas
}

/** El backtest de reglas que vale hoy, dicho (`rule_backtest.estado_de_las_reglas`):
 *  lo sirven `/api/signals/rule-backtest/estado` (Señales) y la lista del día. */
export interface EstadoReglas {
  clase: string
  /** La de las filas (`decision._confianza`). */
  confianza: 'calibrada' | 'refutada' | 'sin_calibrar'
  /** `false`: el último guardado se midió con la regla anterior y ya no calibra;
   *  `null`: no hay ninguno guardado de esta clase. */
  vigente: boolean | null
  /** Por qué, en una frase (la misma del pie de la lista). */
  frase: string
  /** En qué se diferenciaba la regla con que se midió, si no es la de ahora. */
  diferencias: string[]
  guardado_en: string | null
  n_operaciones: number | null
  /** Lo que dijo con aquellas reglas (solo con `vigente: false`). */
  medido: {
    confianza: 'calibrada' | 'refutada' | 'sin_calibrar'
    n_operaciones: number | null
    fiable: boolean | null
    esperanza_pct: number | null
    ventaja_pct: number | null
  } | null
  version_metodo: number
  /** La orden que lo vuelve a ejecutar (docs/MOTOR.md, «El backtest de reglas»). */
  como_ejecutar: string
}

/** Lo que se congeló de la lista al calcularla (`signals._registrar_el_dia`): la primera
 *  que cubre el mercado sin datos viejos; las demás dicen por qué no. */
export interface InstantaneasDeLista {
  guardadas: number
  ya_existian: number
  /** La congelación falló (el detalle está en el log del backend): el día queda sin foto. */
  error: string | null
  /** Por qué el día sigue sin registro (lista parcial, o puntuada con datos viejos); null
   *  si se congeló o si ya lo tenía. */
  sin_congelar: string | null
}

/** Repaso del stop de la cartera (`contexto_cartera.stops_de_la_cartera`). */
export interface StopsDeCartera {
  /** null = no se pudo repasar (`error`). */
  abiertas: number | null
  /** Cuántas están en la lista de este mercado (las que decide el motor aquí). */
  en_lista: number | null
  posiciones: StopDePosicion[]
  error?: string
}

/** Un precio con que se miró el stop: la cotización (60 s, la del Portafolio)
 *  o, como reserva, el último cierre de la lista. */
export interface PrecioDelStop {
  precio: number
  fuente: 'cotizacion' | 'cierre_de_la_lista'
  estado: 'valido' | 'viejo'
  /** El proveedor (finnhub, yfinance…), si lo dijo. */
  proveedor: string | null
  /** De cuándo es el precio, con zona. */
  fecha: string | null
  /** El último cruce de algo que ya no cotiza. */
  ya_no_cotiza?: boolean
}

export interface StopDePosicion {
  symbol: string
  en_lista: boolean
  /** Es de este mercado y la lista no la pudo puntuar: por qué. */
  sin_puntuar?: string
  /** Del mercado de la lista, pero una lista parcial aún no la ha puntuado: no
   *  es «de fuera». Ausente en una respuesta anterior. */
  pendiente?: boolean
  /** El precio que decide el estado: el que perfora el stop o, si ninguno, el
   *  primero válido de `precios`. */
  precio: number | null
  precio_estado: 'valido' | 'viejo' | 'desconocido'
  precio_fuente?: PrecioDelStop['fuente'] | null
  precio_proveedor?: string | null
  precio_fecha?: string | null
  /** Todos los precios que se miraron, el más reciente primero. */
  precios?: PrecioDelStop[]
  moneda: string | null
  /** No se pudo comprobar si se ha desdoblado desde que se anotó: sus cifras podrían no ir
   *  en la escala del precio. */
  desdoblamientos_sin_comprobar?: boolean
  /** Se ha desdoblado y no se sabe si se anotó antes o después: la frase que lo dice. */
  escala_dudosa?: string
  /** El más alto de los de sus lotes (`portfolio.stop_del_lote`, el del Portafolio). */
  stop: number | null
  stop_fijado_al_abrir: boolean
  stop_por_clase: boolean
  /** El del lote que se sirve es provisional: abierto sin histórico, no fijado
   *  (decisión del 30 nov). Ausente en una respuesta anterior. */
  stop_provisional?: boolean
  lotes?: number
  /** Lotes sin stop guardado: el suyo se recalcula desde su coste. */
  lotes_recalculados?: number
  /** De esos, los que sin histórico usan el punto medio de su clase. */
  lotes_por_clase?: number
  /** De esos, los abiertos sin histórico: su stop era provisional. */
  lotes_provisionales?: number
  /** Lotes sin stop ni coste con que calcularlo. */
  lotes_sin_stop?: number
  /** Fail-safe: perforado si lo perfora cualquiera de los precios; por encima
   *  solo con un precio válido y todos los lotes con stop. */
  estado: 'perforado' | 'por_encima' | 'sin_comprobar'
  /** Por qué no se pudo comprobar (sin precio, un lote sin stop, solo un precio viejo). */
  motivo: string | null
}

export interface CalibrationBucket {
  n: number
  hits: number
  rate: number | null
  ci_low: number
  ci_high: number
  reliable: boolean
}

export interface BacktestResponse {
  calibration: Record<string, CalibrationBucket>
  n_observations: number
  n_rebalances: number
  overall_hit_rate: number | null
  horizon_months: number
  universe: string[]
  missing: string[]
  excluded_factors: string[]
  methodology: string
  reliable_buckets: number
  verdict: string
}

export interface SignalExplanation {
  generated_by: 'llm'
  content_md: string
  model: string
  disclaimer: string
}

export interface EarningsEvent {
  symbol: string
  date: string
  hour: string | null
  quarter: number | null
  year: number | null
  eps_estimate: number | null
  eps_actual: number | null
  revenue_estimate: number | null
  revenue_actual: number | null
}

/** `GET /api/market/calendar`. Con el calendario caído, `events` y `total` son
 *  null y `error` dice por qué: antes llegaba `events: []` y la pantalla decía
 *  «Ninguna empresa anuncia resultados» (revisión 13). `total`: cuántos hay en
 *  los 14 días, antes de recortar a los 120 más próximos que se sirven. */
export interface CalendarioMercado {
  events: EarningsEvent[] | null
  total?: number | null
  /** Los de tu cartera, buscados en todo el calendario; con el símbolo como lo tienes. */
  tuyos?: { symbol: string; date: string | null }[] | null
  /** Las tuyas de otra bolsa (SHOP.TO) sin evento: no se sabe si presentan. */
  sin_cubrir?: string[] | null
  error?: string | null
  source?: string
  as_of?: string
  cached?: boolean
}

// ---- Informe de analista (deep dive) ----

export interface MultipleStats {
  available: boolean
  n: number
  /** Primera y última observación (ISO): cada múltiplo empieza cuando puede. */
  desde?: string
  hasta?: string
  reason?: string
  current?: number | null
  median?: number
  min?: number
  max?: number
  p25?: number
  p75?: number
  percentile?: number | null
  cheapness_percentile?: number | null
  vs_median_pct?: number | null
  series?: { ts: string; value: number }[]
}

export interface ValuationHistory {
  multiples: Record<string, MultipleStats>
  cheapness_score: number | null
  reading: string
  /** Los años medidos entre la primera y la última observación, no los pedidos. */
  years_covered: number | null
  caveats: string[]
}

export interface DeepDiveRisk {
  type: string
  severity: string
  evidence: string
  why: string
}

export interface DeepDiveCatalyst {
  type: string
  when: string | null
  detail: string | null
  source: string
  url?: string
}

export interface Verdict {
  stance: string
  positives: string[]
  negatives: string[]
  /** Lo que la lectura mira y no pudo comprobar por falta del dato (revisión 12). */
  sin_comprobar?: string[]
  /** De qué sale la lectura y qué no entra en ella (revisión 12): el ejercicio,
   *  el último trimestre si es posterior, y que el DCF no entra. */
  alcance?: string
  /** La postura que daría el recuento solo. Distinta de `stance` cuando hay
   *  comprobaciones sin dato: entonces no puede ser constructiva (decisión de
   *  Victor, 30 nov) y `stance_motivo` dice por qué. */
  stance_por_recuento?: string
  stance_motivo?: string | null
  /** Lo que no se aplica a esta empresa (el Altman Z de una financiera): no
   *  cuenta ni a favor, ni en contra, ni como sin comprobar. */
  no_aplica?: { comprobacion: string; motivo: string }[]
  /** El último trimestre, si se publicó después del ejercicio (`posterior`);
   *  si no, por qué no se lee. */
  trimestre?: {
    estado: 'posterior' | 'ninguno_posterior' | 'sin_trimestres'
    periodo?: string | null
    periodo_fin?: string | null
    publicado?: string | null
    revenue_yoy?: number | null
    operating_margin?: number | null
  } | null
  quant_label: string | null
  quant_score: number | null
  summary: string
  what_would_change_it: string[]
  disclaimer: string
}

export interface DeepDiveReport {
  symbol: string
  generated_at: string | null
  price: number | null
  business: {
    name: string | null
    sector: string | null
    country: string | null
    website: string | null
    market_cap: number | null
    latest_revenue: number | null
    latest_fiscal_year: string | null
    revenue_by_year: { year: string; revenue: number | null }[]
    years_of_history: number
    note: string
  }
  growth: {
    years: number
    revenue_cagr: number | null
    eps_cagr: number | null
    fcf_cagr: number | null
    revenue_cagr_3y: number | null
    yoy: { year: string; growth: number | null }[]
    acceleration: string | null
    reading: string
  }
  margins: {
    by_year: { year: string; gross_margin: number | null; operating_margin: number | null; net_margin: number | null }[]
    current: { gross_margin: number | null; operating_margin: number | null; net_margin: number | null }
    trends: Record<string, string | null>
    reading: string
    /** El ejercicio de `current`: los márgenes del informe son anuales (revisión 12). */
    ejercicio?: string | null
  }
  debt: {
    net_debt: number | null
    /** Partidas de deuda que el filing no trae y cuentan como cero (null: ninguna). */
    deuda_parcial?: string[] | null
    total_debt: number | null
    cash: number | null
    debt_to_equity: number | null
    /** Por qué `debt_to_equity` va sin cifra con patrimonio negativo; ausente si no pasa. */
    deuda_capital_motivo?: string
    interest_coverage: number | null
    altman_z: AltmanZ
    piotroski_f: { score: number | null; max_possible: number; signals: PiotroskiSignal[] }
    by_year: { year: string; total_debt: number | null; cash: number | null }[]
    leverage_trend: string | null
    reading: string
  }
  cash_flow: {
    by_year: {
      year: string
      cfo: number | null
      capex: number | null
      fcf: number | null
      fcf_margin: number | null
      fcf_conversion: number | null
      capex_intensity: number | null
    }[]
    current: Record<string, number | null | string>
    fcf_trend: string | null
    reading: string
  }
  valuation: ValuationHistory
  /** El DCF del módulo Valoración con los datos del informe (ítem 3.3): mismas
   *  funciones, mismos rangos. Sin FCF positivo o sin acciones no se precarga, y
   *  se dice por qué (revisión 15, H7). */
  dcf: DcfDelInforme | null
  quant_signal: QuantSignal | null
  risk_metrics: {
    annualized_volatility: number | null
    max_drawdown: { max_drawdown: number; peak: string; trough: string } | null
  } | null
  risks: DeepDiveRisk[]
  /** Umbrales de riesgo que no se pudieron mirar por falta del dato (revisión 12). */
  riesgos_sin_comprobar?: string[]
  catalysts: DeepDiveCatalyst[]
  /** Qué hay en la lista de catalizadores: su ventana y su origen (revisión 12). */
  catalysts_note?: string
  /** Fuentes de la lista que no respondieron («calendario de resultados»,
   *  «documentos presentados ante la SEC»): con alguna, una lista vacía no es
   *  «ninguno» (revisión 13). */
  catalysts_sin_comprobar?: string[]
  verdict: Verdict
  /** Las fronteras con que el informe escribe cada cifra (revisión 11); falta en
   *  informes de antes. */
  umbrales?: Partial<Record<UmbralInforme, number[]>>
  data_sources: { financials: string; quote: string | null; as_of: string }
  computed_by: string
}

export type UmbralInforme =
  | 'revenue_cagr'
  | 'operating_margin'
  | 'debt_to_equity'
  | 'interest_coverage'
  | 'fcf_conversion'
  | 'max_drawdown'

export interface DeepDiveNarrative {
  generated_by: 'llm'
  content_md: string
  model: string
  disclaimer: string
}

/** Una operación simulada por el backtest de reglas. */
export interface RuleTrade {
  symbol: string
  score: number
  entrada_fecha: string
  entrada: number
  salida_fecha: string
  salida: number
  motivo: 'stop' | 'objetivo' | 'plazo'
  sesiones: number
  stop_pct: number
  objetivo_pct: number
  bruto_pct: number
  neto_pct: number
  ganadora: boolean
}

/** ¿Ganan dinero las reglas? Simulación operación a operación, neta de costes. */
export interface RuleBacktestResponse {
  n_operaciones: number
  fiable: boolean
  tasa_acierto?: number
  tasa_acierto_ic?: [number, number]
  esperanza_pct?: number
  /** `null` si no hubo operaciones de ese lado: ausente, no un 0. */
  media_ganadora_pct?: number | null
  media_perdedora_pct?: number | null
  factor_beneficio?: number | null
  peor_operacion_pct?: number
  mejor_operacion_pct?: number
  racha_perdedora?: number
  salidas?: Record<'stop' | 'objetivo' | 'plazo', number>
  /** Qué habría dado comprar el universo entero a ciegas en las mismas fechas. */
  referencia_pct?: number | null
  ventaja_pct?: number | null
  coste_por_lado_pct: number
  coste_total_por_operacion_pct: number
  filtro_tendencia: boolean
  umbral: number
  descartes: Record<string, number>
  operaciones: RuleTrade[]
  sesgo_supervivencia: string
  metodologia?: string
  nota?: string
  universo: string[]
  sin_datos: string[]
  /** Con qué se midió (M10): dentro de cada sector, como la lista del día. */
  version_metodo?: number
  puntuacion?: {
    metodo: 'por_sector'
    /** Cuántas del universo hay en cada sector. */
    sectores: Record<string, number>
    /** Las que no están en el mercado: sin sector, no se puntúan. */
    sin_sector: string[]
    nota: string
  }
  mercado?: { key: string; name: string }
  /** Percentiles y forma del resultado. Se servía y la pantalla no lo usaba. */
  distribucion?: {
    n: number
    p10?: number
    p25?: number
    mediana?: number
    p75?: number
    p90?: number
    media?: number
    nota?: string
    histograma?: HistogramaDistribucion
  }
  periodo: { desde: string; hasta: string }
  comparativa_sin_filtro_tendencia: {
    n_operaciones: number
    esperanza_pct?: number
    tasa_acierto?: number
  }
  veredicto: string
}

/** Evaluación de un ETF con criterios propios del activo, no del modelo de acciones. */
export interface EtfPick {
  symbol: string
  name: string | null
  valor: number
  action: 'comprar' | 'vigilar' | 'evitar' | 'ninguna'
  expense_ratio: number | null
  aum: number | null
  reasons: string[]
}

export interface EtfRecommendation {
  evaluados: EtfPick[]
  recomendados: string[]
  avisos: string[]
  nota: string
  errors: Record<string, string>
  aviso_solapamiento: string
}

/** Riesgo abierto: lo que perderías si TODAS tus posiciones tocaran su stop. */
export interface RiskBudget {
  riesgo_total_pct: number
  tope_pct: number
  por_grupo: Record<string, number>
  tope_grupo_pct: number
  posiciones: {
    symbol: string
    grupo: string
    riesgo_pct: number
    peso_pct: number
    nota: string | null
  }[]
  sin_calcular: number
  avisos: string[]
  margen_pct: number
  nota: string
}

// ---------------------------------------------------------------------------
// Screener multifactor
// ---------------------------------------------------------------------------

export type Familia =
  | 'value'
  | 'quality'
  | 'momentum'
  | 'growth'
  | 'low_volatility'
  | 'size'

/** Dónde cae el valor de hoy dentro de la propia historia de la empresa.
 *  `percentil` es la posición cruda; `percentil_favorable` la traduce a «qué
 *  tan bueno es para esta métrica», que es lo único que se puede colorear sin
 *  equivocarse: el percentil 90 de deuda es la peor lectura, no la mejor. */
export interface PercentilHistorico {
  disponible: boolean
  n: number
  actual: number | null
  motivo?: string
  /** Solo cuando pasa: el dato está, pero con patrimonio o capital invertido no
   *  positivo el cociente no dice nada (`motivo`). */
  sin_lectura?: true
  percentil?: number | null
  percentil_favorable?: number | null
  orientacion?: 'alto_mejor' | 'bajo_mejor'
  mediana?: number
  min?: number
  max?: number
  vs_mediana_pct?: number | null
  lectura?: string
}

export interface AvisoHistorico {
  tipo: 'deterioro' | 'maximo' | 'sin_lectura'
  metricas: string[]
  advertencia: string
}

export interface HistoriaEmpresa {
  metricas: Record<string, PercentilHistorico>
  ejercicios?: number
  desde?: number
  hasta?: number
  medidas: number
  deteriorandose?: string[]
  en_maximos?: string[]
  /** En piezas, no como frase montada: así la UI rotula cada métrica en su
   *  idioma en vez de enseñar `asset_turnover` junto a una tabla que la llama
   *  «Rotación de activos». */
  avisos?: AvisoHistorico[]
  nota?: string
}

export interface FilaMultifactor {
  symbol: string
  name: string | null
  sector: string
  price: number | null
  puesto: number
  score: number
  cobertura: number
  familias: Record<Familia, number | null>
  aportaciones: Partial<Record<Familia, number>>
  crudos: Record<string, number>
  historia?: HistoriaEmpresa
}

export interface MultifactorResult {
  ranking: FilaMultifactor[]
  sin_puntuar: { symbol: string; sector: string; motivo: string }[]
  pesos: Record<string, number>
  correlacion_familias: {
    pares: Record<string, number>
    solapamientos: string[]
    nota: string
  }
  sectores: Record<string, number>
  sectores_sin_muestra: string[]
  aviso_sectores: string | null
  market_key: string
  market_name: string
  evaluadas: number
  sin_datos: { symbol: string; motivo: string }[]
  pendientes: string[]
  /** Fuera del ranking porque una fuente falló (precio o cuentas), no por no tener datos. */
  fallidas: { symbol: string; motivo: string }[]
  /** Con las últimas cuentas guardadas, ya caducadas: EDGAR no responde. */
  cuentas_viejas?: string[]
  /** Con el precio de una copia guardada: Yahoo no responde. */
  precios_viejos?: string[]
  /** Nada pendiente, fallido ni con cuentas viejas, y con EDGAR configurado. */
  completo: boolean
  nota_cobertura: string
  nota_coste: string
  nota: string
  advertencia: string
  /** El ROIC de la familia calidad sale con un impuesto supuesto (M16;
   *  decisión de Victor, 30 nov). Ausente en respuestas de antes. */
  aviso_roic?: string
}

export interface MultifactorMeta {
  familias: Record<Familia, string[]>
  pesos_por_defecto: Record<Familia, number>
  markets: MarketInfo[]
}

// ---------------------------------------------------------------------------
// Análisis de reportes trimestrales
// ---------------------------------------------------------------------------

export interface FilingRef {
  type: string
  filed_at: string
  accession_no: string
  url: string
  analizado?: boolean
}

/** Cada dato extraído lleva la frase del documento que lo respalda, y si esa
 *  frase se encontró de verdad en el original. Un `cita_verificada: false` es
 *  información sobre la fiabilidad del análisis, no basura que ocultar. */
export interface ConCita {
  texto_literal: string
  cita_verificada?: boolean
}

export interface GuidanceItem extends ConCita {
  metrica: string
  periodo: string
  valor_bajo: number | null
  valor_alto: number | null
  unidad: string | null
}

export interface RiesgoItem extends ConCita {
  tema: string
  descripcion: string
}

export interface TemaItem extends ConCita {
  tema: string
  prominencia: 'alta' | 'media' | 'baja'
}

export interface DatosTrimestre {
  resumen: string
  menciona_guidance: boolean
  guidance: GuidanceItem[]
  riesgos: RiesgoItem[]
  temas: TemaItem[]
}

export interface Verificacion {
  citas: number
  verificadas: number
  fallidas: number
  tasa: number | null
  nota: string
  fallos: { campo: string; cita: string }[]
  /** «comunicado»: de un 8-K se leyó el anexo, no la portada. */
  documento?: string
}

export interface Extraccion {
  id: number
  symbol: string
  kind: string
  form_type: string
  accession_no: string
  source_url: string
  filed_at: string
  datos: DatosTrimestre
  verificacion: Verificacion | null
  model: string
  usage: { entrada?: number; salida?: number } | null
  created_at: string
  generado_por: 'ia'
}

export interface VariacionCalculada {
  metrica: string
  periodo: string
  unidad: string | null
  antes_bajo: number | null
  antes_alto: number | null
  ahora_bajo: number | null
  ahora_alto: number | null
  variacion_pct: number | null
  direccion: 'sube' | 'baja' | 'se_mantiene' | null
  motivo_sin_variacion?: string
}

export interface DatosComparacion {
  cambios_de_guidance: {
    metrica: string
    periodo: string
    direccion: 'sube' | 'baja' | 'se_mantiene' | 'nueva' | 'retirada'
    antes: string | null
    ahora: string | null
  }[]
  cambios_de_tema: {
    tema: string
    estado: 'aparece' | 'desaparece' | 'se_mantiene'
    texto_literal_nuevo: string | null
    texto_literal_anterior: string | null
  }[]
  riesgos_nuevos: string[]
  riesgos_que_desaparecen: string[]
  resumen_del_cambio: string
  variaciones_calculadas: VariacionCalculada[]
}

/** Lo justo para nombrar y enlazar un reporte ya analizado. */
export interface ReporteAnalizado {
  accession_no: string
  form_type: string
  filed_at: string
  source_url: string
}

export interface Comparacion extends Omit<Extraccion, 'datos'> {
  disponible: true
  datos: DatosComparacion
  /** `null` en una comparación guardada antes de anotar contra cuál se hizo. */
  contra: ReporteAnalizado | null
  nota: string
}

export type ComparacionResult =
  | Comparacion
  | { disponible: false; nota: string }

export interface AnalisisResponse {
  extraccion: Extraccion
  secciones_analizadas: string[]
  secciones_ausentes: string[]
  comparacion: ComparacionResult | null
  disclaimer: string
}

export interface CosteEstimado {
  symbol: string
  filing: FilingRef
  secciones: Record<string, { etiqueta: string; caracteres: number }>
  secciones_ausentes: string[]
  presupuesto: { cabe: boolean; tokens_estimados: number; nota: string | null }
  coste: { tokens_entrada: number | null; usd_estimado: number | null; nota: string }
}

export interface CosteDeComparar {
  symbol: string
  actual: ReporteAnalizado
  contra: ReporteAnalizado
  coste: CosteEstimado['coste']
}

export interface EarningsDisponibles {
  symbol: string
  filings: FilingRef[]
  limitacion_transcripciones: string
}

export interface SerieGuidance {
  metrica: string
  periodo: string
  puntos: {
    filed_at: string
    form_type: string
    source_url: string
    valor_bajo: number | null
    valor_alto: number | null
    unidad: string | null
    texto_literal: string
    cita_verificada?: boolean
  }[]
}

export interface EarningsHistorial {
  symbol: string
  /** `comparable_con`: el analizado inmediatamente anterior, si lo hay. `analizado`: false en
   *  un 8-K del que solo se leyó la portada, que se puede volver a analizar. */
  extracciones: (Extraccion & { comparable_con: ReporteAnalizado | null; analizado?: boolean })[]
  comparaciones: Comparacion[]
  trimestres: number
  serie_guidance: SerieGuidance[]
  nota: string
  disclaimer: string
}

// ---------------------------------------------------------------------------
// Módulo de valoración
// ---------------------------------------------------------------------------
//
// Ningún tipo de este bloque tiene un campo de precio objetivo. No es un olvido:
// los escenarios llevan rango, los comparables un intervalo y el DCF inverso una
// curva. Añadir un `precio_objetivo: number` aquí sería una decisión visible.

export interface SupuestosEscenario {
  growth_rate: number
  discount_rate: number
  terminal_growth: number
}

export interface RangoValor {
  disponible: boolean
  nota: string
  bajo?: number
  centro?: number
  alto?: number
  amplitud_pct?: number
  peso_terminal?: number | null
  banda?: { crecimiento_pp: number; descuento_pp: number }
}

export interface EscenarioValoracion {
  supuestos: SupuestosEscenario
  /** De dónde sale el crecimiento: del histórico real o de un supuesto. `motivo`
   *  dice por qué no es el medido por su factor: el 3 % supuesto, o el suelo del
   *  −50 % (que no es un supuesto: `crecimiento_supuesto` falso). */
  procedencia?: { crecimiento_supuesto: boolean; motivo: string | null }
  rango: RangoValor
}

export interface RangoGlobal {
  bajo: number
  alto: number
  factor: number | null
  nota: string
  precio_actual: number | null
  posicion?: 'dentro' | 'por encima' | 'por debajo'
}

export interface FilaSensibilidad {
  supuesto: string
  etiqueta: string
  valor_actual: number
  perturbacion: number
  valor_abajo: number | null
  valor_arriba: number | null
  recorrido: number
  recorrido_pct: number
  asimetrico: boolean | null
}

export interface Sensibilidad {
  disponible: boolean
  centro?: number
  supuestos?: FilaSensibilidad[]
  dominante?: string | null
  nota: string
}

export interface DcfInverso {
  disponible: boolean
  nota?: string
  market_cap?: number
  curva?: {
    disponible: boolean
    puntos: {
      discount_rate: number
      crecimiento_implicito: number | null
      motivo: string | null
      /** Solo sin solución: «más del 60 %» o «una caída de más del 50 %». */
      texto?: string
    }[]
    rango?: { bajo: number; alto: number }
    nota: string
  }
  contraste?: {
    disponible: boolean
    referencias?: Record<string, number>
    mejor_historico?: number
    rango_implicito?: { bajo: number; alto: number }
    wacc_de_cruce?: number | null
    nota: string
  }
  margen?: {
    disponible: boolean
    motivo?: string
    margen_actual?: number
    margen_implicito?: number
    expansion_necesaria_pp?: number
    nota?: string
  }
  resumen?: string
}

export interface Comparables {
  disponible: boolean
  fiable?: boolean
  nota: string
  etiqueta_multiplo?: string
  pares_usables?: number
  grados_libertad?: number
  r2?: number | null
  error_estandar?: number | null
  indice_condicion?: number
  multiplo_objetivo?: number
  multiplo_sugerido?: number
  intervalo?: { bajo: number; alto: number } | null
  dentro_del_intervalo?: boolean
  crudo?: { p25: number; mediana: number; p75: number; min: number; max: number } | null
  pares?: { symbol: string; multiplo: number; crecimiento: number; calidad: number; residuo: number }[]
  precio_implicito?: {
    disponible: boolean
    precio_bajo?: number
    precio_alto?: number
    precio_actual?: number | null
    posicion?: string
    nota?: string
    ajustado?: boolean
    aviso?: string
  }
}

export interface Valoracion {
  symbol: string
  entradas: {
    base_fcf: number
    net_debt: number
    /** La moneda que declaran los estados financieros (EDGAR: «USD»), la del FCF y
     *  la deuda; también la de lo que escribas, que el DCF no convierte. `null`:
     *  no declarada (una copia de antes), sin suponer; ausente en una respuesta
     *  de antes (decisión de Victor, 30 nov). */
    moneda?: string | null
    deuda_parcial?: string[] | null
    nota_deuda?: string | null
    shares_outstanding: number | null
    revenue: number | null
    eps: number | null
    precio_actual: number | null
    fiscal_year: number | string | null
    crecimiento_historico: { years: number; revenue_cagr: number | null; eps_cagr: number | null; fcf_cagr: number | null }
    years: number
    source: string
  }
  escenarios: Record<string, EscenarioValoracion>
  rango_global: RangoGlobal | null
  sensibilidad: Sensibilidad
  dcf_inverso: DcfInverso
  comparables: Comparables
  nota_supuestos: string
  /** Solo si los centros no van de menos a más (bajista ≤ base ≤ alcista): pasa
   *  con escenarios tuyos pensados para un FCF del otro signo. Lo propuesto
   *  siempre va en orden (revisión 15, H1). */
  aviso_orden?: string
  /** Solo en un banco o una aseguradora: su flujo operativo no es caja libre. */
  aviso_financiera?: string
  /** Que las acciones no son las del filing tal cual, o que no se pudo comprobar que sean
   *  las que cotizan (un ADR). También va al final de `nota_supuestos`. */
  aviso_acciones?: string
  disclaimer: string
  computed_by: string
}

/** El `dcf` del informe completo: el resumen, o por qué no se precarga (con el
 *  FCF de partida no positivo o sin acciones; el módulo sí lo valora). */
export type DcfDelInforme = (ResumenValoracion & { disponible: true }) | { disponible: false; motivo: string }

/** Lo que pinta el resumen del DCF (`ResumenDcf`, ítem 3.3): la parte de
 *  `Valoracion` que trae también el `dcf` del informe completo. Una sola forma
 *  para las dos vistas; aquí la deuda neta puede faltar (el informe no da 422). */
export interface ResumenValoracion {
  /** Como en `Valoracion`. */
  aviso_financiera?: string
  aviso_acciones?: string
  escenarios: Record<string, EscenarioValoracion>
  rango_global: RangoGlobal | null
  entradas: {
    base_fcf: number
    net_debt: number | null
    /** Como en `Valoracion`: la de los estados, o `null` sin declarar. */
    moneda?: string | null
    deuda_parcial?: string[] | null
    nota_deuda?: string | null
    shares_outstanding: number | null
    precio_actual: number | null
    fiscal_year: number | string | null
    years: number
    source: string
  }
}

// ---------------------------------------------------------------------------
// Vigilancia de tesis y registro de decisiones
// ---------------------------------------------------------------------------

export interface DisparadorVigilado {
  id: number
  thesis_id: number
  kind: 'metrica' | 'crecimiento' | 'noticia'
  descripcion: string
  config: Record<string, unknown>
  activo: boolean
  created_at: string
  last_fired_at: string | null
  /** Si el umbral se cruzó. NO es una señal de venta: es que tú dijiste que
   *  esto importaba cuando pensabas con más calma. */
  salta: boolean
  /** «No se pudo medir» nunca es lo mismo que «está bien». */
  medible: boolean
  motivo?: string
  detalle?: string
  valor?: number
  umbral?: number
  ejercicio?: number | string
  serie?: number[]
  tendencia?: 'bajando' | 'subiendo' | 'plana'
  coincidencias?: {
    headline: string
    url: string
    published_at: string
    source: string
    palabras: string[]
  }[]
  titulares_revisados?: number
  aviso?: string
  /** Un punto viejo en «veces» sin unidad guardada (el formulario viejo dividía
   *  los ratios entre 100): sus dos lecturas, para confirmar cuál escribiste sin
   *  borrarlo (`api.confirmarUnidad`; decisión de Victor, 30 nov). Ausente = sin
   *  esa duda. */
  lecturas?: { guardado: number; escrito: number }
}

export interface VigilanciaTesis {
  thesis_id: number
  symbol: string
  title: string
  invalidation_criteria: string | null
  days_elapsed?: number
  /** El estado con la regla de la ficha (`thesis_watch.estado_de_la_tesis`):
   *  `puntos_cruzados` pone en «Revisar» la posición si es la `vigente`
   *  (decisión de Victor, 30 nov). Ausentes en respuestas de antes. */
  estado?: 'intacta' | 'puntos_cruzados' | 'sin_comprobar' | 'sin_puntos'
  /** La tesis que lee la ficha de ese símbolo (la última actualizada). */
  vigente?: boolean
  vigilancia: {
    disparadores: DisparadorVigilado[]
    saltan: number
    sin_medir: number
    total: number
    nota: string
  }
}

export interface VigilanciaResponse {
  tesis: VigilanciaTesis[]
  total_saltan: number
  sin_disparadores: string[]
  nota: string
  aviso_sin_disparadores: string | null
}

/** «pct»: se escribe en % y se guarda como fracción; «veces»: un ratio, tal cual. */
export type UnidadMetrica = 'pct' | 'veces'

export interface MetricasVigilables {
  /** `aviso`: lo que hay que saber de la métrica al elegirla (el ROIC, con su
   *  impuesto supuesto; M16, decisión de Victor, 30 nov). */
  metricas: { clave: string; etiqueta: string; alto_mejor: boolean; unidad?: UnidadMetrica; aviso?: string }[]
  crecimientos: { clave: string; etiqueta: string; unidad?: UnidadMetrica }[]
  operadores: { clave: string; etiqueta: string }[]
  nota: string
}

export interface DecisionRegistrada {
  id: number
  symbol: string
  thesis_id: number | null
  accion: string
  razonamiento: string
  price_at_decision: number | null
  quantity: number | null
  created_at: string
  days_elapsed: number
  precio_actual: number | null
  cambio_pct: number | null
  /** `price_at_decision` va en la escala de hoy tras un desdoblamiento (el congelado,
   *  en `contexto.precio`), o no se pudo comprobar si lo hubo. */
  aviso_escala?: string
  /** Lo que la app enseñaba al decidir, no lo que recuerdas que sabías. */
  contexto: {
    precio: number | null
    tesis: { id: number; titulo: string; creada: string } | null
    disparadores_saltando: { descripcion: string; detalle?: string; aviso?: string }[]
    /** Desde el 9-oct-2026; las decisiones anteriores no lo traen. */
    disparadores_sin_comprobar?: { descripcion: string; motivo?: string | null }[]
    disparadores_totales: number
    capturado_en: string
  } | null
}

export interface DecisionesResponse {
  decisiones: DecisionRegistrada[]
  coherencia: {
    decisiones: number
    sin_tesis?: number
    compras?: number
    con_disparadores_activos?: number
    avisos?: string[]
    nota: string
  }
  nota: string
}

export interface SinTesisResponse {
  posiciones_sin_tesis: string[]
  watchlist_sin_tesis: string[]
  posiciones_totales: number
  watchlist_total: number
  nota: string
}

// --- Análisis de cartera (no de acciones sueltas) ---------------------------

export interface PosicionDeCartera {
  symbol: string
  name: string | null
  peso_pct: number
  sector: string | null
  pais: string | null
  es_etf: boolean
  pe_ttm: number | null
  roe: number | null
  revenue_growth_5y: number | null
  market_cap: number | null
}

export interface MatrizCorrelacion {
  disponible: boolean
  nota: string
  simbolos?: string[]
  matriz?: number[][]
  parejas?: { a: string; b: string; corr: number }[]
  observaciones?: number
  desde?: string
  hasta?: string
  limita_la_ventana?: string | null
  descartadas?: string[]
  media?: number | null
}

export interface ConcentracionReal {
  disponible: boolean
  nota: string
  posiciones?: number
  apuestas_efectivas?: number
  primera_componente_pct?: number
  autovalores_pct?: number[]
}

export interface LookThroughEtf {
  disponible: boolean
  nota: string
  exposicion: {
    symbol: string
    directa_pct: number
    indirecta_pct: number
    total_pct: number
    via: { etf: string; peso_en_etf_pct: number }[]
  }[]
  etfs_analizados: string[]
  etfs_sin_composicion: string[]
  cobertura_por_etf_pct: Record<string, number>
  duplicadas: string[]
}

export interface ExposicionAgregada {
  filas: { etiqueta: string; peso_pct: number }[]
  desconocido_pct: number
  concentracion_mayor_pct: number | null
  nota: string
}

export interface CaracteristicaPonderada {
  campo: string
  etiqueta: string
  familia: string
  valor: number | null
  cobertura_pct: number
  motivo?: string
  referencia?: number
  desvio_pct?: number | null
  inclinacion?: 'hacia' | 'en contra'
}

export interface CaracteristicasDeCartera {
  caracteristicas: CaracteristicaPonderada[]
  con_referencia: boolean
  universo_empresas: number
  nota: string
}

export interface CrisisEstresada {
  clave: string
  nombre: string
  desde: string
  hasta: string
  caida_sp500_pct: number
  contexto: string
  medible: boolean
  nota: string
  cobertura_pct: number
  sin_datos: string[]
  retorno_pct?: number
  max_drawdown_pct?: number
  vs_sp500_pp?: number
  posiciones_cubiertas?: number
  posiciones_totales?: number
  sesiones?: number
  titular_fiable?: boolean
  /** El recorrido en base 100, remuestreado sin perder el suelo. */
  curva?: { fecha: string | null; valor: number }[]
}

export interface RiesgoDeCartera {
  disponible: boolean
  nota?: string
  /** Ninguna posición abierta: no hay histórico que descargar. Sin precio no
   *  viene, y reintentar sí tiene sentido. */
  sin_posiciones?: boolean
  posiciones?: PosicionDeCartera[]
  sin_precio?: string[]
  /** Posiciones con precio pero sin moneda o tipo de cambio: fuera de los pesos. */
  sin_convertir?: { symbol: string; moneda?: string | null; motivo: string }[]
  sin_historico?: Record<string, string>
  correlacion?: MatrizCorrelacion
  concentracion?: ConcentracionReal
  look_through?: LookThroughEtf
  exposicion?: { sector: ExposicionAgregada; geografia: ExposicionAgregada }
  caracteristicas?: CaracteristicasDeCartera
  estres?: { crisis: CrisisEstresada[]; medibles: number; aviso_general: string }
  nota_geografia?: string
}

// --- Señales del mercado de opciones ----------------------------------------
// Deliberadamente SIN un campo de score agregado: estas señales van al lado del
// fundamental, y fundirlas en un número borraría que pueden contradecirlo.

export interface CalidadCadena {
  recibidos: number
  usados: number
  descartados: number
  motivos: Record<string, number>
  nota: string
}

export interface PrimaDeRiesgo {
  disponible: boolean
  nota?: string
  /** El plazo que de verdad mide la implícita: casi siempre 30, no siempre. */
  dias?: number
  iv?: number
  rv?: number
  prima?: number
  ratio?: number | null
  percentil?: number | null
  base_n?: number
  aviso_sesgo?: string
}

export interface SkewSignal {
  disponible: boolean
  nota: string
  skew?: number
  iv_put_25d?: number
  iv_call_25d?: number
  strike_put?: number
  strike_call?: number
  dias?: number
  delta_call_hallado?: number
  delta_put_hallado?: number
}

export interface EstructuraTemporal {
  disponible: boolean
  nota: string
  puntos: { vencimiento: string; dias: number; iv: number }[]
  pendiente?: number
  forma?: 'contango' | 'backwardation' | 'plana'
}

export interface MovimientoEsperado {
  implicito: {
    disponible: boolean
    nota?: string
    movimiento_pct?: number
    strike?: number
    straddle?: number
    vencimiento?: string
    resultados?: string
    dias_tras_resultados?: number
  }
  historico: {
    disponible: boolean
    nota: string
    movimientos: { fecha: string; movimiento_pct: number }[]
    n?: number
    mediana_abs_pct?: number
    maximo_abs_pct?: number
  }
  comparacion: {
    disponible: boolean
    nota: string
    implicito_pct?: number
    mediana_historica_pct?: number
    razon?: number | null
    veces_superado?: number
    de?: number
  }
}

export interface ContraSuMedia {
  disponible: boolean
  nota: string
  detalle: {
    hoy: number
    volumen_hoy: number
    media: number
    z: number | null
    base_n: number
  } | null
}

export interface VariacionOi {
  disponible: boolean
  nota: string
  /** Día de la lectura con que se compara, y cuántos vencimientos comparten. */
  desde?: string
  vencimientos?: number
  anterior?: number
  hoy?: number
  cambio?: number
  cambio_pct?: number
}

export interface ActividadOpciones {
  volumen: ContraSuMedia
  open_interest: ContraSuMedia
  variacion_oi: VariacionOi
  volumen_calls: number
  volumen_puts: number
  oi_calls: number
  oi_puts: number
  put_call_volumen: number | null
  put_call_oi: number | null
  volumen_sobre_oi: number | null
  por_vencimiento?: Record<string, { oi: number; volumen: number }>
  posiciones_nuevas: {
    tipo: string
    strike: number
    vencimiento: string
    volumen: number
    oi: number
    ratio: number
  }[]
  nota_posiciones: string
  nota_base: string
  inusual: {
    volumen_hoy: number
    media: number
    z: number | null
    base_n: number
  } | null
}

export interface SeñalesDeOpciones {
  disponible: boolean
  nota?: string
  symbol: string
  spot?: number
  calidad?: CalidadCadena
  prima_de_riesgo?: PrimaDeRiesgo
  iv_30d?: { disponible: boolean; iv?: number; dias?: number; interpolada?: boolean; nota?: string }
  skew?: SkewSignal
  estructura_temporal?: EstructuraTemporal
  movimiento_esperado?: MovimientoEsperado
  actividad?: ActividadOpciones
  aviso?: string
  fuente?: string
  cacheado?: boolean
  as_of?: string
  /** Las fuentes han fallado (o el mercado está cerrado) y esto es la última copia: de cuándo. */
  aviso_copia?: string | null
  vencimientos_leidos?: string[]
  vencimientos_totales?: number
  vencimientos_fallidos?: string[]
  base_historica?: { n: number; desde: string | null; nota: string }
  sin_precios?: boolean
  nota_precios?: string | null
  fallo_calendario?: string | null
}

export interface HistogramaDistribucion {
  disponible: boolean
  nota: string
  barras?: { desde: number; hasta: number; n: number }[]
  ancho?: number
  n?: number
  perdedoras?: number
  suficiente?: boolean
}

export interface HistorialDeCartera {
  disponible: boolean
  nota?: string
  base?: string
  puntos?: {
    fecha: string
    valor: number
    invertido: number
    abiertas: number
    indice?: number
  }[]
  desde?: string
  hasta?: string
  sesiones?: number
  cierres?: string[]
  excluidas?: { symbol: string; motivo: string }[]
  fallos_de_cambio?: Record<string, string>
  /** Posiciones fuera de la curva por no saberse en qué moneda están. */
  sin_moneda?: string[]
  aviso?: string
  resumen?: {
    disponible: boolean
    maximo?: number
    actual?: number
    invertido_actual?: number
    max_drawdown_pct?: number
    drawdown_desde?: string
    drawdown_hasta?: string
    bajo_maximo_pct?: number | null
    indice_final?: number
    rendimiento_pct?: number
  }
}


// ---------------------------------------------------------------------------
// Evolución: análisis de empresa, replay, qué cambió, expectativas, calidad,
// contribución al riesgo y coste de oportunidad. Los análisis se tipan por
// sección y con campos opcionales: una sección desconocida llega sin datos,
// nunca con ceros.
// ---------------------------------------------------------------------------

export interface Linaje {
  valor: number | null
  fuente?: string
  etiqueta?: string | null
  formulario?: string | null
  accn?: string | null
  publicado?: string | null
  periodo_fin?: string | null
  derivado?: string
}

export interface MetricaDerivada {
  valor: number | null
  unidad: string
  metodo: string
  entradas: Record<string, Linaje | null>
  estado: string
  /** Por qué no hay valor, si no es que falte una entrada. */
  motivo?: string
  /** Lo que no se pudo comprobar de un valor que sí se da. */
  nota?: string
}

export interface FactorConfianza {
  id: string
  factor: string
  estado: 'ok' | 'debil' | 'critico' | 'desconocido'
  detalle: string
}

export interface ConfianzaEvidencia {
  nivel: 'alta' | 'media' | 'baja'
  factores: FactorConfianza[]
  razones: string[]
  regla: string
  nota: string
}

export interface FilaRevision {
  symbol: string
  peso: number | null
  accion: string | null
  tesis: string | null
  valoracion: string | null
  confianza: string | null
  contribucion_riesgo: number | null
  correlacion_con_candidata: number | null
  dias_en_cartera: number | null
  lectura_de: string | null
  prioridad: { puntos: number; desglose: { criterio: string; valor: unknown; puntos: number; nota: string }[] }
  atractivo: { puntos: number; desglose: { criterio: string; valor: unknown; puntos: number; nota: string }[] }
  coste_del_cambio: {
    transaccion_pct: number
    impuestos_pct: number | null
    impuestos: string
    plusvalia_no_realizada: number | null
    total_conocido_pct: number
    nota: string | null
  }
  mejora: number
  mejora_requerida: number
  elegible: boolean
  supera_umbral?: boolean
  motivo?: string
}

export interface CosteOportunidad {
  estado?: string
  motivo?: string
  candidata?: { symbol: string; accion: string; atractivo: { puntos: number; desglose: FilaRevision['atractivo']['desglose'] } }
  tamano?: { maximo_permitido: number; efectivo_disponible?: number | null; financiacion_necesaria?: number }
  candidatos_a_revisar?: FilaRevision[]
  veredicto?: { accion: string; motivo: string; revisar?: string; si_no_hubiera_efectivo?: string | null }
  efectivo?: { usd: number | null; estado: string; motivo?: string }
  impuestos?: { tipo: number | null; nota?: string }
  /** Los controles del dimensionador con tu cartera, como en Explorar. */
  sizing?: { controles?: ControlDeRiesgo[]; recortes?: string[]; todos_los_limites_aplicados?: boolean }
  parametros?: Record<string, unknown>
}

export interface RiesgoEnCartera {
  estado: string
  en_cartera?: boolean
  peso?: number
  peso_supuesto?: number
  contribucion?: number | null
  correlacion_con_cartera?: number | null
  cluster_nivel?: string | null
  riesgo_por_peso?: number | null
  volatilidad_cartera_antes?: number
  volatilidad_cartera_despues?: number
  motivo?: string
  nota?: string
  /** Con posiciones sin precio o sin histórico: el riesgo se mide solo sobre las
   *  que tienen las dos cosas, y esto nombra las que faltan con su motivo. */
  aviso?: string
}

export interface EvidenciaCalidad {
  categoria: string
  estado: 'bueno' | 'normal' | 'aviso' | 'desconocido'
  regla: string
  umbral: Record<string, number> | null
  valor: number | null
  periodo: string | null
  entradas: Record<string, Linaje>
  fuente: string
  motivo?: string
  metodo?: string
  persistente?: boolean
  [k: string]: unknown
}

export interface CalidadBeneficios {
  estado: string
  global: string
  regla_global?: string
  ejercicio?: string
  evidencias: EvidenciaCalidad[]
  puntuacion?: { valor: number; evaluables: number; regla: string }
  historia?: Record<string, number | string | null>[]
  trimestral?: Record<string, number | string | null>[]
  limite?: string
  motivo?: string
}

export interface AnalisisEmpresa {
  esquema: number
  symbol: string
  nombre: string | null
  sector: string | null
  analizado_en: string
  mercado: {
    estado: string
    precio: { valor: number | null; moneda: string | null; fuente: string | null; publicado: string | null; estado: string; motivo: string | null; ya_no_cotiza?: boolean }
    sma200: number | null
    vol_diaria_pct: number | null
  }
  fundamentales: {
    estado: string
    ejercicio?: string
    publicado?: string
    metricas: Record<string, MetricaDerivada & Linaje>
    /** El último trimestre presentado, con su linaje: las cifras clave de la ficha. */
    trimestre?: {
      periodo: string | null
      publicado: string | null
      periodo_fin?: string | null
      revenue?: Linaje
      revenue_yoy?: MetricaDerivada
      operating_margin?: MetricaDerivada
    } | null
    fuente?: string
    motivo?: string
    /** El BPA no va como en el filing (la acción se desdobló después) o no se pudo comprobar. */
    nota_escala?: string
    desdoblamientos_sin_comprobar?: boolean
  }
  valoracion: {
    estado: string
    /** Sin estados financieros, por qué no hay valoración. */
    motivo?: string
    pe?: MetricaDerivada
    fcf_yield?: MetricaDerivada
    dcf_inverso?: {
      estado: string
      crecimiento_implicito?: number | null
      rango?: { bajo: number; alto: number } | null
      /** Descuento y crecimiento terminal en fracción; `anos`, los de la proyección. */
      supuestos?: { descuento: number; terminal: number; anos: number }
      /** Por qué no hay crecimiento implícito (también si solo falta el punto del 9 %). */
      motivo?: string | null
      nota?: string
      /** Las partidas de deuda que el filing no trae y cuentan como cero. */
      deuda_parcial?: string[] | null
    }
  }
  tesis: {
    estado: string
    id?: number
    titulo?: string
    cuerpo?: string
    disparadores?: { id: number; descripcion: string; salta: boolean; medible: boolean; detalle: string | null }[]
    resumen?: string
    motivo?: string
  }
  noticias: { items: { headline: string; url: string; source: string; published_at: string }[]; excluidas_futuras: number; excluidas_sin_fecha: number }
  senal: { estado: string; score: number | null; origen?: string; publicado?: string; motivo?: string }
  posicion: { quantity: number; cost_basis: number | null; stop: number | null } | null
  decision: Decision & { faltan?: string[] }
  confianza: ConfianzaEvidencia
  riesgo: RiesgoEnCartera
  calidad: CalidadBeneficios
  expectativas: {
    estado: string
    ultimo?: {
      evento: EventoCatalizador
      clasificacion: string
      a_favor: string[]
      en_contra: string[]
      guidance: string | null
      impacto_en_tesis?: ImpactoEnTesis[]
    } | null
    proximo?: { evento: EventoCatalizador; expectativas: number } | null
  }
  coste_oportunidad: CosteOportunidad
  faltan: { dato: string; seccion: string; motivo: string | null }[]
  generado_por: string
}

export interface CambioMetrica {
  clave: string
  etiqueta: string
  tipo: 'material' | 'dato_nuevo' | 'dato_perdido' | 'categorico' | 'no_comparable'
  antes: number | string | null
  ahora: number | string | null
  unidad?: string
  absoluto?: number
  relativo?: number | null
  direccion?: 'sube' | 'baja'
  umbral?: { tipo: string; valor: number }
  nota?: string
}

export interface ReglaQueCambio {
  regla: string
  texto: string
  antes: { resultado: string; papel: string; valor?: number; umbral?: number } | null
  ahora: { resultado: string; papel: string; valor?: number; umbral?: number } | null
}

export interface PuntoDeTesis {
  punto: string
  origen?: string
  tesis_id?: number | null
  disparador_id?: number | null
}

export interface CambiosAnalisis {
  primer_analisis?: boolean
  nota?: string
  categorias?: Record<string, CambioMetrica[]>
  /** Cada punto, con `disparador_id` y `tesis_id` (revisión 13); los que vienen
   *  de los resultados del trimestre, además, `origen: 'resultados'`. */
  tesis?: {
    confirmados: (PuntoDeTesis & { detalle?: string })[]
    deteriorados: (PuntoDeTesis & { detalle?: string })[]
    invalidaciones: (PuntoDeTesis & { detalle?: string })[]
    nuevos_riesgos: (PuntoDeTesis & { motivo?: string })[]
    estado: { antes: string | null; ahora: string | null }
  }
  decision?: {
    antes: string
    ahora: string
    cambio: boolean
    reglas_que_cambiaron: ReglaQueCambio[]
    papeles_que_cambiaron: { regla: string; texto: string; antes: string; ahora: string }[]
    explicacion: string[]
    /** Los de cada traza: con ellos se escribe cada lado de la explicación y de la fila de la puntuación. */
    umbrales_puntuacion_antes?: number[]
    umbrales_puntuacion_ahora?: number[]
  }
  materiales?: number
  irrelevantes?: number
  umbrales?: { version: string }
  contra?: { id: number; creado_en: string }
}

export interface AnalisisEmpresaResponse {
  cambios: CambiosAnalisis
  analisis: AnalisisEmpresa
  instantanea: { id: number; nueva: boolean; origen: string; creado_en: string } | null
  /** Por qué no se congeló aunque se pidiera (ninguna fuente conoce el símbolo). */
  sin_congelar?: string | null
  anterior: { id: number; creado_en: string; accion: string } | null
  /** El repaso del stop de esta posición, el de Inicio, Mi cartera y Explorar
   *  (el stop de CADA lote), fuera de `analisis`: es de ahora y no se congela.
   *  Sin posición abierta, `posiciones` vacío. Ausente en una respuesta anterior. */
  repaso?: RepasoDeCartera
}

export interface DecisionHistorica {
  id: number
  fecha: string
  creado_en: string | null
  origen: string
  accion: string
  precio: number | null
  moneda: string | null
  score: number | null
  reglas_version: string
  replay: boolean
  /** Los de su propia traza (con posición, solo el de vender); vacío si no la guardó. */
  umbrales_puntuacion?: number[]
}

export interface ReplayDecision {
  id: number
  fecha: string
  creado_en: string | null
  origen: string
  symbol: string
  accion: string
  esquema: number
  completo: boolean
  momento?: string
  secciones: Partial<AnalisisEmpresa> & Record<string, unknown>
  faltaban?: AnalisisEmpresa['faltan']
  no_congelado: string[]
  incompletas?: string[]
  nota?: string
  integridad: { huella_coincide: boolean; nota: string | null }
  proteccion_anticipacion?: {
    regla: string
    marcas_comprobadas: number
    retiradas_por_fecha_futura: string[]
    sin_fecha_verificable: string[]
    nota: string
  }
  reglas_version: string
  versiones?: { reglas: string; esquema: number; generado_por: string }
  /** `nota`: por qué no se pudo medir, o que se midió a través de un desdoblamiento. */
  resultados: { evaluado_en: string; dias: number; retorno_pct: number | null; estado: string; nota?: string | null }[]
}

export interface EventoCatalizador {
  id: number
  symbol: string
  tipo: string
  periodo: string | null
  periodo_fin: string | null
  fecha_prevista: string | null
  descripcion: string | null
  creado_en: string
  expectativas?: number
  reales?: number
}

export interface ComparacionMetrica {
  metrica: string
  etiqueta: string
  fuente_tipo: string
  fuente: string
  esperado: { valor: number | null; bajo: number | null; alto: number | null; operador: string | null }
  real: number | null
  unidad: string | null
  lectura: string
  sorpresa?: number
  tipo_sorpresa?: string
  motivo?: string
  /** La expectativa estimó otro trimestre que el del real: se enseña, pero sin
   *  lectura (`desconocido`), sin voto y fuera de la calibración. */
  periodo_distinto?: { estimado_fin: string; real_fin: string; real_periodo: string | null; motivo: string }
  /** «se desdobló 10×1 el…»: lo esperado va en la escala del BPA publicado. */
  desdoblamiento?: string
}

/** Un punto de la tesis frente al trimestre. `tesis_id` y `disparador_id` (el
 *  `id` de `tesis.disparadores` del análisis) dicen de qué tesis y de qué punto
 *  es: la vigilancia anual y el trimestre cruzan el mismo punto, y las reglas se
 *  capturan de todas las tesis del símbolo (revisión 13). Faltan en lecturas
 *  congeladas antes. */
export interface ImpactoEnTesis {
  punto: string
  estado: string
  metrica?: string | null
  real?: number | null
  umbral?: number | null
  operador?: string | null
  previo?: number | null
  motivo?: string
  tesis_id?: number | null
  disparador_id?: number | null
}

export interface LecturaEvento {
  evento: EventoCatalizador
  corte: string | null
  por_fuente: Record<string, ComparacionMetrica[]>
  excluidas_por_fecha: { metrica: string; fuente_tipo: string; fuente: string; motivo: string }[]
  guidance: string | null
  clasificacion: string
  a_favor: string[]
  en_contra: string[]
  parcial: boolean
  sin_resultado: string[]
  /** Métricas con real cuya única expectativa era de otro trimestre. */
  no_comparables?: string[]
  /** Resultados guardados de otro trimestre (antes del 10-Q): no cuentan. */
  reales_de_otro_trimestre?: { metrica: string; periodo: string | null; publicado: string | null }[]
  regla_clasificacion: string
  impacto_en_tesis: ImpactoEnTesis[]
  expectativas_por_fuente: Record<string, { metrica: string; fuente: string; valor: number | null; bajo: number | null; alto: number | null; operador: string | null; registrado_en: string; detalle: Record<string, unknown> | null }[]>
}

export interface CapturaExpectativas {
  registradas: unknown[]
  ya_existian: number
  sin_fuente: string[]
  fecha_prevista: string | null
  /** La que tenía el evento, si el calendario la ha movido. */
  fecha_anterior: string | null
  /** La fecha la escribió el usuario y el calendario dice otra: no se cambia, se dice. */
  aviso_fecha: string | null
}

export interface RegistroResultados {
  registrados: string[]
  /** Por qué no se ha registrado nada: el trimestre aún no está en EDGAR. */
  motivo?: string
  trimestre?: string | null
  /** Lo que se ha dejado para otra vez, y por qué (el BPA sin saber si hubo desdoblamiento). */
  pendiente?: string | null
}

export interface CalibracionExpectativas {
  por_fuente: Record<string, { total: { n: number; error_medio_abs?: number; sesgo?: number; cerca_pct?: number; suficiente?: boolean }; mejor_prevista: string | null; empresas_menos_previsibles: string[] }>
  pares: number
  nota: string
  /** Qué miden «Error medio» y «Cerca», con las tolerancias de las métricas que hay. */
  definiciones?: string
  /** Pares fuera porque la expectativa estimó otro trimestre que el del real. */
  excluidos_otro_trimestre?: number
}

export interface ContribucionPosicion {
  symbol: string
  sector: string | null
  industria: string | null
  moneda: string | null
  peso: number
  volatilidad: number
  marginal: number
  componente: number
  contribucion: number
  correlacion_con_cartera: number | null
  beta_a_la_cartera: number
  beta_mercado: number | null
  riesgo_por_peso: number | null
  cluster_nivel: string | null
}

export interface ContribucionAlRiesgo {
  disponible: boolean
  metodo?: string
  volatilidad_cartera_medida?: number
  posiciones: ContribucionPosicion[]
  desconocidas: { symbol: string; peso?: number | null; motivo: string }[]
  cobertura_peso?: number | null
  concentracion?: {
    top3_capital: { symbols: string[]; peso: number }
    top3_riesgo: { symbols: string[]; contribucion: number }
  }
  clusters?: { dimension: string; etiqueta: string; miembros: string[]; peso: number; contribucion: number; desconocidos: string[]; criterio: string }[]
  desde?: string
  hasta?: string
  nota?: string
  indice_beta?: string | null
  /** Ninguna posición abierta: no hay histórico que descargar. */
  sin_posiciones?: boolean
}

export interface SaldosEfectivo {
  saldos: { moneda: string; importe: number; as_of: string; nota: string | null }[]
  nota: string | null
}

// --- «Pregúntale a la IA» (`POST /api/ia/preguntar`) ---------------------------

/** Un bloque de lo ya calculado que se le pasa a la IA, con su fuente y su fecha. */
export interface DatoContextoIA {
  /** Interna: lista, cartera, mercado, ficha o criterios_etf. No se enseña. */
  clave: string
  titulo: string
  fuente: string
  /** ISO con zona; null en lo que no es un dato fechado (los umbrales de la app). */
  fecha: string | null
  estado: 'valido' | 'viejo'
  antiguedad_segundos: number | null
  nota: string | null
}

/** Lo que la app no tenía calculado: la IA no lo vio, y se le dijo que falta. */
export interface DatoAusenteIA {
  clave: string
  titulo: string
  motivo: string
}

/** `POST /api/ia/preguntar/coste`: lo que costaría y qué se le pasaría, sin llamar al modelo. */
export interface CostePreguntaIA {
  coste: CosteEstimado['coste']
  datos_usados: DatoContextoIA[]
  datos_ausentes: DatoAusenteIA[]
  max_caracteres: number
}

export interface RespuestaPreguntaIA {
  generado_por: 'ia'
  pregunta: string
  content_md: string
  model: string
  /** De una pregunta idéntica con los mismos datos: no se volvió a llamar al modelo. */
  cached: boolean
  creado_en: string | null
  coste: { tokens_entrada: number | null; tokens_salida: number | null; usd: number | null; nota: string }
  datos_usados: DatoContextoIA[]
  datos_ausentes: DatoAusenteIA[]
  aviso: string
}
