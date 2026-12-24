import { act, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Rutas } from '../App'

// Un bloque que rompía el pintado se llevaba toda la app, menú incluido, y «Atrás»
// cambiaba la dirección con el mismo error en pantalla: Mi cartera, donde se miran
// los stops, quedaba inaccesible (revisión del 24 dic).

let ir: ReturnType<typeof useNavigate>
function Navegar() {
  ir = useNavigate()
  return null
}

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  vi.stubGlobal('scrollTo', vi.fn())
  // Un sector nulo: una respuesta que Inicio no sabe pintar.
  const rutas: Record<string, unknown> = { '/api/market/sectors': { sectors: [{ symbol: 'XLK', label: 'T', change_pct: 1, quote: null }, null] } }
  vi.stubGlobal(
    'fetch',
    vi.fn((e: RequestInfo | URL) => {
      const r = rutas[String(e).split('?')[0]]
      return r ? Promise.resolve(new Response(JSON.stringify(r))) : new Promise<Response>(() => undefined)
    }),
  )
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('una pantalla que se rompe', () => {
  it('no se lleva el menú, y al ir a otra el error desaparece', async () => {
    render(
      <MemoryRouter initialEntries={['/cartera', '/']}>
        <Rutas />
        <Navegar />
      </MemoryRouter>,
    )
    const aviso = (await screen.findByText('Algo se rompió al pintar esta vista')).parentElement!
    expect(screen.getAllByRole('navigation', { name: 'Principal' }).length).toBeGreaterThan(0)
    // Manda a un sitio que existe, con su enlace: decía «en la vista Hoy».
    expect(aviso.textContent).not.toContain('Hoy')
    expect(within(aviso).getByRole('link', { name: 'Explorar' })).toHaveAttribute('href', '/explorar')
    await act(async () => void ir(-1))
    expect(screen.queryByText('Algo se rompió al pintar esta vista')).toBeNull()
    expect(screen.getByRole('heading', { name: 'Mi cartera' })).toBeInTheDocument()
  })
})
