/**
 * Resultados, con reportes ya pagados y con dos empresas:
 *
 * - La fila decía «analizado» y no había nada que pulsar;
 *   el resumen, los riesgos y las citas no se podían volver a leer.
 * - Analizados del nuevo al viejo, la comparación entre los
 *   dos no se podía pedir.
 * - Al acabar el análisis de ACME con OTRA elegida, salía la
 *   lista de ACME, y el siguiente «Ver qué costaría» pedía un reporte de ACME a OTRA.
 * - «Ver análisis» de ACME, pulsado mientras cargaba OTRA, se quedaba bajo
 *   «Reportes de OTRA» sin decir de quién era.
 *
 * El estado de la IA se comparte en el módulo `llm`: cada test lo importa de nuevo.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const NUEVO = '26-000010'
const PREVIO = '25-000090'
const referencia = (accession: string, fecha: string) => ({
  accession_no: accession, form_type: '10-Q', filed_at: fecha, source_url: `https://www.sec.gov/${accession}.htm`,
})
const extraccion = (symbol: string, accession: string, fecha: string, anterior: unknown = null) => ({
  ...referencia(accession, fecha), id: 1, symbol, kind: 'extraccion',
  datos: { resumen: `Resumen de ${symbol} ${accession}`, menciona_guidance: false, guidance: [], temas: [],
           riesgos: [{ tema: 'aranceles', descripcion: 'encarecen el coste', texto_literal: 'New tariffs may raise our costs.' }] },
  verificacion: { citas: 1, verificadas: 1, fallidas: 0, tasa: 1, nota: '', fallos: [] },
  model: 'm', usage: null, created_at: '2026-08-02T00:00:00+00:00', generado_por: 'ia', comparable_con: anterior,
})
const comparacion = (contra: unknown) => ({
  ...extraccion('ACME', NUEVO, '2026-02-01'), kind: 'comparacion', disponible: true, nota: 'Sobre los dos JSON.', contra,
  datos: { cambios_de_guidance: [], cambios_de_tema: [], riesgos_nuevos: ['aranceles'], riesgos_que_desaparecen: [],
           resumen_del_cambio: 'Aparecen los aranceles.', variaciones_calculadas: [] },
})
const historial = (symbol: string, extracciones: unknown[] = [], comparaciones: unknown[] = []) => ({
  symbol, extracciones, comparaciones, trimestres: extracciones.length, serie_guidance: [], nota: '', disclaimer: 'Extraído por IA. NO una recomendación.',
})
const disponibles = (symbol: string, ...filas: [string, string, boolean][]) => ({
  symbol, limitacion_transcripciones: 'Sin transcripciones.',
  filings: filas.map(([accession, fecha, analizado]) => ({ type: '10-Q', filed_at: fecha, accession_no: accession, url: 'https://www.sec.gov/x.htm', analizado })),
})
const DOS_ANALIZADOS: [string, string, boolean][] = [[NUEVO, '2026-02-01', true], [PREVIO, '2025-11-01', true]]

type Respuesta = { status: number; json: unknown }
type Rutas = Record<string, Respuesta | Promise<Respuesta>>
const ok = (json: unknown): Respuesta => ({ status: 200, json })

async function abrir(rutas: Rutas, { ia = true } = {}) {
  const pedidas: string[] = []
  const todas: Rutas = {
    '/api/meta/llm': ok({ configured: ia, model: ia ? 'm' : null }),
    '/api/watchlist': ok({ items: [{ symbol: 'ACME' }, { symbol: 'OTRA' }] }),
    ...rutas,
  }
  vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL, init?: RequestInit) => {
    const clave = `${init?.method === 'POST' ? 'POST ' : ''}${String(e)}`
    pedidas.push(clave)
    const r = await (todas[clave] ?? { status: 404, json: { detail: `sin fixture: ${clave}` } })
    return new Response(JSON.stringify(r.json), { status: r.status })
  }))
  const { EarningsPage } = await import('./EarningsPage')
  render(<MemoryRouter><EarningsPage /></MemoryRouter>)
  fireEvent.click(await screen.findByRole('button', { name: 'ACME' }))
  await screen.findByText('Reportes de ACME')
  return { pedidas, rutas: todas }
}
const filaDel = (fecha: string) => screen.getByText(fecha).closest('li')!

beforeEach(() => vi.resetModules())
afterEach(() => vi.unstubAllGlobals())

describe('releer un reporte ya pagado (24 dic)', () => {
  it('con la IA apagada también, con su comparación y el enlace al reporte anterior', async () => {
    const { pedidas } = await abrir({
      '/api/earnings/ACME/disponibles': ok(disponibles('ACME', ...DOS_ANALIZADOS)),
      '/api/earnings/ACME': ok(historial('ACME',
        [extraccion('ACME', NUEVO, '2026-02-01', referencia(PREVIO, '2025-11-01')), extraccion('ACME', PREVIO, '2025-11-01')],
        [comparacion(referencia(PREVIO, '2025-11-01'))])),
    }, { ia: false })
    expect(screen.queryByText(`Resumen de ACME ${NUEVO}`)).toBeNull()
    fireEvent.click(within(filaDel('1 feb 2026')).getByRole('button', { name: 'Ver análisis' }))
    expect(screen.getByText(`Resumen de ACME ${NUEVO}`)).toBeInTheDocument()
    expect(screen.getByText('«New tariffs may raise our costs.»')).toBeInTheDocument()
    expect(screen.getByText('Aparecen los aranceles.')).toBeInTheDocument()
    expect(screen.getByText('Qué cambió desde el 10-Q del 1 nov 2025')).toBeInTheDocument()
    // Leía `contra.url`, que el backend no manda: el enlace salía sin destino.
    expect(screen.getByRole('link', { name: /^Trimestre anterior \(10-Q\)/ })).toHaveAttribute('href', `https://www.sec.gov/${PREVIO}.htm`)
    expect(screen.getByText('Extraído por IA. NO una recomendación.')).toBeInTheDocument()
    expect(pedidas.filter((p) => p.startsWith('POST'))).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: 'Ocultar análisis' }))
    expect(screen.queryByText(`Resumen de ACME ${NUEVO}`)).toBeNull()
  })

  it('una comparación de antes, sin contra cuál, se pinta y lo dice', async () => {
    await abrir({
      '/api/earnings/ACME/disponibles': ok(disponibles('ACME', [NUEVO, '2026-02-01', true])),
      '/api/earnings/ACME': ok(historial('ACME', [extraccion('ACME', NUEVO, '2026-02-01')], [comparacion(null)])),
    })
    fireEvent.click(screen.getByRole('button', { name: 'Ver análisis' }))
    expect(screen.getByText('Aparecen los aranceles.')).toBeInTheDocument()
    expect(screen.getByText(/^No consta con qué reporte se comparó/)).toBeInTheDocument()
  })

  it('sin la lista de la SEC, o fuera de ella, los analizados siguen a la vista', async () => {
    await abrir({
      '/api/earnings/ACME/disponibles': { status: 404, json: { detail: 'No hay filings de la SEC para ACME' } },
      '/api/earnings/ACME': ok(historial('ACME', [extraccion('ACME', PREVIO, '2025-11-01')])),
    })
    expect(screen.getByText('No hay filings de la SEC para ACME')).toBeInTheDocument()
    fireEvent.click(within(filaDel('1 nov 2025')).getByRole('button', { name: 'Ver análisis' }))
    expect(screen.getByText(`Resumen de ACME ${PREVIO}`)).toBeInTheDocument()
  })
})

describe('un análisis guardado de un reporte que la lista da por no analizado', () => {
  it('se puede leer y volver a analizar, y no sirve para comparar otro con él', async () => {
    // Un 8-K analizado por su portada, p. ej.: el backend lo ofrece otra vez.
    await abrir({
      '/api/earnings/ACME/disponibles': ok(disponibles('ACME', [NUEVO, '2026-02-01', true], [PREVIO, '2025-11-01', false])),
      '/api/earnings/ACME': ok(historial('ACME',
        [extraccion('ACME', NUEVO, '2026-02-01', referencia(PREVIO, '2025-11-01')), extraccion('ACME', PREVIO, '2025-11-01')])),
    })
    const fila = within(filaDel('1 nov 2025'))
    expect(fila.getByRole('button', { name: 'Ver análisis' })).toBeInTheDocument()
    expect(fila.getByRole('button', { name: 'Ver qué costaría' })).toBeInTheDocument()
    expect(fila.queryByText('analizado')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Comparar con el anterior' })).toBeNull()
  })
})

describe('comparar dos reportes ya pagados (24 dic)', () => {
  const EXTRACCIONES = [extraccion('ACME', NUEVO, '2026-02-01', referencia(PREVIO, '2025-11-01')), extraccion('ACME', PREVIO, '2025-11-01')]
  const CON_DOS: Rutas = {
    '/api/earnings/ACME/disponibles': ok(disponibles('ACME', ...DOS_ANALIZADOS)),
    '/api/earnings/ACME': ok(historial('ACME', EXTRACCIONES)),
  }

  it('se ofrece en el que tiene anterior, dice el coste antes y no relee el documento', async () => {
    const { pedidas, rutas } = await abrir({
      ...CON_DOS,
      [`/api/earnings/ACME/comparar?accession_no=${NUEVO}`]: ok({
        symbol: 'ACME', actual: referencia(NUEVO, '2026-02-01'), contra: referencia(PREVIO, '2025-11-01'),
        coste: { tokens_entrada: 2400, usd_estimado: 0.045, nota: 'Nota del coste.' },
      }),
      'POST /api/earnings/ACME/comparar': ok(comparacion(referencia(PREVIO, '2025-11-01'))),
    })
    expect(within(filaDel('1 nov 2025')).queryByRole('button', { name: 'Comparar con el anterior' })).toBeNull()
    const boton = within(filaDel('1 feb 2026')).getByRole('button', { name: 'Comparar con el anterior' })
    await waitFor(() => expect(boton).toBeEnabled())
    fireEvent.click(boton)
    expect(await screen.findByText('Antes de gastar: ACME, comparar el 10-Q del 1 feb 2026 con el 10-Q del 1 nov 2025')).toBeInTheDocument()
    expect(screen.getByText('0,045 USD')).toBeInTheDocument()
    expect(pedidas.some((p) => p.startsWith('POST'))).toBe(false)
    rutas['/api/earnings/ACME'] = ok(historial('ACME', EXTRACCIONES, [comparacion(referencia(PREVIO, '2025-11-01'))]))
    fireEvent.click(screen.getByRole('button', { name: 'Comparar estos dos reportes' }))
    expect(await screen.findByText('Aparecen los aranceles.')).toBeInTheDocument()
    expect(pedidas.filter((p) => p.startsWith('POST'))).toEqual(['POST /api/earnings/ACME/comparar'])
    // Hecha, ya no se ofrece otra vez.
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Comparar con el anterior' })).toBeNull())
  })

  it('con la IA apagada no se ofrece gastar, y dice por qué', async () => {
    await abrir(CON_DOS, { ia: false })
    const boton = await screen.findByRole('button', { name: 'Comparar con el anterior' })
    expect(boton).toBeDisabled()
    expect(boton.getAttribute('title')).toContain('ANTHROPIC_API_KEY')
  })

  it('si el modelo no pudo comparar, se dice el motivo', async () => {
    await abrir({
      ...CON_DOS,
      [`/api/earnings/ACME/comparar?accession_no=${NUEVO}`]: ok({
        symbol: 'ACME', actual: referencia(NUEVO, '2026-02-01'), contra: referencia(PREVIO, '2025-11-01'),
        coste: { tokens_entrada: null, usd_estimado: null, nota: 'No se pudieron contar los tokens.' },
      }),
      'POST /api/earnings/ACME/comparar': ok({ disponible: false, nota: 'No se pudo comparar: modelo no disponible' }),
    })
    const boton = screen.getByRole('button', { name: 'Comparar con el anterior' })
    await waitFor(() => expect(boton).toBeEnabled())
    fireEvent.click(boton)
    fireEvent.click(await screen.findByRole('button', { name: 'Comparar estos dos reportes' }))
    expect(await screen.findByText('No se pudo comparar: modelo no disponible')).toBeInTheDocument()
  })
})

describe('cambiar de empresa a mitad (24 dic)', () => {
  const coste = (symbol: string, accession: string) => ok({
    symbol, filing: { type: '10-Q', filed_at: '2026-02-01', accession_no: accession, url: '' }, secciones: {}, secciones_ausentes: [],
    presupuesto: { cabe: true, tokens_estimados: 1, nota: null }, coste: { tokens_entrada: 1000, usd_estimado: 0.1, nota: '' },
  })
  /** ACME y OTRA con un reporte por analizar cada una, y ACME analizándose. */
  async function analizandoAcme(final: Respuesta) {
    let acabar = () => {}
    const pagado = new Promise<Respuesta>((r) => { acabar = () => r(final) })
    const { pedidas, rutas } = await abrir({
      '/api/earnings/ACME/disponibles': ok(disponibles('ACME', [NUEVO, '2026-02-01', false])),
      '/api/earnings/ACME': ok(historial('ACME')),
      '/api/earnings/OTRA/disponibles': ok(disponibles('OTRA', ['OTRA-1', '2026-02-05', false])),
      '/api/earnings/OTRA': ok(historial('OTRA')),
      [`/api/earnings/ACME/coste?accession_no=${NUEVO}`]: coste('ACME', NUEVO),
      '/api/earnings/OTRA/coste?accession_no=OTRA-1': coste('OTRA', 'OTRA-1'),
      'POST /api/earnings/ACME/analizar': pagado,
    })
    const ver = screen.getByRole('button', { name: 'Ver qué costaría' })
    await waitFor(() => expect(ver).toBeEnabled())
    fireEvent.click(ver)
    expect(await screen.findByText('Antes de gastar: ACME, 10-Q del 1 feb 2026')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Analizar este reporte' }))
    fireEvent.click(screen.getByRole('button', { name: 'OTRA' }))
    await screen.findByText('Reportes de OTRA')
    return { pedidas, rutas, acabar: () => act(async () => acabar()) }
  }
  const HECHO = ok({ extraccion: extraccion('ACME', NUEVO, '2026-02-01'), secciones_analizadas: [], secciones_ausentes: [], comparacion: null, disclaimer: 'd' })

  it('al acabar el de ACME sigue OTRA en pantalla, y se dice que terminó', async () => {
    const { pedidas, acabar } = await analizandoAcme(HECHO)
    expect(screen.getByText('El análisis de ACME está en marcha: tarda unas decenas de segundos.')).toBeInTheDocument()
    await acabar()
    expect(await screen.findByText('El análisis de ACME ha terminado y se ha guardado: elige ACME y pulsa «Ver análisis».')).toBeInTheDocument()
    expect(screen.getByText('Reportes de OTRA')).toBeInTheDocument()
    expect(screen.queryByText(`Resumen de ACME ${NUEVO}`)).toBeNull()
    // El coste que se pide ahora es el del reporte que se ve, a su empresa.
    fireEvent.click(screen.getByRole('button', { name: 'Ver qué costaría' }))
    expect(await screen.findByText('Antes de gastar: OTRA, 10-Q del 1 feb 2026')).toBeInTheDocument()
    expect(pedidas.at(-1)).toBe('/api/earnings/OTRA/coste?accession_no=OTRA-1')
  })

  it('mientras tanto no se puede lanzar otro de pago', async () => {
    await analizandoAcme(HECHO)
    fireEvent.click(screen.getByRole('button', { name: 'Ver qué costaría' }))
    expect(await screen.findByRole('button', { name: 'Analizar este reporte' })).toBeDisabled()
  })

  it('si falla, el fallo dice de qué empresa es', async () => {
    const { acabar } = await analizandoAcme({ status: 503, json: { detail: 'modelo no disponible' } })
    await acabar()
    expect(await screen.findByText('El análisis de ACME ha fallado: modelo no disponible')).toBeInTheDocument()
  })

  it('de dos listas seguidas se queda la última pedida, aunque la primera llegue después', async () => {
    let soltar = () => {}
    const lenta = new Promise<Respuesta>((r) => { soltar = () => r(ok(disponibles('OTRA', ['OTRA-1', '2026-02-05', false]))) })
    await abrir({
      '/api/earnings/ACME/disponibles': ok(disponibles('ACME', [NUEVO, '2026-02-01', false])),
      '/api/earnings/ACME': ok(historial('ACME')),
      '/api/earnings/OTRA/disponibles': lenta,
      '/api/earnings/OTRA': ok(historial('OTRA')),
    })
    fireEvent.click(screen.getByRole('button', { name: 'OTRA' }))
    fireEvent.click(screen.getByRole('button', { name: 'ACME' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Ver reportes' })).toBeEnabled())
    await act(async () => soltar())
    expect(screen.getByText('Reportes de ACME')).toBeInTheDocument()
    expect(screen.queryByText('Reportes de OTRA')).toBeNull()
  })

  it('lo abierto de ACME mientras carga OTRA no se queda bajo «Reportes de OTRA», y dice de quién es', async () => {
    let soltar = () => {}
    const lenta = new Promise<Respuesta>((r) => { soltar = () => r(ok(disponibles('OTRA', ['OTRA-1', '2026-02-05', false]))) })
    await abrir({
      '/api/earnings/ACME/disponibles': ok(disponibles('ACME', [NUEVO, '2026-02-01', true])),
      '/api/earnings/ACME': ok(historial('ACME', [extraccion('ACME', NUEVO, '2026-02-01')])),
      '/api/earnings/OTRA/disponibles': lenta,
      '/api/earnings/OTRA': ok(historial('OTRA')),
    })
    fireEvent.click(screen.getByRole('button', { name: 'OTRA' }))
    fireEvent.click(screen.getByRole('button', { name: 'Ver análisis' }))
    expect(screen.getByRole('heading', { name: 'ACME: 10-Q · 1 feb 2026' })).toBeInTheDocument()
    await act(async () => soltar())
    expect(screen.getByText('Reportes de OTRA')).toBeInTheDocument()
    expect(screen.queryByText(`Resumen de ACME ${NUEVO}`)).toBeNull()
  })

  it('un análisis que acaba mientras se vuelve a su empresa no se borra al llegar la lista', async () => {
    const { rutas, acabar } = await analizandoAcme(HECHO)
    let soltar = () => {}
    rutas['/api/earnings/ACME/disponibles'] = new Promise<Respuesta>((r) => {
      soltar = () => r(ok(disponibles('ACME', [NUEVO, '2026-02-01', true])))
    })
    fireEvent.click(screen.getByRole('button', { name: 'ACME' }))
    await acabar()
    await act(async () => soltar())
    expect(await screen.findByText('Reportes de ACME')).toBeInTheDocument()
    expect(screen.getByText(`Resumen de ACME ${NUEVO}`)).toBeInTheDocument()
  })
})

describe('lo recién pagado, si no se puede recargar todo (24 dic)', () => {
  const COSTE = ok({
    symbol: 'ACME', filing: { type: '10-Q', filed_at: '2026-02-01', accession_no: NUEVO, url: '' }, secciones: {}, secciones_ausentes: [],
    presupuesto: { cabe: true, tokens_estimados: 1, nota: null }, coste: { tokens_entrada: 1000, usd_estimado: 0.1, nota: '' },
  })
  async function analizar(alAcabar: Rutas) {
    const { rutas } = await abrir({
      '/api/earnings/ACME/disponibles': ok(disponibles('ACME', [NUEVO, '2026-02-01', false], [PREVIO, '2025-11-01', false])),
      '/api/earnings/ACME': ok(historial('ACME')),
      [`/api/earnings/ACME/coste?accession_no=${NUEVO}`]: COSTE,
      'POST /api/earnings/ACME/analizar': ok({
        extraccion: extraccion('ACME', NUEVO, '2026-02-01'), secciones_analizadas: [], secciones_ausentes: [], comparacion: null, disclaimer: 'd',
      }),
    })
    const ver = within(filaDel('1 feb 2026')).getByRole('button', { name: 'Ver qué costaría' })
    await waitFor(() => expect(ver).toBeEnabled())
    fireEvent.click(ver)
    const boton = await screen.findByRole('button', { name: 'Analizar este reporte' })
    Object.assign(rutas, alAcabar)
    fireEvent.click(boton)
    await screen.findByText(`Resumen de ACME ${NUEVO}`)
  }

  it('con EDGAR caído, la fila queda analizada, se puede releer y no se ofrece pagarla otra vez', async () => {
    await analizar({
      '/api/earnings/ACME/disponibles': { status: 404, json: { detail: 'EDGAR no responde' } },
      '/api/earnings/ACME': ok(historial('ACME', [extraccion('ACME', NUEVO, '2026-02-01')])),
    })
    expect(await screen.findByText('El análisis se ha guardado, pero la pantalla no se pudo actualizar entera: EDGAR no responde')).toBeInTheDocument()
    const fila = within(filaDel('1 feb 2026'))
    expect(fila.getByText('analizado')).toBeInTheDocument()
    expect(fila.getByRole('button', { name: 'Ocultar análisis' })).toBeInTheDocument()
    expect(fila.queryByRole('button', { name: 'Ver qué costaría' })).toBeNull()
    // El resto de la lista sigue como estaba.
    expect(within(filaDel('1 nov 2025')).getByRole('button', { name: 'Ver qué costaría' })).toBeInTheDocument()
  })

  it('si lo que falla es el historial, tampoco se pierde el resultado ni la lista', async () => {
    await analizar({
      '/api/earnings/ACME/disponibles': ok(disponibles('ACME', [NUEVO, '2026-02-01', true], [PREVIO, '2025-11-01', false])),
      '/api/earnings/ACME': { status: 503, json: { detail: 'la base de datos está ocupada' } },
    })
    expect(await screen.findByText(/la base de datos está ocupada$/)).toBeInTheDocument()
    expect(within(filaDel('1 feb 2026')).getByText('analizado')).toBeInTheDocument()
    expect(screen.getByText(`Resumen de ACME ${NUEVO}`)).toBeInTheDocument()
  })
})
