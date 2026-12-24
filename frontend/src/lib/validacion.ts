import type { ErrorDeValidacion } from '../api/client'
import { etiqueta } from './etiquetas'
import { fmtNum, fmtPct } from './formato'

// Un 422 de validación del backend, en español y con las unidades de pantalla.
// La revisión 14 (H3) lo hizo solo para Valoración; el resto de los formularios
// seguía pintando el mensaje de Pydantic: con 0 acciones, «Input should be
// greater than 0», sin decir qué campo, y una tesis vacía, «String should have at
// least 1 character» dos veces (24 dic). Una tabla y un lector para
// los dos.

/** Cómo se nombra cada campo que el backend valida, con las palabras de su formulario. */
const NOMBRE_DE_CAMPO: Record<string, string> = {
  // Valoración
  growth_rate: 'el crecimiento del FCF',
  discount_rate: 'el WACC',
  terminal_growth: 'la perpetuidad',
  years: 'el número de años',
  base_fcf: 'el FCF de partida',
  net_debt: 'la deuda neta',
  shares_outstanding: 'las acciones en circulación',
  // Mi cartera
  symbol: 'el ticker',
  symbols: 'la lista de tickers',
  quantity: 'el número de acciones',
  cost_basis: 'el precio de compra por acción',
  opened_at: 'la fecha de compra',
  exit_price: 'el precio de venta por acción',
  closed_at: 'la fecha de venta',
  stop: 'el límite de pérdida (stop)',
  price: 'el precio',
  importe: 'el importe',
  moneda: 'la moneda',
  as_of: 'la fecha del saldo',
  // Tesis, puntos de invalidación y diario
  title: 'el título de la tesis',
  body_md: 'el texto de la tesis',
  value_mid: 'el valor estimado por acción',
  descripcion: 'el motivo del punto de invalidación',
  razonamiento: 'el razonamiento',
  // Lo demás que se escribe a mano
  name: 'el nombre',
  pregunta: 'la pregunta',
}
const EN_PORCENTAJE = new Set(['growth_rate', 'discount_rate', 'terminal_growth'])
const LIMITE: Record<string, string> = { ge: 'como mínimo', le: 'como máximo', gt: 'más de', lt: 'menos de' }

/** Lo que dice un error de validación, por piezas: `null` donde no se sabe. */
export function leerRechazo(e: ErrorDeValidacion): { nombre: string | null; limite: string | null; hay: string | null } {
  // `loc` acaba en un índice cuando lo que falla es un elemento de una lista.
  const campo = String([...e.loc].reverse().find((p) => typeof p === 'string') ?? '')
  const cifra = (v: unknown) =>
    typeof v !== 'number' ? null : EN_PORCENTAJE.has(campo) ? fmtPct(v, 1, { ceros: false }) : fmtNum(v, 2, { ceros: false })
  const limites = Object.entries(e.ctx ?? {}).flatMap(([k, v]) => {
    const c = cifra(v)
    return Object.hasOwn(LIMITE, k) && c !== null ? [`${LIMITE[k]} ${c}`] : []
  })
  const escenario = e.loc[1] === 'escenarios' && typeof e.loc[2] === 'string' ? ` del escenario ${etiqueta(e.loc[2])}` : ''
  return {
    nombre: Object.hasOwn(NOMBRE_DE_CAMPO, campo) ? NOMBRE_DE_CAMPO[campo] + escenario : null,
    limite: limites.length ? limites.join(' y ') : null,
    hay: cifra(e.input),
  }
}

const numero = (v: unknown) => (typeof v === 'number' ? v : null)

function motivo(e: ErrorDeValidacion): string {
  const { limite, hay } = leerRechazo(e)
  if (limite) return `tiene que ser ${limite}${hay ? ` (hay ${hay})` : ''}`
  const min = numero(e.ctx?.min_length)
  const max = numero(e.ctx?.max_length)
  if (e.type === 'string_too_short') return min === null || min <= 1 ? 'no puede quedar en blanco' : `necesita al menos ${fmtNum(min, 0)} caracteres`
  if (e.type === 'string_too_long') return max === null ? 'es demasiado largo' : `no puede pasar de ${fmtNum(max, 0)} caracteres`
  if (e.type === 'too_short' && min !== null) return `hacen falta ${fmtNum(min, 0)} como mínimo`
  if (e.type === 'too_long' && max !== null) return `caben ${fmtNum(max, 0)} como máximo`
  if (e.type === 'missing') return 'falta'
  if (/^(float|int|decimal|finite)_/.test(e.type)) return 'tiene que ser un número'
  return 'no es un valor válido'
}

/** El mensaje que ya escribió el backend, en español, o `null` si es el de
 *  Pydantic: el de un validador («El stop (120) tiene que estar por debajo del
 *  coste (100)…», al que Pydantic antepone «Value error, ») y el del ticker mal
 *  escrito, que `main.py` pone sobre el rechazo del patrón. */
function mensajePropio(e: ErrorDeValidacion): string | null {
  if (e.type === 'value_error') return e.msg.replace(/^Value error, /, '')
  return e.type === 'string_pattern_mismatch' && !e.msg.startsWith('String should') ? e.msg : null
}

/** Los rechazos de un formulario, en una frase por campo: «Número de acciones:
 *  tiene que ser más de 0 (hay 0)». */
export function textoDeRechazo(errores: ErrorDeValidacion[]): string {
  return errores
    .map((e) => {
      const propio = mensajePropio(e)
      if (propio !== null) return propio
      const sinArticulo = (leerRechazo(e).nombre ?? 'un dato de lo enviado').replace(/^(el|la|los|las) /, '')
      return `${sinArticulo.slice(0, 1).toUpperCase()}${sinArticulo.slice(1)}: ${motivo(e)}`
    })
    .join(' · ')
}
