import { useEffect, useState } from 'react'
import { api } from '../../api/client'
import type { Decision, ReplayDecision } from '../../api/types'
import { etiqueta, etiquetaOrigen } from '../../lib/etiquetas'
import { fmtFecha, fmtFrente, fmtNum, fmtPct, fmtPrecio, plural, ZONA_MERCADO } from '../../lib/formato'
import { fmtMetrica } from '../../lib/metricas'
import { mensajeDeError, useDato } from '../../lib/useDato'
import { DecisionExplicada } from '../DecisionExplicada'
import { BloqueDatos, ErrorDeCarga } from '../EstadoDato'
import { CosteOportunidadResumen, RiesgoResumen } from './QueCambioSection'
import { COLUMNA_FIJA_DERECHA, TABLA_COMPACTA } from '../../lib/tablas'
import { MarcoTabla } from '../MarcoTabla'

function Bloque({ titulo, children }: { titulo: string; children: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-3">
      <div className="mb-1 text-[10px] uppercase tracking-wide text-slate-400">{titulo}</div>
      {children}
    </div>
  )
}

/**
 * Qué se comprobó contra «nada posterior a la decisión». Con 0 marcas se leía
 * «Sin información posterior: 0 marcas de tiempo comprobadas», que suena a
 * garantía y es lo contrario: no se comprobó nada (la coherencia ya lo trata
 * como UNKNOWN). Lo que no tiene fecha verificable tampoco se comprobó, y no
 * salía en pantalla (revisión de la Fase 1).
 */
export function Anticipacion({ p }: { p: NonNullable<ReplayDecision['proteccion_anticipacion']> }) {
  const n = p.marcas_comprobadas
  const sinFecha = p.sin_fecha_verificable ?? []
  return (
    <p className="text-[11px] text-slate-500">
      {n === 0 ? (
        <span className="text-amber-800">
          No se pudo comprobar que no hubiera información posterior: la instantánea no guardó ninguna marca de tiempo.
        </span>
      ) : (
        <>
          {sinFecha.length === 0 ? 'Sin información posterior: ' : ''}
          {n} {plural(n, 'marca de tiempo comprobada', 'marcas de tiempo comprobadas')} contra «{p.regla}».
        </>
      )}
      {sinFecha.length > 0 && (
        <span className="text-amber-800"> Sin fecha verificable, no se pudo comprobar: {sinFecha.map((c) => etiqueta(c)).join(', ')}.</span>
      )}
      {p.retiradas_por_fecha_futura.length > 0 && (
        <span className="text-red-700"> Retirado por fecha futura: {p.retiradas_por_fecha_futura.map((c) => etiqueta(c)).join(', ')}.</span>
      )}
    </p>
  )
}

function Replay({ r }: { r: ReplayDecision }) {
  const s = r.secciones
  // La puntuación, frente a los umbrales de las reglas de esa decisión: con dos
  // decimales, «Puntuación 0,35» junto a una traza que ya dice 0,3496 (revisión 8).
  const umbrales = ((s.decision as Decision | undefined)?.reglas ?? [])
    .filter((x) => x.id.startsWith('puntuacion'))
    .map((x) => x.datos?.umbral)
    .filter((u): u is number => typeof u === 'number')
  const precio = (s.mercado as ReplayDecision['secciones']['mercado'])?.precio
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-semibold text-slate-800">
          {r.symbol} — {fmtFecha(r.fecha)} — {etiqueta(r.accion).toUpperCase()}
        </span>
        <span className="text-slate-400">{r.momento ? fmtFecha(r.momento, { hora: true, zona: 'UTC' }) : ''} · {etiquetaOrigen(r.origen)} · reglas v{r.reglas_version}</span>
        <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${r.completo ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}`}>
          {r.completo ? 'completo' : 'INCOMPLETO'}
        </span>
        <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${r.integridad.huella_coincide ? 'bg-emerald-100 text-emerald-800' : 'bg-red-100 text-red-800'}`}>
          {r.integridad.huella_coincide ? 'huella íntegra' : 'MODIFICADA'}
        </span>
      </div>
      {r.nota && <p className="rounded bg-amber-50 p-2 text-xs text-amber-900">{r.nota}</p>}
      {r.proteccion_anticipacion && <Anticipacion p={r.proteccion_anticipacion} />}
      {(r.no_congelado.length > 0 || (r.incompletas ?? []).length > 0) && (
        <p className="text-[11px] text-amber-800">
          {r.no_congelado.length > 0 && <>No se congeló (y no se rellena con lo de hoy): {r.no_congelado.map((c) => etiqueta(c)).join(', ')}. </>}
          {(r.incompletas ?? []).length > 0 && <>Desconocido entonces: {(r.incompletas ?? []).map((c) => etiqueta(c)).join(', ')}.</>}
        </p>
      )}

      <div className="grid gap-3 md:grid-cols-2">
        {precio && (
          <Bloque titulo="Precio utilizado">
            <p className="text-xs text-slate-700">
              {fmtPrecio(precio.valor)} {precio.moneda ?? ''} · {precio.fuente ? etiqueta(precio.fuente) : 'fuente desconocida'} · {precio.publicado ? fmtFecha(precio.publicado, { hora: true, zona: 'UTC' }) : 'sin fecha'} · {etiqueta(precio.estado)}
            </p>
          </Bloque>
        )}
        {s.senal && (
          <Bloque titulo="Señal">
            <p className="text-xs text-slate-700">
              Puntuación {fmtFrente((s.senal as { score: number | null }).score, umbrales, { signo: true })} · {(s.senal as { origen?: string }).origen ?? ''}
            </p>
          </Bloque>
        )}
        {s.fundamentales && (s.fundamentales as { metricas?: Record<string, { valor: number | null; unidad?: string }> }).metricas && (
          <Bloque titulo={`Fundamentales conocidos entonces (ejercicio ${(s.fundamentales as { ejercicio?: string }).ejercicio ?? '—'})`}>
            <ul className="text-xs text-slate-700">
              {Object.entries((s.fundamentales as { metricas: Record<string, { valor: number | null; unidad?: string }> }).metricas).map(([k, m]) => (
                <li key={k} className="flex justify-between">
                  <span>{etiqueta(k, { mayuscula: true })}</span>
                  <span className="tabular-nums">{fmtMetrica(m.valor, m.unidad)}</span>
                </li>
              ))}
            </ul>
          </Bloque>
        )}
        {s.valoracion && (
          <Bloque titulo="Valoración">
            <p className="text-xs text-slate-700">
              P/E {fmtNum((s.valoracion as { pe?: { valor: number | null } }).pe?.valor ?? null, 1)} · crecimiento implícito (DCF inverso al 9&nbsp;%){' '}
              {fmtPct((s.valoracion as { dcf_inverso?: { crecimiento_implicito?: number | null } }).dcf_inverso?.crecimiento_implicito ?? null, 1)}
            </p>
          </Bloque>
        )}
        {s.tesis && (
          <Bloque titulo="Tesis vigente entonces">
            <p className="text-xs text-slate-700">
              {(s.tesis as { titulo?: string }).titulo ?? 'sin tesis'} · estado {etiqueta((s.tesis as { estado: string }).estado)}
            </p>
            <ul className="mt-1 text-[11px] text-slate-500">
              {((s.tesis as { disparadores?: { id: number; descripcion: string; salta: boolean; medible: boolean; aviso?: string }[] }).disparadores ?? []).map((t) => (
                <li key={t.id}>
                  {t.salta ? '✗ cruzado' : t.medible ? '✓' : '?'} {t.descripcion}
                  {/* La duda de un punto sin unidad guardada viajaba congelada y
                      no la pintaba nadie (revisión 6). */}
                  {t.aviso && <span className="block text-amber-800">{t.aviso}</span>}
                </li>
              ))}
            </ul>
          </Bloque>
        )}
        {s.riesgo && (
          <Bloque titulo="Riesgo en cartera entonces"><RiesgoResumen r={s.riesgo as never} /></Bloque>
        )}
        {s.coste_oportunidad && (
          <Bloque titulo="Coste de oportunidad entonces"><CosteOportunidadResumen oc={s.coste_oportunidad as never} /></Bloque>
        )}
        {s.noticias && (
          <Bloque titulo="Noticias disponibles hasta ese momento">
            <ul className="text-[11px] text-slate-600">
              {((s.noticias as { items: { headline: string; published_at: string; source: string }[] }).items ?? []).map((n, i) => (
                <li key={i}>{fmtFecha(n.published_at, { hora: true, zona: ZONA_MERCADO })} · {n.source} · {n.headline}</li>
              ))}
            </ul>
          </Bloque>
        )}
      </div>
      {s.decision && (
        <Bloque titulo="Decisión final y sus reglas">
          <ul className="mb-2 text-xs text-slate-600">
            {((s.decision as { reasons?: string[] }).reasons ?? []).map((x, i) => (
              <li key={i}>· {x}</li>
            ))}
          </ul>
          <DecisionExplicada decision={s.decision as never} abierta />
        </Bloque>
      )}
      {r.faltaban && r.faltaban.length > 0 && (
        <p className="text-[11px] text-amber-800">Datos desconocidos en ese momento: {r.faltaban.map((f) => etiqueta(f.dato)).join(', ')}.</p>
      )}
      {r.resultados.length > 0 && (
        <p className="text-[11px] text-slate-500">
          Medido después (en filas aparte, sin tocar la instantánea): {r.resultados
            // Una fila por día: la nota (el desdoblamiento, por qué no se midió), una vez y no en cada una.
            .map((x, i) => `${etiqueta(x.estado)} ${fmtPct(x.retorno_pct, 1, { enPuntos: true })} a ${x.dias} días${x.nota && x.nota !== r.resultados[i + 1]?.nota ? ` (${x.nota})` : ''}`)
            .join(' · ')}
        </p>
      )}
    </div>
  )
}

export function HistorialSection({ symbol }: { symbol: string }) {
  // Con los umbrales de la puntuación: «Comprar 0,35» y «Sin acción 0,35» eran
  // 0,3504 y 0,3496 (revisión 8).
  const filas = useDato(
    () => api.historialEmpresa(symbol).then((r) => ({ lista: r.decisiones, umbrales: [r.thresholds.favorable, r.thresholds.desfavorable] })),
    symbol,
  )
  const [replay, setReplay] = useState<ReplayDecision | null>(null)
  // El fallo de un replay es del replay: antes ocupaba el sitio de toda la
  // sección y el historial desaparecía por no poder abrir una fila (ítem 2.1).
  const [errorReplay, setErrorReplay] = useState<string | null>(null)

  useEffect(() => {
    setReplay(null)
    setErrorReplay(null)
  }, [symbol])

  const abrir = (id: number) => {
    setErrorReplay(null)
    // Sin replay viejo al lado del error: parecería el de la fila que falló.
    api.replay(id).then(setReplay, (e: unknown) => {
      setReplay(null)
      setErrorReplay(mensajeDeError(e))
    })
  }

  return (
    <div className="space-y-4">
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <h2 className="text-sm font-semibold text-slate-800">Lo que el sistema dijo de {symbol}</h2>
        <p className="mt-1 text-[11px] text-slate-500">
          Cada fila es una instantánea inmutable. El replay enseña SOLO lo que se sabía en ese momento.
        </p>
        <div className="mt-2">
          <BloqueDatos
            carga={filas}
            que="el historial de decisiones"
            vacio={(d) => d.lista.length === 0}
            mensajeVacio="Todavía no hay decisiones congeladas de esta empresa. Abre «Qué cambió» para crear la primera."
          >
            {({ lista, umbrales }) => (
              <MarcoTabla etiqueta="Historial de decisiones">
                <table className={`${TABLA_COMPACTA} text-xs`}>
                  <thead className="text-[10px] uppercase tracking-wide text-slate-400">
                    <tr>
                      <th className="py-1 text-left">Cuándo</th><th className="text-left">Origen</th><th className="text-left">Acción</th>
                      <th className="text-right">Precio</th><th className="text-right">Puntuación</th>
                      <th className={`${COLUMNA_FIJA_DERECHA} bg-white`} />
                    </tr>
                  </thead>
                  <tbody>
                    {lista.map((f) => (
                      <tr key={f.id} className={`border-t border-slate-100 ${replay?.id === f.id ? 'bg-slate-50' : ''}`}>
                        <td className="py-1 text-slate-700">{fmtFecha(f.creado_en, { hora: true, zona: 'UTC' })}</td>
                        <td className="text-slate-500">{etiquetaOrigen(f.origen)}</td>
                        <td className="font-medium text-slate-800">{etiqueta(f.accion, { mayuscula: true })}</td>
                        <td className="text-right tabular-nums">{fmtPrecio(f.precio)}</td>
                        <td className="text-right tabular-nums">
                          {fmtFrente(f.score, f.umbrales_puntuacion?.length ? f.umbrales_puntuacion : umbrales, { signo: true })}
                        </td>
                        {/* Fija a la derecha: el replay es lo que se viene a hacer aquí, y a
                            820 px el botón quedaba fuera del marco con solo su borde
                            asomando (revisión 12, visual). */}
                        <td className={`${COLUMNA_FIJA_DERECHA} text-right ${replay?.id === f.id ? 'bg-slate-50' : 'bg-white'}`}>
                          <button type="button" onClick={() => abrir(f.id)} className="rounded border border-slate-300 px-2 py-0.5 text-[11px]">
                            Replay
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </MarcoTabla>
            )}
          </BloqueDatos>
        </div>
      </section>
      {errorReplay && <ErrorDeCarga que="el replay" error={errorReplay} />}
      {replay && (
        <section className="rounded-xl border border-slate-300 bg-slate-50 p-4">
          <Replay r={replay} />
        </section>
      )}
    </div>
  )
}
