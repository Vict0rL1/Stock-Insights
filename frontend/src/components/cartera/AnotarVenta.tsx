import { useState } from 'react'
import { api } from '../../api/client'
import type { PortfolioPosition } from '../../api/types'
import { diaSiNoEsHoy, hoyEnCampo, leerNumero } from '../../lib/entrada'
import { fmtFecha, fmtNum, fmtPrecio, plural } from '../../lib/formato'
import { mensajeDeError } from '../../lib/useDato'

/** «10 acciones», «0,35 acciones»: con sus decimales y sin ceros de más, para
 *  que lo que se confirma sea lo que hay. */
export function acciones(n: number): string {
  return `${fmtNum(n, 8, { ceros: false })} ${plural(n, 'acción', 'acciones')}`
}

const campo = 'rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900 focus:border-sky-500 focus:outline-none'

/** La venta de un lote, entero o en parte.
 *
 *  Era un `window.prompt` con «Precio de venta por acción:», sin decir de qué
 *  empresa ni que cerraba el lote entero: quien vendió la mitad no podía
 *  anotarlo, y la fecha era siempre la de ahora (24 dic). */
export function AnotarVenta({
  lote,
  moneda,
  alAnotar,
  alCancelar,
}: {
  lote: PortfolioPosition
  moneda: string | null
  /** La venta quedó guardada: qué decir de ella y, aparte, qué se hizo con lo
   *  escrito si hubo un desdoblamiento desde entonces o no se pudo comprobar. */
  alAnotar: (texto: string, aviso: string | null) => void
  alCancelar: () => void
}) {
  const todas = fmtNum(lote.quantity, 8, { ceros: false })
  const [form, setForm] = useState({ cantidad: todas, precio: '', fecha: '' })
  const [error, setError] = useState<string | null>(null)
  const [guardando, setGuardando] = useState(false)

  const guardar = async (e: React.FormEvent) => {
    e.preventDefault()
    if (guardando) return
    const cantidad = leerNumero(form.cantidad)
    const precio = leerNumero(form.precio)
    if (cantidad === null) return setError(`«${form.cantidad}» no es un número de acciones: escribe p. ej. 10 o 2,5.`)
    if (precio === null) return setError(`«${form.precio}» no es un precio de venta: escribe p. ej. 1.250,50 o 98,5.`)
    // El lote entero se manda sin cantidad: escrita con ocho decimales, la de una
    // cripto podía dejar abierto un resto que nadie tiene.
    // Si son más de las que hay lo dice el servidor, que sabe en qué escala están:
    // 100 vendidas en marzo y agrupadas 1×10 en junio son las 10 de la fila, y aquí
    // se rechazaban (24 dic).
    const entero = form.cantidad === todas || cantidad === lote.quantity
    setGuardando(true)
    setError(null)
    try {
      const fecha = diaSiNoEsHoy(form.fecha)
      const venta = await api.closePosition(lote.id, {
        exit_price: precio,
        ...(entero ? {} : { quantity: cantidad }),
        ...(fecha ? { closed_at: fecha } : {}),
      })
      alAnotar(
        venta.restante
          ? `Venta de ${lote.symbol} anotada. En el lote quedan ${acciones(venta.restante)}, con el mismo precio de compra y el mismo límite de pérdida (stop).`
          : `Venta de ${lote.symbol} anotada: el lote queda cerrado.`,
        venta.aviso_desdoblamiento ?? null,
      )
    } catch (err) {
      setError(mensajeDeError(err))
    } finally {
      setGuardando(false)
    }
  }

  return (
    <section className="rounded-xl border border-sky-200 bg-white p-4">
      <h2 className="text-sm font-semibold text-slate-700">Anotar la venta de {lote.symbol}</h2>
      <p className="mt-0.5 text-xs leading-relaxed text-slate-500">
        El lote de {acciones(lote.quantity)} a {fmtPrecio(lote.cost_basis, moneda)}, comprado el {fmtFecha(lote.opened_at)}. Si
        vendiste solo una parte, cambia el número de acciones: el resto sigue abierto.
        {lote.desdoblamiento &&
          ` ${lote.symbol} ${lote.desdoblamiento}: si vendiste antes, escribe las acciones y el precio de aquel día, con su fecha.`}
      </p>
      <form aria-label={`Anotar la venta de ${lote.symbol}`} onSubmit={guardar} className="mt-3 flex flex-wrap items-end gap-2">
        <fieldset disabled={guardando} className="contents">
          <label className="flex flex-col gap-0.5 text-xs text-slate-500">
            Acciones vendidas
            <input className={`${campo} w-32`} value={form.cantidad} onChange={(e) => setForm({ ...form, cantidad: e.target.value })} />
          </label>
          <label className="flex flex-col gap-0.5 text-xs text-slate-500">
            Precio de venta por acción
            {/* Con el foco: el formulario se abre debajo de la tabla. */}
            <input autoFocus className={`${campo} w-40`} value={form.precio} onChange={(e) => setForm({ ...form, precio: e.target.value })} />
          </label>
          <label className="flex flex-col gap-0.5 text-xs text-slate-500">
            Fecha de venta (vacío = hoy)
            <input
              type="date"
              className={`${campo} w-44`}
              min={lote.opened_at.slice(0, 10)}
              max={hoyEnCampo()}
              value={form.fecha}
              onChange={(e) => setForm({ ...form, fecha: e.target.value })}
            />
          </label>
          <button className="rounded-lg bg-slate-900 px-4 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50">
            {guardando ? 'Guardando…' : 'Guardar la venta'}
          </button>
          <button type="button" onClick={alCancelar} className="px-2 py-1.5 text-xs text-slate-500 hover:text-slate-800">
            Cancelar
          </button>
        </fieldset>
      </form>
      {error && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {error}
        </p>
      )}
    </section>
  )
}
