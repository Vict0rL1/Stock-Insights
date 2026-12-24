/**
 * Cifras de Mi cartera › Posiciones (ítem 1.7; antes, del Portafolio). Parte de la respuesta REAL del backend para
 * la cartera de ACME (`empresa_completa.json`, todo en USD) y le añade una
 * posición en CAD para el caso de dos divisas, que el paquete no trae.
 *
 * - V5: un importe de cuatro cifras se agrupa como uno de cinco («6.000,00»
 *   junto a «17.400,00», no «6000,00»).
 * - Con dos divisas, cada importe lleva su código: «120,00» a secas no dice si
 *   son dólares o dólares canadienses. Con una sola divisa, sin código.
 */
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import empresaCompleta from '../../test/fixtures/empresa_completa.json'
import { MiCarteraPage } from '../../pages/MiCarteraPage'

type Rutas = Record<string, { status: number; json: unknown }>
type Cartera = {
  positions: Record<string, unknown>[]
  divisas: Record<string, unknown>
  summary: Record<string, unknown>
}

vi.mock('../PriceChart', () => ({ PriceChart: () => null }))

// Las alertas de precio están en la misma pestaña y el paquete no las trae.
const base: Rutas = {
  ...(empresaCompleta as { rutas: Rutas }).rutas,
  '/api/portfolio/alerts': { status: 200, json: { alerts: [], vigilancia: null } },
}

function conDosDivisas(): Rutas {
  const rutas: Rutas = structuredClone(base)
  const cartera = rutas['/api/portfolio'].json as Cartera
  const usd = cartera.positions[0]
  cartera.positions.push({
    ...usd,
    id: 2,
    symbol: 'RY.TO',
    name: 'Royal Bank',
    currency: 'CAD',
    quantity: 50,
    cost_basis: 120,
    invested: 6000,
    price: 130,
    market_value: 6500,
    unrealized_pnl: 500,
    unrealized_pct: 500 / 6000,
  })
  cartera.divisas = { ...cartera.divisas, mezcla_de_divisas: true, monedas: { USD: 18000, CAD: 4745 } }
  return rutas
}

// Revisión de la Fase 1 (A3): toda la cartera en CAD. Las filas van en CAD y los
// totales en USD; el backend ya lo marca como mezcla.
function soloCad(): Rutas {
  const rutas = conDosDivisas()
  const cartera = rutas['/api/portfolio'].json as Cartera
  cartera.positions = cartera.positions.filter((p) => p.currency === 'CAD')
  cartera.divisas = { ...cartera.divisas, mezcla_de_divisas: true, monedas: { CAD: 4745 } }
  return rutas
}

function servir(rutas: Rutas) {
  vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
    const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
    const r = rutas[url]
    return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
  }))
}

const fila = (simbolo: string) =>
  screen.getAllByRole('row').find((r) => r.querySelector('a')?.textContent?.includes(simbolo))

const pintar = (pestana = 'posiciones') =>
  render(<MemoryRouter initialEntries={[`/cartera?pestana=${pestana}`]}><MiCarteraPage /></MemoryRouter>)

afterEach(() => vi.unstubAllGlobals())

describe('cifras de la cartera', () => {
  it('una fracción se lee entera: 0,05 bitcoins no son «0» ni 1,5 acciones «2»', async () => {
    const rutas = conDosDivisas()
    const [acme, ry] = (rutas['/api/portfolio'].json as Cartera).positions
    acme.quantity = 0.05
    ry.quantity = 1.5
    servir(rutas)
    pintar()
    await screen.findAllByRole('row')
    const celdas = (s: string) => [...fila(s)!.querySelectorAll('td')].map((c) => c.textContent)
    expect(celdas(String(acme.symbol))).toContain('0,05')
    expect(celdas('RY.TO')).toContain('1,5')
  })

  it('con una sola divisa, importes sin código y agrupados en es-ES', async () => {
    servir(base)
    pintar()
    expect(await screen.findByText('Invertido')).toBeInTheDocument()
    const ko = fila('KO')!
    expect(ko.textContent).toContain('58,00')
    expect(ko.textContent).toContain('18.000,00')
    expect(ko.textContent).not.toMatch(/USD|CAD/)
  })

  it('con dos divisas, cada importe dice la suya y los totales la base', async () => {
    servir(conDosDivisas())
    pintar()
    expect(await screen.findByText('Invertido')).toBeInTheDocument()
    const ry = fila('RY.TO')!
    expect(ry.textContent).toContain('120,00\u00a0CAD')
    expect(ry.textContent).toContain('6.500,00\u00a0CAD') // V5: cuatro cifras, con punto
    expect(ry.textContent).toContain('+500,00\u00a0CAD')
    expect(fila('KO')!.textContent).toContain('58,00\u00a0USD')
    expect(screen.getByText('Invertido').parentElement?.textContent).toBe('Invertido17.400,00\u00a0USD')
  })

  it('con una sola divisa que no es la base, filas y totales dicen la suya', async () => {
    servir(soloCad())
    pintar()
    expect(await screen.findByText('Invertido')).toBeInTheDocument()
    expect(fila('RY.TO')!.textContent).toContain('6.500,00\u00a0CAD')
    expect(screen.getByText('Invertido').parentElement?.textContent).toMatch(/\u00a0USD$/)
    expect(screen.getByText(/· todo convertido a USD/).textContent).toBe('1 divisa · todo convertido a USD')
  })

  it('el riesgo abierto se escribe de su lado del tope y el margen no sale «0,0 %» (revisión 10)', async () => {
    // Con 5,97 el número grande decía «6,0 %» sin rojo y «quedan 0,0 % de margen».
    const rutas: Rutas = structuredClone(base)
    const cartera = rutas['/api/portfolio'].json as Cartera & { risk_budget: Record<string, unknown> }
    cartera.risk_budget = { ...cartera.risk_budget, riesgo_total_pct: 5.97, tope_pct: 6, margen_pct: 0.03, avisos: [] }
    servir(rutas)
    // El riesgo abierto está en la pestaña Riesgo.
    pintar('riesgo')
    expect(await screen.findByText('5,97 %')).toBeInTheDocument()
    expect(screen.getByText(/quedan 0,03 % de margen/)).toBeInTheDocument()
  })

  it('un P&L que se escribe cero no sale en verde (revisión 13)', async () => {
    // Con `value >= 0`, «0,00 (0,0 %)» se pintaba como una ganancia.
    const rutas: Rutas = structuredClone(base)
    const cartera = rutas['/api/portfolio'].json as Cartera
    Object.assign(cartera.positions[0], { unrealized_pnl: 0.001, unrealized_pct: 0.00001 })
    servir(rutas)
    pintar()
    expect(await screen.findByText('Invertido')).toBeInTheDocument()
    const pnl = [...fila('KO')!.querySelectorAll('span.inline-flex')].find((s) => s.textContent === '0,00(0,0 %)')!
    expect(pnl.className.split(/\s+/)).not.toContain('text-emerald-600')
    expect(pnl.className.split(/\s+/)).toContain('text-slate-500')
  })
})

