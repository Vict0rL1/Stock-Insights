/**
 * Revisión del 2.1 en Tesis (hoy, «Mis tesis» en Mi cartera › Tesis y
 * vigilancia; se pinta la pestaña entera, con el resto de sus cargas vacías):
 *
 * - La lista que no cargaba decía «Sin tesis guardadas»: el error solo se
 *   pintaba dentro del formulario cerrado y parecía que las tesis se habían
 *   perdido.
 * - El registro de aciertos se pedía dos veces al montar (y cada vez cotiza
 *   todos los símbolos con escenarios).
 * - Borrar y «+ Escenario» fallaban en silencio.
 * - Tras una acción, el registro pasaba por «Cargando…» y la página saltaba.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ThesisRecord, TrackRecord } from '../../api/types'
import { TesisYVigilancia } from './TesisYVigilancia'

const TESIS: ThesisRecord = {
  id: 3, symbol: 'KO', title: 'Marca y dividendo', body_md: 'Porque sí.', assumptions: null,
  invalidation_criteria: null, created_at: '2026-01-05T15:00:00+00:00', days_elapsed: 270,
  current_price: 60, scenarios: [],
}
const REGISTRO: TrackRecord = {
  scenarios: [],
  summary: { total: 0, evaluable: 0, hits: 0, misses: 0, hit_rate: null, median_estimate_error_pct: null, note: 'Sin escenarios aún.' },
}

type Respuesta = { status: number; json: unknown } | 'pendiente'

// Lo demás que pide la pestaña, vacío: sin esto, sus fallos y sus «Reintentar»
// se mezclarían con lo que se prueba.
const RESTO: Record<string, Respuesta> = {
  '/api/theses/vigilancia': {
    status: 200,
    json: { tesis: [], total_saltan: 0, sin_disparadores: [], nota: '', aviso_sin_disparadores: null },
  },
  '/api/theses/sin-tesis': {
    status: 200,
    json: { posiciones_sin_tesis: [], watchlist_sin_tesis: [], posiciones_totales: 0, watchlist_total: 0, nota: '' },
  },
  '/api/theses/decisiones': { status: 200, json: { decisiones: [], coherencia: { decisiones: 0, nota: '' }, nota: '' } },
  '/api/theses/vigilancia/metricas': { status: 200, json: { metricas: [], crecimientos: [], operadores: [], nota: '' } },
  '/api/watchlist': { status: 200, json: { name: 'principal', items: [] } },
}

function servir(propias: Record<string, Respuesta>) {
  // El mismo objeto que recibe el test: los que cambian una ruta a mitad de
  // test (`rutas[x] = 'pendiente'`) lo cambian aquí.
  const rutas = Object.assign(propias, { ...RESTO, ...propias })
  const pedidas: string[] = []
  vi.stubGlobal('fetch', vi.fn((e: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
    const clave = `${init?.method ?? 'GET'} ${url}`
    pedidas.push(clave)
    const r = rutas[clave] ?? rutas[url]
    if (r === 'pendiente') return new Promise<Response>(() => {})
    return Promise.resolve(new Response(JSON.stringify(r ? r.json : { detail: `sin fixture: ${url}` }), { status: r ? r.status : 404 }))
  }))
  return pedidas
}

const pintar = () => render(<MemoryRouter><TesisYVigilancia /></MemoryRouter>)

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Tesis (revisión del 2.1)', () => {
  it('si la lista no carga, lo dice con su motivo; no sale «Sin tesis guardadas»', async () => {
    servir({
      '/api/theses': { status: 503, json: { detail: 'la base de datos está bloqueada' } },
      '/api/theses/track-record': { status: 200, json: REGISTRO },
    })
    pintar()
    expect(await screen.findByText('No se pudieron cargar las tesis: la base de datos está bloqueada')).toBeInTheDocument()
    expect(screen.queryByText(/Sin tesis guardadas/)).toBeNull()
  })

  // Guarda de no regresión (pasa también con el código anterior).
  it('si carga y no hay ninguna, sí lo dice', async () => {
    servir({ '/api/theses': { status: 200, json: { theses: [] } }, '/api/theses/track-record': { status: 200, json: REGISTRO } })
    pintar()
    expect(await screen.findByText(/Sin tesis guardadas/)).toBeInTheDocument()
  })

  it('el registro de aciertos se pide una sola vez al montar', async () => {
    const pedidas = servir({
      '/api/theses': { status: 200, json: { theses: [TESIS] } },
      '/api/theses/track-record': { status: 200, json: REGISTRO },
    })
    pintar()
    expect(await screen.findByText('Marca y dividendo')).toBeInTheDocument()
    expect(await screen.findByText('Registro de aciertos')).toBeInTheDocument()
    expect(pedidas.filter((p) => p === 'GET /api/theses/track-record')).toHaveLength(1)
  })

  it('un borrado rechazado dice su motivo', async () => {
    servir({
      '/api/theses': { status: 200, json: { theses: [TESIS] } },
      '/api/theses/track-record': { status: 200, json: REGISTRO },
      'DELETE /api/theses/3': { status: 409, json: { detail: 'tiene decisiones registradas' } },
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: 'Borrar' }))
    expect(await screen.findByText('No se pudo borrar la tesis: tiene decisiones registradas')).toBeInTheDocument()
  })

  it('un escenario rechazado dice su motivo', async () => {
    servir({
      '/api/theses': { status: 200, json: { theses: [TESIS] } },
      '/api/theses/track-record': { status: 200, json: REGISTRO },
      'POST /api/theses/3/scenarios': { status: 422, json: { detail: 'valor no válido' } },
    })
    vi.spyOn(window, 'prompt').mockReturnValueOnce('base').mockReturnValueOnce('70')
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: '+ Escenario' }))
    expect(await screen.findByText('No se pudo añadir el escenario: valor no válido')).toBeInTheDocument()
  })

  it('tras borrar, la lista y el registro siguen a la vista mientras recargan', async () => {
    const rutas: Record<string, Respuesta> = {
      '/api/theses': { status: 200, json: { theses: [TESIS] } },
      '/api/theses/track-record': { status: 200, json: REGISTRO },
      'DELETE /api/theses/3': { status: 200, json: { deleted: 3 } },
    }
    const pedidas = servir(rutas)
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    pintar()
    expect(await screen.findByText('Registro de aciertos')).toBeInTheDocument()
    rutas['/api/theses'] = 'pendiente'
    rutas['/api/theses/track-record'] = 'pendiente'
    const registros = () => pedidas.filter((p) => p === 'GET /api/theses/track-record').length
    const antes = registros()
    fireEvent.click(await screen.findByRole('button', { name: 'Borrar' }))
    await waitFor(() => expect(registros()).toBe(antes + 1))
    expect(screen.getByText('Registro de aciertos')).toBeInTheDocument()
    expect(screen.getByText('Marca y dividendo')).toBeInTheDocument()
    expect(screen.queryByText(/^Cargando/)).toBeNull()
  })

  it('el escenario se escribe como se ve («bajista») y «12,5» se guarda como 12,5', async () => {
    // Segunda revisión del 2.1: el prompt pedía «bear / base / bull», escribir
    // «bajista» salía sin decir nada, y `parseFloat('12,5')` guardaba 12.
    const cuerpos: unknown[] = []
    servir({
      '/api/theses': { status: 200, json: { theses: [TESIS] } },
      '/api/theses/track-record': { status: 200, json: REGISTRO },
    })
    const fetchBase = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation((e, init) => {
      if (init?.method === 'POST') {
        cuerpos.push(JSON.parse(String(init.body)))
        return Promise.resolve(new Response(JSON.stringify({ id: 1, price_at_creation: 60, warning: null }), { status: 200 }))
      }
      return fetchBase(e, init)
    })
    vi.spyOn(window, 'prompt').mockReturnValueOnce('Bajista').mockReturnValueOnce('12,5')
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: '+ Escenario' }))
    await waitFor(() => expect(cuerpos).toHaveLength(1))
    expect(cuerpos[0]).toMatchObject({ kind: 'bear', value_mid: 12.5 })
  })

  it('un escenario o un valor que no se entienden se dicen, en vez de salir sin más', async () => {
    servir({ '/api/theses': { status: 200, json: { theses: [TESIS] } }, '/api/theses/track-record': { status: 200, json: REGISTRO } })
    vi.spyOn(window, 'prompt').mockReturnValueOnce('bear').mockReturnValueOnce('doce')
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: '+ Escenario' }))
    expect(await screen.findByText('«doce» no es un número: escribe el valor por acción, p. ej. 12,5.')).toBeInTheDocument()
    vi.spyOn(window, 'prompt').mockReturnValueOnce('optimista')
    fireEvent.click(screen.getByRole('button', { name: '+ Escenario' }))
    expect(await screen.findByText('«optimista» no es un escenario: escribe bajista, base, alcista.')).toBeInTheDocument()
  })

  it('borrar una tesis que ya no existía (404) no es un fallo: se recarga sin aviso', async () => {
    const pedidas = servir({
      '/api/theses': { status: 200, json: { theses: [TESIS] } },
      '/api/theses/track-record': { status: 200, json: REGISTRO },
      'DELETE /api/theses/3': { status: 404, json: { detail: 'Tesis no encontrada' } },
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: 'Borrar' }))
    await waitFor(() => expect(pedidas.filter((p) => p === 'GET /api/theses')).toHaveLength(2))
    expect(screen.queryByText(/No se pudo borrar/)).toBeNull()
  })

  it('sin servidor, el fallo se dice en español y no como «Failed to fetch»', async () => {
    servir({ '/api/theses': { status: 200, json: { theses: [TESIS] } }, '/api/theses/track-record': { status: 200, json: REGISTRO } })
    const fetchBase = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation((e, init) =>
      init?.method === 'DELETE' ? Promise.reject(new TypeError('Failed to fetch')) : fetchBase(e, init),
    )
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    pintar()
    fireEvent.click(await screen.findByRole('button', { name: 'Borrar' }))
    expect(
      await screen.findByText('No se pudo borrar la tesis: No se pudo conectar con la app: ¿está arrancado el servidor (./start.sh)?'),
    ).toBeInTheDocument()
  })
})

describe('Tesis (revisión 13)', () => {
  it('el movimiento sigue al signo que se lee: el «—» de un dato ausente y un «0,0 %» no son verdes', async () => {
    // Con `(price_change_pct ?? 0) >= 0`, un precio que faltaba salía «—» en
    // verde, como una subida, y un 0,04 % escrito «0,0 %», también.
    const escenario = (scenario_id: number, symbol: string, price_change_pct: number | null) => ({
      id: scenario_id, scenario_id, thesis_id: 3, symbol, kind: 'base' as const, assumptions: {}, value_low: null,
      value_mid: null, value_high: null, price_at_creation: 60, created_at: '2026-01-05T15:00:00+00:00', days_elapsed: 270,
      direction: null, outcome: null, price_change_pct, implied_upside_pct: null, reason: null, current_price: 61,
    })
    servir({
      '/api/theses': { status: 200, json: { theses: [] } },
      '/api/theses/track-record': {
        status: 200,
        json: {
          ...REGISTRO,
          scenarios: [escenario(1, 'SINDATO', null), escenario(2, 'CERO', 0.0004), escenario(3, 'SUBE', 0.05), escenario(4, 'BAJA', -0.05)],
        },
      },
    })
    pintar()
    const movimiento = async (symbol: string) => {
      const fila = (await screen.findByRole('link', { name: symbol })).closest('tr')!
      const celda = fila.querySelectorAll('td')[6]
      return { texto: celda.textContent, clases: celda.className.split(/\s+/) }
    }
    const sinDato = await movimiento('SINDATO')
    expect(sinDato.texto).toBe('—')
    expect(sinDato.clases).not.toContain('text-emerald-600')
    const cero = await movimiento('CERO')
    expect(cero.texto).toBe('0,0 %')
    expect(cero.clases).not.toContain('text-emerald-600')
    expect((await movimiento('SUBE')).clases).toContain('text-emerald-600')
    expect((await movimiento('BAJA')).clases).toContain('text-red-600')
  })
})

describe('el registro de aciertos tras un desdoblamiento (TESIS-4)', () => {
  it('dice que lo guardado va en la escala de hoy', async () => {
    const aviso = 'Lo guardado entonces va en la escala de hoy: se desdobló 10×1 el 17 nov 2025.'
    servir({
      '/api/theses': { status: 200, json: { theses: [] } },
      '/api/theses/track-record': { status: 200, json: { ...REGISTRO, scenarios: [{
        id: 1, scenario_id: 1, thesis_id: 3, symbol: 'NFLX', kind: 'bull', assumptions: {}, value_low: null, value_mid: 140,
        value_high: null, price_at_creation: 112, created_at: '2025-11-12T15:00:00+00:00', days_elapsed: 40, direction: 'alcista',
        outcome: 'acertado', price_change_pct: 0.036, implied_upside_pct: 0.25, reason: null, current_price: 116, aviso_escala: aviso,
      }] } },
    })
    pintar()
    expect(await screen.findByText(aviso)).toBeInTheDocument()
  })
})
