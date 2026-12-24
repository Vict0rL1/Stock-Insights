/**
 * Revisión del 24 dic: el jueves 24 a las 10:00 en Madrid, con Nueva York
 * cerrada, la ficha decía «+0,89 (+0,26 %) hoy» y «Hoy, entre 340,38 y 343,11», con
 * la insignia «retrasado ~15 min». Todo era del miércoles.
 */
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TickerPage } from './TickerPage'

vi.mock('../components/PriceChart', () => ({ PriceChart: () => null }))
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

// Lo que devolvió GET /api/stocks/AAPL/quote a las 09:13 UTC del 24 de diciembre.
const AAPL = {
  symbol: 'AAPL', price: 342.43, change: 0.89, change_pct: 0.2606, prev_close: 341.54, day_low: 340.38, day_high: 343.108,
  day_open: 341, currency: 'USD', freshness: 'delayed', source: 'yfinance', as_of: '2026-12-23T21:00:01+00:00', cached: false,
  fetched_at: null, estado: 'valido',
}

async function cabecera(ahora: string, cambios: Record<string, unknown> = {}) {
  vi.useFakeTimers({ toFake: ['Date'], now: new Date(ahora) })
  vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
    const es = String(e) === '/api/stocks/AAPL/quote'
    return new Response(JSON.stringify(es ? { ...AAPL, ...cambios } : { detail: 'sin fixture' }), { status: es ? 200 : 503 })
  }))
  render(
    <MemoryRouter initialEntries={['/empresa/AAPL']}>
      <Routes><Route path="/empresa/:symbol" element={<TickerPage />} /></Routes>
    </MemoryRouter>,
  )
  await screen.findByText('342,43')
  return screen.getByRole('banner').textContent!.replace(/\u00a0/g, ' ')
}

describe('la cabecera de la ficha dice de qué sesión es', () => {
  it('con el mercado cerrado: la última sesión, sin «hoy» ni «retrasado ~15 min»', async () => {
    const texto = await cabecera('2026-12-24T09:13:00Z')
    expect(texto).toContain('+0,89 (+0,26 %)sobre el cierre anterior')
    expect(texto).toContain('En la sesión del 23 dic 2026, entre 340,38 y 343,11')
    expect(texto).not.toMatch(/\bhoy\b/i)
    expect(texto).not.toContain('retrasado')
  })

  it('en sesión, el mismo texto con su día y el retraso de la fuente', async () => {
    const texto = await cabecera('2026-12-23T18:10:00Z', { as_of: '2026-12-23T18:00:00+00:00' })
    expect(texto).toContain('En la sesión del 23 dic 2026, entre')
    expect(texto).toContain('retrasado ~15 min')
  })

  it('el día es el del mercado: las 02:00 UTC del 24 son aún el 23 en Nueva York', async () => {
    expect(await cabecera('2026-12-24T03:00:00Z', { as_of: '2026-12-24T02:00:00+00:00' })).toContain('En la sesión del 23 dic 2026')
  })

  it('sin la hora del dato, ni fecha ni «hoy»', async () => {
    const texto = await cabecera('2026-12-24T09:13:00Z', { as_of: null })
    expect(texto).toContain('En la última sesión, entre 340,38 y 343,11')
    expect(texto).not.toMatch(/\bhoy\b/i)
  })
})
