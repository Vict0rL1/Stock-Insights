import type {
  AnalisisEmpresaResponse,
  CalibracionExpectativas,
  CapturaExpectativas,
  CalidadBeneficios,
  CambiosAnalisis,
  ContribucionAlRiesgo,
  DecisionHistorica,
  EventoCatalizador,
  LecturaEvento,
  RegistroResultados,
  ReplayDecision,
  SaldosEfectivo,
  CalendarioMercado,
  EtfComparison,
  EtfData,
  EtfRecommendation,
  FilterSpec,
  Interpretation,
  NewsFeed,
  BacktestResponse,
  DeepDiveNarrative,
  DeepDiveReport,
  Portfolio,
  PriceAlert,
  QuantSignal,
  EstadoReglas,
  RuleBacktestResponse,
  ScanResponse,
  ScreenerPreset,
  UniverseInfo,
  Vigilancia,
  SignalExplanation,
  SignalResponse,
  ScreenResult,
  MultifactorMeta,
  MultifactorResult,
  AnalisisResponse,
  CosteEstimado,
  EarningsDisponibles,
  EarningsHistorial,
  Valoracion,
  SupuestosEscenario,
  VigilanciaResponse,
  DisparadorVigilado,
  MetricasVigilables,
  DecisionesResponse,
  DecisionRegistrada,
  SinTesisResponse,
  ThesisRecord,
  TodayResponse,
  TrackRecord,
  UniversesMeta,
  WatchlistItem,
  FilingsResponse,
  Financials,
  Fundamentals,
  Health,
  History,
  HistoryRange,
  IndexEntry,
  Macro,
  MarketInfo,
  PeersResponse,
  Profile,
  LlmStatus,
  ProviderUsage,
  Quote,
  HistorialDeCartera,
  RiesgoDeCartera,
  SeñalesDeOpciones,
  RiskResponse,
  SectorEntry,
  YieldCurve,
  CostePreguntaIA,
  RespuestaPreguntaIA,
  ComparacionResult,
  CosteDeComparar,
  PosicionNueva,
  PosicionCreada,
  VentaAnotada,
} from './types'
import { textoDeRechazo } from '../lib/validacion'

/** Un error de validación de FastAPI (un 422 cuyo `detail` es una lista): qué
 *  campo (`loc`), qué límite (`ctx`) y lo que llegó (`input`). */
export interface ErrorDeValidacion {
  loc: (string | number)[]
  type: string
  msg: string
  input?: unknown
  ctx?: Record<string, unknown>
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    /** Los errores de validación, si el `detail` venía en lista: lo enviado no
     *  cabe en el contrato. `null` si el backend explicó el error con su propio
     *  texto (un dato que falta, un recurso que no existe). */
    public validacion: ErrorDeValidacion[] | null = null,
    /** En un 422 de un dato que falta, qué campo del cuerpo no trae el filing
     *  (`net_debt`, `base_fcf`, `shares_outstanding`; cabecera `X-Dato-Que-Falta`
     *  del módulo de valoración). Sin él, la ayuda del campo vacío de la deuda
     *  decía «la del filing» junto al 422 que decía que no la trae (revisión 15,
     *  H8). */
    public datoQueFalta: string | null = null,
    /** El `codigo` del cuerpo, si el backend le puso uno para distinguirlo de los
     *  demás errores del mismo estado («posicion_duplicada» entre los 409): la
     *  pantalla puede ofrecer la salida sin leer la frase (24 dic). */
    public codigo: string | null = null,
  ) {
    super(message)
  }
}

/** El `codigo` del 409 de una compra igual a otra recién anotada. */
export const POSICION_DUPLICADA = 'posicion_duplicada'

/** La cabecera con que el módulo de valoración dice qué dato no trae el filing. */
export const CABECERA_DATO_QUE_FALTA = 'X-Dato-Que-Falta'

/** Un 422 con texto propio del backend: el filing no trae un dato sin el que no
 *  se puede calcular («escribe la deuda neta»). Un 422 de validación es otra
 *  cosa, un error de lo enviado, y contarlo como dato que falta abría «Tus
 *  entradas» del DCF como si faltara la deuda (revisión 14, H3). */
export function faltaUnDato(e: unknown): e is ApiError {
  return e instanceof ApiError && e.status === 422 && e.validacion === null
}

// Sin límite, una petición que se queda colgada deja la vista cargando para
// siempre y parece que la app no arranca. Con límite, al menos se puede decir
// qué pasó. La lista diaria pide un margen mucho mayor: su primera pasada
// descarga fundamentales de verdad y tarda.
const DEFAULT_TIMEOUT_MS = 30_000
export const SCAN_TIMEOUT_MS = 300_000

/** El `detail` de FastAPI, legible. En los 422 de validación es una LISTA de
 *  errores, y antes se mostraba solo «Error HTTP 422»: mensajes como «el stop
 *  tiene que estar por debajo del coste» no llegaban nunca a la pantalla. Los de
 *  Pydantic se traducen (`lib/validacion.ts`): salían en inglés y sin el campo. */
function textoDeError(detail: unknown): string | null {
  if (typeof detail === 'string') return detail
  if (esValidacion(detail)) return textoDeRechazo(detail)
  return null
}

function esValidacion(detail: unknown): detail is ErrorDeValidacion[] {
  return (
    Array.isArray(detail) &&
    detail.length > 0 &&
    detail.every((e) => e !== null && typeof e === 'object' && 'msg' in e && 'type' in e && Array.isArray((e as { loc?: unknown }).loc))
  )
}

async function fetchJson<T>(path: string, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<T> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  let resp: Response
  try {
    resp = await fetch(path, { signal: controller.signal })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new ApiError(
        408,
        `La petición superó ${Math.round(timeoutMs / 1000)} s sin responder. ` +
          'Si es la primera carga del día puede seguir trabajando en segundo ' +
          'plano: espera un poco y vuelve a intentarlo.',
      )
    }
    throw sinConexion(err)
  } finally {
    clearTimeout(timer)
  }
  if (!resp.ok) throw await errorDe(resp)
  return resp.json() as Promise<T>
}

/** Sin servidor que responda, `fetch` lanza un `TypeError` del navegador
 *  («Failed to fetch»), y llegaba tal cual a frases como «No se pudo borrar la
 *  tesis: Failed to fetch» (segunda revisión del 2.1). */
function sinConexion(err: unknown): unknown {
  if (err instanceof TypeError) {
    return new ApiError(0, 'No se pudo conectar con la app: ¿está arrancado el servidor (./start.sh)?')
  }
  return err
}

/** `fetch` con el fallo de red dicho en español. */
async function conectar(path: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(path, init)
  } catch (err) {
    throw sinConexion(err)
  }
}

/** El error de una respuesta: el `detail` del backend como motivo o, si el
 *  cuerpo no es JSON, el código HTTP. Antes, tres copias de lo mismo. */
async function errorDe(resp: Response): Promise<ApiError> {
  const generico = `Error HTTP ${resp.status}`
  let detail: unknown
  let codigo: unknown
  try {
    const cuerpo = (await resp.json()) as { detail?: unknown; codigo?: unknown }
    detail = cuerpo.detail
    codigo = cuerpo.codigo
    // eslint-disable-next-line no-restricted-syntax -- un cuerpo que no es JSON no es otro fallo: el fallo es el código HTTP, y se lanza igual.
  } catch {
    return new ApiError(resp.status, generico)
  }
  return new ApiError(
    resp.status,
    textoDeError(detail) ?? generico,
    Array.isArray(detail) ? (detail as ErrorDeValidacion[]) : null,
    resp.headers.get(CABECERA_DATO_QUE_FALTA),
    typeof codigo === 'string' ? codigo : null,
  )
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const resp = await conectar(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!resp.ok) throw await errorDe(resp)
  return resp.json() as Promise<T>
}

async function patchJson<T>(path: string, body: unknown): Promise<T> {
  const resp = await conectar(path, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!resp.ok) throw await errorDe(resp)
  return resp.json() as Promise<T>
}

async function deleteJson<T>(path: string): Promise<T> {
  const resp = await conectar(path, { method: 'DELETE' })
  if (!resp.ok) throw await errorDe(resp)
  return resp.json() as Promise<T>
}

export const api = {
  // Evolución: análisis congelable, replay, expectativas, calidad, riesgo, coste de oportunidad
  analisisEmpresa: (symbol: string, tipoImpositivo?: number | null) =>
    fetchJson<AnalisisEmpresaResponse>(
      `/api/empresa/${encodeURIComponent(symbol)}/analisis${tipoImpositivo != null ? `?tipo_impositivo=${tipoImpositivo}` : ''}`,
      120_000,
    ),
  /** El mismo análisis, SIN congelar instantánea: lo que la ficha enseña al
   *  abrirse («Qué dice la app»). Abrir una ficha es leer, no escribir: con el
   *  de arriba cada visita guardaría una instantánea inmutable. Congela solo
   *  «Qué cambió», al abrirlo. */
  leerAnalisisEmpresa: (symbol: string) =>
    fetchJson<AnalisisEmpresaResponse>(`/api/empresa/${encodeURIComponent(symbol)}/analisis?congelar=false`, 120_000),
  historialEmpresa: (symbol: string) =>
    fetchJson<{
      symbol: string
      decisiones: DecisionHistorica[]
      thresholds: { favorable: number; desfavorable: number }
      reglas_version_actual: string
    }>(
      `/api/empresa/${encodeURIComponent(symbol)}/historial`,
    ),
  replay: (id: number) => fetchJson<ReplayDecision>(`/api/snapshots/${id}/replay`),
  calidad: (symbol: string) => fetchJson<CalidadBeneficios & { symbol: string }>(`/api/empresa/${encodeURIComponent(symbol)}/calidad`),
  resumenCambiosIa: (symbol: string, cambios: CambiosAnalisis) =>
    postJson<{ generado_por: 'ia'; content_md: string; model: string; aviso: string }>(
      `/api/empresa/${encodeURIComponent(symbol)}/cambios/resumen-ia`,
      cambios,
    ),
  eventos: (symbol: string) =>
    fetchJson<{ eventos: EventoCatalizador[] }>(`/api/expectativas/eventos?symbol=${encodeURIComponent(symbol)}`),
  evento: (id: number) => fetchJson<LecturaEvento>(`/api/expectativas/eventos/${id}`),
  prepararResultados: (symbol: string) =>
    postJson<{ evento: EventoCatalizador; captura: CapturaExpectativas; creado: boolean }>(
      `/api/expectativas/${encodeURIComponent(symbol)}/proximos-resultados`,
      {},
    ),
  capturarExpectativas: (id: number) =>
    postJson<CapturaExpectativas>(`/api/expectativas/eventos/${id}/capturar`, {}),
  registrarResultados: (id: number) =>
    postJson<RegistroResultados>(`/api/expectativas/eventos/${id}/resultados`, {}),
  calibracion: (symbol?: string) =>
    fetchJson<CalibracionExpectativas>(`/api/expectativas/calibracion${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ''}`),
  contribucion: (descargar: boolean) =>
    fetchJson<ContribucionAlRiesgo>(`/api/portfolio/contribucion?descargar=${descargar}`, 120_000),
  efectivo: () => fetchJson<SaldosEfectivo>('/api/portfolio/efectivo'),
  anotarEfectivo: (body: { moneda: string; importe: number; as_of?: string; nota?: string }) =>
    postJson<{ id: number }>('/api/portfolio/efectivo', body),
  quote: (symbol: string) => fetchJson<Quote>(`/api/stocks/${encodeURIComponent(symbol)}/quote`),
  profile: (symbol: string) => fetchJson<Profile>(`/api/stocks/${encodeURIComponent(symbol)}/profile`),
  fundamentals: (symbol: string) =>
    fetchJson<Fundamentals>(`/api/stocks/${encodeURIComponent(symbol)}/fundamentals`),
  history: (symbol: string, range: HistoryRange) =>
    fetchJson<History>(`/api/stocks/${encodeURIComponent(symbol)}/history?range=${range}`),
  usage: () => fetchJson<ProviderUsage[]>('/api/meta/usage'),
  llmStatus: () => fetchJson<LlmStatus>('/api/meta/llm'),
  // Fase 2
  financials: (symbol: string) => fetchJson<Financials>(`/api/stocks/${encodeURIComponent(symbol)}/financials`),
  health: (symbol: string) => fetchJson<Health>(`/api/stocks/${encodeURIComponent(symbol)}/health`),
  peers: (symbol: string) => fetchJson<PeersResponse>(`/api/stocks/${encodeURIComponent(symbol)}/peers`),
  risk: (symbol: string) => fetchJson<RiskResponse>(`/api/stocks/${encodeURIComponent(symbol)}/risk`),
  filings: (symbol: string) => fetchJson<FilingsResponse>(`/api/stocks/${encodeURIComponent(symbol)}/filings`),
  news: (symbol: string | null, days = 7) =>
    fetchJson<NewsFeed>(
      `/api/news?days=${days}${symbol ? `&symbol=${encodeURIComponent(symbol)}` : ''}`,
    ),
  interpretNews: (body: { headline: string; summary: string | null; symbol: string | null }) =>
    postJson<Interpretation>('/api/news/interpret', body),
  // Fase 4
  etf: (symbol: string) => fetchJson<EtfData>(`/api/etfs/${encodeURIComponent(symbol)}`),
  recomendarEtfs: (symbols: string[]) =>
    fetchJson<EtfRecommendation>(
      `/api/etfs/recomendar?symbols=${encodeURIComponent(symbols.join(','))}`,
    ),
  compareEtfs: (symbols: string[]) =>
    fetchJson<EtfComparison>(
      `/api/etfs/compare/side-by-side?symbols=${encodeURIComponent(symbols.join(','))}`,
    ),
  screenerPresets: () =>
    fetchJson<{ builtin: ScreenerPreset[]; saved: ScreenerPreset[] }>('/api/screener/presets'),
  savePreset: (body: { name: string; logic_md: string | null; filters: Record<string, FilterSpec> }) =>
    postJson<{ id: number; name: string }>('/api/screener/presets', body),
  runScreen: (body: { symbols: string[]; filters: Record<string, FilterSpec> }) =>
    postJson<ScreenResult>('/api/screener/run', body),
  multifactorMeta: () =>
    fetchJson<MultifactorMeta>('/api/screener/multifactor/meta'),
  runMultifactor: (body: {
    market: string
    weights?: Record<string, number>
    con_historia?: number
    budget?: number
  }) => postJson<MultifactorResult>('/api/screener/multifactor', body),
  earningsDisponibles: (symbol: string) =>
    fetchJson<EarningsDisponibles>(`/api/earnings/${encodeURIComponent(symbol)}/disponibles`),
  earningsCoste: (symbol: string, accession?: string) =>
    fetchJson<CosteEstimado>(
      `/api/earnings/${encodeURIComponent(symbol)}/coste` +
        (accession ? `?accession_no=${encodeURIComponent(accession)}` : ''),
    ),
  analizarEarnings: (symbol: string, body: { accession_no?: string; comparar?: boolean }) =>
    postJson<AnalisisResponse>(`/api/earnings/${encodeURIComponent(symbol)}/analizar`, body),
  earningsHistorial: (symbol: string) =>
    fetchJson<EarningsHistorial>(`/api/earnings/${encodeURIComponent(symbol)}`),
  /** Con qué reporte se compararía uno ya analizado y cuánto costaría, sin gastar nada. */
  costeDeComparar: (symbol: string, accession: string) =>
    fetchJson<CosteDeComparar>(
      `/api/earnings/${encodeURIComponent(symbol)}/comparar?accession_no=${encodeURIComponent(accession)}`,
    ),
  /** Compara dos reportes ya analizados, sin releer ni repagar ninguno. */
  compararEarnings: (symbol: string, accession: string) =>
    postJson<ComparacionResult>(`/api/earnings/${encodeURIComponent(symbol)}/comparar`, { accession_no: accession }),
  // El único DCF (ítem 3.3): el módulo, la pestaña Valoración de la ficha y el
  // informe. Las entradas que mandes sustituyen a las del filing; sin ellas, las
  // del filing (`/api/stocks/{s}/valuation/{defaults,dcf}` son alias obsoletos).
  // Los escenarios que no mandes los propone el backend con esas entradas.
  valorar: (
    symbol: string,
    body: {
      escenarios?: Record<string, SupuestosEscenario>
      years?: number
      base_fcf?: number
      net_debt?: number
      shares_outstanding?: number
    } = {},
  ) => postJson<Valoracion>(`/api/valuation/${encodeURIComponent(symbol)}`, body),
  vigilancia: () => fetchJson<VigilanciaResponse>('/api/theses/vigilancia'),
  metricasVigilables: () =>
    fetchJson<MetricasVigilables>('/api/theses/vigilancia/metricas'),
  addTrigger: (
    thesisId: number,
    body: { kind: string; descripcion: string; config: Record<string, unknown> },
  ) => postJson<{ id: number }>(`/api/theses/${thesisId}/triggers`, body),
  deleteTrigger: (id: number) =>
    deleteJson<{ deleted: number }>(`/api/theses/triggers/${id}`),
  /** Confirma en qué unidad se escribió un punto viejo en «veces» sin borrarlo:
   *  conserva su fecha y sigue en las reconstrucciones de antes (decisión de
   *  Victor, 30 nov). «guardado»: el umbral tal cual; «escrito»: ×100. */
  confirmarUnidad: (id: number, lectura: 'guardado' | 'escrito') =>
    patchJson<DisparadorVigilado>(`/api/theses/triggers/${id}/unidad`, { lectura }),
  decisiones: (symbol?: string) =>
    fetchJson<DecisionesResponse>(
      '/api/theses/decisiones' + (symbol ? `?symbol=${encodeURIComponent(symbol)}` : ''),
    ),
  registrarDecision: (body: {
    symbol: string
    accion: string
    razonamiento: string
    thesis_id?: number | null
    quantity?: number | null
  }) => postJson<DecisionRegistrada>('/api/theses/decisiones', body),
  sinTesis: () => fetchJson<SinTesisResponse>('/api/theses/sin-tesis'),
  // Fase 5
  watchlist: () => fetchJson<{ name: string; items: WatchlistItem[] }>('/api/watchlist'),
  addToWatchlist: (body: { symbol: string; notes: string | null }) =>
    postJson<{ id: number; symbol: string }>('/api/watchlist', body),
  removeFromWatchlist: (id: number) => deleteJson<{ deleted: number }>(`/api/watchlist/${id}`),
  portfolio: () => fetchJson<Portfolio>('/api/portfolio'),
  // `descargar` distingue abrir la pantalla (que puede costar una llamada por
  // posición, una vez por semana) de refrescarla (que no debería costar nada).
  historialDeCartera: (descargar: boolean) =>
    fetchJson<HistorialDeCartera>(`/api/portfolio/historial?descargar=${descargar}`),
  riesgoDeCartera: (descargar: boolean) =>
    fetchJson<RiesgoDeCartera>(`/api/portfolio/riesgo?descargar=${descargar}`),
  addPosition: (body: PosicionNueva) => postJson<PosicionCreada>('/api/portfolio/positions', body),
  /** Fija o SUBE el stop de una posición abierta. Bajarlo lo rechaza el servidor. */
  fijarStop: (id: number, stop: number) =>
    postJson<{ id: number; stop: number; anterior: number | null }>(
      `/api/portfolio/positions/${id}/stop`,
      { stop },
    ),
  /** Anota una venta: el lote entero o, con `quantity`, una parte (el resto sigue abierto). */
  closePosition: (id: number, venta: { exit_price: number; quantity?: number; closed_at?: string }) =>
    postJson<VentaAnotada>(`/api/portfolio/positions/${id}/close`, venta),
  /** Quita un lote anotado por error, abierto o cerrado: no es una venta. */
  deletePosition: (id: number) =>
    deleteJson<{ deleted: number }>(`/api/portfolio/positions/${id}`),
  alerts: () =>
    fetchJson<{ alerts: PriceAlert[]; vigilancia: Vigilancia }>('/api/portfolio/alerts'),
  addAlert: (body: { symbol: string; op: 'lt' | 'gt'; price: number }) =>
    // `duplicada`: ya la tenías. `rearmada`: además había saltado, y vuelve a vigilar.
    postJson<{ id: number; duplicada: boolean; rearmada: boolean }>('/api/portfolio/alerts', body),
  deleteAlert: (id: number) => deleteJson<{ deleted: number }>(`/api/portfolio/alerts/${id}`),
  theses: () => fetchJson<{ theses: ThesisRecord[] }>('/api/theses'),
  createThesis: (body: {
    symbol: string
    title: string
    body_md: string
    invalidation_criteria: string | null
  }) => postJson<{ id: number }>('/api/theses', body),
  deleteThesis: (id: number) => deleteJson<{ deleted: number }>(`/api/theses/${id}`),
  addScenario: (
    thesisId: number,
    body: {
      kind: 'bear' | 'base' | 'bull'
      assumptions: Record<string, number>
      value_mid: number | null
    },
  ) =>
    postJson<{ id: number; price_at_creation: number | null; warning: string | null }>(
      `/api/theses/${thesisId}/scenarios`,
      body,
    ),
  trackRecord: () => fetchJson<TrackRecord>('/api/theses/track-record'),
  // Informe de analista
  deepDive: (symbol: string, years = 10) =>
    fetchJson<DeepDiveReport>(`/api/deep-dive/${encodeURIComponent(symbol)}?history_years=${years}`),
  deepDiveNarrative: (symbol: string, report: DeepDiveReport) =>
    postJson<DeepDiveNarrative>(`/api/deep-dive/${encodeURIComponent(symbol)}/narrative`, report),
  // Motor de señales cuantitativas
  markets: () =>
    fetchJson<{ markets: MarketInfo[]; meta: UniversesMeta }>('/api/signals/markets'),
  today: (market: string, refresh = false, budget?: number) =>
    fetchJson<TodayResponse>(
      `/api/signals/today?market=${encodeURIComponent(market)}${
        refresh ? '&refresh=true' : ''
      }${budget === undefined ? '' : `&budget=${budget}`}`,
      SCAN_TIMEOUT_MS,
    ),
  /** La lista guardada al momento, sin calcular nada: la vigente o, si caducó, la
   *  última (`estado: 'viejo'`, con `antiguedad_segundos`). 404 si no hay ninguna.
   *  Con el límite corto de siempre: no descarga nada, y si tarda es que algo va mal. */
  todayGuardada: (market: string) =>
    fetchJson<TodayResponse>(`/api/signals/today?market=${encodeURIComponent(market)}&vencida=aceptar`),
  universes: () =>
    fetchJson<{ universes: UniverseInfo[]; note: string }>('/api/signals/universes'),
  scanUniverse: (universe: string, topN: number) =>
    postJson<ScanResponse>('/api/signals/scan', { universe, top_n: topN }),
  scoreSignals: (symbols: string[], useNews: boolean) =>
    postJson<SignalResponse>('/api/signals/score', { symbols, use_news: useNews }),
  runBacktest: (symbols: string[], horizonMonths: number, years: number) =>
    postJson<BacktestResponse>('/api/signals/backtest', {
      symbols,
      horizon_months: horizonMonths,
      years,
    }),
  runRuleBacktest: (symbols: string[], years: number, conDivisa: boolean) =>
    postJson<RuleBacktestResponse>('/api/signals/rule-backtest', {
      symbols,
      years,
      con_divisa: conDivisa,
    }),
  /** El backtest de reglas guardado que vale hoy: calibradas, refutadas o sin
   *  calibrar, y por qué (también si se midió con la regla anterior). */
  estadoReglas: (clase: 'accion' | 'cripto' = 'accion') =>
    fetchJson<EstadoReglas>(`/api/signals/rule-backtest/estado?clase=${encodeURIComponent(clase)}`),
  explainSignal: (symbol: string, signal: QuantSignal) =>
    postJson<SignalExplanation>(`/api/signals/${encodeURIComponent(symbol)}/explain`, {
      signal,
      context: signal.context,
    }),
  opciones: (symbol: string) =>
    fetchJson<SeñalesDeOpciones>(`/api/options/${encodeURIComponent(symbol)}`),
  marketOverview: () => fetchJson<{ indices: IndexEntry[] }>('/api/market/overview'),
  marketSectors: () => fetchJson<{ sectors: SectorEntry[]; note: string }>('/api/market/sectors'),
  yieldCurve: () => fetchJson<YieldCurve>('/api/market/yield-curve'),
  macro: () => fetchJson<Macro>('/api/market/macro'),
  calendar: () => fetchJson<CalendarioMercado>('/api/market/calendar'),
  // «Pregúntale a la IA»: el coste antes de enviar (sin llamar al modelo) y la pregunta.
  costePreguntaIA: (body: { pregunta?: string; mercado?: string; simbolo?: string }) =>
    postJson<CostePreguntaIA>('/api/ia/preguntar/coste', body),
  preguntarIA: (body: { pregunta: string; mercado?: string; simbolo?: string }) =>
    postJson<RespuestaPreguntaIA>('/api/ia/preguntar', body),
}
