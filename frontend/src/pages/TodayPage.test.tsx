/**
 * Un día sin candidatas (V3): el reparto del tamaño dice que no hay nada que
 * repartir en vez de pintar «undefined %». Con la respuesta REAL del backend
 * para ese día (`hoy_sin_candidatas.json`), que trae un aviso de la cartera y
 * por eso enseña el panel.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import hoyCompleto from '../test/fixtures/hoy_completo.json'
import hoySinCandidatas from '../test/fixtures/hoy_sin_candidatas.json'
import { bandaDeEntrada, TodayPage } from './TodayPage'

const rutas = (hoySinCandidatas as { rutas: Record<string, { status: number; json: unknown }> }).rutas

afterEach(() => vi.unstubAllGlobals())

describe('Hoy sin candidatas', () => {
  it('el reparto del tamaño dice que no hay candidatas, sin «undefined»', async () => {
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      const r = rutas[url]
      return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
    }))
    const { container } = render(<MemoryRouter><TodayPage /></MemoryRouter>)
    expect(await screen.findByText('Cómo se repartió el tamaño')).toBeInTheDocument()
    expect(screen.getByText('Hoy no hay candidatas que dimensionar.')).toBeInTheDocument()
    expect(container.textContent).not.toMatch(/undefined|NaN/)
  })

  it('el estado vacío pide la media con su banda y su cifra, como la regla', async () => {
    // Revisión 4: decía «cotizar sobre su media de 200 sesiones» cuando la regla
    // exige cerrar en o por encima de la media + 2 %. La cifra viaja ahora en los
    // `thresholds` de Hoy (decisión de Victor, 30 nov).
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      const r = rutas[url]
      return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
    }))
    const { container } = render(<MemoryRouter><TodayPage /></MemoryRouter>)
    fireEvent.click(await screen.findByRole('button', { name: /^Todas las que califican \(0\)/ }))
    await screen.findByText(/Ninguna empresa está hoy en «Comprar»/)
    expect(container.textContent).toContain('cerrar en o por encima de su media de 200 sesiones + 2\u00a0%)')
    // Revisión 5: una «Vigilar» aplazada por resultados cumple las dos y no
    // espera ningún precio; el texto no puede decir lo contrario.
    expect(container.textContent).toContain('o se aplaza (resultados en los próximos días o sin poder consultarlos, precio viejo)')
    expect(container.textContent).not.toContain('dice a qué precio')
    expect(container.textContent).not.toContain('cotizar sobre su media')
  })

  it('con el calendario de resultados caído lo dice arriba una vez, con cuántas esperan y por qué', async () => {
    const hoy = structuredClone(Object.entries(rutas).find(([r]) => r.startsWith('/api/signals/today'))![1].json) as {
      signals: { decision: Record<string, unknown> }[]
      calendario_sin_consultar?: string
      shortlist: { nota: string }
    }
    for (const s of hoy.signals.slice(0, 3)) s.decision = { ...s.decision, action: 'vigilar', owned: false, aplazada_por_calendario: true }
    hoy.calendario_sin_consultar = 'Finnhub: HTTP 502.'
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      const r = url.startsWith('/api/signals/today') ? { status: 200, json: hoy } : rutas[url]
      return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
    }))
    render(<MemoryRouter><TodayPage /></MemoryRouter>)
    const aviso = await screen.findByText(/^3 empresas cumplen las reglas de compra, pero esperan en «Vigilar»/)
    expect(aviso).toHaveAttribute('role', 'alert')
    expect(aviso.textContent).toContain('HTTP 502')
    expect(screen.getByText('esperando el calendario de resultados o la tendencia')).toBeInTheDocument()
    // «de 0 que califican» junto a «3 empresas cumplen» se contradecía, y la nota lo repetía.
    expect(screen.getByText('3 esperan al calendario de resultados')).toBeInTheDocument()
    expect(document.body.textContent).not.toContain(hoy.shortlist.nota)
  })

  it('con una sola aplazada entre muchas compras, la nota y el recuento siguen hablando de las demás', async () => {
    const completas = (hoyCompleto as { rutas: Record<string, { status: number; json: unknown }> }).rutas
    const hoy = structuredClone(Object.entries(completas).find(([r]) => r.startsWith('/api/signals/today'))![1].json) as {
      signals: { decision: Record<string, unknown> }[]
      shortlist: { nota: string }
    }
    const fila = hoy.signals[hoy.signals.length - 1]
    fila.decision = { ...fila.decision, action: 'vigilar', aplazada_por_calendario: true }
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      const r = url.startsWith('/api/signals/today') ? { status: 200, json: hoy } : completas[url]
      return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
    }))
    render(<MemoryRouter><TodayPage /></MemoryRouter>)
    await screen.findByText(/^1 empresa cumple las reglas de compra, pero espera/)
    expect(screen.getByText(hoy.shortlist.nota)).toBeInTheDocument()
    expect(screen.queryByText('1 espera al calendario de resultados')).toBeNull()
  })

  it('una lista guardada sin la banda en `thresholds` la nombra sin suponer su cifra', () => {
    expect(bandaDeEntrada({ favorable: 0.35, desfavorable: -0.35 })).toBe('con el margen de su banda')
    expect(bandaDeEntrada({ favorable: 0.35, desfavorable: -0.35, banda_tendencia_entrar_pct: 2.5 })).toBe('+ 2,5\u00a0%')
  })
})

describe('Hoy en móvil', () => {
  it('el puesto global va junto al símbolo cuando su columna no cabe (sm:hidden)', async () => {
    // Revisión 3: por debajo de 640 px la columna del puesto se ocultaba y el
    // dato no salía en ningún otro sitio de la fila.
    const completas = (hoyCompleto as { rutas: Record<string, { status: number; json: unknown }> }).rutas
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      const r = completas[url]
      return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
    }))
    const { container } = render(<MemoryRouter><TodayPage /></MemoryRouter>)
    await screen.findAllByText('HSY')
    fireEvent.click(screen.getByRole('button', { name: /^Todas \(/ }))
    const filas = container.querySelectorAll('li button[aria-expanded]')
    expect(filas.length).toBeGreaterThan(0)
    const puesto = Array.from(filas[0].querySelectorAll('span')).find((s) => /^#\d+$/.test(s.textContent ?? ''))
    expect(puesto?.className).toMatch(/(^|\s)sm:hidden(\s|$)/)
  })
})


describe('el plan de una idea, sin precio objetivo (decisión de Victor, 30 nov)', () => {
  it('enseña la zona de compra y el stop, pero no el «Objetivo» ni su %', async () => {
    // El motor lo sigue calculando para el backtest; en pantalla se leía como un
    // precio objetivo, que la app no da.
    const completas = (hoyCompleto as { rutas: Record<string, { status: number; json: unknown }> }).rutas
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      const r = completas[url]
      return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
    }))
    const { container } = render(<MemoryRouter><TodayPage /></MemoryRouter>)
    fireEvent.click(await screen.findByRole('button', { name: /^Todas las que califican/ }))
    const fila = await waitFor(() => {
      const b = container.querySelector('li button[aria-expanded]')
      expect(b).not.toBeNull()
      return b as HTMLElement
    })
    fireEvent.click(fila)
    expect(await screen.findByText('Zona de compra')).toBeInTheDocument()
    expect(screen.getByText('Stop')).toBeInTheDocument()
    expect(screen.queryByText('Objetivo')).toBeNull()
    expect(container.textContent).not.toMatch(/Tomar beneficios/)
  })
})

describe('reglas sin calibrar por un backtest de la regla anterior (decisión de Victor, 30 nov)', () => {
  type Rutas = Record<string, { status: number; json: unknown }>
  const completas = (hoyCompleto as { rutas: Rutas }).rutas

  /** La lista del día real, con `validacion_reglas` cambiada en cada respuesta. */
  function servirCon(validacion: Record<string, unknown>) {
    const rutas: Rutas = JSON.parse(JSON.stringify(completas))
    for (const r of Object.values(rutas)) {
      const json = r.json as Record<string, unknown>
      if (json && typeof json === 'object' && 'validacion_reglas' in json) {
        json.validacion_reglas = { ...(json.validacion_reglas as object), ...validacion }
      }
    }
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      const r = rutas[url]
      return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
    }))
  }

  async function abrirUnaFila() {
    const { container } = render(<MemoryRouter><TodayPage /></MemoryRouter>)
    fireEvent.click(await screen.findByRole('button', { name: /^Todas las que califican/ }))
    const fila = await waitFor(() => {
      const b = container.querySelector('li button[aria-expanded]')
      expect(b).not.toBeNull()
      return b as HTMLElement
    })
    fireEvent.click(fila)
    await screen.findByText('Zona de compra')
    return container
  }

  it('la fila dice por qué está sin calibrar y cómo volver a ejecutarlo', async () => {
    // Decía «todavía sin validar… ejecuta el backtest», como si no lo hubiera:
    // había uno, daba «calibrada», y se midió con la regla anterior.
    servirCon({ vigente: false, diferencias: ['entraba con «precio por encima de la media de 200 sesiones»'],
                guardado_en: '2026-10-28T09:00:00+00:00' })
    const container = await abrirUnaFila()
    expect(container.textContent).toContain('Reglas sin calibrar:')
    expect(container.textContent).toContain('se midió con la regla anterior')
    expect(container.textContent).toContain('scripts/run_rule_backtest.py')
    expect(container.textContent).not.toContain('Reglas mecánicas todavía sin validar')
    expect(screen.getAllByRole('link', { name: 'Señales' }).length).toBeGreaterThan(0)
  })

  it('una refutación medida con la regla anterior no se calla', async () => {
    servirCon({ vigente: false, diferencias: ['puntuaba cada empresa contra todo el universo'],
                medido: { confianza: 'refutada', n_operaciones: 90, fiable: true, esperanza_pct: -1.1, ventaja_pct: -2 } })
    const container = await abrirUnaFila()
    expect(container.textContent).toContain('Con aquellas reglas salió «refutada»')
  })

  it('sin ningún backtest guardado, lo de siempre', async () => {
    servirCon({ vigente: null })
    const container = await abrirUnaFila()
    expect(container.textContent).toContain('Reglas mecánicas todavía sin validar')
    expect(container.textContent).not.toContain('Reglas sin calibrar:')
  })
})
