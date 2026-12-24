import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Rutas } from '../App'
import type { TodayResponse } from '../api/types'
import hoyCompleto from '../test/fixtures/hoy_completo.json'

// Buscar y filtrar en Explorar, desde la vista de entrada («Mejores ideas») y sin
// que una búsqueda olvidada haga mentir a las demás vistas (revisión del 24 dic).

type RespuestaFija = { status: number; json: unknown }
const RUTAS_FIJAS = (hoyCompleto as unknown as { rutas: Record<string, RespuestaFija> }).rutas
const LISTA = '/api/signals/today?market=us_sp500'

afterEach(() => vi.unstubAllGlobals())

let ubicacion = ''
let ir: ReturnType<typeof useNavigate>
function Ubicacion() {
  const l = useLocation()
  ubicacion = l.pathname + l.search
  ir = useNavigate()
  return null
}

async function abrir(ruta: string | string[] = '/explorar', cambiar: (hoy: TodayResponse) => void = () => undefined) {
  vi.stubGlobal('scrollTo', vi.fn())
  vi.stubGlobal(
    'fetch',
    vi.fn((e: RequestInfo | URL) => {
      const url = String(e)
      if (url.startsWith('/api/signals/today')) {
        const mercado = new URLSearchParams(url.split('?')[1]).get('market')!
        const hoy = structuredClone(RUTAS_FIJAS[LISTA].json) as TodayResponse
        if (mercado !== 'us_sp500') Object.assign(hoy, { market_key: mercado, market_name: `Mercado ${mercado}` })
        cambiar(hoy)
        return Promise.resolve(new Response(JSON.stringify(hoy)))
      }
      const fija = RUTAS_FIJAS[url]
      return fija ? Promise.resolve(new Response(JSON.stringify(fija.json), { status: fija.status })) : new Promise<Response>(() => undefined)
    }),
  )
  render(
    <MemoryRouter initialEntries={[ruta].flat()}>
      <Rutas />
      <Ubicacion />
    </MemoryRouter>,
  )
  await screen.findByRole('button', { name: /^Todas \(/ }, { timeout: 5000 })
}

const campo = () => screen.getByLabelText<HTMLInputElement>('Buscar ticker o empresa')
const buscar = (texto: string) => fireEvent.change(campo(), { target: { value: texto } })
const pulsar = (nombre: RegExp | string) => fireEvent.click(screen.getByRole('button', { name: nombre }))
const filas = () => [...document.querySelectorAll('li button[aria-expanded]')].map((b) => b.querySelector('.font-medium')!.textContent)
const pagina = () => (document.querySelector('main')!.textContent ?? '').replace(/\u00a0/g, ' ')

const conPosicionPorVender = (hoy: TodayResponse) => {
  const tpl = hoy.signals.find((s) => s.symbol === 'TPL')!
  tpl.decision = { ...tpl.decision, owned: true, action: 'vender', label: 'Vender' }
  hoy.cartera = {
    abiertas: 1,
    en_lista: 1,
    posiciones: [
      { symbol: 'TPL', en_lista: true, precio: 90, precio_estado: 'valido', moneda: 'USD', stop: 100, stop_fijado_al_abrir: true, stop_por_clase: false, estado: 'perforado', motivo: null },
    ],
  }
}

describe('desde la vista de entrada, buscar y filtrar hacen algo', () => {
  it('buscar una empresa de la lista la enseña, y borrar no devuelve a las ideas', async () => {
    await abrir()
    expect(filas()).toEqual([])
    buscar('TPL')
    expect(filas()).toEqual(['TPL'])
    buscar('')
    expect(filas().length).toBeGreaterThan(5)
  })

  it('elegir un sector enseña las de ese sector', async () => {
    await abrir()
    pulsar('Energía')
    const deEnergia = (RUTAS_FIJAS[LISTA].json as TodayResponse).signals.filter((s) => s.context.sector_key === 'Energy')
    expect(filas()).toEqual(deEnergia.map((s) => s.symbol))
  })

  it('volver a «Mejores ideas» no deja un filtro marcado que allí no hace nada', async () => {
    await abrir()
    buscar('TPL')
    pulsar(/^Mejores ideas/)
    expect(campo().value).toBe('')
    expect(screen.getByText('Hershey Company (The)')).toBeInTheDocument()
  })
})

describe('una búsqueda sin filas dice dónde está lo buscado', () => {
  it('está en la lista, en otra vista o en otro sector: se dice, y el enlace lleva a ella', async () => {
    await abrir()
    buscar('HSY')
    pulsar(/^Vigilar/)
    expect(pagina()).not.toContain('«HSY» no está en EE. UU.')
    expect(pagina()).toContain('«HSY» está en esta lista, pero no en esta vista')
    pulsar(/^Todas \(/)
    pulsar('Energía')
    expect(pagina()).toContain('«HSY» está en esta lista, pero no en esta vista')
    pulsar(/Buscarla en todas/)
    expect(filas()).toEqual(['HSY'])
  })

  it('con la lista a medias no afirma que una empresa del mercado no esté', async () => {
    await abrir('/explorar', (hoy) => Object.assign(hoy, { complete: false, scored: 120, requested: 502, pending: 382, cached: true }))
    buscar('AAPL')
    expect(pagina()).not.toContain('«AAPL» no está en EE. UU.')
    expect(pagina()).toContain('«AAPL» no está entre las 120 empresas puntuadas de 502 de EE. UU. — S&P 500: la lista aún no está completa')
  })

  it('está en el mercado y no se pudo puntuar: con su motivo', async () => {
    await abrir('/explorar', (hoy) => {
      hoy.unavailable = [{ symbol: 'MMC', reason: 'sin fundamentales en ninguna fuente' }]
    })
    buscar('MMC')
    expect(pagina()).toContain('MMC está en EE. UU. — S&P 500, pero no se ha podido puntuar: sin fundamentales en ninguna fuente')
  })

  it('con la lista completa y sin ella, «no está» sigue siendo «no está»', async () => {
    await abrir('/explorar', completa([]))
    buscar('ZZZZ')
    expect(pagina()).toContain('«ZZZZ» no está en EE. UU. — S&P 500')
  })

  it('una clase de acción se encuentra se escriba con guion o con punto', async () => {
    // La lista dice BRK.B; Yahoo y quien la anota en su cartera, BRK-B.
    await abrir('/explorar', (hoy) => {
      completa([{ symbol: 'BF.B', name: 'Brown–Forman', reason: 'sin fundamentales en ninguna fuente' }])(hoy)
      hoy.signals.find((s) => s.symbol === 'TPL')!.symbol = 'BRK.B'
    })
    for (const escrito of ['BRK.B', 'BRK-B', 'brk-', 'BRK.']) {
      buscar(escrito)
      expect(filas(), escrito).toEqual(['BRK.B'])
    }
    buscar('BF-B')
    expect(pagina()).toContain('BF.B (Brown–Forman) está en EE. UU. — S&P 500, pero no se ha podido puntuar')
  })

  it('una sin puntuar se encuentra también por su nombre, y la ficha es la suya', async () => {
    await abrir('/explorar', completa([{ symbol: 'MMC', name: 'Marsh McLennan', reason: 'sin fundamentales en ninguna fuente' }]))
    buscar('Marsh')
    expect(pagina()).toContain('MMC (Marsh McLennan) está en EE. UU. — S&P 500, pero no se ha podido puntuar: sin fundamentales en ninguna fuente')
    expect(screen.getByRole('link', { name: 'ficha de MMC' })).toHaveAttribute('href', '/empresa/MMC')
  })

  it('si la lista no nombra a todas las que faltan, no afirma que no esté', async () => {
    // Una lista guardada de antes no trae el nombre de las que no puntuó.
    await abrir('/explorar', completa([{ symbol: 'MMC', reason: 'sin fundamentales en ninguna fuente' }]))
    buscar('Marsh')
    expect(pagina()).not.toContain('«Marsh» no está en EE. UU.')
    expect(pagina()).toContain('«Marsh» no está entre las 501 empresas puntuadas de 502 de EE. UU. — S&P 500: 1 se ha quedado sin puntuar')
  })
})

/** La lista entera del mercado, con esas sin puntuar y el resto puntuadas. */
const completa = (unavailable: TodayResponse['unavailable']) => (hoy: TodayResponse) =>
  void Object.assign(hoy, { complete: true, pending: 0, fallidas: 0, unavailable, scored: hoy.requested - unavailable.length })

describe('un mercado sin estados financieros', () => {
  it('dice cuáles son las dos familias que le faltan', async () => {
    // «Las otras tres»: la lista del día puntúa valor, calidad y momentum (LIMPIEZA-6).
    await abrir('/explorar', (hoy) => Object.assign(hoy, { solo_momentum: true }))
    expect(pagina()).toContain('las otras dos familias (valor y calidad) existen para contrastar')
  })
})

describe('la tarjeta de una idea no deja una búsqueda puesta', () => {
  it('«Ver el análisis completo» abre la ficha, como el de la fila', async () => {
    await abrir()
    fireEvent.click(screen.getAllByRole('link', { name: 'Ver el análisis completo →' })[0])
    expect(ubicacion).toBe('/empresa/HSY')
  })

  it('una casilla del resumen enseña lo suyo aunque hubiera una búsqueda y un sector', async () => {
    await abrir('/explorar', conPosicionPorVender)
    buscar('HSY')
    pulsar('Energía')
    fireEvent.click(screen.getByText('Para vender', { selector: 'div' }).closest('button')!)
    expect(filas()).toEqual(['TPL'])
    expect(campo().value).toBe('')
  })
})

describe('lo que se mira va en la URL: «Atrás» vuelve a ello', () => {
  it('mercado, vista y búsqueda siguen ahí al volver de una ficha', async () => {
    await abrir()
    fireEvent.click(await screen.findByRole('button', { name: /NASDAQ/ }))
    await screen.findByRole('button', { name: /^Todas \(/ }, { timeout: 5000 })
    buscar('HSY')
    fireEvent.click(document.querySelector('li button[aria-expanded]')!)
    fireEvent.click(screen.getByRole('link', { name: /^Ver el análisis completo de/ }))
    expect(ubicacion).toBe('/empresa/HSY')
    await act(async () => void ir(-1))
    await screen.findByRole('button', { name: /^Todas \(/ }, { timeout: 5000 })
    expect(ubicacion).toBe('/explorar?mercado=nasdaq&vista=todas&buscar=HSY')
    expect(filas()).toEqual(['HSY'])
    expect(campo().value).toBe('HSY')
  })

  it('cada letra no es un paso de «Atrás»', async () => {
    await abrir(['/avanzado', '/explorar'])
    for (const t of ['H', 'HS', 'HSY']) buscar(t)
    await act(async () => void ir(-1))
    expect(ubicacion).toBe('/avanzado')
  })

  it('ir a ETFs y volver conserva el mercado y la vista', async () => {
    await abrir('/explorar?mercado=nasdaq&vista=vigilar')
    pulsar('ETFs')
    pulsar('Acciones')
    expect(ubicacion).toBe('/explorar?mercado=nasdaq&vista=vigilar')
  })

  it('un mercado o una vista desconocidos caen en los de siempre', async () => {
    await abrir('/explorar?mercado=marte&vista=rara')
    expect(await screen.findByText('Hershey Company (The)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /S&P 500/ }).className).toContain('bg-slate-900')
  })

  it('pulsar «Explorar» en el menú empieza de cero, también el buscador', async () => {
    await abrir('/explorar?vista=todas&buscar=HSY')
    expect(campo().value).toBe('HSY')
    await act(async () => void ir('/explorar'))
    expect(campo().value).toBe('')
    expect(screen.getByText('Hershey Company (The)')).toBeInTheDocument()
  })
})
