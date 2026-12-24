/**
 * Revisión del 24 dic: anotar, vender y borrar en Mi cartera › Posiciones, con el contrato del
 * backend (`POST /api/portfolio/positions` y `…/{id}/close`, `DELETE …/{id}`):
 *
 * - Dos clics seguidos en «Anotar compra» guardaban dos lotes.
 * - No se podía escribir la fecha de compra.
 * - Un lote anotado por error solo se podía «vender», entero y
 *   sin decir cuál, con una ganancia falsa.
 * - El segundo lote igual pedía un parámetro de la API.
 * - Un stop mal tecleado se fijaba sin preguntar y ya no se podía bajar.
 * - 0,35 BTC salía como «0» acciones.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest'
import empresaCompleta from '../../test/fixtures/empresa_completa.json'
import { hoyEnCampo } from '../../lib/entrada'
import { MiCarteraPage } from '../../pages/MiCarteraPage'

vi.mock('../PriceChart', () => ({ PriceChart: () => null }))

type Respuesta = { status: number; json: unknown }
type Rutas = Record<string, Respuesta | 'pendiente' | Promise<Respuesta>>
type Fila = Record<string, unknown>
type Cartera = { positions: Fila[]; closed_positions: Fila[] }

const POSICIONES = '/api/portfolio/positions'
const CERRADA = {
  id: 9, symbol: 'PEP', quantity: 100, cost_basis: 60, realized_pnl: 4400, opened_at: '2026-01-05T15:00:00+00:00',
  closed_at: '2026-06-01T15:00:00+00:00', currency: 'USD', realized_pnl_base: 4400,
}
const ok = (json: unknown): Respuesta => ({ status: 200, json })

/** La cartera real de ACME (KO: 300 acciones a 58,00) con lo que cambie cada
 *  caso. Devuelve lo que se manda al servidor. */
function pintar(rutas: Rutas = {}, cambiar: (c: Cartera) => void = () => {}) {
  const todas: Rutas = structuredClone((empresaCompleta as { rutas: Record<string, Respuesta> }).rutas)
  todas['/api/portfolio/alerts'] = ok({ alerts: [], vigilancia: null })
  cambiar((todas['/api/portfolio'] as Respuesta).json as Cartera)
  Object.assign(todas, rutas)
  const envios: { que: string; cuerpo: unknown }[] = []
  vi.stubGlobal('fetch', vi.fn(async (e: RequestInfo | URL, init?: RequestInit) => {
    const que = `${init?.method ?? 'GET'} ${String(e)}`
    if (init?.method) envios.push({ que, cuerpo: init.body ? JSON.parse(String(init.body)) : null })
    const r = todas[que] ?? todas[String(e)]
    if (r === 'pendiente') return new Promise<Response>(() => {})
    const { json = {}, status = 404 } = (await r) ?? {}
    return new Response(JSON.stringify(json), { status })
  }))
  render(<MemoryRouter initialEntries={['/cartera?pestana=posiciones']}><MiCarteraPage /></MemoryRouter>)
  return { envios, rutas: todas }
}

const compra = () => within(screen.getByRole('form', { name: 'Anotar una compra' }))
const filaDe = (simbolo: string) => screen.getAllByRole('row').find((r) => r.querySelector('a')?.textContent?.includes(simbolo))!
async function escribirCompra({ fecha }: { fecha?: string } = {}) {
  await screen.findByText('Invertido')
  fireEvent.change(compra().getByPlaceholderText('Ticker (p. ej. KO)'), { target: { value: 'pep' } })
  fireEvent.change(compra().getByPlaceholderText('Nº de acciones'), { target: { value: '5' } })
  fireEvent.change(compra().getByPlaceholderText('Precio de compra por acción'), { target: { value: '150' } })
  if (fecha !== undefined) fireEvent.change(compra().getByLabelText('Fecha de compra (vacío = hoy)'), { target: { value: fecha } })
}
const anotar = () => fireEvent.click(compra().getByRole('button', { name: 'Anotar compra' }))

let confirmar: MockInstance<typeof window.confirm>
beforeEach(() => {
  confirmar = vi.spyOn(window, 'confirm').mockReturnValue(true)
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('anotar una compra', () => {
  it('mientras se guarda, el botón lo dice y un segundo envío no sale', async () => {
    const { envios } = pintar({ [`POST ${POSICIONES}`]: 'pendiente' })
    await escribirCompra()
    anotar()
    const boton = compra().getByRole('button')
    expect(boton).toBeDisabled()
    expect(boton).toHaveTextContent('Anotando…')
    fireEvent.click(boton)
    fireEvent.submit(screen.getByRole('form', { name: 'Anotar una compra' }))
    expect(envios).toHaveLength(1)
  })

  it('con la fecha escrita, va como `opened_at`; vacía o de hoy, no', async () => {
    const { envios } = pintar({ [`POST ${POSICIONES}`]: ok({ id: 5, symbol: 'PEP' }) })
    await escribirCompra({ fecha: '2026-03-02' })
    anotar()
    await waitFor(() => expect(envios).toHaveLength(1))
    expect(envios[0].cuerpo).toEqual({ symbol: 'PEP', quantity: 5, cost_basis: 150, opened_at: '2026-03-02' })
    // Anotada, el formulario se vacía entero, también la fecha.
    await waitFor(() => expect(compra().getByLabelText('Fecha de compra (vacío = hoy)')).toHaveValue(''))
    for (const fecha of ['', hoyEnCampo()]) {
      await escribirCompra({ fecha })
      anotar()
      await waitFor(() => expect(compra().getByRole('button', { name: 'Anotar compra' })).toBeEnabled())
      expect(envios.at(-1)!.cuerpo).toEqual({ symbol: 'PEP', quantity: 5, cost_basis: 150 })
    }
    expect(envios).toHaveLength(3)
  })

  it('con el año a dos cifras (el campo lo lee como 0026) no se envía', async () => {
    const { envios } = pintar({ [`POST ${POSICIONES}`]: ok({ id: 5, symbol: 'PEP' }) })
    await escribirCompra({ fecha: '0026-03-02' })
    anotar()
    await escribirCompra({ fecha: '2026-03-02' })
    anotar()
    await waitFor(() => expect(envios).toHaveLength(1))
    expect(envios[0].cuerpo).toMatchObject({ opened_at: '2026-03-02' })
  })

  it('una compra de antes de un desdoblamiento dice en qué se quedó', async () => {
    const AVISO = 'NVDA se desdobló 10×1 el 10 jun 2024: 5 acciones a 900,00 son hoy 50 a 90,00.'
    pintar({ [`POST ${POSICIONES}`]: ok({ id: 5, symbol: 'NVDA', aviso_desdoblamiento: AVISO }) })
    await escribirCompra({ fecha: '2024-05-02' })
    anotar()
    expect(await screen.findByText(AVISO)).toBeInTheDocument()
  })

  describe('igual a otra recién anotada', () => {
    const FRASE = 'Ya tienes 5 acciones de PEP a 150,00, anotadas hace un momento.'
    const DUPLICADA: Respuesta = { status: 409, json: { detail: FRASE, codigo: 'posicion_duplicada' } }

    it('«Anotarla igualmente» repite la misma, confirmada', async () => {
      const { envios, rutas } = pintar({ [`POST ${POSICIONES}`]: DUPLICADA })
      await escribirCompra({ fecha: '2026-03-02' })
      anotar()
      expect(await screen.findByText(FRASE)).toBeInTheDocument()
      rutas[`POST ${POSICIONES}`] = ok({ id: 6, symbol: 'PEP' })
      fireEvent.click(screen.getByRole('button', { name: 'Anotarla igualmente' }))
      await waitFor(() => expect(screen.queryByText(FRASE)).toBeNull())
      expect(envios.map((e) => e.cuerpo)).toEqual([
        { symbol: 'PEP', quantity: 5, cost_basis: 150, opened_at: '2026-03-02' },
        { symbol: 'PEP', quantity: 5, cost_basis: 150, opened_at: '2026-03-02', confirmar_duplicado: true },
      ])
      expect(screen.queryByRole('button', { name: 'Anotarla igualmente' })).toBeNull()
    })

    it('si se cambia algo ya no se ofrece: sería confirmar otra compra', async () => {
      pintar({ [`POST ${POSICIONES}`]: DUPLICADA })
      await escribirCompra()
      anotar()
      await screen.findByRole('button', { name: 'Anotarla igualmente' })
      fireEvent.change(compra().getByPlaceholderText('Nº de acciones'), { target: { value: '7' } })
      expect(screen.queryByRole('button', { name: 'Anotarla igualmente' })).toBeNull()
    })

    it('mientras se guarda no se puede cambiar: lo que se confirma es lo que se ve', async () => {
      let responder = () => {}
      const { envios } = pintar({ [`POST ${POSICIONES}`]: new Promise<Respuesta>((r) => { responder = () => r(DUPLICADA) }) })
      await escribirCompra()
      anotar()
      const campos = [
        ...['Ticker (p. ej. KO)', 'Nº de acciones', 'Precio de compra por acción'].map((c) => compra().getByPlaceholderText(c)),
        compra().getByLabelText('Fecha de compra (vacío = hoy)'),
      ]
      for (const c of campos) expect(c).toBeDisabled()
      await act(async () => responder())
      for (const c of campos) expect(c).toBeEnabled()
      fireEvent.click(await screen.findByRole('button', { name: 'Anotarla igualmente' }))
      expect(compra().getByPlaceholderText('Nº de acciones')).toHaveValue('5')
      expect(envios.at(-1)!.cuerpo).toMatchObject({ quantity: 5, confirmar_duplicado: true })
    })

    it('otro 409 no lo ofrece', async () => {
      pintar({ [`POST ${POSICIONES}`]: { status: 409, json: { detail: 'La base de datos está ocupada.' } } })
      await escribirCompra()
      anotar()
      expect(await screen.findByText('La base de datos está ocupada.')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Anotarla igualmente' })).toBeNull()
    })
  })
})

describe('anotar una venta', () => {
  async function abrirVenta() {
    await screen.findByText('Invertido')
    fireEvent.click(within(filaDe('KO')).getByRole('button', { name: 'Anotar venta' }))
    return within(screen.getByRole('form', { name: 'Anotar la venta de KO' }))
  }
  const escribir = (venta: ReturnType<typeof within>, campo: string, value: string) =>
    fireEvent.change(venta.getByLabelText(campo), { target: { value } })

  it('dice qué lote es y propone venderlo entero', async () => {
    pintar()
    const venta = await abrirVenta()
    expect(screen.getByText(/^El lote de 300 acciones a 58,00, comprado el /)).toBeInTheDocument()
    expect(venta.getByLabelText('Acciones vendidas')).toHaveValue('300')
    expect(venta.getByLabelText('Precio de venta por acción')).toHaveFocus()
  })

  it('una parte, con su fecha: se dice cuánto queda', async () => {
    const { envios } = pintar({ [`POST ${POSICIONES}/1/close`]: ok({ id: 1, realized_pnl: 500, restante: 200 }) })
    const venta = await abrirVenta()
    escribir(venta, 'Acciones vendidas', '100')
    escribir(venta, 'Precio de venta por acción', '63')
    escribir(venta, 'Fecha de venta (vacío = hoy)', '2026-09-02')
    fireEvent.click(venta.getByRole('button', { name: 'Guardar la venta' }))
    expect(await screen.findByText(/^Venta de KO anotada\. En el lote quedan 200 acciones/)).toBeInTheDocument()
    expect(envios).toEqual([{ que: `POST ${POSICIONES}/1/close`, cuerpo: { exit_price: 63, quantity: 100, closed_at: '2026-09-02' } }])
    expect(screen.queryByRole('form', { name: 'Anotar la venta de KO' })).toBeNull()
  })

  it('entera, sin cantidad ni fecha: la de una cripto con más de ocho decimales no deja un resto', async () => {
    const { envios } = pintar(
      { [`POST ${POSICIONES}/1/close`]: ok({ id: 1, realized_pnl: 1, restante: 0 }) },
      (c) => Object.assign(c.positions[0], { quantity: 0.1234567891 }),
    )
    const venta = await abrirVenta()
    expect(venta.getByLabelText('Acciones vendidas')).toHaveValue('0,12345679')
    escribir(venta, 'Precio de venta por acción', '63')
    fireEvent.click(venta.getByRole('button', { name: 'Guardar la venta' }))
    expect(await screen.findByText('Venta de KO anotada: el lote queda cerrado.')).toBeInTheDocument()
    expect(envios[0].cuerpo).toEqual({ exit_price: 63 })
  })

  it('más de las que hay: lo dice el servidor y lo escrito no se pierde', async () => {
    const FRASE = 'En este lote de KO hay 300 acciones: no se pueden vender 400.'
    pintar({ [`POST ${POSICIONES}/1/close`]: { status: 422, json: { detail: FRASE } } })
    const venta = await abrirVenta()
    escribir(venta, 'Precio de venta por acción', '63')
    escribir(venta, 'Acciones vendidas', '400')
    fireEvent.click(venta.getByRole('button', { name: 'Guardar la venta' }))
    expect(await screen.findByText(FRASE)).toBeInTheDocument()
    expect(venta.getByLabelText('Acciones vendidas')).toHaveValue('400')
  })

  it('un segundo clic no se envía, ni se cambia nada mientras', async () => {
    const { envios } = pintar({ [`POST ${POSICIONES}/1/close`]: 'pendiente' })
    const venta = await abrirVenta()
    escribir(venta, 'Precio de venta por acción', '63')
    fireEvent.click(venta.getByRole('button', { name: 'Guardar la venta' }))
    fireEvent.click(venta.getByRole('button', { name: 'Guardando…' }))
    expect(envios).toHaveLength(1)
    expect(venta.getByLabelText('Acciones vendidas')).toBeDisabled()
    expect(venta.getByRole('button', { name: 'Cancelar' })).toBeDisabled()
  })

  // 100 acciones a 5, agrupadas 1×10: la fila va en 10 a 50, y la venta de marzo fue de 100 a 6.
  it('de antes de un agrupamiento se puede escribir como fue, y se dice en qué quedó', async () => {
    const AVISO = 'KO se agrupó 1×10 el 1 jun 2026: 100 acciones a 6,00 son hoy 10 a 60,00.'
    const { envios } = pintar(
      { [`POST ${POSICIONES}/1/close`]: ok({ id: 1, realized_pnl: 100, restante: 0, aviso_desdoblamiento: AVISO }) },
      (c) => Object.assign(c.positions[0], {
        quantity: 10, cost_basis: 50, opened_at: '2026-01-05T15:00:00+00:00', desdoblamiento: 'se agrupó 1×10 el 1 jun 2026',
      }),
    )
    const venta = await abrirVenta()
    expect(screen.getByText(/KO se agrupó 1×10 el 1 jun 2026: si vendiste antes, escribe las acciones y el precio de aquel día, con su fecha\.$/)).toBeInTheDocument()
    escribir(venta, 'Acciones vendidas', '100')
    escribir(venta, 'Precio de venta por acción', '6')
    escribir(venta, 'Fecha de venta (vacío = hoy)', '2026-03-02')
    fireEvent.click(venta.getByRole('button', { name: 'Guardar la venta' }))
    expect(await screen.findByText('Venta de KO anotada: el lote queda cerrado.')).toBeInTheDocument()
    expect(screen.getByText(AVISO)).toBeInTheDocument()
    expect(envios[0].cuerpo).toEqual({ exit_price: 6, quantity: 100, closed_at: '2026-03-02' })
  })

  it('si no se pudo comprobar el desdoblamiento, se dice aunque la venta se guarde', async () => {
    const AVISO = 'No se pudo comprobar si KO se ha desdoblado desde el 2 sept 2026: se guarda como lo has escrito.'
    pintar({ [`POST ${POSICIONES}/1/close`]: ok({ id: 1, realized_pnl: 1, restante: 0, aviso_desdoblamiento: AVISO }) })
    const venta = await abrirVenta()
    escribir(venta, 'Precio de venta por acción', '63')
    escribir(venta, 'Fecha de venta (vacío = hoy)', '2026-09-02')
    fireEvent.click(venta.getByRole('button', { name: 'Guardar la venta' }))
    expect(await screen.findByText(AVISO)).toBeInTheDocument()
  })

  it('la venta de un lote que termina no cierra el formulario de otro', async () => {
    let responder = () => {}
    pintar(
      { [`POST ${POSICIONES}/1/close`]: new Promise<Respuesta>((r) => { responder = () => r(ok({ id: 1, realized_pnl: 1, restante: 0 })) }) },
      (c) => { c.positions.push({ ...c.positions[0], id: 2, symbol: 'PEP' }) },
    )
    const venta = await abrirVenta()
    escribir(venta, 'Precio de venta por acción', '63')
    fireEvent.click(venta.getByRole('button', { name: 'Guardar la venta' }))
    fireEvent.click(within(filaDe('PEP')).getByRole('button', { name: 'Anotar venta' }))
    await act(async () => responder())
    expect(await screen.findByText('Venta de KO anotada: el lote queda cerrado.')).toBeInTheDocument()
    expect(screen.getByRole('form', { name: 'Anotar la venta de PEP' })).toBeInTheDocument()
  })
})

describe('borrar un lote anotado por error', () => {
  const BORRAR = { name: 'Borrar (anotada por error)' }

  it('pregunta con el símbolo, las acciones y el precio, y lo borra sin venderlo', async () => {
    const { envios } = pintar({ [`DELETE ${POSICIONES}/1`]: ok({ deleted: 1 }) })
    await screen.findByText('Invertido')
    fireEvent.click(within(filaDe('KO')).getByRole('button', BORRAR))
    expect(confirmar.mock.calls[0][0]).toMatch(/^¿Borrar KO, 300 acciones a 58,00\? .*usa «Anotar venta»/)
    await waitFor(() => expect(envios.map((e) => e.que)).toEqual([`DELETE ${POSICIONES}/1`]))
    // La cartera y el recorrido se vuelven a pedir.
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.filter(([u]) => u === '/api/portfolio')).toHaveLength(2))
  })

  it('sin confirmar no se borra nada', async () => {
    confirmar.mockReturnValue(false)
    const { envios } = pintar()
    await screen.findByText('Invertido')
    fireEvent.click(within(filaDe('KO')).getByRole('button', BORRAR))
    expect(envios).toHaveLength(0)
  })

  it('una venta que no fue se quita del realizado; si falla, lo dice en su lista', async () => {
    const { envios } = pintar(
      { [`DELETE ${POSICIONES}/9`]: { status: 500, json: { detail: 'la base de datos está bloqueada' } } },
      (c) => { c.closed_positions = [CERRADA] },
    )
    const lista = (await screen.findByText('Posiciones cerradas')).parentElement!
    expect(within(lista).getByText('100 acciones · 1 jun 2026')).toBeInTheDocument()
    fireEvent.click(within(lista).getByRole('button', BORRAR))
    expect(confirmar.mock.calls[0][0]).toMatch(/^¿Borrar PEP, 100 acciones a 60,00, venta del 1 jun 2026\?/)
    expect(await within(lista).findByText('PEP: la base de datos está bloqueada')).toBeInTheDocument()
    expect(envios.map((e) => e.que)).toEqual([`DELETE ${POSICIONES}/9`])
  })

  it('si ya no existía (otra pestaña), no es un fallo', async () => {
    pintar({ [`DELETE ${POSICIONES}/1`]: { status: 404, json: { detail: 'Posición no encontrada' } } })
    await screen.findByText('Invertido')
    fireEvent.click(within(filaDe('KO')).getByRole('button', BORRAR))
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.filter(([u]) => u === '/api/portfolio')).toHaveLength(2))
    expect(screen.queryByText(/Posición no encontrada/)).toBeNull()
  })
})

describe('fijar un stop por encima del precio (24 dic)', () => {
  const RUTA = `POST ${POSICIONES}/1/stop`
  async function fijar(escrito: string, cambios: Fila = {}, respuesta = ok({ id: 1, stop: 1, anterior: null })) {
    const p = pintar({ [RUTA]: respuesta },
      (c) => Object.assign(c.positions[0], { price: 93.59, precio_estado: 'valido', stop_fijado_al_abrir: false, ...cambios }))
    vi.spyOn(window, 'prompt').mockReturnValue(escrito)
    await screen.findByText('Invertido')
    fireEvent.click(within(filaDe('KO')).getByRole('button', { name: 'Fijar stop' }))
    return p.envios
  }

  it('pregunta si la cifra es esa: fijado, ya no se podría bajar', async () => {
    confirmar.mockReturnValue(false)
    const envios = await fijar('736')
    expect(confirmar.mock.calls[0][0]).toMatch(/^Has escrito 736,00 como límite de pérdida \(stop\) de KO, y su último precio es 93,59\..*¿Es la cifra que querías\?$/)
    expect(envios).toHaveLength(0)
  })

  // Preguntaba «¿Fijarlo así?», y al decir que sí el servidor lo rechazaba.
  it('si lo es, decide el servidor, y su motivo sale junto a la tabla', async () => {
    const MOTIVO = 'Un stop de 736 queda en o por encima de la cotización (93,59 USD): nacería perforado y la app te diría que vendas.'
    const envios = await fijar('736', {}, { status: 409, json: { detail: MOTIVO } })
    expect(await screen.findByText(`KO: ${MOTIVO}`)).toBeInTheDocument()
    expect(envios).toEqual([{ que: RUTA, cuerpo: { stop: 736 } }])
    expect(confirmar).toHaveBeenCalledTimes(1)
    expect(confirmar.mock.calls[0][0]).not.toContain('Fijarlo')
  })

  // Con una cotización vieja el servidor lo acepta: solo queda esta pregunta.
  it('si el precio con que se compara es viejo, lo dice', async () => {
    const envios = await fijar('100', { precio_estado: 'viejo' })
    expect(confirmar.mock.calls[0][0]).toContain('su último precio, que es viejo, es 93,59')
    await waitFor(() => expect(envios).toEqual([{ que: RUTA, cuerpo: { stop: 100 } }]))
  })

  it('por debajo del precio, o sin precio con que comparar, no pregunta', async () => {
    const envios = await fijar('736', { price: null, precio_estado: 'desconocido' })
    await waitFor(() => expect(envios).toHaveLength(1))
    expect(confirmar).not.toHaveBeenCalled()
  })
})

describe('la fila de un lote', () => {
  it('dice el desdoblamiento junto al símbolo', async () => {
    pintar({}, (c) => Object.assign(c.positions[0], { desdoblamiento: 'se desdobló 10×1 el 10 jun 2024' }))
    await screen.findByText('Invertido')
    const ticker = within(filaDe('KO')).getAllByRole('cell')[0]
    expect(ticker.textContent).toContain('se desdobló 10×1 el 10 jun 2024')
  })

  // Guarda: el redondeo a enteros se quitó en los cimientos, sin test.
  it.each([[0.35, '0,35'], [10.5, '10,5'], [0.00001234, '0,00001234'], [100, '100']])('%s acciones se leen «%s»', async (quantity, leido) => {
    pintar({}, (c) => Object.assign(c.positions[0], { quantity }))
    await screen.findByText('Invertido')
    expect(within(filaDe('KO')).getAllByRole('cell')[2].textContent).toBe(leido)
  })
})
