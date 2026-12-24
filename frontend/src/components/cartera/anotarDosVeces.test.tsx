/**
 * Revisión del 24 dic en los formularios de Mi cartera › Tesis y vigilancia y en
 * las alertas de precio:
 *
 * - «Guardar tesis», «Guardar» un punto, «Crear alerta» y
 *   «Añadir» a la lista no se desactivaban mientras se enviaban, y dos clics
 *   guardaban dos (dos tesis iguales, dos puntos iguales).
 * - El formulario de un punto no decía de qué tesis era, y al
 *   pulsar el de otra se llevaba lo escrito: el texto de KO acababa en PEP. «quitar»
 *   un punto y «Borrar» una alerta no pedían confirmación.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest'
import { AlertasDePrecio } from './AlertasDePrecio'
import { TesisYVigilancia } from './TesisYVigilancia'

type Rutas = Record<string, unknown>
const tesisDe = (id: number, symbol: string, title: string) => ({
  thesis_id: id, symbol, title, invalidation_criteria: null,
  vigilancia: {
    saltan: 0, sin_medir: 0, total: 1, nota: '',
    disparadores: [{ id: id * 10, thesis_id: id, kind: 'metrica', descripcion: `Margen de ${symbol} por debajo del 18 %`, config: { metrica: 'operating_margin' },
      activo: true, created_at: '2026-01-05T15:00:00+00:00', last_fired_at: null, salta: false, medible: true, detalle: '' }],
  },
})
const BASE: Rutas = {
  '/api/theses/vigilancia': { tesis: [tesisDe(1, 'KO', 'Marca y dividendo'), tesisDe(2, 'PEP', 'Aperitivos')], total_saltan: 0, sin_disparadores: [], nota: '', aviso_sin_disparadores: null },
  '/api/theses/vigilancia/metricas': {
    metricas: [{ clave: 'operating_margin', etiqueta: 'Margen operativo', alto_mejor: true, unidad: 'pct' }], crecimientos: [],
    operadores: [{ clave: 'lt', etiqueta: 'por debajo de' }], nota: '',
  },
  '/api/theses/decisiones': { decisiones: [], coherencia: { decisiones: 0, nota: '' }, nota: '' },
  '/api/theses/sin-tesis': { posiciones_sin_tesis: [], watchlist_sin_tesis: [], posiciones_totales: 0, watchlist_total: 0, nota: '' },
  '/api/theses': { theses: [] },
  '/api/theses/track-record': { scenarios: [], summary: { total: 0, evaluable: 0, hits: 0, misses: 0, hit_rate: null, median_estimate_error_pct: null, note: '' } },
  '/api/watchlist': { name: 'principal', items: [] },
  '/api/portfolio/alerts': {
    alerts: [{ id: 7, symbol: 'KO', kind: 'precio', condition: { op: 'lt', price: 50 }, active: true, current_price: 58, triggered: false, estado: 'ok', motivo: '', triggered_at: null }],
    vigilancia: null,
  },
}

/** Sirve las lecturas y deja colgados los envíos, que se apuntan. */
function servir() {
  const envios: { que: string; cuerpo: unknown }[] = []
  vi.stubGlobal('fetch', vi.fn((e: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method) {
      envios.push({ que: `${init.method} ${String(e)}`, cuerpo: init.body ? JSON.parse(String(init.body)) : null })
      return new Promise<Response>(() => {})
    }
    return Promise.resolve(new Response(JSON.stringify(BASE[String(e)] ?? {}), { status: BASE[String(e)] ? 200 : 404 }))
  }))
  return envios
}
const escribir = (campo: string, value: string) => fireEvent.change(screen.getByPlaceholderText(campo), { target: { value } })
/** Dos clics seguidos en el botón, que tras el primero dice otra cosa. */
function dosClics(boton: HTMLElement, mientras: string) {
  fireEvent.click(boton)
  expect(boton).toBeDisabled()
  expect(boton).toHaveTextContent(mientras)
  fireEvent.click(boton)
}

let confirmar: MockInstance<typeof window.confirm>
beforeEach(() => {
  confirmar = vi.spyOn(window, 'confirm').mockReturnValue(false)
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('dos clics seguidos envían una vez (24 dic)', () => {
  it('guardar una tesis', async () => {
    const envios = servir()
    render(<MemoryRouter><TesisYVigilancia /></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: 'Nueva tesis' }))
    escribir('Ticker', 'ko')
    escribir('Título de la tesis', 'Marca')
    dosClics(screen.getByRole('button', { name: 'Guardar tesis' }), 'Guardando…')
    expect(envios.map((e) => e.que)).toEqual(['POST /api/theses'])
  })

  it('añadir a la lista de seguimiento', async () => {
    const envios = servir()
    render(<MemoryRouter><TesisYVigilancia /></MemoryRouter>)
    escribir('Añadir ticker', 'ko')
    dosClics(screen.getByRole('button', { name: 'Añadir' }), 'Añadiendo…')
    expect(envios.map((e) => e.que)).toEqual(['POST /api/watchlist'])
  })

  it('crear una alerta', async () => {
    const envios = servir()
    render(<MemoryRouter><AlertasDePrecio /></MemoryRouter>)
    escribir('Ticker', 'ko')
    escribir('Precio', '45')
    dosClics(screen.getByRole('button', { name: 'Crear alerta' }), 'Creando…')
    expect(envios.map((e) => e.que)).toEqual(['POST /api/portfolio/alerts'])
  })
})

describe('un punto de invalidación va a su tesis (24 dic)', () => {
  const MOTIVO = 'Por qué esto invalidaría la tesis'

  it('dice de cuál es, se lleva el foco y no arrastra lo escrito a otra', async () => {
    const envios = servir()
    render(<MemoryRouter><TesisYVigilancia /></MemoryRouter>)
    const [deKo, dePep] = await screen.findAllByRole('button', { name: '+ punto de invalidación' })
    fireEvent.click(deKo)
    expect(screen.getByText('Qué tendría que pasar para cambiar de opinión sobre KO')).toBeInTheDocument()
    expect(screen.getByText('Tesis: Marca y dividendo')).toBeInTheDocument()
    expect(screen.getByPlaceholderText(MOTIVO)).toHaveFocus()
    escribir(MOTIVO, 'el margen de KO se hunde')
    fireEvent.click(dePep)
    expect(screen.getByText('Qué tendría que pasar para cambiar de opinión sobre PEP')).toBeInTheDocument()
    expect(screen.getByPlaceholderText(MOTIVO)).toHaveValue('')
    escribir(MOTIVO, 'los aperitivos pierden cuota')
    dosClics(screen.getByRole('button', { name: 'Guardar' }), 'Guardando…')
    expect(envios).toHaveLength(1)
    expect(envios[0]).toMatchObject({ que: 'POST /api/theses/2/triggers', cuerpo: { descripcion: 'los aperitivos pierden cuota' } })
  })

  it('quitar uno pregunta cuál, y sin confirmar no lo quita', async () => {
    const envios = servir()
    render(<MemoryRouter><TesisYVigilancia /></MemoryRouter>)
    const [quitar] = await screen.findAllByRole('button', { name: 'quitar' })
    fireEvent.click(quitar)
    expect(confirmar.mock.calls[0][0]).toContain('«Margen de KO por debajo del 18 %»')
    expect(envios).toHaveLength(0)
    confirmar.mockReturnValue(true)
    fireEvent.click(quitar)
    await waitFor(() => expect(envios.map((e) => e.que)).toEqual(['DELETE /api/theses/triggers/10']))
  })

  it('borrar una alerta también', async () => {
    const envios = servir()
    render(<MemoryRouter><AlertasDePrecio /></MemoryRouter>)
    const alerta = (await screen.findByText('baja de 50,00')).closest('li')!
    fireEvent.click(within(alerta).getByRole('button', { name: 'Borrar' }))
    expect(confirmar.mock.calls[0][0]).toContain('KO (baja de 50,00)')
    expect(envios).toHaveLength(0)
    confirmar.mockReturnValue(true)
    fireEvent.click(within(alerta).getByRole('button', { name: 'Borrar' }))
    expect(envios.map((e) => e.que)).toEqual(['DELETE /api/portfolio/alerts/7'])
  })
})
