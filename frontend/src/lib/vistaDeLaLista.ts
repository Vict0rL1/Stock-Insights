/**
 * Lo que se está mirando de la lista del día en Explorar, en la URL
 * (`/explorar?mercado=canada&vista=todas&buscar=SHOP`).
 *
 * Era estado local de la pantalla: entrar en una ficha y pulsar «Atrás» volvía a
 * «EE. UU. — S&P 500 · Mejores ideas» desde cualquier mercado y cualquier vista, y
 * para mirar diez empresas canadienses había que elegir Canadá diez veces
 * (revisión del 24 dic).
 */

// Los filtros por señal del plan (`docs/PLAN_NAVEGACION.md`): ideas, las que
// califican, vigilar, evitar, tu cartera y todas.
const VISTAS = ['ideas', 'comprar', 'vigilar', 'evitar', 'cartera', 'todas'] as const
export type VistaDeLista = (typeof VISTAS)[number]

export const PARAMETROS_DE_LA_LISTA = ['mercado', 'vista', 'sector', 'buscar'] as const
export const MERCADO_POR_DEFECTO = 'us_sp500'

export interface QueSeMira {
  mercado: string
  vista: VistaDeLista
  sector: string | null
  buscar: string
}

/** Una vista desconocida (un enlace viejo, una errata) abre «Mejores ideas». Y con
 *  una búsqueda o un sector, «Todas»: la lista corta no se filtra, y desde ella
 *  buscar TPL —que está en la lista— no cambiaba nada en la pantalla ni decía por
 *  qué (revisión del 24 dic). */
export function vistaDeLaLista(params: URLSearchParams): QueSeMira {
  const sector = params.get('sector') || null
  const buscar = params.get('buscar') ?? ''
  const pedida = VISTAS.find((v) => v === params.get('vista')) ?? 'ideas'
  return {
    mercado: params.get('mercado') || MERCADO_POR_DEFECTO,
    vista: pedida === 'ideas' && (sector !== null || buscar.trim()) ? 'todas' : pedida,
    sector,
    buscar,
  }
}

/** La consulta con esos cambios, sin tocar lo demás (`tipo`, `filtros`). Lo que
 *  vale lo de siempre no se escribe: `/explorar` a secas es la vista de entrada. */
export function conCambios(params: URLSearchParams, cambios: Partial<QueSeMira>): URLSearchParams {
  const q = new URLSearchParams(params)
  const nuevo = { ...vistaDeLaLista(params), ...cambios }
  const poner = (k: (typeof PARAMETROS_DE_LA_LISTA)[number], v: string | null, deSiempre: string) =>
    v && v !== deSiempre ? q.set(k, v) : q.delete(k)
  poner('mercado', nuevo.mercado, MERCADO_POR_DEFECTO)
  poner('vista', nuevo.vista, 'ideas')
  poner('sector', nuevo.sector, '')
  poner('buscar', nuevo.buscar, '')
  return q
}
