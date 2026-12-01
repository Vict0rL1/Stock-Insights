import { useState } from 'react'
import { api } from '../../api/client'
import type { AnalisisEmpresaResponse } from '../../api/types'
import { etiqueta, nombreDeSector } from '../../lib/etiquetas'
import { fmtFecha, fmtNum, fmtPct } from '../../lib/formato'
import { leerNumero } from '../../lib/entrada'
import { useDato } from '../../lib/useDato'
import { BloqueDatos } from '../EstadoDato'
import { CosteOportunidadResumen, RiesgoResumen } from '../ticker/QueCambioSection'
import { MarcoTabla } from '../MarcoTabla'

function Caja({ titulo, subtitulo, children }: { titulo: string; subtitulo: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4">
      <h2 className="text-sm font-semibold text-slate-800">{titulo}</h2>
      <p className="mb-3 text-xs text-slate-500">{subtitulo}</p>
      {children}
    </section>
  )
}

export function ContribucionAlRiesgoPanel() {
  // La primera carga no descarga; el botón vuelve a pedir, ya descargando, y
  // la tabla anterior sigue a la vista mientras tanto (una clave nueva por
  // pulsación la vaciaba durante minutos; revisión del 2.1). El fallo salía
  // como un motivo suelto, sin decir qué no había cargado (ítem 2.1).
  const [descargas, setDescargas] = useState(0)
  const contribucion = useDato(() => api.contribucion(descargas > 0), 'contribucion')
  const descargar = () => {
    setDescargas((n) => n + 1)
    contribucion.refrescar()
  }

  return (
    <>
      <Caja titulo="Contribución al riesgo" subtitulo="Cuánto de lo que se mueve la cartera lo mueve cada posición. Peso y riesgo no son lo mismo.">
        <BloqueDatos carga={contribucion} que="la contribución al riesgo">
          {(c) => (
            <div className="space-y-3">
              {!c.disponible && <p className="text-xs text-slate-500">{c.nota}</p>}
              {c.disponible && (
                <>
                  <p className="text-xs text-slate-600">
                    Volatilidad anual medida {fmtPct(c.volatilidad_cartera_medida ?? null, 1)} · {fmtFecha(c.desde)} → {fmtFecha(c.hasta)} · cobertura{' '}
                    {fmtPct(c.cobertura_peso ?? null, 0)} del peso.
                  </p>
                  {c.concentracion && (
                    // Dos columnas también en móvil (ítem 2.12): cabe de sobra, y
                    // apiladas ocupaban 175 px para dos cifras.
                    <div className="grid grid-cols-2 gap-3">
                      <div className="rounded-lg bg-slate-50 p-3 text-xs">
                        <div className="text-[10px] uppercase tracking-wide text-slate-400">Top 3 por capital</div>
                        <div className="text-lg font-semibold tabular-nums text-slate-900">{fmtPct(c.concentracion.top3_capital.peso, 0)}</div>
                        <div className="text-slate-500">{c.concentracion.top3_capital.symbols.join(', ')}</div>
                      </div>
                      <div className="rounded-lg bg-slate-50 p-3 text-xs">
                        <div className="text-[10px] uppercase tracking-wide text-slate-400">Top 3 por riesgo</div>
                        <div className="text-lg font-semibold tabular-nums text-slate-900">{fmtPct(c.concentracion.top3_riesgo.contribucion, 0)}</div>
                        <div className="text-slate-500">{c.concentracion.top3_riesgo.symbols.join(', ')}</div>
                      </div>
                    </div>
                  )}
                  <MarcoTabla etiqueta="Contribución al riesgo por posición">
                    <table className="w-full text-right text-xs tabular-nums [&_td]:px-1.5 [&_th]:px-1.5">
                      <thead className="text-[10px] uppercase tracking-wide text-slate-400">
                        <tr>
                          <th className="text-left">Posición</th><th>Peso</th><th>Volatilidad</th><th>Riesgo</th><th>Riesgo/peso</th>
                          <th>Marginal</th><th>Corr. cartera</th><th>Beta {c.indice_beta ?? ''}</th><th className="text-left">Sector</th><th className="text-left">Moneda</th>
                        </tr>
                      </thead>
                      <tbody>
                        {c.posiciones.map((p) => (
                          <tr key={p.symbol} className="border-t border-slate-100">
                            <td className="text-left font-medium text-slate-800">{p.symbol}</td>
                            <td>{fmtPct(p.peso, 1)}</td>
                            <td>{fmtPct(p.volatilidad, 0)}</td>
                            <td className="font-semibold text-slate-900">{fmtPct(p.contribucion, 1)}</td>
                            <td className={p.riesgo_por_peso && p.riesgo_por_peso > 1.2 ? 'text-red-700' : 'text-slate-600'}>{fmtNum(p.riesgo_por_peso, 2)}×</td>
                            <td className="text-slate-500">{fmtNum(p.marginal, 3)}</td>
                            <td className="text-slate-500">{fmtNum(p.correlacion_con_cartera, 2)}</td>
                            <td className="text-slate-500">{fmtNum(p.beta_mercado, 2)}</td>
                            <td className="text-left text-slate-500">{nombreDeSector(p.sector) ?? '—'}</td>
                            <td className="text-left text-slate-500">{p.moneda ?? '—'}</td>
                          </tr>
                        ))}
                        {c.desconocidas.map((d) => (
                          <tr key={d.symbol} className="border-t border-slate-100 text-amber-800">
                            <td className="text-left font-medium">{d.symbol}</td>
                            <td>{d.peso != null ? fmtPct(d.peso, 1) : '—'}</td>
                            <td colSpan={8} className="text-left">DESCONOCIDO — {d.motivo}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </MarcoTabla>
                  <p className="text-[10px] text-slate-400">{c.metodo}. {c.nota}</p>
                </>
              )}
              {/* Sin ninguna posición no hay histórico que descargar: con la
                  cartera vacía se ofrecía igual (revisión 12, visual). */}
              {!c.sin_posiciones && (
                <button type="button" onClick={descargar} disabled={contribucion.refrescando}
                  className="rounded-md border border-slate-300 px-2 py-1 text-xs disabled:opacity-50">
                  {contribucion.refrescando ? 'Descargando…' : 'Descargar histórico y recalcular'}
                </button>
              )}
            </div>
          )}
        </BloqueDatos>
      </Caja>

      {contribucion.datos?.disponible && (contribucion.datos.clusters ?? []).length > 0 && (
        <Caja titulo="Clústeres de riesgo" subtitulo="Lo que comparte exposición: sector, industria, moneda, correlación medida o beta alta.">
          <ul className="space-y-1 text-xs">
            {contribucion.datos.clusters!.map((g) => (
              <li key={g.dimension + g.etiqueta} className="flex flex-wrap justify-between gap-2 border-b border-slate-100 py-1 last:border-0">
                <span className="text-slate-700">
                  <span className="rounded bg-slate-100 px-1 text-[10px] text-slate-800">{etiqueta(g.dimension)}</span>{' '}
                  {/* El de un clúster de sector es el nombre del sector, tal como llega (decisión de Victor, 30 nov). */}
                  {g.dimension === 'sector' ? nombreDeSector(g.etiqueta) : g.etiqueta}: {g.miembros.join(', ')}
                  {g.desconocidos.length > 0 && <span className="text-amber-800"> (riesgo desconocido: {g.desconocidos.join(', ')})</span>}
                </span>
                <span className="tabular-nums text-slate-600">
                  {fmtPct(g.peso, 0)} del capital · {fmtPct(g.contribucion, 0)} del riesgo
                </span>
              </li>
            ))}
          </ul>
        </Caja>
      )}
    </>
  )
}

/** El efectivo sin invertir, en Mi cartera › Posiciones. Iba dentro del coste
 *  de oportunidad (pantalla Cartera); el motor lo usa también para el tamaño
 *  de una compra, y es dinero tuyo: se anota donde se anota lo demás. */
export function EfectivoPanel() {
  // Con la carga fallida, `() => setEfectivo(null)` decía «ninguno — el motor lo
  // trata como DESCONOCIDO»: se leía como «no lo has anotado» y la invitación
  // era anotarlo otra vez (ítem 2.1). No haberlo anotado y no poder leerlo son
  // cosas distintas.
  const efectivo = useDato(() => api.efectivo(), 'efectivo')
  const cargarEfectivo = efectivo.refrescar
  const [importe, setImporte] = useState('')
  const [moneda, setMoneda] = useState('USD')
  const [msg, setMsg] = useState<string | null>(null)

  const anotar = (e: React.FormEvent) => {
    e.preventDefault()
    // `Number('10.000'.replace(',', '.'))` daba 10: diez mil anotados como
    // diez, y el efectivo entra en el tamaño (tercera pasada de la revisión
    // del 2.1). Se lee con la convención de la app.
    const n = leerNumero(importe)
    if (n === null || n < 0) {
      setMsg(`«${importe}» no es un importe: escribe p. ej. 10.000 o 1.500,50.`)
      return
    }
    api.anotarEfectivo({ moneda, importe: n }).then(() => { setImporte(''); setMsg(null); cargarEfectivo() }, (er: Error) => setMsg(er.message))
  }

  return (
    <Caja titulo="Efectivo disponible" subtitulo="El dinero que tienes sin invertir. Con él la app decide cuánto comprar y compara ideas nuevas con lo que ya tienes.">
      <div className="space-y-3">
        <div className="text-xs text-slate-600">
          <BloqueDatos carga={efectivo} que="el efectivo anotado">
            {(ef) => (
              <>
                Efectivo anotado:{' '}
                {ef.saldos.length
                  ? ef.saldos.map((s) => `${fmtNum(s.importe, 2)} ${s.moneda} (${fmtFecha(s.as_of, { hora: true })})`).join(' · ')
                  : <span className="text-amber-800">ninguno — el motor lo trata como DESCONOCIDO, no como cero</span>}
              </>
            )}
          </BloqueDatos>
        </div>
        <form onSubmit={anotar} className="flex flex-wrap gap-2">
          <input value={importe} onChange={(e) => setImporte(e.target.value)} placeholder="Efectivo disponible"
            className="w-40 rounded-md border border-slate-300 px-2 py-1 text-xs" />
          <select value={moneda} onChange={(e) => setMoneda(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-xs">
            <option>USD</option><option>CAD</option><option>EUR</option>
          </select>
          <button type="submit" className="rounded-md border border-slate-300 px-2 py-1 text-xs">Anotar efectivo</button>
        </form>
        {msg && <p className="rounded bg-amber-50 p-2 text-xs text-amber-900">{msg}</p>}
      </div>
    </Caja>
  )
}

export function CosteOportunidadPanel() {
  const [ticker, setTicker] = useState('')
  const [tipo, setTipo] = useState('')
  const [res, setRes] = useState<AnalisisEmpresaResponse | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [cargando, setCargando] = useState(false)

  const evaluar = (e: React.FormEvent) => {
    e.preventDefault()
    const s = ticker.trim().toUpperCase()
    if (!s) return
    const leido = tipo.trim() ? leerNumero(tipo) : null
    if (tipo.trim() && leido === null) {
      setMsg(`«${tipo}» no es un tipo en %: escribe p. ej. 19 o 21,5.`)
      return
    }
    const t = leido === null ? null : leido / 100
    setCargando(true)
    setRes(null)
    api.analisisEmpresa(s, t).then(setRes, (er: Error) => setMsg(er.message)).finally(() => setCargando(false))
  }

  return (
    <Caja titulo="Coste de oportunidad" subtitulo="¿Esta idea es MEJOR que lo que ya tienes? Si no lo es claramente, la respuesta es no hacer nada.">
      <div className="space-y-3">
        {/* El efectivo con que compara se anota en Posiciones: dicho, para que
            nadie lo busque aquí. */}
        <p className="text-xs text-slate-500">Usa el efectivo que anotas en la pestaña Posiciones.</p>
        <form onSubmit={evaluar} className="flex flex-wrap gap-2">
          <input value={ticker} onChange={(e) => setTicker(e.target.value)} placeholder="Idea nueva (p. ej. MSFT)"
            className="w-40 rounded-md border border-slate-300 px-2 py-1 text-xs" />
          <input value={tipo} onChange={(e) => setTipo(e.target.value)} placeholder="Tipo sobre plusvalías % (opcional)"
            className="w-56 rounded-md border border-slate-300 px-2 py-1 text-xs" />
          <button type="submit" disabled={cargando} className="rounded-md bg-slate-800 px-3 py-1 text-xs font-medium text-white disabled:opacity-50">
            {cargando ? 'Evaluando…' : 'Comparar con mi cartera'}
          </button>
        </form>
        {msg && <p className="rounded bg-amber-50 p-2 text-xs text-amber-900">{msg}</p>}
        {res && (
          <div className="space-y-3 rounded-lg border border-slate-200 p-3">
            <p className="text-xs text-slate-700">
              <strong>{res.analisis.symbol}</strong>: el motor dice «{res.analisis.decision.label}» con confianza {res.analisis.confianza.nivel}.
            </p>
            <RiesgoResumen r={res.analisis.riesgo} />
            <CosteOportunidadResumen oc={res.analisis.coste_oportunidad} />
          </div>
        )}
      </div>
    </Caja>
  )
}
