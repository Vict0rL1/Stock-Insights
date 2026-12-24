/**
 * Revisión del 24 dic: los rechazos de validación de FastAPI llegaban a la
 * pantalla con el mensaje de Pydantic: «Input should be greater than 0» al anotar
 * 0 acciones, sin decir qué campo; «String should have at least 1 character» dos
 * veces con una tesis vacía. Los cuerpos de aquí son los que manda el backend de
 * verdad (`type`, `loc`, `ctx`, `input`), por la misma puerta que las pantallas.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError, type ErrorDeValidacion } from '../api/client'

afterEach(() => vi.unstubAllGlobals())

/** Lo que diría la pantalla si el backend rechazara el formulario con ese cuerpo. */
async function rechazo(cuerpo: unknown, status = 422): Promise<ApiError> {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(cuerpo), { status })))
  try {
    await api.addPosition({ symbol: 'KO', quantity: 0, cost_basis: 60 })
  } catch (e) {
    return e as ApiError
  }
  throw new Error('no se rechazó')
}
const error = (campo: string, resto: Partial<ErrorDeValidacion>): ErrorDeValidacion =>
  ({ type: 'x', msg: 'Input should be …', loc: ['body', campo], ...resto })

describe('un 422 de validación, en español y con su campo', () => {
  it.each([
    ['cero acciones', [error('quantity', { type: 'greater_than', ctx: { gt: 0 }, input: 0 })],
      'Número de acciones: tiene que ser más de 0 (hay 0)'],
    ['un precio negativo', [error('cost_basis', { type: 'greater_than_equal', ctx: { ge: 0 }, input: -60.5 })],
      'Precio de compra por acción: tiene que ser como mínimo 0 (hay -60,5)'],
    ['una tesis vacía', [
      error('title', { type: 'string_too_short', ctx: { min_length: 1 }, input: '' }),
      error('body_md', { type: 'string_too_short', ctx: { min_length: 1 }, input: '' }),
    ], 'Título de la tesis: no puede quedar en blanco · Texto de la tesis: no puede quedar en blanco'],
    ['un razonamiento corto', [error('razonamiento', { type: 'string_too_short', ctx: { min_length: 10 }, input: 'porque sí' })],
      'Razonamiento: necesita al menos 10 caracteres'],
    ['pocos símbolos', [error('symbols', { type: 'too_short', ctx: { min_length: 3, actual_length: 2, field_type: 'List' }, input: ['KO', 'PEP'] })],
      'Lista de tickers: hacen falta 3 como mínimo'],
    ['lo que falta y lo que no es un número', [
      error('price', { type: 'missing' }),
      error('stop', { type: 'float_parsing', input: 'diez' }),
    ], 'Precio: falta · Límite de pérdida (stop): tiene que ser un número'],
    ['un campo que nadie ha nombrado: ni su código ni el inglés', [error('otro_campo', { type: 'raro' })],
      'Un dato de lo enviado: no es un valor válido'],
  ])('%s', async (_, detail, texto) => {
    const e = await rechazo({ detail })
    expect(e.message).toBe(texto)
    expect(e.validacion).toEqual(detail)
  })

  it('el mensaje que ya escribió el backend se deja: el de un validador y el del ticker mal escrito', async () => {
    const e = await rechazo({
      detail: [
        error('symbol', { type: 'string_pattern_mismatch', msg: 'Símbolo inválido: «K O». Ticker: letras, números, «.» y «-»; 12 caracteres como mucho.', ctx: { pattern: '^x$' }, input: 'K O' }),
        error('stop', { type: 'value_error', msg: 'Value error, El stop (120) tiene que estar por debajo del coste (100).', ctx: { error: {} } }),
      ],
    })
    expect(e.message).toBe(
      'Símbolo inválido: «K O». Ticker: letras, números, «.» y «-»; 12 caracteres como mucho. · ' +
        'El stop (120) tiene que estar por debajo del coste (100).',
    )
  })

  it('un patrón rechazado por Pydantic no enseña el patrón', async () => {
    const e = await rechazo({ detail: [error('op', { type: 'string_pattern_mismatch', msg: "String should match pattern '^(lt|gt)$'", input: 'x' })] })
    expect(e.message).toBe('Un dato de lo enviado: no es un valor válido')
  })

  it('el `codigo` del cuerpo llega con el error; sin él, `null`', async () => {
    expect((await rechazo({ detail: 'Ya hay una', codigo: 'posicion_duplicada' }, 409)).codigo).toBe('posicion_duplicada')
    expect((await rechazo({ detail: 'La posición está cerrada' }, 409)).codigo).toBeNull()
  })
})
