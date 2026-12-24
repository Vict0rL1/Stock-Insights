import { useRef, useState } from 'react'
import { api } from '../../api/client'
import type { PriceAlert, Vigilancia, VigilanciaCorreo, VigilanciaStops } from '../../api/types'
import { ZONA_MERCADO, fmtFecha, fmtPrecio, plural } from '../../lib/formato'
import { leerNumero } from '../../lib/entrada'
import { useDato } from '../../lib/useDato'
import { useHaceCuanto, useRefrescarAlVolver } from '../../lib/alVolver'
import { BloqueDatos } from '../EstadoDato'

// Como en las posiciones: «1.050» es mil cincuenta, no 1,05 (tercera pasada de
// la revisión del 2.1).
const EJEMPLO = 'escribe p. ej. 1.250,50 o 98,5'

/** El aviso de arriba de las alertas: quién las vigila y desde cuándo.
 *
 * Antes esto era una frase fija — «no hay notificaciones, es una app local» —
 * que dejó de ser verdad en cuanto existió el comando programado, pero que
 * tampoco se puede sustituir por la contraria: depende de si el usuario llegó a
 * programarlo. Así que se dice lo que el backend encuentra, que es lo único que
 * no miente en ninguno de los dos casos.
 */
function AvisoDeVigilancia({ v }: { v: Vigilancia | null }) {
  if (!v) return null

  // Bordes en el tono 100, no 200: solo 50/100/800/900 se invierten en oscuro
  // (ver index.css), y un borde 200 se queda pastel — el aviso tranquilo
  // acabaría siendo lo más llamativo de la pantalla, que es justo al revés.
  // Vigilando pero sin poder avisar por correo (sin configurar o el último no
  // salió) no es verde: alguien mira, pero el aviso no te llega fuera del Mac. Ni lo
  // es una revisión que no pudo con las alertas o con los stops: con la base
  // bloqueada salía en verde «0 alertas revisadas, 0 nuevas».
  const tono = v.activa && v.correo?.ok !== false && !v.error_alertas && !v.stops?.error
    ? 'border-emerald-100 bg-emerald-50 text-emerald-900'
    : v.nunca
      ? 'border-slate-200 bg-slate-100 text-slate-600'
      : 'border-amber-100 bg-amber-50 text-amber-900'

  return (
    <div className={`rounded-xl border px-3 py-2 text-xs ${tono}`}>
      <p>{v.nota}</p>
      {v.activa && v.revisadas != null && (
        <p className="mt-1 opacity-80">
          {v.revisadas} {plural(v.revisadas, 'alerta revisada', 'alertas revisadas')},{' '}
          {v.nuevas == null ? 'nuevas: sin dato' : `${v.nuevas} ${plural(v.nuevas, 'nueva', 'nuevas')}`}
          {v.ya_saltadas ? `, ${v.ya_saltadas} que ya ${plural(v.ya_saltadas, 'saltó y no vuelve', 'saltaron y no vuelven')} a avisar` : ''}
          {v.no_evaluables ? `, ${v.no_evaluables} sin poder comprobar` : ''}.
        </p>
      )}
      {v.activa && v.stops && <LineaDeStops s={v.stops} />}
      {v.correo && <LineaDeCorreo c={v.correo} />}
      {!v.activa && (
        <p className="mt-1 opacity-80">
          Mientras no lo esté, las alertas y los stops solo se miran cuando abres la app — y si
          estás mirando la pantalla, no necesitas el aviso.
        </p>
      )}
    </div>
  )
}

/** El repaso de stops de la última revisión: el mismo que Mi cartera, contado. */
function LineaDeStops({ s }: { s: VigilanciaStops }) {
  if (s.error) return <p className="mt-1 font-medium">Stops: {s.error}</p>
  // Sin posiciones abiertas no hay stops que contar.
  if (!s.posiciones) return null
  return (
    <p className="mt-1 opacity-80">
      {s.posiciones} {plural(s.posiciones, 'stop repasado', 'stops repasados')}
      {s.perforadas ? `, ${s.perforadas} ${plural(s.perforadas, 'perforado', 'perforados')}` : ''}
      {s.sin_comprobar ? `, ${s.sin_comprobar} sin poder comprobar` : ''}.
    </p>
  )
}

/** Si los avisos salen por correo. Un correo que no salió no se pinta como uno
 *  que salió: el tono lo dice, y la frase del backend trae su motivo. */
function LineaDeCorreo({ c }: { c: VigilanciaCorreo }) {
  return <p className={`mt-1 ${c.ok === false ? 'font-medium' : 'opacity-80'}`}>{c.nota}</p>
}

/** La condición en palabras, sin adivinar el operador.
 *
 * Antes cualquier operador que no fuera `lt` se pintaba como «sube de», así que
 * una condición guardada con un operador raro se leía al revés y con total
 * aplomo. Si no se reconoce, se dice.
 */
function textoDeCondicion(c: PriceAlert['condition']): string {
  const verbo = c.op === 'lt' ? 'baja de' : c.op === 'gt' ? 'sube de' : null
  if (verbo === null) return `condición no reconocida (${c.op ?? 'sin operador'})`
  return `${verbo} ${fmtPrecio(c.price)}`
}

/** Lo que no se puede comprobar no se pinta como tranquilo. */
function EstadoDeAlerta({ a }: { a: PriceAlert }) {
  if (a.estado === 'ok') {
    return a.triggered ? (
      <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-800">
        Cumplida
      </span>
    ) : null
  }
  const etiqueta = {
    sin_precio: 'Sin comprobar',
    error: 'Error al comprobar',
    condicion_invalida: 'Condición inválida',
    desactivada: 'Desactivada',
  }[a.estado]
  const tono =
    a.estado === 'desactivada' ? 'bg-slate-100 text-slate-800' : 'bg-red-100 text-red-800'
  return (
    <span className={`ml-2 rounded px-1.5 py-0.5 text-xs ${tono}`} title={a.last_error ?? a.motivo}>
      {etiqueta}
      {/* Cuántas revisiones seguidas lleva sin poder mirarse: una es un
          tropiezo, cinco es una alerta que no te está protegiendo. */}
      {a.consecutive_errors != null && a.consecutive_errors > 1 && ` · ${a.consecutive_errors} seguidas`}
    </span>
  )
}

/** Una alerta que ya saltó, se cumpla ahora o no: salta una vez, así que no va a
 *  avisar más. Sin esto, la de «KO baja de 110» que saltó en octubre salía en la
 *  lista igual que una en guardia. */
function YaSalto({ a, rearmar }: { a: PriceAlert; rearmar: () => void }) {
  if (!a.active || !a.triggered_at) return null
  return (
    <p className="mt-0.5 text-xs text-slate-500">
      Saltó el {fmtFecha(a.triggered_at, { hora: true, zona: ZONA_MERCADO })} y ya no avisa.
      {/* Cumplida ahora mismo, rearmarla la haría saltar otra vez al momento. */}
      {a.triggered !== true && (
        <button onClick={rearmar} className="ml-1 font-medium text-sky-700 underline hover:text-sky-900">
          Volver a vigilar
        </button>
      )}
    </p>
  )
}

type Respuesta = Awaited<ReturnType<typeof api.addAlert>>

/** Qué ha pasado con la alerta que se acaba de pedir, según la lista recargada
 *  DESPUÉS de pedirla (`null` si no se pudo recargar).
 *
 *  Con la respuesta del POST a secas se leía «se ha puesto a vigilar otra vez» encima
 *  de una fila que decía «Saltó el 24 dic… y ya no avisa»: con KO a 105, «KO baja de
 *  110» ya se cumple, y recargar la lista la gasta al momento. Lo mismo al crear una
 *  nueva que ya se cumple. */
function avisoDeLaPedida(r: Respuesta & { symbol: string }, lista: PriceAlert[] | null): string | null {
  const alerta = lista?.find((a) => a.id === r.id)
  if (alerta?.triggered_at) return `${alerta.motivo}: la alerta ha saltado ahora mismo y no vuelve a avisar.`
  if (r.rearmada) return `La alerta de ${r.symbol} ya había saltado: se ha puesto a vigilar otra vez.`
  // Con el formulario vacío y sin decir nada, pedir una que ya estaba se leía como creada.
  if (r.duplicada) return `Ya tenías esa alerta de ${r.symbol}, y sigue vigilada.`
  return null
}

/** Las alertas de precio, dentro de Mi cartera › Posiciones (era la pestaña
 *  «Alertas» del Portafolio). */
export function AlertasDePrecio() {
  // Un control de riesgo que se callaba: con la carga fallida, `() => setAlerts([])`
  // pintaba «Sin alertas configuradas.» y quien tenía un stop vigilado creía
  // que no había ninguno (ítem 2.1). Ahora el fallo se dice, con su motivo.
  const alertas = useDato(() => api.alerts(), 'alertas')
  const load = alertas.refrescar
  // Mientras se guarda, un segundo clic no crea otra (24 dic).
  const [guardando, setGuardando] = useState(false)
  const [form, setForm] = useState<{ symbol: string; op: 'lt' | 'gt'; price: string }>({
    symbol: '',
    op: 'lt',
    price: '',
  })
  const [error, setError] = useState<string | null>(null)
  // La última que se pidió, y la lista que había entonces: mientras siga siendo la
  // misma, la nueva no ha llegado y no hay nada que decir todavía.
  const [pedida, setPedida] = useState<{ r: Respuesta & { symbol: string }; antes: unknown } | null>(null)
  const listaActual = useRef(alertas.datos)
  listaActual.current = alertas.datos
  const recargada = alertas.estado === 'error' || (alertas.estado === 'listo' && alertas.datos !== pedida?.antes)
  const aviso = pedida && recargada ? avisoDeLaPedida(pedida.r, alertas.datos?.alerts ?? null) : null

  /** Crear una alerta, o volver a pedir la que ya saltó: es la misma petición. */
  const pedir = async (alerta: { symbol: string; op: 'lt' | 'gt'; price: number }) => {
    const r = await api.addAlert(alerta)
    setPedida({ r: { ...r, symbol: alerta.symbol }, antes: listaActual.current })
    load()
  }

  // Crear y borrar tampoco capturaban: una alerta que no se guardaba no decía nada.
  const add = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setPedida(null)
    const price = leerNumero(form.price)
    if (price === null) {
      setError(`«${form.price}» no es un precio: ${EJEMPLO}.`)
      return
    }
    setGuardando(true)
    try {
      await pedir({
        symbol: form.symbol.trim().toUpperCase(),
        op: form.op,
        price,
      })
      setForm({ symbol: '', op: 'lt', price: '' })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error')
    }
  }

  const rearmar = async (a: PriceAlert) => {
    const { op, price } = a.condition
    if ((op !== 'lt' && op !== 'gt') || price === undefined) return
    setError(null)
    setPedida(null)
    try {
      await pedir({ symbol: a.symbol, op, price })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error')
    } finally {
      setGuardando(false)
    }
  }

  const borrar = async (id: number) => {
    setError(null)
    setPedida(null)
    try {
      await api.deleteAlert(id)
      load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error')
    }
  }

  // Es un control de precios como el límite de pérdida, y como él se repite al volver
  // y dice de cuándo es: tres horas abierta, seguía «KO baja de 45 · 60,00» con KO a
  // 44 y sin fecha (revisión del 24 dic).
  useRefrescarAlVolver([{ carga: alertas }])
  const hace = useHaceCuanto(alertas.recibidaEn)

  const inputCls =
    'rounded-lg border border-slate-300 px-3 py-1.5 text-sm focus:border-sky-500 focus:outline-none'

  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
      <div>
        <h2 className="text-sm font-semibold text-slate-700">Alertas de precio</h2>
        <p className="mt-0.5 text-xs leading-relaxed text-slate-500">
          Un aviso cuando una acción baja o sube de un precio que eliges.
        </p>
      </div>
      <form aria-label="Crear una alerta de precio" onSubmit={add} className="flex flex-wrap gap-2">
        <input
          className={`${inputCls} w-32`}
          placeholder="Ticker"
          value={form.symbol}
          onChange={(e) => setForm({ ...form, symbol: e.target.value })}
        />
        <select
          className={inputCls}
          value={form.op}
          onChange={(e) => setForm({ ...form, op: e.target.value as 'lt' | 'gt' })}
        >
          <option value="lt">baja de</option>
          <option value="gt">sube de</option>
        </select>
        <input
          className={`${inputCls} w-32`}
          placeholder="Precio"
          value={form.price}
          onChange={(e) => setForm({ ...form, price: e.target.value })}
        />
        <button
          disabled={guardando}
          className="rounded-lg bg-slate-900 px-4 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
        >
          {guardando ? 'Creando…' : 'Crear alerta'}
        </button>
        {error && <span className="self-center text-sm text-red-600">{error}</span>}
        {aviso && <span role="status" className="self-center text-sm text-slate-600">{aviso}</span>}
      </form>

      <BloqueDatos carga={alertas} que="las alertas">
        {({ alerts, vigilancia }) => (
          <div className="space-y-3">
            <AvisoDeVigilancia v={vigilancia} />

            {hace && alerts.length > 0 && <p className="text-xs text-slate-600">Precios comprobados {hace}.</p>}
            {alerts.length === 0 ? (
              <p className="text-sm text-slate-400">Sin alertas configuradas.</p>
            ) : (
              <ul className="space-y-2">
                {alerts.map((a) => (
                  <li
                    key={a.id}
                    className={`flex items-center justify-between rounded-xl border p-3 ${
                      a.triggered ? 'border-amber-300 bg-amber-50' : 'border-slate-200 bg-white'
                    }`}
                  >
                    <div className="text-sm">
                      <span className="font-medium text-slate-800">{a.symbol}</span>
                      <span className="ml-2 text-slate-500">{textoDeCondicion(a.condition)}</span>
                      <EstadoDeAlerta a={a} />
                      <YaSalto a={a} rearmar={() => rearmar(a)} />
                    </div>
                    <div className="flex items-center gap-4">
                      <span className="text-sm tabular-nums text-slate-600">
                        {fmtPrecio(a.current_price)}
                      </span>
                      <button
                        // Una alerta se borra de verdad, y con ella el aviso (24 dic).
                        onClick={() => {
                          const cual = `${a.symbol} (${textoDeCondicion(a.condition)})`
                          if (window.confirm(`¿Borrar la alerta de ${cual}? Dejará de avisarte.`)) void borrar(a.id)
                        }}
                        className="text-xs text-slate-400 hover:text-red-600"
                      >
                        Borrar
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </BloqueDatos>
    </section>
  )
}
