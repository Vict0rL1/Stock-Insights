import { useEffect, useRef, useState } from 'react'
import { api } from '../../api/client'
import type { CalibracionExpectativas, CapturaExpectativas, LecturaEvento, RegistroResultados } from '../../api/types'
import { etiqueta } from '../../lib/etiquetas'
import { fmtFecha, fmtFrente, fmtNum, fmtPct, plural } from '../../lib/formato'
import { fmtMetrica } from '../../lib/metricas'
import { mensajeDeError, useDato } from '../../lib/useDato'
import { BloqueDatos } from '../EstadoDato'
import { TABLA_COMPACTA } from '../../lib/tablas'
import { MarcoTabla } from '../MarcoTabla'

// De dónde sale cada fuente. El nombre es su etiqueta (uno solo en toda la app);
// esto solo añade la procedencia, que en la guidance es además la marca de IA.
const PROCEDENCIA: Record<string, string> = {
  consenso: 'Finnhub',
  guidance: 'extraído por IA, cita verificada',
  modelo_interno: 'de la app',
}
const fuente = (f: string) => `${etiqueta(f, { mayuscula: true })}${PROCEDENCIA[f] ? ` (${PROCEDENCIA[f]})` : ''}`

const LECTURA: Record<string, string> = {
  supera: 'text-emerald-700',
  en_linea: 'text-slate-700',
  por_debajo: 'text-red-700',
  desconocido: 'text-amber-800',
}

const CLASIFICACION: Record<string, string> = {
  mejora_fundamental: 'bg-emerald-100 text-emerald-800',
  deterioro: 'bg-red-100 text-red-800',
  mixto: 'bg-amber-100 text-amber-800',
  neutral: 'bg-slate-100 text-slate-800',
  desconocido: 'bg-amber-100 text-amber-800',
}

// La misma forma que «Qué cambió» y el replay (`fmtMetrica`): con su copia
// propia, el BPA esperado de 0,0042 y el real de 0,0038 salían «0,00 0,00» con
// una sorpresa del −10 % entre ellos (revisión 5).
function cifra(v: number | null | undefined, unidad: string | null): string {
  return fmtMetrica(v, unidad, { ausente: '—' })
}

/** Qué dejó una captura. La respuesta del botón se tiraba: con el calendario caído o
 *  la empresa fuera de él parecía que no había hecho nada. */
function textoDeCaptura(c: CapturaExpectativas): string {
  const n = c.registradas.length
  return [
    c.fecha_anterior && c.fecha_prevista
      ? `La fecha prevista pasa del ${fmtFecha(c.fecha_anterior)} al ${fmtFecha(c.fecha_prevista)}.`
      : null,
    c.aviso_fecha,
    `${n} ${plural(n, 'expectativa capturada', 'expectativas capturadas')}${c.ya_existian > 0 ? ` (${c.ya_existian} ya ${plural(c.ya_existian, 'estaba', 'estaban')})` : ''}.`,
    c.sin_fuente.length > 0 ? `Sin fuente: ${c.sin_fuente.join(' · ')}` : null,
  ].filter(Boolean).join(' ')
}

function textoDeRegistro(r: RegistroResultados): string {
  if (r.motivo) return r.motivo
  const hecho =
    r.registrados.length > 0
      ? `Registrado${r.trimestre ? ` de ${r.trimestre}` : ''}: ${r.registrados.map((m) => etiqueta(m)).join(', ')}.`
      : r.pendiente
        ? null
        : 'Nada nuevo que registrar: estos resultados ya estaban guardados.'
  return [hecho, r.pendiente].filter(Boolean).join(' ')
}

/** `vuelta`: sube cuando algo de fuera (el botón «Preparar») ha podido cambiar el evento. */
function Evento({ id, vuelta, alCambiar }: { id: number; vuelta: number; alCambiar: () => void }) {
  // Si la lectura no llegaba, el fallo se guardaba en un mensaje que solo se
  // pintaba con la lectura cargada: «Cargando evento…» para siempre (ítem 2.1).
  const carga = useDato(() => api.evento(id), id)
  const [msg, setMsg] = useState<string | null>(null)
  const { refrescar } = carga
  // Solo si sube estando ya abierto: al abrirse, la primera carga ya trae lo de ahora.
  const vista = useRef(vuelta)
  useEffect(() => {
    if (vista.current === vuelta) return
    vista.current = vuelta
    refrescar()
  }, [vuelta, refrescar])

  // Capturar y registrar son acciones del usuario: su fallo va en `msg`, junto
  // a los botones, y no tapa la lectura.
  // Lo que devuelven también se dice: «el 10-Q aún no está en EDGAR» se tiraba y
  // «Registrar resultados» parecía no hacer nada.
  // Se recarga también si falla: un 409 puede haber movido antes la fecha del evento
  // (la da el calendario), y el botón seguía enseñando la vieja (24 dic).
  const accion = (p: Promise<string>) =>
    p.catch(mensajeDeError).then((texto) => {
      setMsg(texto)
      // `refrescar`, no `reintentar`: la lectura sigue a la vista hasta que
      // llega la nueva (antes desaparecía y la página saltaba).
      refrescar()
      alCambiar()
    })

  return (
    <BloqueDatos carga={carga} que="el evento">
      {(l) => <LecturaDeEvento l={l} msg={msg} accion={accion} id={id} />}
    </BloqueDatos>
  )
}

/** Las filas de una fuente que estimaron otro trimestre que el del real. El
 *  modelo interno estimó el Q1 y la pantalla lo comparaba con el real del Q2 sin
 *  decirlo (revisión 12, visual). Las filas viejas son inmutables: se enseñan,
 *  pero se dice que no miden lo mismo. */
function OtroTrimestre({ nombre, filas }: { nombre: string; filas: LecturaEvento['por_fuente'][string] }) {
  const motivos = [...new Set(filas.flatMap((c) => (c.periodo_distinto ? [c.periodo_distinto.motivo] : [])))]
  if (motivos.length === 0) return null
  return (
    <p className="mt-1 rounded bg-amber-50 p-2 text-[11px] text-amber-900">
      {fuente(nombre)}: {motivos.join('; ')}. Esas filas no comparan el mismo trimestre: no cuentan en la lectura
      ni en la calibración.
    </p>
  )
}

/** Resultados que se guardaron de otro trimestre: se pulsó «Registrar» antes de que
 *  el 10-Q estuviera en EDGAR y se cogió el anterior. Las filas no se borran; no cuentan. */
function OtrosReales({ filas }: { filas: NonNullable<LecturaEvento['reales_de_otro_trimestre']> }) {
  if (filas.length === 0) return null
  const de = [...new Set(filas.map((r) => `${r.periodo ?? 'otro trimestre'}${r.publicado ? `, publicado el ${fmtFecha(r.publicado)}` : ''}`))]
  return (
    <p className="rounded bg-amber-50 p-2 text-[11px] text-amber-900">
      {filas.length} {plural(filas.length, 'resultado guardado es', 'resultados guardados son')} de otro trimestre
      ({de.join('; ')}): no {plural(filas.length, 'cuenta', 'cuentan')} en la lectura ni en la calibración.
    </p>
  )
}

function LecturaDeEvento({
  l,
  msg,
  accion,
  id,
}: {
  l: LecturaEvento
  msg: string | null
  accion: (p: Promise<string>) => void
  id: number
}) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`rounded px-2 py-0.5 text-xs font-medium ${CLASIFICACION[l.clasificacion]}`}>
          {etiqueta(l.clasificacion).toUpperCase()}
        </span>
        {/* Con etiquetas: «eps_diluted, revenue» salía en crudo (revisión 6). Una
            métrica con real pero sin expectativa del mismo trimestre no es «sin
            resultado» (revisión 12, visual). */}
        {l.parcial && (
          <span className="text-xs text-amber-800">
            parcial:{' '}
            {[
              l.sin_resultado.length > 0 ? `sin resultado para ${l.sin_resultado.map((m) => etiqueta(m)).join(', ')}` : null,
              l.no_comparables?.length ? `sin expectativa del mismo trimestre para ${l.no_comparables.map((m) => etiqueta(m)).join(', ')}` : null,
            ]
              .filter((t) => t !== null)
              .join('; ')}
          </span>
        )}
        {l.guidance && <span className="text-xs text-slate-600">guidance: {l.guidance}</span>}
        <button type="button" className="ml-auto rounded-md border border-slate-300 px-2 py-1 text-xs"
          onClick={() => accion(api.capturarExpectativas(id).then(textoDeCaptura))}>Capturar expectativas</button>
        <button type="button" className="rounded-md border border-slate-300 px-2 py-1 text-xs"
          onClick={() => accion(api.registrarResultados(id).then(textoDeRegistro))}>Registrar resultados (EDGAR)</button>
      </div>
      {msg && <p className="rounded bg-amber-50 p-2 text-xs text-amber-900">{msg}</p>}
      {(l.a_favor.length > 0 || l.en_contra.length > 0) && (
        <p className="text-xs text-slate-600">
          A favor: {l.a_favor.join('; ') || '—'} · En contra: {l.en_contra.join('; ') || '—'}
        </p>
      )}
      <p className="text-[10px] text-slate-400">{l.regla_clasificacion}</p>
      <OtrosReales filas={l.reales_de_otro_trimestre ?? []} />

      {Object.keys(l.por_fuente).length === 0 && (
        <p className="text-xs text-slate-500">Sin expectativas válidas registradas para este evento todavía.</p>
      )}
      {Object.entries(l.por_fuente).map(([nombre, filas]) => (
        <div key={nombre}>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">{fuente(nombre)}</div>
          <table className="w-full text-xs tabular-nums">
            <thead className="text-[10px] text-slate-400">
              <tr><th className="text-left">Métrica</th><th className="text-right">Esperado</th><th className="text-right">Real</th><th className="text-right">Sorpresa</th><th className="text-right">Lectura</th></tr>
            </thead>
            <tbody>
              {filas.map((c) => (
                <tr key={c.metrica + c.fuente} className="border-t border-slate-100">
                  <td className="text-left text-slate-700">{c.etiqueta}</td>
                  <td className="text-right text-slate-600">
                    {c.esperado.valor != null ? cifra(c.esperado.valor, c.unidad) : `${cifra(c.esperado.bajo, c.unidad)}–${cifra(c.esperado.alto, c.unidad)}`}
                  </td>
                  <td className="text-right text-slate-800">{cifra(c.real, c.unidad)}</td>
                  <td className="text-right text-slate-600">
                    {/* La sorpresa absoluta (referencia no positiva), en la unidad de la fila: con
                        dos decimales, un BPA de céntimos con pérdidas salía «0,00» junto a
                        «supera», y un beneficio negativo «2.000.000,00» junto a «M» (revisión 6). */}
                    {c.sorpresa == null ? '—' : c.tipo_sorpresa === 'relativa' ? fmtPct(c.sorpresa, 1) : c.unidad === 'fracción' ? `${fmtNum(c.sorpresa * 100, 1)} pp` : fmtMetrica(c.sorpresa, c.unidad, { ausente: '—', signo: true })}
                  </td>
                  <td className={`text-right font-medium ${LECTURA[c.lectura]}`}>
                    {c.periodo_distinto ? 'otro trimestre' : etiqueta(c.lectura)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <OtroTrimestre nombre={nombre} filas={filas} />
          {filas.some((c) => c.desdoblamiento) && (
            <p className="mt-1 text-[11px] text-slate-500">
              BPA esperado en la escala del publicado: la acción {filas.find((c) => c.desdoblamiento)?.desdoblamiento}.
            </p>
          )}
        </div>
      ))}

      {l.impacto_en_tesis.length > 0 && (
        <div className="text-xs">
          <div className="text-[10px] uppercase tracking-wide text-slate-400">Impacto en la tesis</div>
          <ul>
            {l.impacto_en_tesis.map((i, k) => (
              <li key={k} className={i.estado === 'invalidado' ? 'text-red-700' : i.estado === 'debilitado' ? 'text-amber-800' : i.estado === 'confirmado' ? 'text-emerald-700' : 'text-slate-500'}>
                {etiqueta(i.estado, { mayuscula: true })}: {i.punto}{/* De su lado del umbral: con un decimal fijo, un invalidado salía «real
                    18,0 %, umbral 18,0 %» con el margen en 17,96 % (revisión 6). */}
                {i.real != null ? ` (real ${fmtFrente(i.real, i.umbral ?? null, { pct: true })}, umbral ${fmtFrente(i.umbral ?? null, i.umbral ?? null, { pct: true })})` : ''}{i.motivo ? ` — ${i.motivo}` : ''}
              </li>
            ))}
          </ul>
        </div>
      )}
      {l.excluidas_por_fecha.length > 0 && (
        <p className="rounded bg-amber-50 p-2 text-[11px] text-amber-900">
          {l.excluidas_por_fecha.length}{' '}
          {plural(l.excluidas_por_fecha.length, 'expectativa excluida', 'expectativas excluidas')} por fecha (registradas cuando el resultado ya se conocía o el
          mismo día): {l.excluidas_por_fecha.map((x) => `${etiqueta(x.metrica)} (${etiqueta(x.fuente_tipo)})`).join(', ')}.
        </p>
      )}
    </div>
  )
}

export function ExpectativasSection({ symbol }: { symbol: string }) {
  // Montado por símbolo: el evento abierto y el mensaje de otra empresa no se
  // arrastran a esta (antes se reseteaban a mano en el efecto de carga).
  return <Expectativas key={symbol} symbol={symbol} />
}

function Expectativas({ symbol }: { symbol: string }) {
  const eventos = useDato(() => api.eventos(symbol).then((r) => r.eventos), symbol)
  // La calibración hacía `() => setCal(null)`: un fallo y «aún no hay pares»
  // se pintaban igual, con la sección desaparecida (ítem 2.1).
  const cal = useDato(() => api.calibracion(symbol), symbol)
  const [abierto, setAbierto] = useState<number | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  // Sin elección del usuario se abre el primer evento, como antes; una recarga
  // de la lista (tras capturar o registrar) no cierra el que está abierto.
  const primero = eventos.estado === 'listo' ? (eventos.datos[0]?.id ?? null) : null
  useEffect(() => {
    if (primero !== null) setAbierto((a) => a ?? primero)
  }, [primero])

  const recargar = () => {
    eventos.refrescar()
    cal.refrescar()
  }

  // Cuántas veces se ha pulsado «Preparar»: el evento abierto se vuelve a leer, también
  // si ha fallado (el 409 llega después de mover la fecha).
  const [vuelta, setVuelta] = useState(0)
  const preparar = () =>
    api
      .prepararResultados(symbol)
      .then((r) => {
        setAbierto(r.evento.id)
        // Decía «creado» también cuando el evento ya existía.
        return `Evento ${r.evento.periodo ?? ''} ${r.creado ? 'creado' : 'ya existente'}. ${textoDeCaptura(r.captura)}`
      })
      .catch(mensajeDeError)
      .then((texto) => {
        setMsg(texto)
        setVuelta((n) => n + 1)
        recargar()
      })

  return (
    <div className="space-y-4">
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-800">Resultados frente a expectativas</h2>
          <button type="button" onClick={preparar} className="rounded-md bg-slate-800 px-3 py-1 text-xs font-medium text-white">
            Preparar próximos resultados
          </button>
        </div>
        <p className="mt-1 text-[11px] text-slate-500">
          Las expectativas se registran ANTES del evento y no se pueden editar. Cada fuente va por separado: el consenso no se
          mezcla nunca con el modelo interno.
        </p>
        {msg && <p className="mt-2 rounded bg-slate-50 p-2 text-xs text-slate-700">{msg}</p>}
        <div className="mt-3">
          <BloqueDatos
            carga={eventos}
            que="los eventos"
            vacio={(d) => d.length === 0}
            mensajeVacio={`Todavía no hay eventos registrados para ${symbol}.`}
          >
            {(lista) => (
              <div className="flex flex-wrap gap-2">
                {lista.map((e) => (
                  <button key={e.id} type="button" onClick={() => setAbierto(e.id)}
                    className={`rounded-md border px-2 py-1 text-xs ${abierto === e.id ? 'border-slate-900 bg-slate-900 text-white' : 'border-slate-300 text-slate-700'}`}>
                    {etiqueta(e.tipo, { mayuscula: true })} {e.periodo ?? ''} · {e.fecha_prevista ? fmtFecha(e.fecha_prevista) : 'sin fecha'} · {e.expectativas} exp / {e.reales} reales
                  </button>
                ))}
              </div>
            )}
          </BloqueDatos>
        </div>
        {/* Fuera del bloque de la lista: recargarla no desmonta el evento abierto. */}
        {abierto != null && <div className="mt-4"><Evento key={abierto} id={abierto} vuelta={vuelta} alCambiar={recargar} /></div>}
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <h2 className="mb-2 text-sm font-semibold text-slate-800">
          Calibración histórica
          {cal.estado === 'listo' && cal.datos.pares > 0 && ` (${cal.datos.pares} ${plural(cal.datos.pares, 'par', 'pares')})`}
        </h2>
        <BloqueDatos
          carga={cal}
          que="la calibración histórica"
          vacio={(c) => c.pares === 0}
          mensajeVacio="Todavía no hay pares de expectativa y resultado con los que medir lo bien que prevé cada fuente."
        >
          {(c) => <Calibracion cal={c} />}
        </BloqueDatos>
      </section>
    </div>
  )
}

function Calibracion({ cal }: { cal: CalibracionExpectativas }) {
  return (
    <>
      <MarcoTabla etiqueta="Calibración de las expectativas">
        <table className={`${TABLA_COMPACTA} text-xs tabular-nums`}>
          <thead className="text-[10px] text-slate-400"><tr><th className="text-left">Fuente</th><th className="text-right">n</th><th className="text-right">Error medio</th><th className="text-right">Sesgo</th><th className="text-right">Cerca</th><th className="text-right">Mejor prevista</th></tr></thead>
          <tbody>
            {Object.entries(cal.por_fuente).map(([f, c]) => (
              <tr key={f} className="border-t border-slate-100">
                <td className="text-left text-slate-700">{fuente(f)}{!c.total.suficiente && <span className="ml-1 text-amber-800">(muestra insuficiente)</span>}</td>
                <td className="text-right">{c.total.n}</td>
                <td className="text-right">{fmtPct(c.total.error_medio_abs ?? null, 1)}</td>
                <td className="text-right">{fmtPct(c.total.sesgo ?? null, 1)}</td>
                <td className="text-right">{fmtPct(c.total.cerca_pct ?? null, 0)}</td>
                <td className="text-right">{etiqueta(c.mejor_prevista)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </MarcoTabla>
      {/* Qué miden «Error medio» y «Cerca»: la nota solo explicaba el sesgo
          (revisión 12, visual). Las definiciones, con las tolerancias, vienen del
          backend, que es quien decide «en línea». */}
      <p className="mt-1 text-[10px] text-slate-400">
        {cal.nota} {cal.definiciones ? `${cal.definiciones} ` : ''}Sesgo positivo = lo real salió por encima de lo esperado.
        {cal.excluidos_otro_trimestre
          ? ` ${cal.excluidos_otro_trimestre} ${plural(cal.excluidos_otro_trimestre, 'par queda fuera', 'pares quedan fuera')}: la expectativa estimó otro trimestre que el del resultado.`
          : ''}
      </p>
    </>
  )
}
