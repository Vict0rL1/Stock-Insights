/**
 * Ítem 2.1, Expectativas: dos fallos que no se veían.
 *
 * - La calibración hacía `() => setCal(null)`: un fallo y «todavía no hay pares»
 *   se pintaban igual, con la sección desaparecida.
 * - Un evento que no cargaba guardaba el fallo en un mensaje que solo se pintaba
 *   con el evento cargado: «Cargando evento…» para siempre.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import empresaCompleta from '../../test/fixtures/empresa_completa.json'
import { ExpectativasSection } from './ExpectativasSection'

type Rutas = Record<string, { status: number; json: unknown }>
const ACME = (empresaCompleta as { rutas: Rutas }).rutas
const FALLO = { status: 502, json: { detail: 'el servidor no respondió' } }

afterEach(() => vi.unstubAllGlobals())

function servir(rutas: Rutas) {
  vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL) => {
    const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
    const r = rutas[url]
    return new Response(JSON.stringify(r ? r.json : { detail: `sin fixture: ${url}` }), { status: r ? r.status : 404 })
  }))
}

describe('resultados frente a expectativas', () => {
  it('una calibración que no carga lo dice, con su motivo; los eventos siguen', async () => {
    servir({ ...ACME, '/api/expectativas/calibracion?symbol=ACME': FALLO })
    render(<ExpectativasSection symbol="ACME" />)
    expect(await screen.findByText('No se pudo cargar la calibración histórica: el servidor no respondió')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: /^Resultados 2026-Q2/ })).toBeInTheDocument()
  })

  it('una calibración sin pares dice que aún no hay con qué medir, no que falló', async () => {
    servir({ ...ACME, '/api/expectativas/calibracion?symbol=ACME': { status: 200, json: { pares: 0, por_fuente: {}, nota: '' } } })
    render(<ExpectativasSection symbol="ACME" />)
    expect(await screen.findByText(/^Todavía no hay pares de expectativa y resultado/)).toBeInTheDocument()
    expect(screen.queryByText(/No se pudo cargar la calibración/)).toBeNull()
  })

  it('un evento que no carga lo dice en vez de quedarse «cargando» para siempre', async () => {
    servir({ ...ACME, '/api/expectativas/eventos/1': FALLO })
    render(<ExpectativasSection symbol="ACME" />)
    expect(await screen.findByText('No se pudo cargar el evento: el servidor no respondió')).toBeInTheDocument()
    expect(screen.queryByText(/Cargando/)).toBeNull()
  })

  it('un BPA de céntimos se escribe como un precio, no «0,00»', async () => {
    // Revisión 5: una tercera copia del formateador de métricas escribía el BPA
    // esperado de 0,0042 y el real de 0,0038 como «0,00 0,00».
    const evento = structuredClone(ACME['/api/expectativas/eventos/1'].json) as {
      por_fuente: Record<string, { metrica: string; esperado: { valor: number | null }; real: number | null }[]>
    }
    const bpa = evento.por_fuente.consenso.find((c) => c.metrica === 'eps_diluted')!
    bpa.esperado.valor = 0.0042
    bpa.real = 0.0038
    servir({ ...ACME, '/api/expectativas/eventos/1': { status: 200, json: evento } })
    render(<ExpectativasSection symbol="ACME" />)
    expect(await screen.findByText('0,0042')).toBeInTheDocument()
    expect(screen.getAllByText('0,0038').length).toBeGreaterThan(0)
  })

  it('las cifras de un evento, cada una en su forma y de su lado', async () => {
    // Revisión 6: códigos en crudo en «parcial: sin resultado para…», un
    // invalidado «real 18,0 %, umbral 18,0 %» y una sorpresa absoluta «0,00».
    const evento = structuredClone(ACME['/api/expectativas/eventos/1'].json) as {
      parcial: boolean; sin_resultado: string[]
      impacto_en_tesis: { real?: number; umbral?: number }[]
      por_fuente: Record<string, { metrica: string; esperado: { valor: number | null }; real: number | null;
        sorpresa: number | null; tipo_sorpresa: string; lectura: string }[]>
    }
    evento.parcial = true
    evento.sin_resultado = ['eps_diluted', 'revenue']
    evento.impacto_en_tesis[0].real = 0.1796
    const bpa = evento.por_fuente.consenso.find((c) => c.metrica === 'eps_diluted')!
    Object.assign(bpa, { esperado: { ...bpa.esperado, valor: -0.0042 }, real: -0.0038, sorpresa: 0.0004,
                         tipo_sorpresa: 'absoluta (referencia no positiva)', lectura: 'supera' })
    servir({ ...ACME, '/api/expectativas/eventos/1': { status: 200, json: evento } })
    const { container } = render(<ExpectativasSection symbol="ACME" />)
    expect(await screen.findByText(/parcial: sin resultado para BPA diluido, ingresos/)).toBeInTheDocument()
    expect(container.textContent).toContain('real 17,96\u00a0%, umbral 18,0\u00a0%')
    expect(screen.getByText('+0,0004')).toBeInTheDocument()
  })

  it('una estimación de otro trimestre se enseña marcada y la pantalla dice cuál era', async () => {
    // Revisión 12, visual: el modelo interno estimó el trimestre que cierra el
    // 31 mar y la pantalla lo comparaba con el real del 2026-Q2 sin decirlo. Las
    // filas son inmutables; el backend marca la comparación y aquí se dice.
    const evento = structuredClone(ACME['/api/expectativas/eventos/1'].json) as {
      parcial: boolean; sin_resultado: string[]; no_comparables?: string[]
      por_fuente: Record<string, { metrica: string; lectura: string; sorpresa?: number | null; periodo_distinto?: unknown }[]>
    }
    const motivo = 'estimó el trimestre que cierra el 31 mar 2026, y el real es de 2026-Q2, que cierra el 30 jun 2026'
    for (const c of evento.por_fuente.modelo_interno) {
      Object.assign(c, { lectura: 'desconocido', sorpresa: undefined, motivo,
                         periodo_distinto: { estimado_fin: '2026-03-31', real_fin: '2026-06-30', real_periodo: '2026-Q2', motivo } })
    }
    Object.assign(evento, { parcial: true, sin_resultado: [], no_comparables: ['gross_margin', 'operating_margin'] })
    servir({ ...ACME, '/api/expectativas/eventos/1': { status: 200, json: evento } })
    render(<ExpectativasSection symbol="ACME" />)
    expect(await screen.findByText(`Modelo interno (de la app): ${motivo}. Esas filas no comparan el mismo trimestre: no cuentan en la lectura ni en la calibración.`)).toBeInTheDocument()
    expect(screen.getAllByText('otro trimestre')).toHaveLength(evento.por_fuente.modelo_interno.length)
    expect(screen.getByText('parcial: sin expectativa del mismo trimestre para margen bruto, margen operativo')).toBeInTheDocument()
  })

  it('la calibración dice qué miden «Error medio» y «Cerca», y cuántos pares quedan fuera', async () => {
    // Revisión 12, visual: «Cerca 0 %» y «25 %» sin decir de qué.
    const cal = structuredClone(ACME['/api/expectativas/calibracion?symbol=ACME'].json) as Record<string, unknown>
    Object.assign(cal, {
      definiciones: 'Error medio: la media del error sin signo. Cerca: la parte de los pares que cayó dentro de la tolerancia (±1\u00a0% en ingresos).',
      excluidos_otro_trimestre: 4,
    })
    servir({ ...ACME, '/api/expectativas/calibracion?symbol=ACME': { status: 200, json: cal } })
    const { container } = render(<ExpectativasSection symbol="ACME" />)
    await screen.findByText(/^Calibración histórica/)
    await waitFor(() => expect(container.textContent).toContain('Cerca: la parte de los pares que cayó dentro de la tolerancia (±1\u00a0% en ingresos).'))
    expect(container.textContent).toContain('4 pares quedan fuera: la expectativa estimó otro trimestre que el del resultado.')
  })

  it('tras «Capturar expectativas» la lectura sigue a la vista mientras recarga', async () => {
    // Revisión del 2.1: la recarga pasaba por «cargando» y la lectura, la
    // lista y la calibración desaparecían; la página saltaba.
    let recargando = false
    const pedidas: string[] = []
    vi.stubGlobal('fetch', vi.fn((e: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      pedidas.push(`${init?.method ?? 'GET'} ${url}`)
      if (init?.method === 'POST') {
        recargando = true
        return Promise.resolve(new Response(JSON.stringify({ registradas: [], sin_fuente: [] }), { status: 200 }))
      }
      if (recargando) return new Promise<Response>(() => {})
      const r = ACME[url]
      return Promise.resolve(new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 }))
    }))
    render(<ExpectativasSection symbol="ACME" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Capturar expectativas' }))
    await waitFor(() => expect(pedidas.filter((p) => p === 'GET /api/expectativas/eventos/1')).toHaveLength(2))
    expect(screen.getByRole('button', { name: 'Capturar expectativas' })).toBeInTheDocument()
    expect(screen.queryByText(/^Cargando/)).toBeNull()
  })

  /** Las lecturas del fixture, y la respuesta que se diga a cada POST. */
  function conRespuestas(posts: Record<string, unknown>, rutas: Rutas = ACME) {
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      if (init?.method === 'POST') return new Response(JSON.stringify(posts[url]), { status: 200 })
      const r = rutas[url]
      return new Response(JSON.stringify(r ? r.json : {}), { status: r ? r.status : 404 })
    }))
    render(<ExpectativasSection symbol="ACME" />)
  }

  it('«Registrar resultados» dice que el 10-Q aún no está, en vez de parecer que no hace nada', async () => {
    // TESIS-1: la respuesta se tiraba. Ahora que ya no se guarda el trimestre
    // anterior, sin este texto el botón no haría nada visible.
    conRespuestas({ '/api/expectativas/eventos/1/resultados': { registrados: [], motivo: 'Todavía no hay nada que registrar: aún no está en EDGAR.' } })
    fireEvent.click(await screen.findByRole('button', { name: 'Registrar resultados (EDGAR)' }))
    expect(await screen.findByText('Todavía no hay nada que registrar: aún no está en EDGAR.')).toBeInTheDocument()
  })

  it('lo registrado se nombra con sus etiquetas, no con códigos', async () => {
    conRespuestas({ '/api/expectativas/eventos/1/resultados': { registrados: ['revenue', 'eps_diluted'], trimestre: '2026-Q2' } })
    fireEvent.click(await screen.findByRole('button', { name: 'Registrar resultados (EDGAR)' }))
    const texto = await screen.findByText(/^Registrado de 2026-Q2:/)
    expect(texto.textContent).not.toMatch(/revenue|eps_diluted/)
  })

  it('«Capturar expectativas» dice qué fuente faltó y si la fecha se ha movido', async () => {
    conRespuestas({ '/api/expectativas/eventos/1/capturar': {
      registradas: [{}], ya_existian: 2, sin_fuente: ['guidance: ninguna previsión verificada'],
      fecha_prevista: '2026-10-29', fecha_anterior: '2026-10-22' } })
    fireEvent.click(await screen.findByRole('button', { name: 'Capturar expectativas' }))
    expect(await screen.findByText(
      'La fecha prevista pasa del 22 oct 2026 al 29 oct 2026. 1 expectativa capturada (2 ya estaban). Sin fuente: guidance: ninguna previsión verificada',
    )).toBeInTheDocument()
  })

  it('un BPA que se deja para otra vez se dice junto a lo registrado', async () => {
    // Sin saber si la acción se ha desdoblado no se guarda: la fila no se corrige.
    const pendiente = 'El BPA diluido no se ha registrado todavía, porque no se pudo comprobar si la acción se ha desdoblado.'
    conRespuestas({ '/api/expectativas/eventos/1/resultados': { registrados: ['revenue'], trimestre: '2026-Q2', pendiente } })
    const boton = await screen.findByRole('button', { name: 'Registrar resultados (EDGAR)' })
    fireEvent.click(boton)
    expect(await screen.findByText(`Registrado de 2026-Q2: ingresos. ${pendiente}`)).toBeInTheDocument()
    cleanup()
    // Y si era lo único que faltaba, no se dice que ya estaba todo guardado.
    conRespuestas({ '/api/expectativas/eventos/1/resultados': { registrados: [], trimestre: '2026-Q2', pendiente } })
    fireEvent.click(await screen.findByRole('button', { name: 'Registrar resultados (EDGAR)' }))
    expect(await screen.findByText(pendiente)).toBeInTheDocument()
  })

  it.each([
    ['Capturar expectativas', '/api/expectativas/eventos/1/capturar'],
    ['Preparar próximos resultados', '/api/expectativas/ACME/proximos-resultados'],
  ])('un 409 de «%s» también recarga: ha podido mover la fecha del evento', async (nombre, ruta) => {
    // El calendario adelantó los resultados: se guarda la fecha nueva y DESPUÉS se niega
    // la captura. La pantalla seguía con «30 jul 2026».
    const lista = '/api/expectativas/eventos?symbol=ACME'
    const detalle = 'No se capturan expectativas: puede que el resultado ya se conozca. La fecha prevista ha pasado del 30 jul 2026 al 21 jul 2026.'
    let movida = false
    const lecturas: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof e === 'string' ? e : e instanceof URL ? e.pathname + e.search : e.url
      if (init?.method === 'POST') {
        movida = url === ruta
        return new Response(JSON.stringify({ detail: detalle }), { status: 409 })
      }
      if (movida) lecturas.push(url)
      const json = structuredClone(ACME[url].json) as { eventos?: { id: number; fecha_prevista: string }[] }
      if (movida && url === lista) json.eventos!.find((x) => x.id === 1)!.fecha_prevista = '2026-07-21'
      return new Response(JSON.stringify(json), { status: 200 })
    }))
    render(<ExpectativasSection symbol="ACME" />)
    expect(await screen.findByRole('button', { name: /^Resultados 2026-Q2 · 30 jul 2026/ })).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: nombre }))
    expect(await screen.findByText(detalle)).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: /^Resultados 2026-Q2 · 21 jul 2026/ })).toBeInTheDocument()
    expect(lecturas).toContain('/api/expectativas/eventos/1')
  })

  it('dice si la fecha escrita a mano no coincide con la del calendario', async () => {
    const aviso = 'La fecha de este evento, el 22 oct 2026, la escribiste tú y no se cambia; el calendario de resultados dice el 29 oct 2026.'
    conRespuestas({ '/api/expectativas/eventos/1/capturar': {
      registradas: [{}], ya_existian: 0, sin_fuente: [], fecha_prevista: '2026-10-22', fecha_anterior: null, aviso_fecha: aviso } })
    fireEvent.click(await screen.findByRole('button', { name: 'Capturar expectativas' }))
    expect(await screen.findByText(`${aviso} 1 expectativa capturada.`)).toBeInTheDocument()
  })

  it('«Preparar próximos resultados» no dice «creado» de un evento que ya existía', async () => {
    const evento = { id: 1, symbol: 'ACME', tipo: 'earnings', periodo: '2026-Q3', fecha_prevista: '2026-10-29' }
    const captura = { registradas: [], ya_existian: 6, sin_fuente: [], fecha_prevista: '2026-10-29', fecha_anterior: null }
    conRespuestas({ '/api/expectativas/ACME/proximos-resultados': { evento, captura, creado: false } })
    fireEvent.click(await screen.findByRole('button', { name: 'Preparar próximos resultados' }))
    expect(await screen.findByText('Evento 2026-Q3 ya existente. 0 expectativas capturadas (6 ya estaban).')).toBeInTheDocument()
  })

  it('unos resultados guardados de otro trimestre se dicen, y también un BPA reescalado', async () => {
    const evento = structuredClone(ACME['/api/expectativas/eventos/1'].json) as {
      reales_de_otro_trimestre: unknown[]; por_fuente: Record<string, { metrica: string; desdoblamiento?: string }[]>
    }
    evento.reales_de_otro_trimestre = ['revenue', 'eps_diluted'].map((metrica) => ({ metrica, periodo: '2026-Q1', publicado: '2026-05-01' }))
    evento.por_fuente.consenso.find((c) => c.metrica === 'eps_diluted')!.desdoblamiento = 'se desdobló 10×1 el 20 jul 2026'
    conRespuestas({}, { ...ACME, '/api/expectativas/eventos/1': { status: 200, json: evento } })
    expect(await screen.findByText(/2 resultados guardados son de otro trimestre/)).toHaveTextContent(
      '2 resultados guardados son de otro trimestre (2026-Q1, publicado el 1 may 2026): no cuentan en la lectura ni en la calibración.')
    expect(screen.getByText('BPA esperado en la escala del publicado: la acción se desdobló 10×1 el 20 jul 2026.')).toBeInTheDocument()
  })
})
