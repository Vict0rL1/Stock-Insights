/**
 * Ítem 2.1: un fallo de carga se dice como fallo, con su motivo, y nunca como
 * «no hay». Parte de la respuesta REAL de la cartera de ACME
 * (`empresa_completa.json`) y rompe o retoca una ruta cada vez. Eran las tres
 * pestañas del Portafolio; hoy, Mi cartera: la cartera y las alertas en
 * Posiciones, la lista de seguimiento (antes «Watchlist») en Tesis y vigilancia.
 *
 * - Alertas: es un control de riesgo. Con la carga fallida salían «Sin alertas
 *   configuradas.» y quien vigilaba un stop creía que no tenía ninguno.
 * - Lista de seguimiento: el fallo dejaba la lista en `[]` y decía «Watchlist vacía.».
 * - Cartera y recorrido: el motivo salía suelto, sin decir qué no había cargado.
 * - Cerradas: el P&L realizado salía sin código de moneda con dos divisas.
 * - Precio: «viejo · N min» a mano, y el «desconocido» del backend no se decía.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import empresaCompleta from '../../test/fixtures/empresa_completa.json'
import { MiCarteraPage } from '../../pages/MiCarteraPage'

type Rutas = Record<string, { status: number; json: unknown }>
type Cartera = {
  positions: Record<string, unknown>[]
  closed_positions: Record<string, unknown>[]
  summary: Record<string, unknown>
}

vi.mock('../PriceChart', () => ({ PriceChart: () => null }))

// Lo que el paquete no trae y piden las mismas pestañas: alertas sin ninguna y
// tesis, vigilancia y decisiones vacías. Sin esto, cada test pintaría además
// sus fallos y sus «Reintentar».
const base: Rutas = {
  ...(empresaCompleta as { rutas: Rutas }).rutas,
  '/api/portfolio/alerts': { status: 200, json: { alerts: [], vigilancia: null } },
  '/api/theses': { status: 200, json: { theses: [] } },
  '/api/theses/track-record': {
    status: 200,
    json: { scenarios: [], summary: { total: 0, evaluable: 0, hits: 0, misses: 0, hit_rate: null, median_estimate_error_pct: null, note: '' } },
  },
  '/api/theses/vigilancia': {
    status: 200,
    json: { tesis: [], total_saltan: 0, sin_disparadores: [], nota: '', aviso_sin_disparadores: null },
  },
  '/api/theses/sin-tesis': {
    status: 200,
    json: { posiciones_sin_tesis: [], watchlist_sin_tesis: [], posiciones_totales: 1, watchlist_total: 0, nota: '' },
  },
  '/api/theses/decisiones': { status: 200, json: { decisiones: [], coherencia: { decisiones: 0, nota: '' }, nota: '' } },
  '/api/theses/vigilancia/metricas': { status: 200, json: { metricas: [], crecimientos: [], operadores: [], nota: '' } },
}
const falla = (motivo: string) => ({ status: 503, json: { detail: motivo } })

function servir(rutas: Rutas) {
  const fetchFalso = vi.fn(async (e: RequestInfo | URL) => {
    const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
    const r = rutas[url]
    return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
  })
  vi.stubGlobal('fetch', fetchFalso)
  return fetchFalso
}

function con(cambios: (rutas: Rutas, cartera: Cartera) => void): Rutas {
  const rutas: Rutas = structuredClone(base)
  cambios(rutas, rutas['/api/portfolio'].json as Cartera)
  return rutas
}

const pintar = (pestana = 'posiciones') =>
  render(<MemoryRouter initialEntries={[`/cartera?pestana=${pestana}`]}><MiCarteraPage /></MemoryRouter>)
// Los dos formularios de Posiciones, por su nombre: los dos piden un ticker.
const compra = () => within(screen.getByRole('form', { name: 'Anotar una compra' }))
const alerta = () => within(screen.getByRole('form', { name: 'Crear una alerta de precio' }))
const fila = (simbolo: string) =>
  screen.getAllByRole('row').find((r) => r.querySelector('a')?.textContent?.includes(simbolo))

/** Anota la venta de KO, el lote entero, en su formulario (era un `window.prompt`). */
function vender(precio: string) {
  fireEvent.click(within(fila('KO')!).getByRole('button', { name: 'Anotar venta' }))
  const venta = within(screen.getByRole('form', { name: 'Anotar la venta de KO' }))
  fireEvent.change(venta.getByLabelText('Precio de venta por acción'), { target: { value: precio } })
  fireEvent.click(venta.getByRole('button', { name: 'Guardar la venta' }))
}

afterEach(() => vi.unstubAllGlobals())

describe('alertas (ítem 2.1)', () => {
  it('si no cargan, lo dicen con su motivo; no salen «Sin alertas configuradas.»', async () => {
    servir({ ...base, '/api/portfolio/alerts': falla('la base de datos está bloqueada') })
    pintar()
    expect(
      await screen.findByText('No se pudieron cargar las alertas: la base de datos está bloqueada'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Sin alertas configuradas.')).toBeNull()
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument()
  })

  // Guarda de no regresión (pasa también con el código anterior): el arreglo
  // no puede convertir un «no hay ninguna» de verdad en un error.
  it('si cargan y no hay ninguna, sí lo dicen', async () => {
    servir({
      ...base,
      '/api/portfolio/alerts': {
        status: 200,
        json: { alerts: [], vigilancia: { activa: false, nunca: true, nota: 'Nadie vigila las alertas.' } },
      },
    })
    pintar()
    expect(await screen.findByText('Sin alertas configuradas.')).toBeInTheDocument()
    expect(screen.getByText('Nadie vigila las alertas.')).toBeInTheDocument()
  })
})

describe('lista de seguimiento (ítem 2.1)', () => {
  it('si no carga, lo dice; no sale «Lista de seguimiento vacía.»', async () => {
    servir({ ...base, '/api/watchlist': falla('el servidor no respondió') })
    pintar('tesis')
    expect(await screen.findByText('No se pudo cargar la lista de seguimiento: el servidor no respondió')).toBeInTheDocument()
    expect(screen.queryByText('Lista de seguimiento vacía.')).toBeNull()
  })

  it('una variación desconocida no se pinta en verde', async () => {
    servir({
      ...base,
      '/api/watchlist': {
        status: 200,
        json: {
          name: 'principal',
          items: [
            {
              id: 1, symbol: 'KO', name: 'KO Corp', sector: null, notes: null,
              added_at: '2026-09-01T14:00:00+00:00', spark: null,
              quote: { price: 60, change_pct: null },
            },
          ],
        },
      },
    })
    pintar('tesis')
    const item = (await screen.findByText('KO')).closest('li')!
    const variacion = within(item).getByText('—')
    expect(variacion.className).not.toMatch(/emerald|red/)
  })
})

describe('lista de seguimiento: precio viejo (revisión del 2.1)', () => {
  it('un precio rescatado de la caché se dice, con su antigüedad', async () => {
    servir({
      ...base,
      '/api/watchlist': {
        status: 200,
        json: {
          name: 'principal',
          items: [
            {
              id: 1, symbol: 'KO', name: 'KO Corp', sector: null, notes: null,
              added_at: '2026-09-01T14:00:00+00:00', spark: null,
              quote: {
                symbol: 'KO', price: 60, change_pct: 1, source: 'yfinance', as_of: '2026-09-11T20:00:00+00:00',
                cached: true, fetched_at: '2026-09-11T20:00:00+00:00', estado: 'viejo', antiguedad_segundos: 86400,
              },
            },
          ],
        },
      },
    })
    pintar('tesis')
    const item = (await screen.findByText('KO')).closest('li')!
    expect(item.textContent).toContain('DATO VIEJO · Yahoo Finance · hace 24 h')
  })
})

describe('cartera y recorrido (ítem 2.1)', () => {
  it('si la cartera no carga, dice qué no cargó y se puede reintentar', async () => {
    const rutas = con((r) => {
      r['/api/portfolio'] = falla('tiempo de espera agotado')
    })
    servir(rutas)
    pintar()
    expect(await screen.findByText('No se pudo cargar la cartera: tiempo de espera agotado')).toBeInTheDocument()
    rutas['/api/portfolio'] = base['/api/portfolio']
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }))
    expect(await screen.findByText('Invertido')).toBeInTheDocument()
  })

  it('si el recorrido no carga, lo dice con su nombre', async () => {
    servir({ ...base, '/api/portfolio/historial?descargar=false': falla('sin histórico en caché') })
    pintar()
    expect(
      await screen.findByText('No se pudo cargar el recorrido de la cartera: sin histórico en caché'),
    ).toBeInTheDocument()
  })

  it('un rendimiento desconocido del recorrido no se pinta en verde', async () => {
    servir(con((r) => {
      const h = r['/api/portfolio/historial?descargar=false'].json as { resumen: Record<string, unknown> }
      h.resumen.rendimiento_pct = null
    }))
    pintar()
    const valor = (await screen.findByText('Rendimiento')).nextElementSibling!
    expect(valor.textContent).toBe('—')
    expect(valor.className).not.toMatch(/emerald|red/)
  })
})

describe('posiciones cerradas (ítem 2.1)', () => {
  const cerradas = () =>
    con((_, cartera) => {
      cartera.closed_positions = [
        {
          id: 9, symbol: 'RY.TO', quantity: 10, cost_basis: 120, realized_pnl: 370,
          opened_at: '2026-01-05T15:00:00+00:00', closed_at: '2026-06-01T15:00:00+00:00',
          currency: 'CAD', realized_pnl_base: 270.5,
        },
        {
          id: 10, symbol: 'XYZ', quantity: 5, cost_basis: 10, realized_pnl: 12,
          opened_at: '2026-01-05T15:00:00+00:00', closed_at: '2026-06-01T15:00:00+00:00',
          currency: null, realized_pnl_base: null,
        },
      ]
      cartera.summary.realized_pnl = 270.5
      cartera.summary.realizado_sin_convertir = ['XYZ']
    })

  it('cada realizado dice su moneda, y el total la base, aunque las abiertas sean todas USD', async () => {
    servir(cerradas())
    pintar()
    const ry = (await screen.findByText('Posiciones cerradas')).parentElement!
    expect(within(ry).getByText('RY.TO').closest('li')!.textContent).toContain('+370,00 CAD')
    expect(screen.getByText('Realizado (cerradas)').parentElement!.textContent).toContain('+270,50 USD')
    // Con dos monedas en pantalla, también las abiertas dicen la suya.
    expect(fila('KO')!.textContent).toContain('58,00 USD')
  })

  it('una cerrada sin moneda conocida lo dice, en vez de un importe sin código', async () => {
    servir(cerradas())
    pintar()
    const lista = (await screen.findByText('Posiciones cerradas')).parentElement!
    const xyz = within(lista).getByText('XYZ').closest('li')!
    expect(xyz.textContent).toContain('+12,00')
    expect(xyz.textContent).toContain('moneda desconocida')
  })

  it('una cerrada en peniques dice su código y que no se convierte, no «moneda desconocida»', async () => {
    // Revisión de A3: se sabía que era GBX y salía «moneda desconocida».
    servir(con((_, cartera) => {
      cartera.closed_positions = [
        {
          id: 11, symbol: 'VOD.L', quantity: 100, cost_basis: 70, realized_pnl: 200,
          opened_at: '2026-01-05T15:00:00+00:00', closed_at: '2026-06-01T15:00:00+00:00',
          currency: 'GBX', realized_pnl_base: null,
          sin_convertir: '«GBX» son céntimos de GBP, no una moneda',
        },
      ]
      cartera.summary.realizado_sin_convertir = ['VOD.L']
    }))
    pintar()
    const lista = (await screen.findByText('Posiciones cerradas')).parentElement!
    const vod = within(lista).getByText('VOD.L').closest('li')!
    expect(vod.textContent).toContain('+200,00\u00a0GBX')
    expect(vod.textContent).toContain('sin convertir')
    expect(vod.textContent).not.toContain('moneda desconocida')
    expect(within(vod).getByText('sin convertir').getAttribute('title')).toContain('céntimos de GBP')
  })
})

describe('estado del precio de cada fila (ítem 2.1)', () => {
  it('el viejo dice su antigüedad con fmtAntiguedad y el desconocido se dice', async () => {
    servir(con((_, cartera) => {
      const ko = cartera.positions[0]
      ko.precio_estado = 'viejo'
      ko.precio_antiguedad_segundos = 660
      cartera.positions.push({
        ...ko,
        id: 3, symbol: 'PEP', name: 'PEP Corp',
        price: null, market_value: null, market_value_base: null,
        unrealized_pnl: null, unrealized_pct: null,
        precio_estado: 'desconocido', precio_antiguedad_segundos: null,
      })
    }))
    pintar()
    expect(await screen.findByText('Invertido')).toBeInTheDocument()
    expect(fila('KO')!.textContent).toContain('viejo · hace 11 min')
    expect(fila('PEP')!.textContent).toContain('precio desconocido')
  })
})

describe('una posición que ya no cotiza (KVUE, 24 dic)', () => {
  it('no dice que fallaran las fuentes: en la fila y sobre los totales', async () => {
    const aviso = 'Su último precio es del 30 oct 2026: no ha vuelto a cotizar desde entonces.'
    servir(con((_, cartera) => {
      Object.assign(cartera.positions[0], { precio_estado: 'viejo', precio_antiguedad_segundos: 55 * 86400, precio_ya_no_cotiza: aviso })
      Object.assign(cartera.summary, { precios_viejos: [], ya_no_cotizan: ['KO'] })
    }))
    const { container } = pintar()
    expect(await screen.findByTitle(aviso)).toHaveTextContent('ya no cotiza')
    expect(container.textContent).toMatch(/KO: no ha vuelto\s+a cotizar/)
    expect(container.innerHTML).not.toMatch(/[Tt]odas las fuentes\s+fallaron/)
  })
})

/** Como `servir`, pero distingue el método y deja colgadas las rutas marcadas:
 *  sirve para ver la pantalla A MITAD de una recarga. */
function servirConMetodo(rutas: Record<string, { status: number; json: unknown } | 'pendiente'>) {
  const fetchFalso = vi.fn(async (e: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
    const r = rutas[`${init?.method ?? 'GET'} ${url}`] ?? rutas[url]
    if (r === 'pendiente') return new Promise<Response>(() => {})
    return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
  })
  vi.stubGlobal('fetch', fetchFalso)
  return fetchFalso
}

const ALERTA = {
  id: 7, symbol: 'KO', kind: 'precio', condition: { op: 'lt', price: 50 }, active: true,
  current_price: 58, triggered: false, estado: 'ok', motivo: '', triggered_at: null,
}
const WATCHLIST = {
  name: 'principal',
  items: [{ id: 4, symbol: 'PEP', name: 'PEP Corp', sector: null, notes: null, added_at: '2026-09-01T14:00:00+00:00', spark: null, quote: null }],
}

describe('recargar tras una acción (revisión del 2.1)', () => {
  it('al añadir una posición, la tabla y el recorrido siguen a la vista y los dos se vuelven a pedir', async () => {
    // Con `reintentar` como recarga, la cartera pasaba por «Cargando la
    // cartera…» y la página se encogía. Con `refrescar` a secas (c9eea22) el
    // recorrido ya no se volvía a pedir y la curva se quedaba en la cartera de
    // antes (segunda revisión del 2.1).
    const rutas: Record<string, { status: number; json: unknown } | 'pendiente'> = {
      ...base,
      'POST /api/portfolio/positions': { status: 200, json: { id: 5, symbol: 'PEP' } },
    }
    const fetchFalso = servirConMetodo(rutas)
    pintar()
    expect(await screen.findByText('Invertido')).toBeInTheDocument()
    expect(await screen.findByText('Recorrido de la cartera')).toBeInTheDocument()
    rutas['/api/portfolio'] = 'pendiente'
    rutas['/api/portfolio/historial?descargar=false'] = 'pendiente'
    fireEvent.change(compra().getByPlaceholderText('Ticker (p. ej. KO)'), { target: { value: 'pep' } })
    fireEvent.change(compra().getByPlaceholderText('Nº de acciones'), { target: { value: '3' } })
    fireEvent.change(compra().getByPlaceholderText('Precio de compra por acción'), { target: { value: '150' } })
    fireEvent.click(compra().getByRole('button', { name: 'Anotar compra' }))
    await waitFor(() => expect(fetchFalso.mock.calls.filter(([u]) => u === '/api/portfolio')).toHaveLength(2))
    await waitFor(() =>
      expect(fetchFalso.mock.calls.filter(([u]) => String(u).startsWith('/api/portfolio/historial'))).toHaveLength(2),
    )
    expect(screen.getByText('Invertido')).toBeInTheDocument()
    expect(screen.getByText('Recorrido de la cartera')).toBeInTheDocument()
    expect(screen.queryByText(/^Cargando/)).toBeNull()
    // Lo que se ve es lo de antes de la acción, y se dice.
    expect(screen.getByText('Actualizando la cartera…')).toBeInTheDocument()
  })
})

describe('refrescar en la lista de seguimiento y en las alertas (segunda revisión del 2.1)', () => {
  // Volver a `reintentar` en estas dos no lo cazaba ningún test.
  it('al añadir a la lista de seguimiento, la lista sigue a la vista mientras recarga', async () => {
    const rutas: Record<string, { status: number; json: unknown } | 'pendiente'> = {
      ...base,
      '/api/watchlist': { status: 200, json: WATCHLIST },
      'POST /api/watchlist': { status: 200, json: { id: 5, symbol: 'KO' } },
    }
    const fetchFalso = servirConMetodo(rutas)
    pintar('tesis')
    expect(await screen.findByText('PEP')).toBeInTheDocument()
    rutas['/api/watchlist'] = 'pendiente'
    fireEvent.change(screen.getByPlaceholderText('Añadir ticker'), { target: { value: 'ko' } })
    fireEvent.click(screen.getByRole('button', { name: 'Añadir' }))
    await waitFor(() => expect(fetchFalso.mock.calls.filter(([u, i]) => u === '/api/watchlist' && !i?.method)).toHaveLength(2))
    expect(screen.getByText('PEP')).toBeInTheDocument()
    expect(screen.getByText('Actualizando la lista de seguimiento…')).toBeInTheDocument()
    expect(screen.queryByText(/^Cargando/)).toBeNull()
  })

  it('al crear una alerta, las que había siguen a la vista mientras recarga', async () => {
    const rutas: Record<string, { status: number; json: unknown } | 'pendiente'> = {
      ...base,
      '/api/portfolio/alerts': { status: 200, json: { alerts: [ALERTA], vigilancia: { activa: true, nunca: false, nota: '' } } },
      'POST /api/portfolio/alerts': { status: 200, json: { id: 8 } },
    }
    const fetchFalso = servirConMetodo(rutas)
    pintar()
    expect(await screen.findByText('baja de 50,00')).toBeInTheDocument()
    rutas['/api/portfolio/alerts'] = 'pendiente'
    fireEvent.change(alerta().getByPlaceholderText('Ticker'), { target: { value: 'ko' } })
    fireEvent.change(alerta().getByPlaceholderText('Precio'), { target: { value: '45' } })
    fireEvent.click(screen.getByRole('button', { name: 'Crear alerta' }))
    await waitFor(() =>
      expect(fetchFalso.mock.calls.filter(([u, i]) => u === '/api/portfolio/alerts' && !i?.method)).toHaveLength(2),
    )
    expect(screen.getByText('baja de 50,00')).toBeInTheDocument()
    expect(screen.getByText('Actualizando las alertas…')).toBeInTheDocument()
  })
})

// Guardas de no regresión (pasan también con el código anterior: los try/catch
// de estos botones ya estaban en d05312c). Fijan que su motivo se vea.
describe('acciones rechazadas (ítem 2.1: fallaban en silencio)', () => {
  afterEach(() => vi.restoreAllMocks())

  it('un cierre rechazado dice su motivo', async () => {
    servirConMetodo({
      ...base,
      'POST /api/portfolio/positions/1/close': { status: 409, json: { detail: 'la posición ya está cerrada' } },
    })
    pintar()
    await screen.findByText('Invertido')
    vender('60')
    expect(await screen.findByText('la posición ya está cerrada')).toBeInTheDocument()
  })

  it('quitar de la lista de seguimiento rechazado dice su motivo', async () => {
    servirConMetodo({
      ...base,
      '/api/watchlist': { status: 200, json: WATCHLIST },
      'DELETE /api/watchlist/4': { status: 409, json: { detail: 'la base de datos está bloqueada' } },
    })
    pintar('tesis')
    fireEvent.click(await screen.findByRole('button', { name: 'Quitar' }))
    expect(await screen.findByText('la base de datos está bloqueada')).toBeInTheDocument()
  })

  it('crear o borrar una alerta rechazado dice su motivo', async () => {
    servirConMetodo({
      ...base,
      '/api/portfolio/alerts': { status: 200, json: { alerts: [ALERTA], vigilancia: { activa: true, nunca: false, nota: '' } } },
      'POST /api/portfolio/alerts': { status: 422, json: { detail: 'el precio tiene que ser positivo' } },
      'DELETE /api/portfolio/alerts/7': { status: 409, json: { detail: 'no se pudo borrar la alerta' } },
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: 'Borrar' }))
    expect(await screen.findByText('no se pudo borrar la alerta')).toBeInTheDocument()
    fireEvent.change(alerta().getByPlaceholderText('Ticker'), { target: { value: 'ko' } })
    fireEvent.change(alerta().getByPlaceholderText('Precio'), { target: { value: '-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Crear alerta' }))
    expect(await screen.findByText('el precio tiene que ser positivo')).toBeInTheDocument()
  })
})

describe('cifras escritas a mano (tercera pasada de la revisión del 2.1)', () => {
  // Con `parseFloat`, «1.250,50» se guardaba como 1,25 y «1.000» como 1.
  afterEach(() => vi.restoreAllMocks())

  function conCuerpos(rutas: Record<string, { status: number; json: unknown } | 'pendiente'>) {
    const cuerpos: { url: string; cuerpo: unknown }[] = []
    servirConMetodo(rutas)
    const fetchBase = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation((e, init) => {
      if (init?.method === 'POST') cuerpos.push({ url: String(e), cuerpo: JSON.parse(String(init.body)) })
      return fetchBase(e, init)
    })
    return cuerpos
  }

  it('una posición «1.000» acciones a «1.250,50» se guarda como 1000 a 1250,5', async () => {
    const cuerpos = conCuerpos({ ...base, 'POST /api/portfolio/positions': { status: 200, json: { id: 5, symbol: 'PEP' } } })
    pintar()
    await screen.findByText('Invertido')
    fireEvent.change(compra().getByPlaceholderText('Ticker (p. ej. KO)'), { target: { value: 'pep' } })
    fireEvent.change(compra().getByPlaceholderText('Nº de acciones'), { target: { value: '1.000' } })
    fireEvent.change(compra().getByPlaceholderText('Precio de compra por acción'), { target: { value: '1.250,50' } })
    fireEvent.click(compra().getByRole('button', { name: 'Anotar compra' }))
    await waitFor(() => expect(cuerpos).toHaveLength(1))
    expect(cuerpos[0].cuerpo).toMatchObject({ quantity: 1000, cost_basis: 1250.5 })
  })

  it('lo que no se entiende se dice y no se envía', async () => {
    const cuerpos = conCuerpos(base)
    pintar()
    await screen.findByText('Invertido')
    fireEvent.change(compra().getByPlaceholderText('Ticker (p. ej. KO)'), { target: { value: 'pep' } })
    fireEvent.change(compra().getByPlaceholderText('Nº de acciones'), { target: { value: 'diez' } })
    fireEvent.change(compra().getByPlaceholderText('Precio de compra por acción'), { target: { value: '150' } })
    fireEvent.click(compra().getByRole('button', { name: 'Anotar compra' }))
    expect(await screen.findByText('«diez» no es un número de acciones: escribe p. ej. 1.250,50 o 98,5.')).toBeInTheDocument()
    expect(cuerpos).toHaveLength(0)
  })

  it('una venta a «1.250,00» se registra a 1250', async () => {
    const cuerpos = conCuerpos({ ...base, 'POST /api/portfolio/positions/1/close': { status: 200, json: { id: 1, realized_pnl: 1 } } })
    pintar()
    await screen.findByText('Invertido')
    vender('1.250,00')
    await waitFor(() => expect(cuerpos).toHaveLength(1))
    expect(cuerpos[0].cuerpo).toEqual({ exit_price: 1250 })
  })

  it('una alerta a «1.050» salta a 1050, no a 1,05', async () => {
    const cuerpos = conCuerpos({
      ...base,
      '/api/portfolio/alerts': { status: 200, json: { alerts: [], vigilancia: { activa: true, nunca: false, nota: '' } } },
      'POST /api/portfolio/alerts': { status: 200, json: { id: 8 } },
    })
    pintar()
    await screen.findByText('Sin alertas configuradas.')
    fireEvent.change(alerta().getByPlaceholderText('Ticker'), { target: { value: 'ko' } })
    fireEvent.change(alerta().getByPlaceholderText('Precio'), { target: { value: '1.050' } })
    fireEvent.click(screen.getByRole('button', { name: 'Crear alerta' }))
    await waitFor(() => expect(cuerpos).toHaveLength(1))
    expect(cuerpos[0].cuerpo).toMatchObject({ price: 1050 })
  })
})

describe('la tabla de posiciones (revisión 14)', () => {
  afterEach(() => vi.restoreAllMocks())

  it('el peso es el de cada lote: con dos lotes de KO la columna no suma 200 %', async () => {
    servir(con((_, c) => {
      const ko = c.positions[0]
      // 18.000 y 6.000: `allocation_by_position` agrega los lotes (KO = 100 %).
      c.positions.push({ ...ko, id: 2, quantity: 100, invested: 5800, market_value: 6000, market_value_base: 6000 })
      Object.assign(c.summary, { total_market_value: 24000 })
    }))
    pintar()
    const tabla = await screen.findByRole('table')
    const pesos = within(tabla).getAllByRole('row').slice(1).map((f) => f.querySelector('[title^="Lo que pesa"]')!.textContent)
    // Decía «100,0 %» en las dos filas.
    expect(pesos).toEqual(['75,0 %', '25,0 %'])
  })

  it('el rechazo de «Fijar stop» sale junto a la tabla, con su símbolo, y no bajo «Anotar una compra»', async () => {
    servirConMetodo(con((rutas, c) => {
      Object.assign(c.positions[0], { stop_fijado_al_abrir: false })
      rutas['POST /api/portfolio/positions/1/stop'] = { status: 400, json: { detail: 'No se puede bajar un stop ya fijado (50,00).' } }
    }))
    vi.spyOn(window, 'prompt').mockReturnValue('40')
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: 'Fijar stop' }))
    const error = await screen.findByText('KO: No se puede bajar un stop ya fijado (50,00).')
    expect(within(error.closest('section')!).queryByRole('heading', { name: 'Anotar una compra' })).toBeNull()
    expect(within(error.closest('section')!).getByRole('heading', { name: 'Posiciones abiertas' })).toBeInTheDocument()
  })

  it('«Fijar stop» propone el stop como lo escribe la app, con coma decimal', async () => {
    servir(con((_, c) => Object.assign(c.positions[0], { stop: 50.25, stop_fijado_al_abrir: false })))
    const prompt = vi.spyOn(window, 'prompt').mockReturnValue(null)
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: 'Fijar stop' }))
    await waitFor(() => expect(prompt).toHaveBeenCalled())
    // Proponía «50.25» (`String(sugerido)`).
    expect(prompt.mock.calls[0][1]).toBe('50,25')
  })

  it('un stop provisional se marca en su fila, y anotarla sin histórico dice que no queda fijado (30 nov)', async () => {
    servirConMetodo({
      ...con((_, c) => Object.assign(c.positions[0], { stop: 48.43, stop_fijado_al_abrir: false, stop_por_clase: true, stop_provisional: true })),
      'POST /api/portfolio/positions': { status: 200, json: { id: 5, symbol: 'PEP', stop_por_clase: true, stop_provisional: true } },
    })
    pintar()
    const marca = await within((await screen.findAllByRole('row')).find((r) => r.textContent?.includes('KO'))!).findByText('provisional')
    expect(marca.getAttribute('title')).toContain('es el punto medio de su clase. Se recalcula cuando haya histórico; no está fijado.')
    fireEvent.change(compra().getByPlaceholderText('Ticker (p. ej. KO)'), { target: { value: 'pep' } })
    fireEvent.change(compra().getByPlaceholderText('Nº de acciones'), { target: { value: '3' } })
    fireEvent.change(compra().getByPlaceholderText('Precio de compra por acción'), { target: { value: '150' } })
    fireEvent.click(compra().getByRole('button', { name: 'Anotar compra' }))
    // Decía «… y queda fijado así».
    expect(await screen.findByText(/su límite de pérdida \(stop\) es provisional/)).toHaveTextContent('No queda fijado: se recalcula cuando haya histórico')
  })

  it('sin la cartera, el recorrido no pierde el código de moneda', async () => {
    servir(con((rutas) => {
      rutas['/api/portfolio'] = falla('tiempo de espera agotado')
    }))
    pintar()
    const rotulo = await screen.findByText('Último cierre')
    // Sin la cartera no se sabe si hay varias monedas: ante la duda, con código.
    expect(rotulo.parentElement!.textContent).toContain('USD')
  })
})
