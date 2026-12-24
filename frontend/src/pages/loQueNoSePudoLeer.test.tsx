import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DashboardPage } from './DashboardPage'
import { EtfsPage } from './EtfsPage'
import { InicioPage } from './InicioPage'
import { MultifactorPage } from './MultifactorPage'
import { ScreenerPage } from './ScreenerPage'
import { SignalsPage } from './SignalsPage'

// Pantallas que callaban lo que el backend sí dice —de qué filtro es un resultado,
// qué falló y por qué, qué copia es vieja— o lo daban por mirado (revisión del 24
// dic). Las respuestas llevan la forma que sirve el backend.

afterEach(() => vi.unstubAllGlobals())

type Ruta = unknown | ((cuerpo: Record<string, unknown>) => unknown)
let peticiones: string[] = []

function servir(rutas: Record<string, Ruta>) {
  peticiones = []
  vi.stubGlobal(
    'fetch',
    vi.fn((e: RequestInfo | URL, opciones?: RequestInit) => {
      const url = String(e)
      peticiones.push(url)
      const r = rutas[url.split('?')[0]]
      if (r === undefined) return new Promise<Response>(() => undefined)
      const json = typeof r === 'function' ? (r as (c: unknown) => unknown)(opciones?.body ? JSON.parse(String(opciones.body)) : {}) : r
      return Promise.resolve(new Response(JSON.stringify(json)))
    }),
  )
}

let ubicacion = ''
function Ubicacion() {
  const l = useLocation()
  ubicacion = l.pathname + l.search
  return null
}
const pintar = (pagina: React.ReactNode, ruta = '/') =>
  render(
    <MemoryRouter initialEntries={[ruta]}>
      {pagina}
      <Ubicacion />
    </MemoryRouter>,
  )
const limpio = (s: string | null | undefined) => (s ?? '').replace(/\u00a0/g, ' ')
const pagina = () => limpio(document.body.textContent)
const veces = (ruta: string) => peticiones.filter((u) => u.split('?')[0] === ruta).length

// ---------------------------------------------------------------------------

const VALUE = { name: 'Value con balance sólido', logic_md: '', filters: { pe_ratio: { op: 'lte', value: 18 } } }
const DIVIDENDOS = { name: 'Dividendos sostenibles', logic_md: '', filters: { dividend_yield: { op: 'gte', value: 0.025 } } }
const fila = (symbol: string, metric: string) => ({
  symbol, passes: true, estado: 'pasa', checks: [{ metric, op: 'lte', value: 18, actual: 12, estado: 'pasa' }], metrics: {}, source: 'finnhub', cached: false,
})
const resultado = (x: object) => ({
  results: [], unavailable: [], passed: 0, no_pasan: 0, sin_comprobar: 0, evaluated: 0, note: '', ...x,
})

describe('Screener', () => {
  it('el resultado dice de qué filtro es, y avisa si ya se ha elegido otro', async () => {
    servir({
      '/api/screener/presets': { builtin: [VALUE, DIVIDENDOS], saved: [] },
      '/api/screener/run': (c: Record<string, object>) =>
        'pe_ratio' in c.filters
          ? resultado({ results: [fila('KO', 'pe_ratio')], passed: 1, evaluated: 3 })
          : resultado({ results: [fila('VZ', 'dividend_yield')], passed: 1, evaluated: 3 }),
    })
    pintar(<ScreenerPage incrustada />)
    fireEvent.click(await screen.findByRole('button', { name: 'Ejecutar screener' }))
    await screen.findByText('1 de 3 pasa el filtro «Value con balance sólido»')
    expect(pagina()).not.toContain('Este resultado es de')
    fireEvent.click(await screen.findByRole('button', { name: 'Dividendos sostenibles' }))
    expect(pagina()).toContain('Este resultado es de «Value con balance sólido»')
    expect(pagina()).toContain('para evaluar «Dividendos sostenibles»')
    fireEvent.click(screen.getByRole('button', { name: 'Ejecutar screener' }))
    await screen.findByText('1 de 3 pasa el filtro «Dividendos sostenibles»')
    expect(pagina()).not.toContain('Este resultado es de')
  })

  it('las que no se pudieron leer llevan su motivo; con ninguna evaluada no dice «0 de 0 pasan»', async () => {
    const motivo = 'Todas las fuentes fallaron para «fundamentales». Finnhub: HTTP 429.'
    servir({
      '/api/screener/presets': { builtin: [VALUE], saved: [] },
      '/api/screener/run': resultado({ unavailable: [{ symbol: 'AAPL', reason: motivo }, { symbol: 'MSFT', reason: motivo }] }),
    })
    pintar(<ScreenerPage incrustada />)
    fireEvent.click(await screen.findByRole('button', { name: 'Ejecutar screener' }))
    await screen.findByText('No se ha podido evaluar ninguna empresa')
    expect(pagina()).not.toContain('0 de 0')
    expect(pagina()).toContain(`AAPL, MSFT: ${motivo}`)
  })
})

// ---------------------------------------------------------------------------

const PESOS = { value: 0.25, quality: 0.25, momentum: 0.25, growth: 0.1, low_volatility: 0.1, size: 0.05 }
const HISTORIA = { medidas: 1, metricas: { roe: { disponible: true, percentil: 0.1, percentil_favorable: 0.1, actual: 0.1, mediana: 0.2, min: 0.1, max: 0.3 } }, ejercicios: 8, desde: 2017, hasta: 2024, deteriorandose: ['roe'], nota: 'n', avisos: [] }

function multifactor(n: number, conHistoria: number, x: object = {}) {
  return {
    ranking: Array.from({ length: n }, (_, i) => ({
      symbol: `S${i}`, name: `Empresa ${i}`, sector: 'Energy', puesto: i + 1, score: (n - i) / n, cobertura: 1,
      // Por tamaño, justo al revés.
      familias: { value: (n - i) / n, quality: null, momentum: null, growth: null, low_volatility: null, size: i / n },
      ...(i < conHistoria ? { historia: HISTORIA } : {}),
    })),
    sin_puntuar: [], pesos: PESOS, correlacion_familias: { pares: {}, solapamientos: [], nota: '' }, sectores: { Energy: n },
    sectores_sin_muestra: [], aviso_sectores: null, market_key: 'us_sp500', market_name: 'EE. UU. — S&P 500', evaluadas: n, sin_datos: [],
    pendientes: [], fallidas: [], cuentas_viejas: [], completo: true, nota_cobertura: 'Universo completo.', nota_coste: '', nota: '', advertencia: 'ADVERTENCIA', ...x,
  }
}
const META = { familias: {}, pesos_por_defecto: PESOS, markets: [{ key: 'us_sp500', name: 'EE. UU. — S&P 500' }, { key: 'canada', name: 'Canadá — cotizadas en EE. UU.' }] }

async function ejecutar(respuesta: object) {
  let cuerpo: Record<string, unknown> = {}
  servir({ '/api/screener/multifactor/meta': META, '/api/screener/multifactor': (c: Record<string, unknown>) => ((cuerpo = c), respuesta) })
  pintar(<MultifactorPage incrustada />)
  fireEvent.click(await screen.findByRole('button', { name: 'Ejecutar' }))
  await screen.findByText('ADVERTENCIA')
  return () => cuerpo
}
const filasDe = () => [...document.querySelectorAll('tbody tr')]

describe('Multifactor', () => {
  it('pide la historia de todas las filas que enseña y dice cuántas son de cuántas', async () => {
    const cuerpo = await ejecutar(multifactor(500, 40))
    expect(filasDe()).toHaveLength(40)
    expect(cuerpo().con_historia).toBe(40)
    expect(pagina()).toContain('Las 40 primeras de 500 empresas de EE. UU. — S&P 500')
  })

  it('una fila cuya historia no se pidió no dice «sin histórico», y se ve que falta', async () => {
    await ejecutar(multifactor(500, 40))
    expect(pagina()).not.toContain('historia sin mirar')
    fireEvent.change(document.getElementById('peso-size')!, { target: { value: '100' } })
    for (const k of ['value', 'quality', 'momentum', 'growth', 'low_volatility'])
      fireEvent.change(document.getElementById(`peso-${k}`)!, { target: { value: '0' } })
    expect(filasDe()[0].textContent).toContain('S499')
    expect(filasDe()[0].textContent).toContain('historia sin mirar')
    expect(pagina()).not.toContain('no hace falta recalcular')
    expect(pagina()).toContain('40 de las que se ven no traen su historia')
    fireEvent.click(filasDe()[0])
    expect(pagina()).not.toContain('Sin histórico anual suficiente')
    expect(pagina()).toContain('Su historia no se ha mirado con estos pesos')
  })

  it('al elegir otro mercado, avisa de que la tabla es del anterior', async () => {
    await ejecutar(multifactor(3, 3))
    expect(pagina()).not.toContain('Esta tabla es de')
    fireEvent.change(screen.getByLabelText('Mercado'), { target: { value: 'canada' } })
    expect(pagina()).toContain('Esta tabla es de EE. UU. — S&P 500')
  })

  it('con EDGAR caído enseña lo que dice el backend', async () => {
    await ejecutar(multifactor(3, 3, { completo: false, fallidas: ['S0', 'S1', 'S2'], nota_cobertura: 'EDGAR no responde ahora: 3 empresas van sin valor.' }))
    expect(screen.getByRole('alert').textContent).toBe('EDGAR no responde ahora: 3 empresas van sin valor.')
  })

  it('lo que EDGAR no tiene se dice también con el mercado completo, sin tono de alarma', async () => {
    // Canadá entera sin cuentas: «completo», cobertura 35 % y ni una palabra de por qué.
    const nota = 'Universo completo: 44 empresas evaluadas. 44 no las tiene EDGAR: van sin valor, calidad ni crecimiento.'
    await ejecutar(multifactor(3, 3, { nota_cobertura: nota }))
    expect(screen.getByText(nota).className).not.toMatch(/amber|sky/)
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

// ---------------------------------------------------------------------------

const etf = (symbol: string, x: object = {}) => ({
  symbol, name: symbol, category: 'c', expense_ratio: 0.001, aum: 1e9, dividend_yield: 0.01, currency: 'USD', top_holdings: [], sector_weights: {},
  composicion_error: null, source: 'yfinance', as_of: '2026-12-24T15:00:00Z', fetched_at: '2026-12-24T15:00:00Z', cached: false, estado: 'valido', ...x,
})
const RECO = { evaluados: [], recomendados: [], avisos: [], nota: '', aviso_solapamiento: '', errors: {} }

describe('ETFs', () => {
  it('dice por qué no hay composición, qué falló y qué pesos faltan', async () => {
    servir({
      '/api/etfs/compare/side-by-side': {
        etfs: [etf('GLD', { composicion_error: 'Yahoo no publica la composición de este fondo' })],
        overlaps: [{ a: 'VOO', b: 'IVV', overlap_weight: 0.1, desconocido: false, shared_count: 2, motivo: null, note: '',
          common_holdings: [{ symbol: 'A', weight_a: 0.1, weight_b: 0.1, min_weight: 0.1 }, { symbol: 'B', weight_a: null, weight_b: 0.1, min_weight: null }], pesos_desconocidos: ['B'] }],
        errors: { QQQ: 'Todas las fuentes fallaron para «composición del ETF». Yahoo Finance: 429 Too Many Requests.' },
        note: '',
      },
      '/api/etfs/recomendar': RECO,
    })
    pintar(<EtfsPage incrustada />, '/explorar?tipo=etfs&simbolos=GLD,QQQ')
    await screen.findByText('Comparador lado a lado')
    expect(pagina()).toContain('Yahoo no publica la composición de este fondo')
    expect(pagina()).toContain('QQQ: Todas las fuentes fallaron para «composición del ETF». Yahoo Finance: 429 Too Many Requests.')
    expect(pagina()).not.toContain('¿es un ETF')
    expect(pagina()).toContain('Sin contar B: la fuente no da su peso')
  })

  it('lo comparado va en la URL, para volver a ello desde una ficha, y se pide una sola vez', async () => {
    servir({ '/api/etfs/compare/side-by-side': { etfs: [etf('SPY')], overlaps: [], errors: {}, note: '' }, '/api/etfs/recomendar': RECO })
    pintar(<EtfsPage incrustada />, '/explorar?tipo=etfs')
    fireEvent.change(screen.getByLabelText(/ETFs a comparar/), { target: { value: 'spy, qqq' } })
    fireEvent.click(screen.getByRole('button', { name: 'Analizar y recomendar' }))
    await screen.findByText('Comparador lado a lado')
    expect(ubicacion).toBe('/explorar?tipo=etfs&simbolos=SPY%2CQQQ')
    expect(veces('/api/etfs/compare/side-by-side')).toBe(1)
  })
})

// ---------------------------------------------------------------------------

const cotizacion = (cambio: number, viejo: boolean) => ({
  symbol: 'x', price: 500, change_pct: cambio, currency: 'USD', source: 'finnhub', as_of: '2026-12-24T14:40:00Z', fetched_at: '2026-12-24T14:40:00Z',
  cached: true, ...(viejo ? { estado: 'viejo', antiguedad_segundos: 1700, aviso: 'Dato viejo' } : { estado: 'valido' }),
})

describe('Inicio: el mercado', () => {
  it('un índice viejo o sin dato lo dice, y los sectores llevan fuente y fecha', async () => {
    servir({
      '/api/market/overview': { indices: [
        { symbol: 'SPY', label: 'S&P 500 (SPY)', quote: cotizacion(2.4, true) }, { symbol: 'QQQ', label: 'Nasdaq 100 (QQQ)', quote: cotizacion(1, false) },
        { symbol: '^VIX', label: 'VIX', quote: null }] },
      '/api/market/sectors': { sectors: [
        { symbol: 'XLK', label: 'Tecnología', change_pct: 3.9, quote: cotizacion(3.9, true) }, { symbol: 'XLV', label: 'Salud', change_pct: null, quote: null },
        { symbol: 'XLE', label: 'Energía', change_pct: -0.4, quote: cotizacion(-0.4, false) }] },
    })
    pintar(<InicioPage />)
    const mercado = screen.getByRole('region', { name: 'El mercado hoy' })
    await within(mercado).findByText('S&P 500 (SPY)')
    await within(mercado).findByText(/Sector que más sube/)
    const texto = limpio(mercado.textContent)
    expect(texto).toContain('S&P 500 (SPY): DATO VIEJO · Finnhub · hace 28 min')
    expect(texto).toContain('Sin dato (ninguna fuente dio precio): VIX.')
    expect(texto).toContain('Tecnología: DATO VIEJO · Finnhub · hace 28 min')
    // La de los índices y la de los sectores.
    expect(texto.match(/Finnhub · dato del 24 dic 2026, 09:40 ET/g)).toHaveLength(2)
  })
})

describe('Inicio: los resultados de tu cartera', () => {
  const calendario = (x: object) => ({ events: [], total: 0, tuyos: [], sin_cubrir: [], error: null, ...x })
  const proximos = async (x: object) => {
    servir({ '/api/market/calendar': calendario(x) })
    pintar(<InicioPage />)
    const region = screen.getByRole('region', { name: 'Próximos días' })
    await waitFor(() => expect(region.textContent).not.toContain('Cargando'))
    return limpio(region.textContent)
  }

  it('salen los que el backend reconoce como tuyos, sin esperar a la cartera', async () => {
    expect(await proximos({ tuyos: [{ symbol: 'BRK-B', date: '2026-12-28' }], total: 900 })).toContain('BRK-B presenta resultados el 28 dic 2026')
  })

  it('de una que el calendario no cubre no dice que no presente', async () => {
    const texto = await proximos({ sin_cubrir: ['SHOP.TO'] })
    expect(texto).toContain('ninguna empresa de tu cartera presenta cuentas')
    expect(texto).toContain('De SHOP.TO no se sabe')
  })

  it('una respuesta que no dice cuáles son tuyas no es «ninguna»', async () => {
    expect(await proximos({ tuyos: undefined })).not.toContain('ninguna empresa de tu cartera')
  })
})

// ---------------------------------------------------------------------------

describe('Mercado: curva y macro', () => {
  const curva = (x: object) => ({ curve: [{ tenor: '1M', series_id: 'a', value: null, ts: null }, { tenor: '2A', series_id: 'b', value: 4, ts: '2026-12-22' }, { tenor: '10A', series_id: 'c', value: 4.2, ts: '2026-12-21' }],
    spread_10y_2y: null, spread_series: [], note: '', source: 'fred', error: null, aviso: null, ...x })
  const macro = (x: object) => ({ indicators: [{ series_id: 'u', label: 'Desempleo', value: 4.1, ts: '2026-11-01' }], source: 'fred', error: null, aviso: null, ...x })
  const seccion = (titulo: RegExp) => screen.getByRole('heading', { name: titulo }).parentElement!

  it('con FRED caído (un 200 con `error`) se dice y se puede reintentar', async () => {
    const error = 'Todas las fuentes fallaron para «dato macroeconómico». FRED: HTTP 503.'
    servir({ '/api/market/yield-curve': curva({ error }), '/api/market/macro': macro({ error }) })
    pintar(<DashboardPage />)
    for (const t of [/^Curva/, /^Macro/]) {
      const s = seccion(t)
      expect(limpio((await within(s).findByRole('alert')).textContent)).toContain('FRED: HTTP 503')
      expect(within(s).getByRole('button', { name: 'Reintentar' })).toBeInTheDocument()
      expect(s.textContent).not.toContain('—')
    }
  })

  it('con alguna serie sin leer, enseña las demás, el aviso y la fecha del último dato', async () => {
    servir({ '/api/market/yield-curve': curva({ aviso: 'Sin leer: 1M.' }), '/api/market/macro': macro({ aviso: 'FRED no responde ahora: es la última copia guardada, de hace 30 h.' }) })
    pintar(<DashboardPage />)
    await within(seccion(/^Curva/)).findByText('Sin leer: 1M.')
    expect(limpio(seccion(/^Curva/).textContent)).toContain('FRED · último dato del 22 dic 2026')
    expect(await within(seccion(/^Macro/)).findByText(/última copia guardada/)).toBeInTheDocument()
    expect(limpio(seccion(/^Macro/).textContent)).toContain('4,1 %')
  })
})

// ---------------------------------------------------------------------------

describe('Señales', () => {
  const estado = (x: object) => ({ confianza: 'sin_calibrar', vigente: false, frase: 'ANTES', diferencias: ['x'], guardado_en: '2026-10-20T10:00:00Z', como_ejecutar: 'c', ...x })
  const BACKTEST = {
    n_operaciones: 45, fiable: true, esperanza_pct: -1, ventaja_pct: -2, referencia_pct: 1, tasa_acierto: 0.4, tasa_acierto_ic: [0.3, 0.5], media_ganadora_pct: 5,
    media_perdedora_pct: -5, racha_perdedora: 6, salidas: { objetivo: 1, stop: 1, plazo: 1 }, coste_total_por_operacion_pct: 0.2, coste_por_lado_pct: 0.1, universo: ['A'],
    periodo: { desde: '2019-01-01', hasta: '2024-01-01' }, comparativa_sin_filtro_tendencia: { n_operaciones: 0 }, veredicto: 'PIERDEN DINERO', sesgo_supervivencia: '', distribucion: null,
  }

  it('tras «Validar reglas» el panel de arriba dice lo nuevo, y cambiar de pestaña no borra nada', async () => {
    let guardado = false
    servir({
      '/api/signals/universes': { universes: [], note: '' },
      '/api/signals/rule-backtest/estado': () => (guardado ? estado({ confianza: 'refutada', vigente: true, frase: 'AHORA', diferencias: [] }) : estado({})),
      '/api/signals/rule-backtest': () => ((guardado = true), BACKTEST),
    })
    pintar(<SignalsPage />)
    await screen.findByText(/ANTES/)
    fireEvent.click(screen.getByRole('button', { name: 'Universo propio' }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'KO, PEP, MO' } })
    fireEvent.click(screen.getByRole('button', { name: /^Validar reglas/ }))
    await screen.findByText('PIERDEN DINERO')
    expect(await screen.findByText(/AHORA/)).toBeInTheDocument()
    expect(screen.queryByText(/ANTES/)).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Descubrir automáticamente' }))
    expect(screen.queryByRole('textbox')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Universo propio' }))
    expect(screen.getByText('PIERDEN DINERO')).toBeVisible()
    expect(screen.getByRole<HTMLTextAreaElement>('textbox').value).toBe('KO, PEP, MO')
  })

  it('las que se quedan sin datos llevan su motivo', async () => {
    servir({
      '/api/signals/universes': { universes: [], note: '' },
      '/api/signals/rule-backtest/estado': estado({}),
      '/api/signals/score': { signals: [], unavailable: [{ symbol: 'AAPL', reason: 'sin cuota en las fuentes de fundamentales' }], universe_size: 0, calibrated: true, label_thresholds: {}, note: '', disclaimer: '' },
    })
    pintar(<SignalsPage />)
    fireEvent.click(screen.getByRole('button', { name: 'Universo propio' }))
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Puntuar universo' })))
    await waitFor(() => expect(pagina()).toContain('AAPL: sin cuota en las fuentes de fundamentales'))
  })
})
