import { api } from '../../api/client'
import type {
  ActividadOpciones,
  EstructuraTemporal,
  MovimientoEsperado,
  PrimaDeRiesgo,
  SeñalesDeOpciones,
  SkewSignal,
} from '../../api/types'
import { fmtAntiguedad, fmtFecha, fmtNum, fmtPct } from '../../lib/formato'
import { ausenteSi404, useDato } from '../../lib/useDato'
import { BloqueDatos } from '../EstadoDato'
import { etiqueta } from '../../lib/etiquetas'

const pct = (v: number | null | undefined, d = 1) => fmtPct(v, d)

/** Una nota al pie. Lo que hace legible al número de arriba, no decoración. */
function Nota({ children }: { children: React.ReactNode }) {
  if (!children) return null
  return <p className="mt-2 text-[11px] leading-relaxed text-slate-500">{children}</p>
}

function Bloque({
  titulo,
  pregunta,
  children,
}: {
  titulo: string
  pregunta: string
  children: React.ReactNode
}) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4">
      <h3 className="text-sm font-semibold text-slate-800">{titulo}</h3>
      <p className="mt-0.5 text-xs text-slate-500">{pregunta}</p>
      <div className="mt-3">{children}</div>
    </section>
  )
}

/** Cuando una señal no se puede calcular, decirlo ocupa el mismo sitio. */
function NoDisponible({ nota }: { nota?: string }) {
  return <p className="text-sm text-slate-500">{nota ?? 'No hay datos suficientes.'}</p>
}

function Prima({ p, notaIv }: { p: PrimaDeRiesgo; notaIv?: string }) {
  if (!p.disponible) return <NoDisponible nota={p.nota} />
  // Sin prima, «—» y en neutro: `p.prima ?? 0` pintaba «0,0 %» en azul, una
  // prima medida de cero que nadie midió (ítem 2.1).
  const prima = p.prima ?? null
  return (
    <>
      <div className="flex flex-wrap items-baseline gap-x-8 gap-y-3">
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            {/* Los días que de verdad mide: sin vencimientos a ambos lados de 30, la IV
                es la de otro plazo, y se rotulaba «30 d» una de 15 (revisión del 24 dic). */}
            Implícita{p.dias != null ? ` ${p.dias} d` : ''}
          </div>
          <div className="text-2xl font-semibold tabular-nums text-slate-800">
            {pct(p.iv)}
          </div>
        </div>
        <div className="text-xl text-slate-300">−</div>
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            Realizada 30 d
          </div>
          <div className="text-2xl font-semibold tabular-nums text-slate-500">
            {pct(p.rv)}
          </div>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">Prima</div>
          <div
            className={`text-2xl font-semibold tabular-nums ${
              prima === null ? 'text-slate-500' : prima > 0 ? 'text-amber-800' : 'text-sky-700'
            }`}
          >
            {fmtPct(prima, 1, { signo: true })}
          </div>
        </div>
        {p.percentil !== null && p.percentil !== undefined && (
          <div>
            <div className="text-[10px] uppercase tracking-wide text-slate-400">
              Percentil propio
            </div>
            <div className="text-2xl font-semibold tabular-nums text-slate-800">
              {fmtNum(p.percentil, 0)}
            </div>
          </div>
        )}
      </div>
      {p.dias !== 30 && <Nota>{notaIv}</Nota>}
      <Nota>{p.nota}</Nota>
      {/* El sesgo va SIEMPRE, tenga o no percentil: es la letra pequeña de la
          resta misma, no un aviso de cobertura. */}
      <p className="mt-1 text-[11px] leading-relaxed text-amber-800">{p.aviso_sesgo}</p>
    </>
  )
}

function Skew({ s }: { s: SkewSignal }) {
  if (!s.disponible) return <NoDisponible nota={s.nota} />
  return (
    <>
      <div className="flex flex-wrap items-baseline gap-x-8 gap-y-3">
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            Put 25Δ ({fmtNum(s.strike_put, 2, { ceros: false })})
          </div>
          <div className="text-xl font-semibold tabular-nums text-slate-800">
            {pct(s.iv_put_25d)}
          </div>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            Call 25Δ ({fmtNum(s.strike_call, 2, { ceros: false })})
          </div>
          <div className="text-xl font-semibold tabular-nums text-slate-800">
            {pct(s.iv_call_25d)}
          </div>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">Skew</div>
          {/* El color por signo, solo con el dato delante; sin él, neutro (ítem 2.1). */}
          <div className={`text-2xl font-semibold tabular-nums ${s.skew != null && s.skew < 0 ? 'text-amber-800' : 'text-slate-800'}`}>
            {fmtPct(s.skew, 1, { signo: true })}
          </div>
        </div>
      </div>
      <Nota>
        {s.dias != null && `Vencimiento a ${s.dias} ${s.dias === 1 ? 'día' : 'días'}. `}
        {s.nota}
      </Nota>
    </>
  )
}

function Estructura({ e }: { e: EstructuraTemporal }) {
  if (!e.disponible) return <NoDisponible nota={e.nota} />
  const ivs = e.puntos.map((p) => p.iv)
  const min = Math.min(...ivs)
  const max = Math.max(...ivs)
  const span = max - min || 1
  return (
    <>
      <div className="flex items-baseline gap-2">
        <span
          className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
            e.forma === 'backwardation'
              ? 'bg-amber-100 text-amber-800'
              : 'bg-slate-100 text-slate-700'
          }`}
        >
          {e.forma?.toUpperCase()}
        </span>
      </div>
      <ul className="mt-3 space-y-1.5">
        {e.puntos.map((p) => (
          <li key={p.vencimiento} className="flex items-center gap-2">
            <span className="w-16 shrink-0 text-right text-xs tabular-nums text-slate-500">
              {p.dias} d
            </span>
            <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-slate-100">
              <div
                className="h-full rounded-full bg-slate-400"
                style={{ width: `${30 + ((p.iv - min) / span) * 70}%` }}
              />
            </div>
            <span className="w-14 shrink-0 text-right text-xs tabular-nums text-slate-700">
              {pct(p.iv)}
            </span>
          </li>
        ))}
      </ul>
      <Nota>{e.nota}</Nota>
    </>
  )
}

function Movimiento({ m }: { m: MovimientoEsperado }) {
  const { implicito: imp, historico: hist, comparacion: cmp } = m
  if (!imp.disponible && !hist.disponible) {
    return <NoDisponible nota={imp.nota ?? hist.nota} />
  }
  return (
    <>
      <div className="flex flex-wrap items-baseline gap-x-8 gap-y-3">
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            Implícito (straddle)
          </div>
          <div className="text-2xl font-semibold tabular-nums text-slate-800">
            {imp.disponible ? `±${fmtPct(imp.movimiento_pct, 1, { enPuntos: true })}` : '—'}
          </div>
          {imp.vencimiento && (
            <div className="text-[10px] text-slate-400">
              vence {fmtFecha(imp.vencimiento)} · resultados {fmtFecha(imp.resultados)}
            </div>
          )}
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            Mediana real de la empresa
          </div>
          <div className="text-2xl font-semibold tabular-nums text-slate-500">
            {hist.disponible ? fmtPct(hist.mediana_abs_pct, 1, { enPuntos: true }) : '—'}
          </div>
          {hist.disponible && (
            <div className="text-[10px] text-slate-400">
              {hist.n} resultados · mayor {fmtPct(hist.maximo_abs_pct, 1, { enPuntos: true })}
            </div>
          )}
        </div>
        {cmp.disponible && (
          <div>
            <div className="text-[10px] uppercase tracking-wide text-slate-400">Razón</div>
            <div className="text-2xl font-semibold tabular-nums text-slate-800">
              {fmtNum(cmp.razon, 2)}×
            </div>
          </div>
        )}
      </div>

      {hist.disponible && hist.movimientos.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {hist.movimientos.map((mv) => (
            <span
              key={mv.fecha}
              title={fmtFecha(mv.fecha)}
              className={`rounded px-1.5 py-0.5 text-[11px] tabular-nums ${
                Math.abs(mv.movimiento_pct) > (imp.movimiento_pct ?? Infinity)
                  ? 'bg-amber-100 text-amber-800'
                  : 'bg-slate-100 text-slate-600'
              }`}
            >
              {fmtPct(mv.movimiento_pct, 1, { enPuntos: true, signo: true })}
            </span>
          ))}
        </div>
      )}

      <Nota>{cmp.disponible ? cmp.nota : (imp.nota ?? hist.nota)}</Nota>
      {imp.disponible && <Nota>{imp.nota}</Nota>}
    </>
  )
}

function Actividad({ a }: { a: ActividadOpciones }) {
  return (
    <>
      <div className="flex flex-wrap items-baseline gap-x-8 gap-y-3">
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            Volumen calls / puts
          </div>
          <div className="text-xl font-semibold tabular-nums text-slate-800">
            {fmtNum(a.volumen_calls, 0)} / {fmtNum(a.volumen_puts, 0)}
          </div>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            Put/Call (volumen)
          </div>
          <div className="text-xl font-semibold tabular-nums text-slate-800">
            {fmtNum(a.put_call_volumen, 2)}
          </div>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">
            Volumen / OI
          </div>
          <div className="text-xl font-semibold tabular-nums text-slate-800">
            {fmtNum(a.volumen_sobre_oi, 2)}
          </div>
        </div>
        {/* Volumen y open interest se juzgan por separado a propósito: pueden
            decir cosas opuestas, y mucho volumen con el OI plano es trasiego
            intradía, no posicionamiento. */}
        {a.volumen?.detalle?.z !== null && a.volumen?.detalle && (
          <div>
            <div className="text-[10px] uppercase tracking-wide text-slate-400">
              Volumen vs. su media
            </div>
            <div
              className={`text-xl font-semibold tabular-nums ${
                Math.abs(a.volumen.detalle.z as number) >= 2
                  ? 'text-amber-800'
                  : 'text-slate-800'
              }`}
            >
              {(a.volumen.detalle.z as number) > 0 ? '+' : ''}
              {fmtNum(a.volumen.detalle.z, 1)} σ
            </div>
          </div>
        )}
        {a.open_interest?.detalle?.z !== null && a.open_interest?.detalle && (
          <div>
            <div className="text-[10px] uppercase tracking-wide text-slate-400">
              OI vs. su media
            </div>
            <div
              className={`text-xl font-semibold tabular-nums ${
                Math.abs(a.open_interest.detalle.z as number) >= 2
                  ? 'text-amber-800'
                  : 'text-slate-800'
              }`}
            >
              {(a.open_interest.detalle.z as number) > 0 ? '+' : ''}
              {fmtNum(a.open_interest.detalle.z, 1)} σ
            </div>
          </div>
        )}
        {a.variacion_oi?.disponible && (
          <div>
            <div className="text-[10px] uppercase tracking-wide text-slate-400">
              {/* La lectura anterior puede ser de hace semanas: «desde ayer» lo suponía. */}
              OI desde {a.variacion_oi.desde ? `el ${fmtFecha(a.variacion_oi.desde)}` : 'la lectura anterior'}
            </div>
            <div
              className={`text-xl font-semibold tabular-nums ${
                a.variacion_oi.cambio_pct != null && Math.abs(a.variacion_oi.cambio_pct) >= 5
                  ? 'text-amber-800'
                  : 'text-slate-800'
              }`}
            >
              {fmtPct(a.variacion_oi.cambio_pct, 1, { enPuntos: true, signo: true })}
            </div>
          </div>
        )}
      </div>

      {a.posiciones_nuevas.length > 0 && (
        <table className="mt-3 w-full text-xs">
          <thead>
            <tr className="text-left text-[10px] uppercase tracking-wide text-slate-400">
              <th className="pb-1 font-medium">Contrato</th>
              <th className="pb-1 text-right font-medium">Volumen</th>
              <th className="pb-1 text-right font-medium">Abierto</th>
              <th className="pb-1 text-right font-medium">×</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {a.posiciones_nuevas.map((p) => (
              <tr key={`${p.tipo}-${p.strike}-${p.vencimiento}`}>
                <td className="py-1 text-slate-700">
                  {p.tipo === 'call' ? 'Call' : 'Put'} {fmtNum(p.strike, 2, { ceros: false })} ·{' '}
                  {fmtFecha(p.vencimiento)}
                </td>
                <td className="py-1 text-right tabular-nums text-slate-700">
                  {fmtNum(p.volumen, 0)}
                </td>
                <td className="py-1 text-right tabular-nums text-slate-500">
                  {fmtNum(p.oi, 0)}
                </td>
                <td className="py-1 text-right font-medium tabular-nums text-amber-800">
                  {fmtNum(p.ratio, 1)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <Nota>{a.nota_posiciones}</Nota>
      <Nota>{a.volumen?.nota}</Nota>
      <Nota>{a.open_interest?.nota}</Nota>
      <Nota>{a.variacion_oi?.nota}</Nota>
    </>
  )
}

export function OptionsSection({ symbol }: { symbol: string }) {
  // Cargando y fallo con las mismas palabras y el mismo «Reintentar» que el
  // resto de la app (ítem 2.1); antes el fallo era un mensaje suelto. Un 404
  // («no cotiza opciones») no es un fallo: el motivo del backend ya es la frase
  // entera (revisión del 2.1).
  const carga = useDato(() => ausenteSi404(api.opciones(symbol)), symbol)
  return (
    <BloqueDatos carga={carga} que="la cadena de opciones" ausente={(m) => m}>
      {(datos) => <Opciones datos={datos} />}
    </BloqueDatos>
  )
}

function Opciones({ datos }: { datos: SeñalesDeOpciones }) {
  const fallidos = datos.vencimientos_fallidos?.length ?? 0
  const copia = datos.aviso_copia ? (
    <p className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
      {datos.aviso_copia}
    </p>
  ) : null
  if (!datos.disponible) {
    return (
      <div className="space-y-3">
        {copia}
        <p className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">
          {datos.nota}
        </p>
        {datos.calidad && <Nota>{datos.calidad.nota}</Nota>}
      </div>
    )
  }

  return (
    <div className="space-y-4">
      {copia}

      {/* La regla de la casa, arriba del todo y no en letra pequeña: esto va al
          lado del fundamental, no dentro de él. */}
      <p className="rounded-xl border border-sky-200 bg-sky-50 p-3 text-xs leading-relaxed text-sky-900">
        {datos.aviso}
      </p>

      {datos.sin_precios && datos.nota_precios && (
        <p className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
          {datos.nota_precios}
        </p>
      )}

      {datos.prima_de_riesgo && (
        <Bloque
          titulo="Prima de riesgo"
          pregunta="¿Se está pagando más por cubrirse de lo que la acción se mueve de verdad?"
        >
          <Prima p={datos.prima_de_riesgo} notaIv={datos.iv_30d?.nota} />
        </Bloque>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        {datos.skew && (
          <Bloque titulo="Skew 25Δ" pregunta="¿A qué lado le tiene miedo el mercado?">
            <Skew s={datos.skew} />
          </Bloque>
        )}
        {datos.estructura_temporal && (
          <Bloque titulo="Estructura temporal" pregunta="¿El susto es ahora o más adelante?">
            <Estructura e={datos.estructura_temporal} />
          </Bloque>
        )}
      </div>

      {datos.movimiento_esperado && (
        <Bloque
          titulo="Movimiento esperado en resultados"
          pregunta="¿Lo que se paga se parece a lo que esta empresa hace de verdad?"
        >
          <Movimiento m={datos.movimiento_esperado} />
        </Bloque>
      )}

      {datos.actividad && (
        <Bloque
          titulo="Volumen y posiciones abiertas"
          pregunta="¿Se está montando algo hoy que no estaba ayer?"
        >
          <Actividad a={datos.actividad} />
        </Bloque>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-3">
        <Nota>{datos.base_historica?.nota}</Nota>
        {datos.calidad && <Nota>{datos.calidad.nota}</Nota>}
        <Nota>
          {datos.vencimientos_leidos?.length} de {datos.vencimientos_totales} vencimientos
          leídos{fallidos > 0 ? ` (${fallidos} ${fallidos === 1 ? 'falló' : 'fallaron'})` : ''}
          {datos.fuente ? ` · fuente: ${etiqueta(datos.fuente)}` : ''}
          {/* La copia de caché dice de cuándo es (`as_of` es la hora de la descarga):
              «(de caché)» a secas hacía pasar por fresca una cadena de hace una hora. */}
          {datos.cacheado ? ` (de caché, ${fmtAntiguedad(datos.as_of)})` : ''}
        </Nota>
        {datos.fallo_calendario && (
          <Nota>Calendario de resultados no disponible: {datos.fallo_calendario}</Nota>
        )}
      </div>
    </div>
  )
}
