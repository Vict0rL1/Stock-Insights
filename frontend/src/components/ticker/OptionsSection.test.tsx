/**
 * Ítem 2.1, Opciones: lo que falta no se pinta como un cero medido, y una copia
 * de caché dice de cuándo es.
 *
 * - `p.prima ?? 0` pintaba «0,0 %» (en azul, el color de «prima negativa o
 *   nula») cuando no había prima.
 * - «(de caché)» a secas hacía pasar por fresca una cadena descargada hace una hora.
 */
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SeñalesDeOpciones } from '../../api/types'
import { OptionsSection } from './OptionsSection'

afterEach(() => vi.unstubAllGlobals())

function servir(datos: SeñalesDeOpciones) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(datos), { status: 200 })))
}

const BASE: SeñalesDeOpciones = {
  disponible: true,
  symbol: 'ACME',
  aviso: 'Las opciones van al lado del fundamental, no dentro.',
  fuente: 'yfinance',
  cacheado: false,
  vencimientos_leidos: ['2026-10-16'],
  vencimientos_totales: 6,
}

describe('panel de opciones', () => {
  it('sin prima, «—» en neutro, no un «0,0 %» que nadie midió', async () => {
    servir({ ...BASE, prima_de_riesgo: { disponible: true, iv: 0.3, rv: 0.25, aviso_sesgo: 'La IV tiende a exceder a la RV.' } })
    render(<OptionsSection symbol="ACME" />)
    const rotulo = await screen.findByText('Prima')
    const cifra = rotulo.nextElementSibling as HTMLElement
    expect(cifra.textContent).toBe('—')
    expect(cifra.className).toMatch(/text-slate-/)
    expect(cifra.className).not.toMatch(/text-sky-|text-amber-/)
  })

  it('con prima, su signo y su color, como antes', async () => {
    servir({ ...BASE, prima_de_riesgo: { disponible: true, iv: 0.3, rv: 0.25, prima: 0.05, aviso_sesgo: 'La IV tiende a exceder a la RV.' } })
    render(<OptionsSection symbol="ACME" />)
    const cifra = (await screen.findByText('Prima')).nextElementSibling as HTMLElement
    expect(cifra.textContent).toBe('+5,0 %')
    expect(cifra.className).toMatch(/text-amber-800/)
  })

  it('una cadena de caché dice cuánto tiene', async () => {
    const hace20 = new Date(Date.now() - 20 * 60_000).toISOString()
    servir({ ...BASE, cacheado: true, as_of: hace20 })
    render(<OptionsSection symbol="ACME" />)
    expect(await screen.findByText(/fuente: Yahoo Finance \(de caché, hace 20 min\)/)).toBeInTheDocument()
  })
})

/** Revisión del 24 dic, con las cadenas que manda Yahoo de verdad. */
describe('lo que el panel afirma de la cadena', () => {
  const prima = { disponible: true, iv: 0.12, rv: 0.1, prima: 0.02, aviso_sesgo: 'No son el mismo periodo.' }

  it('la implícita se rotula con los días que mide, y dice por qué no son 30', async () => {
    servir({
      ...BASE,
      prima_de_riesgo: { ...prima, dias: 15 },
      iv_30d: { disponible: true, iv: 0.12, dias: 15, nota: 'Se usa el de 15 días sin interpolar.' },
    })
    render(<OptionsSection symbol="SPY" />)
    expect(await screen.findByText('Implícita 15 d')).toBeInTheDocument()
    expect(screen.queryByText('Implícita 30 d')).not.toBeInTheDocument()
    expect(screen.getByText('Se usa el de 15 días sin interpolar.')).toBeInTheDocument()
  })

  it('a 30 días, el rótulo de siempre y sin nota de más', async () => {
    servir({
      ...BASE,
      prima_de_riesgo: { ...prima, dias: 30 },
      iv_30d: { disponible: true, iv: 0.12, dias: 30, interpolada: true, nota: 'Interpolada en varianza.' },
    })
    render(<OptionsSection symbol="SPY" />)
    expect(await screen.findByText('Implícita 30 d')).toBeInTheDocument()
    expect(screen.queryByText('Interpolada en varianza.')).not.toBeInTheDocument()
  })

  it('la variación del open interest dice desde qué día, no «desde ayer»', async () => {
    servir({
      ...BASE,
      actividad: {
        volumen: { disponible: false, nota: '', detalle: null },
        open_interest: { disponible: false, nota: '', detalle: null },
        variacion_oi: { disponible: true, nota: 'Contando solo los comunes.', desde: '2026-12-03', cambio_pct: 1.2 },
        volumen_calls: 10, volumen_puts: 5, oi_calls: 100, oi_puts: 50,
        put_call_volumen: 0.5, put_call_oi: 0.5, volumen_sobre_oi: 0.1,
        // El mismo strike en dos vencimientos son dos contratos: sin la fecha salían dos filas iguales.
        posiciones_nuevas: [
          { tipo: 'call', strike: 340, vencimiento: '2027-01-15', volumen: 900, oi: 100, ratio: 9 },
          { tipo: 'call', strike: 340, vencimiento: '2027-02-19', volumen: 800, oi: 100, ratio: 8 },
        ],
        nota_posiciones: '', nota_base: '', inusual: null,
      },
    })
    render(<OptionsSection symbol="AAPL" />)
    expect(await screen.findByText('OI desde el 3 dic 2026')).toBeInTheDocument()
    expect(screen.queryByText(/desde ayer/)).not.toBeInTheDocument()
    expect(screen.getByText(/Call 340 · 15 ene 2027/)).toBeInTheDocument()
    expect(screen.getByText(/Call 340 · 19 feb 2027/)).toBeInTheDocument()
  })

  it('con el mercado cerrado, la copia dice de cuándo es', async () => {
    const aviso = 'Mercado cerrado: esto es la última lectura con horquillas, del 23 dic 2026, 15:12 ET.'
    servir({ ...BASE, aviso_copia: aviso })
    render(<OptionsSection symbol="AAPL" />)
    expect(await screen.findByText(aviso)).toBeInTheDocument()
  })

  it('y sin copia, el motivo y el horario, sin pintarlo como un fallo', async () => {
    const nota = 'Yahoo no da horquillas con el mercado cerrado. Vuelve entre las 9:30 y las 16:00 ET.'
    servir({ symbol: 'AAPL', disponible: false, nota })
    render(<OptionsSection symbol="AAPL" />)
    expect(await screen.findByText(nota)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument()
  })

  it('un vencimiento que falló se cuenta', async () => {
    servir({ ...BASE, vencimientos_fallidos: ['2027-01-15'] })
    render(<OptionsSection symbol="AAPL" />)
    expect(await screen.findByText(/1 de 6 vencimientos leídos \(1 falló\) · fuente/)).toBeInTheDocument()
  })
})
