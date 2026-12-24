/**
 * La tarjeta de la vigilancia con la app cerrada dice, además de si alguien
 * mira, si los avisos salen por correo y cómo fue el repaso de stops. Un correo
 * que no salió no se pinta en verde: alguien mira, pero el aviso no te llega.
 * (Las notas son las que escribe `alertas.ultima_pasada` en el backend.)
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PriceAlert, Vigilancia } from '../../api/types'
import { AlertasDePrecio } from './AlertasDePrecio'

function servir(vigilancia: Vigilancia) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify({ alerts: [], vigilancia }), { status: 200 })),
  )
}

const ACTIVA: Vigilancia = {
  activa: true,
  nunca: false,
  completa: true,
  nota: 'Última revisión en segundo plano hace 8 minutos.',
  revisadas: 2,
  nuevas: 0,
  no_evaluables: 0,
  stops: { posiciones: 3, perforadas: 1, sin_comprobar: 1, error: null },
  correo: {
    configurado: true,
    falta: [],
    ok: true,
    nota: 'Correo configurado. El último, un aviso de stop, salió el 1 dic 2026, 10:00 ET.',
    ultimo: { cuando: '2026-12-01T15:00:00+00:00', que: 'stops', enviado: true, motivo: null },
  },
}

const tarjeta = async (texto: string) => (await screen.findByText(texto)).closest('div') as HTMLElement

afterEach(() => vi.unstubAllGlobals())

describe('la tarjeta de la vigilancia', () => {
  it('cuenta los stops repasados y dice que el correo sale', async () => {
    servir(ACTIVA)
    render(<AlertasDePrecio />)
    const t = await tarjeta(ACTIVA.nota)
    expect(t).toHaveTextContent('3 stops repasados, 1 perforado, 1 sin poder comprobar.')
    expect(t).toHaveTextContent('Correo configurado. El último, un aviso de stop, salió')
    expect(t.className).toContain('emerald')
  })

  it('un correo que no salió no es verde, y dice por qué', async () => {
    const nota = 'El último correo, un aviso de stop, NO se pudo enviar (1 dic 2026, 10:00 ET): OSError: sin red.'
    servir({ ...ACTIVA, correo: { ...ACTIVA.correo!, ok: false, nota } })
    render(<AlertasDePrecio />)
    const t = await tarjeta(ACTIVA.nota)
    // (toHaveTextContent normaliza el espacio duro de «10:00 ET»: se mira por partes.)
    expect(t).toHaveTextContent('El último correo, un aviso de stop, NO se pudo enviar')
    expect(t).toHaveTextContent('OSError: sin red.')
    expect(t.className).toContain('amber')
  })

  it('sin correo configurado, lo dice', async () => {
    const nota =
      'Los avisos no salen por correo: correo sin configurar: falta CORREO_PARA en .env (está en docs/AVISOS.md). ' +
      'Mientras, solo llegan al escritorio de esta máquina.'
    servir({ ...ACTIVA, correo: { configurado: false, falta: ['CORREO_PARA'], ok: false, nota, ultimo: null } })
    render(<AlertasDePrecio />)
    expect(await tarjeta(ACTIVA.nota)).toHaveTextContent('solo llegan al escritorio')
  })

  it('un repaso de stops caído se dice, no se cuenta como cero', async () => {
    servir({ ...ACTIVA, stops: { posiciones: 2, perforadas: 0, sin_comprobar: 2, error: 'No se pudo repasar el stop.' } })
    render(<AlertasDePrecio />)
    const t = await tarjeta(ACTIVA.nota)
    expect(t).toHaveTextContent('Stops: No se pudo repasar el stop.')
    expect(t).not.toHaveTextContent('stops repasados')
  })

  it('una revisión que no pudo con las alertas no es verde ni dice «0 revisadas»', async () => {
    const nota =
      'La última revisión en segundo plano, hace 5 minutos, no pudo mirar las alertas de precio ' +
      '(OperationalError: database is locked). Aún no ha hecho ninguna revisión completa.'
    servir({ ...ACTIVA, nota, error_alertas: 'x', revisadas: null, nuevas: null, no_evaluables: null })
    render(<AlertasDePrecio />)
    const t = await tarjeta(nota)
    expect(t.className).toContain('amber')
    expect(t).not.toHaveTextContent('revisadas')
  })

  it('un repaso de stops caído tampoco es verde', async () => {
    servir({ ...ACTIVA, stops: { posiciones: 2, perforadas: 0, sin_comprobar: 2, error: 'No se pudo repasar el stop.' } })
    render(<AlertasDePrecio />)
    expect((await tarjeta(ACTIVA.nota)).className).toContain('amber')
  })

  it('cuenta aparte las que ya saltaron: se revisan, pero no van a avisar', async () => {
    servir({ ...ACTIVA, ya_saltadas: 1 })
    render(<AlertasDePrecio />)
    expect(await tarjeta(ACTIVA.nota)).toHaveTextContent(
      '2 alertas revisadas, 0 nuevas, 1 que ya saltó y no vuelve a avisar.',
    )
  })
})

/** «KO baja de 110» saltó en octubre; KO vuelve a estar a 120. */
const GASTADA: PriceAlert = {
  id: 1,
  symbol: 'KO',
  kind: 'price',
  condition: { op: 'lt', price: 110 },
  active: true,
  current_price: 120,
  triggered: false,
  estado: 'ok',
  motivo: 'KO a 120,00; el umbral es 110,00',
  triggered_at: '2026-10-06T15:00:00+00:00',
}

/** Sirve la lista de alertas y contesta a los POST con `respuesta`, apuntándolos.
 *  Tras un POST la lista es `despues`, como la deja el backend al recargarla. */
function conAlertas(lista: PriceAlert[], respuesta: object, despues: PriceAlert[] = lista) {
  const pedidas: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method !== 'POST') {
        const alerts = pedidas.length ? despues : lista
        return new Response(JSON.stringify({ alerts, vigilancia: ACTIVA }), { status: 200 })
      }
      pedidas.push(JSON.parse(String(init.body)))
      return new Response(JSON.stringify(respuesta), { status: 200 })
    }),
  )
  return pedidas
}

describe('una alerta que ya saltó', () => {
  it('lo dice, y «Volver a vigilar» pide la misma otra vez', async () => {
    const pedidas = conAlertas([GASTADA], { id: 1, symbol: 'KO', duplicada: true, rearmada: true }, [
      { ...GASTADA, triggered_at: null },
    ])
    render(<AlertasDePrecio />)
    const fila = (await screen.findByText('KO')).closest('li') as HTMLElement
    expect(fila).toHaveTextContent('Saltó el 6 oct 2026, 11:00 ET y ya no avisa.')
    fireEvent.click(within(fila).getByRole('button', { name: 'Volver a vigilar' }))
    expect(await screen.findByText('La alerta de KO ya había saltado: se ha puesto a vigilar otra vez.')).toBeVisible()
    expect(screen.queryByText(/ya no avisa/)).toBeNull()
    expect(pedidas).toEqual([{ symbol: 'KO', op: 'lt', price: 110 }])
  })

  // Con KO a 105, el backend la rearma y la recarga de la lista la gasta en el acto: se
  // leía «se ha puesto a vigilar otra vez» y, en la fila, «Saltó… y ya no avisa».
  it.each([
    ['volver a pedir una gastada', { duplicada: true, rearmada: true }, [GASTADA]],
    ['crear una nueva', { duplicada: false, rearmada: false }, []],
  ])('%s que ya se cumple: dice que ha saltado, no que vigila', async (_que, respuesta, antes) => {
    const saltada: PriceAlert = {
      ...GASTADA,
      current_price: 105,
      triggered: true,
      motivo: 'KO a 105,00, por debajo de 110,00',
      triggered_at: '2026-12-24T15:10:10+00:00',
    }
    conAlertas(antes, { id: 1, symbol: 'KO', ...respuesta }, [saltada])
    render(<AlertasDePrecio />)
    await screen.findByText(ACTIVA.nota)
    fireEvent.change(screen.getByPlaceholderText('Ticker'), { target: { value: 'KO' } })
    fireEvent.change(screen.getByPlaceholderText('Precio'), { target: { value: '110' } })
    fireEvent.click(screen.getByRole('button', { name: 'Crear alerta' }))
    const dice = 'KO a 105,00, por debajo de 110,00: la alerta ha saltado ahora mismo y no vuelve a avisar.'
    expect(await screen.findByText(dice)).toBeVisible()
    expect(screen.queryByText(/se ha puesto a vigilar/)).toBeNull()
    expect(screen.getByText(/Saltó el 24 dic 2026/)).toBeVisible()
  })

  it('si la lista no se pudo recargar, dice lo que contestó el backend', async () => {
    let pedida = false
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        if (init?.method === 'POST') {
          pedida = true
          return new Response(JSON.stringify({ id: 1, duplicada: true, rearmada: true }), { status: 200 })
        }
        return pedida
          ? new Response(JSON.stringify({ detail: 'caído' }), { status: 502 })
          : new Response(JSON.stringify({ alerts: [GASTADA], vigilancia: ACTIVA }), { status: 200 })
      }),
    )
    render(<AlertasDePrecio />)
    fireEvent.click(await screen.findByRole('button', { name: 'Volver a vigilar' }))
    expect(await screen.findByText('La alerta de KO ya había saltado: se ha puesto a vigilar otra vez.')).toBeVisible()
  })

  it('una en guardia no lleva nada, y una cumplida ahora no ofrece rearmarla', async () => {
    conAlertas(
      [
        { ...GASTADA, id: 2, symbol: 'MSFT', triggered_at: null },
        { ...GASTADA, id: 3, symbol: 'AAPL', triggered: true },
      ],
      {},
    )
    render(<AlertasDePrecio />)
    expect((await screen.findByText('MSFT')).closest('li')).not.toHaveTextContent('Saltó')
    const cumplida = screen.getByText('AAPL').closest('li') as HTMLElement
    expect(cumplida).toHaveTextContent('Cumplida')
    expect(cumplida).toHaveTextContent('Saltó el 6 oct 2026')
    expect(within(cumplida).queryByRole('button', { name: 'Volver a vigilar' })).toBeNull()
  })

  it('crear una que ya tenías en guardia lo dice, en vez de vaciar el formulario y callar', async () => {
    conAlertas([], { id: 1, symbol: 'KO', duplicada: true, rearmada: false })
    render(<AlertasDePrecio />)
    fireEvent.change(screen.getByPlaceholderText('Ticker'), { target: { value: 'ko' } })
    fireEvent.change(screen.getByPlaceholderText('Precio'), { target: { value: '110' } })
    fireEvent.click(screen.getByRole('button', { name: 'Crear alerta' }))
    expect(await screen.findByText('Ya tenías esa alerta de KO, y sigue vigilada.')).toBeVisible()
    await waitFor(() => expect(screen.getByPlaceholderText('Ticker')).toHaveValue(''))
    // Y se puede crear otra: el botón se quedaba en «Creando…» para siempre (24 dic).
    expect(screen.getByRole('button', { name: 'Crear alerta' })).toBeEnabled()
  })
})
