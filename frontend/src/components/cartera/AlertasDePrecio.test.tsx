/**
 * La tarjeta de la vigilancia con la app cerrada dice, además de si alguien
 * mira, si los avisos salen por correo y cómo fue el repaso de stops. Un correo
 * que no salió no se pinta en verde: alguien mira, pero el aviso no te llega.
 * (Las notas son las que escribe `alertas.ultima_pasada` en el backend.)
 */
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Vigilancia } from '../../api/types'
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
      'Los avisos no salen por correo: correo sin configurar: falta CORREO_PARA en .env (está en el README). ' +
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
})
