import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { posicionDelRepaso, repasoDe, senalDePosicion } from '../test/repaso'
import { InicioPage } from './InicioPage'
import { MiCarteraPage } from './MiCarteraPage'

// Una pantalla abierta desde las 9:35 seguía diciendo a las 14:05 «Nada urgente:
// todas tus posiciones siguen por encima de su límite de pérdida» y «el límite de
// pérdida sí es de ahora», con KO caído de 60 a 44 y el stop en 50 (revisión del
// 24 dic). Un repaso de hace horas dice de cuándo es, y al volver se repite.

const T0 = Date.parse('2026-12-23T14:35:00Z')
const HORA = 3_600_000
const limpio = (s: string | null) => (s ?? '').replace(/\u00a0/g, ' ')
const texto = () => limpio(document.body.textContent)
const pasa = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)))

let precio = 60
let conAlerta = false
let peticiones: Record<string, number> = {}

/** «KO baja de 45», evaluada con el precio de ahora, como `/api/portfolio/alerts`. */
const alertas = () => ({
  alerts: conAlerta
    ? [{ id: 1, symbol: 'KO', kind: 'price', condition: { op: 'lt', price: 45 }, active: true, current_price: precio, triggered: precio < 45, estado: 'ok', motivo: '' }]
    : [],
  vigilancia: null,
})

function cartera(estadoLista: 'valido' | 'viejo') {
  const roto = precio <= 50
  const estado = roto ? 'perforado' : 'por_encima'
  return {
    positions: [
      {
        id: 1, symbol: 'KO', name: null, sector: null, opened_at: '2026-09-01T00:00:00Z', quantity: 10, cost_basis: 50,
        invested: 500, price: precio, market_value: 600, unrealized_pnl: 100, unrealized_pct: 20, spark: null,
        currency: 'USD', market_value_base: 600, invested_base: 500, stop: 50, stop_perforado: roto, stop_estado: estado, stop_fijado_al_abrir: false,
        precio_estado: 'valido',
      },
    ],
    closed_positions: [],
    alerts: [],
    summary: { total_market_value: 600, priced_positions: 1, total_positions: 1 },
    divisas: { base: 'USD', monedas: { USD: 600 }, sin_convertir: [], tipos_usados: {}, mezcla_de_divisas: false, nota: '' },
    repaso: repasoDe([posicionDelRepaso({ symbol: 'KO', precio, en_lista: true, estado })], {
      senales: [senalDePosicion('KO', { action: 'mantener', label: 'Mantener' })],
      lista: { mercado: 'us_sp500', as_of: new Date(T0 - 7 * HORA).toISOString(), estado: estadoLista, antiguedad_segundos: null },
    }),
  }
}

function servidor(estadoLista: 'valido' | 'viejo') {
  const rutas: Record<string, () => unknown> = {
    '/api/portfolio': () => cartera(estadoLista),
    '/api/portfolio/alerts': alertas,
    '/api/theses/vigilancia': () => ({ tesis: [], total_saltan: 0, sin_disparadores: [], nota: '', aviso_sin_disparadores: null }),
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((entrada: RequestInfo | URL) => {
      const url = String(entrada).split('?')[0]
      peticiones[url] = (peticiones[url] ?? 0) + 1
      return rutas[url] ? Promise.resolve(new Response(JSON.stringify(rutas[url]()))) : new Promise(() => undefined)
    }),
  )
}

const abrir = (pagina: 'inicio' | 'cartera') =>
  render(<MemoryRouter>{pagina === 'inicio' ? <InicioPage /> : <MiCarteraPage />}</MemoryRouter>)

beforeEach(() => {
  vi.useFakeTimers({ now: T0 })
  precio = 60
  conAlerta = false
  peticiones = {}
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('un repaso de hace horas no se presenta como de ahora', () => {
  it('Inicio: recién llegado no lleva edad; tres horas después dice de cuándo es', async () => {
    servidor('valido')
    abrir('inicio')
    await pasa(100)
    expect(texto()).toContain('Nada urgente: todas tus posiciones siguen por encima')
    await pasa(3 * HORA)
    expect(texto()).not.toContain('siguen por encima')
    expect(texto()).toContain('Nada urgente cuando se comprobó, hace 3 h')
    expect(screen.getByRole('region', { name: 'Tu cartera' }).textContent).toContain('comprobado hace 3 h')
  })

  it('Mi cartera: la línea de arriba y la nota de la lista caducada llevan la edad, y avanza', async () => {
    servidor('viejo')
    abrir('cartera')
    await pasa(100)
    expect(texto()).toContain('hace 7 h')
    expect(texto()).toContain('el límite de pérdida sí es de ahora')
    await pasa(3 * HORA)
    expect(texto()).not.toContain('sí es de ahora')
    expect(texto()).toContain('ninguna necesita atención (comprobado hace 3 h)')
    expect(texto()).toContain('el límite de pérdida se comprobó hace 3 h')
    expect(texto()).toContain('guardada hace 10 h')
  })

  it('con el botón se vuelve a comprobar, y lo perforado sale', async () => {
    servidor('valido')
    abrir('cartera')
    await pasa(3 * HORA)
    precio = 44
    fireEvent.click(screen.getByRole('button', { name: 'Volver a comprobar' }))
    await pasa(100)
    expect(peticiones['/api/portfolio']).toBe(2)
    expect(texto()).toContain('1 necesita atención')
    expect(screen.queryByRole('button', { name: 'Volver a comprobar' })).toBeNull()
  })
})

it('«Volver a comprobar» repite también las alertas que no se pudieron comprobar', async () => {
  servidor('valido')
  const responder = vi.mocked(fetch).getMockImplementation()!
  let caidas = true
  vi.mocked(fetch).mockImplementation((url, opciones) =>
    caidas && String(url) === '/api/portfolio/alerts'
      ? Promise.resolve(new Response(JSON.stringify({ detail: 'sin cuota' }), { status: 503 }))
      : responder(url, opciones),
  )
  abrir('inicio')
  await pasa(3 * HORA)
  expect(texto()).toContain('Tus alertas de precio no se han podido comprobar')
  caidas = false
  fireEvent.click(screen.getByRole('button', { name: 'Volver a comprobar' }))
  await pasa(100)
  expect(texto()).not.toContain('no se han podido comprobar')
  expect(peticiones).toMatchObject({ '/api/portfolio': 2, '/api/portfolio/alerts': 1, '/api/theses/vigilancia': 2 })
})

describe('al volver a la pestaña se comprueba otra vez', () => {
  it.each(['inicio', 'cartera'] as const)('%s: el stop perforado mientras tanto sale solo', async (pagina) => {
    servidor('valido')
    abrir(pagina)
    await pasa(3 * HORA)
    precio = 44
    act(() => void document.dispatchEvent(new Event('visibilitychange')))
    act(() => void window.dispatchEvent(new Event('focus')))
    await pasa(100)
    expect(peticiones['/api/portfolio']).toBe(2)
    expect(texto()).toMatch(/KO bajó de tu límite de pérdida|1 necesita atención/)
  })

  it.each(['volver', 'botón'] as const)('Mi cartera: las alertas de precio también (%s)', async (como) => {
    // Arriba «Vender KO: cotiza a 44,00» y, más abajo, la alerta «KO baja de 45 · 60,00»
    // de hace tres horas, sin fecha y sin marcar.
    conAlerta = true
    servidor('valido')
    abrir('cartera')
    await pasa(3 * HORA)
    const panel = () => limpio(screen.getByRole('heading', { name: 'Alertas de precio' }).closest('section')!.textContent)
    expect(panel()).toContain('Precios comprobados hace 3 h')
    precio = 44
    if (como === 'volver') act(() => void document.dispatchEvent(new Event('visibilitychange')))
    else fireEvent.click(screen.getByRole('button', { name: 'Volver a comprobar' }))
    await pasa(100)
    expect(peticiones['/api/portfolio/alerts']).toBe(2)
    expect(panel()).toContain('Cumplida')
    expect(panel()).toContain('44,00')
    expect(panel()).not.toContain('Precios comprobados hace')
  })

  it('el clic con que se vuelve a la ventana no se pierde', async () => {
    // El `focus` llega antes que el clic: con el bloque apagado mientras se pedía, el
    // «Fijar stop» de debajo del ratón ya no estaba en el documento.
    const prompt = vi.fn(() => null)
    vi.stubGlobal('prompt', prompt)
    servidor('valido')
    abrir('cartera')
    await pasa(3 * HORA)
    const boton = screen.getByRole('button', { name: 'Fijar stop' })
    act(() => void window.dispatchEvent(new Event('focus')))
    expect(boton).toBeInTheDocument()
    expect(boton.closest('[inert]')).toBeNull()
    fireEvent.click(boton)
    expect(prompt).toHaveBeenCalledOnce()
    await pasa(100)
    expect(peticiones['/api/portfolio']).toBe(2)
    expect(boton).toBeInTheDocument()
  })

  it('con la respuesta de hace menos de un minuto no pide nada', async () => {
    servidor('valido')
    abrir('inicio')
    await pasa(30_000)
    act(() => void document.dispatchEvent(new Event('visibilitychange')))
    await pasa(100)
    expect(peticiones['/api/portfolio']).toBe(1)
  })

  it('no se lleva por delante una compra a medio escribir', async () => {
    // Quien va al bróker a copiar el precio vuelve con el formulario a medias.
    servidor('valido')
    abrir('cartera')
    await pasa(3 * HORA)
    const simbolo = () => screen.getByRole('form', { name: 'Anotar una compra' }).querySelector('input')!
    fireEvent.change(simbolo(), { target: { value: 'MSFT' } })
    simbolo().focus()
    act(() => void document.dispatchEvent(new Event('visibilitychange')))
    await pasa(100)
    expect(peticiones['/api/portfolio']).toBe(2)
    expect(simbolo().value).toBe('MSFT')
    expect(simbolo()).toHaveFocus()
  })
})
