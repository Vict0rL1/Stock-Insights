/**
 * Revisión del 24 dic: con dos atajos seguidos en Valoración, la respuesta lenta
 * de la primera empresa llegaba después y pisaba a la segunda, con la caja y la
 * URL diciendo la otra. Y ningún panel decía de qué empresa era.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import empresaCompleta from '../test/fixtures/empresa_completa.json'
import { ValuationPage } from './ValuationPage'

type Rutas = Record<string, { status: number; json: unknown }>
type Valorada = { rango_global: Record<string, unknown> }
const ACME = (empresaCompleta as { rutas: Rutas }).rutas['/api/valuation/ACME'].json as Valorada
const aPrecio = (precio: number) => ({ ...ACME, rango_global: { ...ACME.rango_global, precio_actual: precio } })

afterEach(() => vi.unstubAllGlobals())

/** Dos atajos. Las respuestas de cada empresa las suelta el test cuando quiere. */
function servir() {
  const soltar: Record<string, (r: { status: number; json: unknown }) => void> = {}
  vi.stubGlobal('fetch', vi.fn((e: RequestInfo | URL) => {
    const url = String(e)
    if (url === '/api/watchlist') {
      return Promise.resolve(new Response(JSON.stringify({ items: [{ symbol: 'UNO' }, { symbol: 'DOS' }] })))
    }
    return new Promise<Response>((ok) => {
      soltar[url.split('/').pop()!] = (r) => ok(new Response(JSON.stringify(r.json), { status: r.status }))
    })
  }))
  render(<MemoryRouter initialEntries={['/avanzado/valoracion']}><ValuationPage /></MemoryRouter>)
  return soltar
}

/** Pulsa UNO y, sin esperar, DOS. */
async function unoYLuegoDos() {
  const soltar = servir()
  fireEvent.click(await screen.findByRole('button', { name: 'UNO' }))
  await waitFor(() => expect(soltar.UNO).toBeDefined())
  fireEvent.click(screen.getByRole('button', { name: 'DOS' }))
  await waitFor(() => expect(soltar.DOS).toBeDefined())
  return soltar
}

describe('dos empresas seguidas en Valoración (24 dic)', () => {
  it('la respuesta tardía de la primera no pisa a la segunda, y lo que se ve dice de quién es', async () => {
    const soltar = await unoYLuegoDos()
    await act(async () => soltar.DOS({ status: 200, json: aPrecio(999) }))
    expect(await screen.findByText('999,00')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Valoración de DOS' })).toBeInTheDocument()
    await act(async () => soltar.UNO({ status: 200, json: aPrecio(111) }))
    expect(screen.queryByText('111,00')).toBeNull()
    expect(screen.getByText('999,00')).toBeInTheDocument()
    expect(screen.getByLabelText('Símbolo')).toHaveValue('DOS')
  })

  it('el fallo tardío de la primera no borra la valoración de la segunda ni sale como suyo', async () => {
    const soltar = await unoYLuegoDos()
    await act(async () => soltar.DOS({ status: 200, json: aPrecio(999) }))
    await screen.findByText('999,00')
    await act(async () => soltar.UNO({ status: 502, json: { detail: 'EDGAR no respondió' } }))
    expect(screen.getByText('999,00')).toBeInTheDocument()
    expect(screen.queryByText('EDGAR no respondió')).toBeNull()
  })

  it('al llegar la primera, la segunda sigue «Calculando…»', async () => {
    const soltar = await unoYLuegoDos()
    await act(async () => soltar.UNO({ status: 200, json: aPrecio(111) }))
    expect(screen.queryByText('111,00')).toBeNull()
    expect(screen.getByRole('button', { name: 'Calculando…' })).toBeDisabled()
  })
})
