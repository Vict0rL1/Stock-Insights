/**
 * Ítem 2.1 en Señales:
 * - si los universos no llegan se dice, con su motivo y «Reintentar»; antes el
 *   fallo hacía `setUniverses([])` y quedaba solo «Mi watchlist», como si el
 *   servidor no tuviera ninguno;
 * - un backtest de reglas sin la racha perdedora no pinta «0 seguidas», la
 *   mejor racha posible, para algo que no se midió.
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SignalsPage } from './SignalsPage'

afterEach(() => vi.unstubAllGlobals())

const REGLAS = {
  n_operaciones: 12,
  fiable: false,
  tasa_acierto: 0.5,
  esperanza_pct: 1.2,
  media_ganadora_pct: 6,
  media_perdedora_pct: -4,
  referencia_pct: 0.4,
  ventaja_pct: 0.8,
  // Sin `racha_perdedora`: el tipo la declara opcional.
  coste_por_lado_pct: 0.1,
  coste_total_por_operacion_pct: 0.2,
  filtro_tendencia: true,
  umbral: 0.5,
  descartes: {},
  operaciones: [],
  sesgo_supervivencia: 'El universo es el de hoy: sesgo de supervivencia.',
  universo: ['AAPL', 'MSFT', 'KO'],
  sin_datos: [],
  periodo: { desde: '2020-01-01', hasta: '2026-01-01' },
  comparativa_sin_filtro_tendencia: { n_operaciones: 0 },
  veredicto: 'Muestra corta para concluir.',
}

// Lo que sirve `/api/signals/rule-backtest/estado` sin ningún backtest guardado.
const SIN_BACKTEST = {
  clase: 'accion',
  confianza: 'sin_calibrar',
  vigente: null,
  frase: 'Las reglas son razonables pero aún no están validadas contra histórico — ejecuta el backtest en Señales para saber si han funcionado.',
  diferencias: [],
  guardado_en: null,
  n_operaciones: null,
  medido: null,
  version_metodo: 2,
  como_ejecutar: 'cd backend && .venv/bin/python scripts/run_rule_backtest.py',
}

function servir(
  universos: { status: number; json: unknown },
  reglas: object = REGLAS,
  estado: { status: number; json: unknown } = { status: 200, json: SIN_BACKTEST },
) {
  vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
    const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
    if (url === '/api/signals/universes') return new Response(JSON.stringify(universos.json), { status: universos.status })
    if (url === '/api/signals/rule-backtest') return new Response(JSON.stringify(reglas), { status: 200 })
    if (url === '/api/signals/rule-backtest/estado?clase=accion')
      return new Response(JSON.stringify(estado.json), { status: estado.status })
    return new Response(JSON.stringify({ detail: 'sin datos en el test' }), { status: 503 })
  }))
}

describe('Señales', () => {
  it('universos que no llegan: se dice el fallo y la watchlist sigue disponible', async () => {
    servir({ status: 502, json: { detail: 'el servidor no respondió' } })
    render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    expect(await screen.findByText('No se pudieron cargar los universos: el servidor no respondió')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Mi watchlist/ })).toBeInTheDocument()
  })

  // Guarda de no regresión (pasa también con el código anterior): el arreglo
  // del fallo no puede esconder los universos que sí llegan.
  it('universos que llegan se pintan junto a la watchlist', async () => {
    servir({ status: 200, json: { universes: [{ key: 'megacaps', name: 'Megacaps', description: 'Las más grandes.', size: 30 }], note: '' } })
    render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    expect(await screen.findByRole('button', { name: /Megacaps/ })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /Mi watchlist/ })).toHaveLength(1)
    expect(screen.queryByText(/No se pudieron cargar/)).not.toBeInTheDocument()
  })

  it('sin racha perdedora en el backtest de reglas, «—» y no «0 seguidas»', async () => {
    servir({ status: 200, json: { universes: [], note: '' } })
    render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: 'Universo propio' }))
    fireEvent.click(screen.getByRole('button', { name: 'Validar reglas (comprar/vender)' }))
    const rotulo = await screen.findByText('Peor racha')
    const celda = rotulo.parentElement!
    expect(celda.textContent).not.toMatch(/0 seguidas/)
    expect(celda.textContent).toContain('—')
    expect(celda.textContent).toContain('sin dato')
  })

  it('un backtest sin muestra fiable no se pinta como rentable', async () => {
    // Revisión de M2: con 12 operaciones el veredicto dice que no sirve para
    // concluir nada, y la caja salía en verde y las cifras en positivo.
    servir({ status: 200, json: { universes: [], note: '' } })
    render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: 'Universo propio' }))
    fireEvent.click(screen.getByRole('button', { name: 'Validar reglas (comprar/vender)' }))
    const veredicto = await screen.findByText('Muestra corta para concluir.')
    expect(veredicto.className).not.toMatch(/emerald/)
    expect(veredicto.className).toContain('bg-slate-100')
    const esperanza = screen.getByText('Esperanza / operación').nextElementSibling!
    expect(esperanza.className).not.toMatch(/emerald|red/)
  })

  it('sin operaciones de un lado, su media es «—» sin color y no «+0,00 %»', async () => {
    servir({ status: 200, json: { universes: [], note: '' } },
      { ...REGLAS, fiable: true, media_ganadora_pct: null, media_perdedora_pct: -4 })
    render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: 'Universo propio' }))
    fireEvent.click(screen.getByRole('button', { name: 'Validar reglas (comprar/vender)' }))
    const ganadora = (await screen.findByText('Media ganadora')).nextElementSibling!
    expect(ganadora.textContent).toBe('—')
    expect(ganadora.className).not.toMatch(/emerald/)
    const perdedora = screen.getByText('Media perdedora').nextElementSibling!
    expect(perdedora.className).toContain('text-red-600')
  })

  it('el universo propio no recorta en silencio: nombra los que no caben y un repetido no ocupa sitio (revisión 13)', async () => {
    // Un `.slice(0, 15)` dejaba fuera a los que pasaban de quince sin decirlo, y
    // con «KO, ko» contaban dos.
    servir({ status: 200, json: { universes: [], note: '' } })
    const fetchBase = vi.mocked(fetch).getMockImplementation()!
    const enviados: string[][] = []
    vi.mocked(fetch).mockImplementation((e, init) => {
      if (init?.method === 'POST') enviados.push((JSON.parse(String(init.body)) as { symbols: string[] }).symbols)
      return fetchBase(e, init)
    })
    render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    // El estado de las reglas, cargado: mientras carga también es un `status`.
    await screen.findByText(/^Ahora:/)
    fireEvent.click(screen.getByRole('button', { name: 'Universo propio' }))
    const quince = Array.from({ length: 15 }, (_, i) => `S${i + 1}`)
    // Los repetidos, al principio: con el recorte de antes ocupaban dos de los quince.
    fireEvent.change(screen.getByRole('textbox'), { target: { value: `S1, s1, S2, ${quince.join(', ')}, TARDE, ULTIMA` } })
    expect(screen.getByRole('status')).toHaveTextContent(
      'Solo caben 15 a la vez: TARDE, ULTIMA quedan fuera de la puntuación y de las validaciones.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Validar reglas (comprar/vender)' }))
    await vi.waitFor(() => expect(enviados).toHaveLength(1))
    expect(enviados[0]).toEqual(quince)
    // Con quince o menos, sin aviso.
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'KO, ko, PEP, MSFT' } })
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('un backtest guardado con la regla anterior: «sin calibrar», por qué y cómo volver a ejecutarlo', async () => {
    // Decisión de Victor (30 nov): seguía dando «calibrada»; ahora no calibra,
    // la fila no se borra y la pantalla lo explica.
    servir({ status: 200, json: { universes: [], note: '' } }, REGLAS, {
      status: 200,
      json: {
        ...SIN_BACKTEST,
        vigente: false,
        guardado_en: '2026-10-28T09:00:00+00:00',
        diferencias: [
          'puntuaba cada empresa contra todo el universo, no dentro de su sector como la lista del día',
          'medía el stop con su propia volatilidad, no con la del motor',
        ],
        medido: { confianza: 'calibrada', n_operaciones: 120, fiable: true, esperanza_pct: 1.4, ventaja_pct: 0.6 },
        frase: 'Las reglas están sin calibrar: el último backtest guardado, del 28 oct 2026, se midió con la regla anterior.',
      },
    })
    const { container } = render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    expect(await screen.findByText('Ahora: sin calibrar.')).toBeInTheDocument()
    expect(container.textContent).toContain('se midió con la regla anterior')
    expect(container.textContent).toContain('El backtest guardado el 28 oct 2026 se midió con otras reglas')
    expect(screen.getByText(/no dentro de su sector como la lista del día/)).toBeInTheDocument()
    expect(screen.getByText(/su propia volatilidad/)).toBeInTheDocument()
    expect(container.textContent).toContain('No se borra')
    expect(screen.getByText(/^Cómo volver a ejecutarlo/)).toBeInTheDocument()
    expect(screen.getByText('cd backend && .venv/bin/python scripts/run_rule_backtest.py')).toBeInTheDocument()
    // Sin el verde de una calibración que ya no vale.
    expect(screen.getByText('Ahora: sin calibrar.').parentElement!.className).not.toMatch(/emerald/)
  })

  it('si el estado de las reglas no llega, se dice con «Reintentar» (no se supone ninguno)', async () => {
    servir({ status: 200, json: { universes: [], note: '' } }, REGLAS, { status: 502, json: { detail: 'sin base' } })
    render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    expect(await screen.findByText(/No se pudo cargar el estado del backtest de reglas/)).toBeInTheDocument()
    expect(screen.queryByText(/^Ahora:/)).toBeNull()
  })

  it('el resultado del botón dice que puntúa por sector y cuáles no tienen sector', async () => {
    servir({ status: 200, json: { universes: [], note: '' } }, {
      ...REGLAS,
      mercado: { key: 'us_sp500', name: 'EE. UU. — S&P 500' },
      puntuacion: {
        metodo: 'por_sector',
        sectores: { Financials: 3, 'Information Technology': 3 },
        sin_sector: ['ZZZZ'],
        nota: 'Cada empresa se puntúa contra las de su sector.',
      },
    })
    const { container } = render(<MemoryRouter><SignalsPage /></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: 'Universo propio' }))
    fireEvent.click(screen.getByRole('button', { name: 'Validar reglas (comprar/vender)' }))
    expect(await screen.findByText('Puntuación por sector, como la lista del día')).toBeInTheDocument()
    expect(container.textContent).toContain('Financials 3 · Information Technology 3')
    expect(container.textContent).toContain('Sin sector en ese mercado, no se puntúa: ZZZZ')
  })
})
