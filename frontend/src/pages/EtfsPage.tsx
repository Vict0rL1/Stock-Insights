import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import type { EtfComparison, EtfRecommendation } from '../api/types'
import { EstadoDato } from '../components/EstadoDato'
import { SinDatos } from '../components/SinDatos'
import { etiqueta } from '../lib/etiquetas'
import { fmtCompacto, fmtPct, plural } from '../lib/formato'
import { listaDeSimbolos } from '../lib/simbolos'
import { COLUMNA_FIJA } from '../lib/tablas'
import { MarcoTabla } from '../components/MarcoTabla'
import { rutaEmpresa } from '../lib/rutas'

const ETF_ACTION_STYLES: Record<string, string> = {
  comprar: 'bg-emerald-600 text-white',
  vigilar: 'bg-amber-100 text-amber-800',
  evitar: 'bg-red-600 text-white',
  ninguna: 'bg-slate-100 text-slate-500',
}

/** Cuál de estos ETFs está mejor construido, y cuáles se repiten entre sí. */
function EtfPicks({ reco }: { reco: EtfRecommendation }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4">
      <h2 className="text-sm font-semibold text-slate-800">Recomendación</h2>

      {/* El error más caro al montar una cartera de ETFs va arriba, no al pie:
          se compran tres fondos creyendo que se diversifica y los tres llevan
          dentro las mismas diez empresas. */}
      {reco.avisos.map((a, i) => (
        <p
          key={i}
          className="mt-2 rounded-lg bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-900"
        >
          {a}
        </p>
      ))}

      <ul className="mt-3 space-y-2">
        {reco.evaluados.map((e) => (
          <li key={e.symbol} className="rounded-lg border border-slate-200 p-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div className="flex items-baseline gap-2">
                <span className="text-sm font-semibold text-slate-900">{e.symbol}</span>
                <span className="text-xs text-slate-500">{e.name}</span>
              </div>
              <span
                className={`rounded-md px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${
                  ETF_ACTION_STYLES[e.action] ?? ETF_ACTION_STYLES.ninguna
                }`}
              >
                {etiqueta(e.action)}
              </span>
            </div>
            <ul className="mt-1.5 space-y-0.5 text-[11px] leading-snug text-slate-600">
              {e.reasons.map((r, i) => (
                <li key={i}>· {r}</li>
              ))}
            </ul>
          </li>
        ))}
      </ul>

      <p className="mt-3 text-[11px] leading-relaxed text-slate-400">{reco.nota}</p>
      <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
        {reco.aviso_solapamiento}
      </p>
    </section>
  )
}

function OverlapBar({ value }: { value: number }) {
  // Escala: 40 % de solapamiento por peso ya es mucha exposición duplicada.
  const width = Math.min((value / 0.4) * 100, 100)
  const tone = value > 0.25 ? 'bg-red-400' : value > 0.1 ? 'bg-amber-400' : 'bg-emerald-400'
  return (
    <div className="h-2 w-full overflow-hidden rounded bg-slate-100">
      <div className={`h-full ${tone}`} style={{ width: `${width}%` }} />
    </div>
  )
}

/** Los que compara el lado a lado del backend (`compare_etfs`). */
export const MAX_ETFS = 4

/** `incrustada`: dentro de Explorar, con su título como subtítulo (h2) bajo el de la pantalla. */
export function EtfsPage({ incrustada = false }: { incrustada?: boolean } = {}) {
  // Vacío, con el ejemplo en el texto de ayuda: llegaba relleno con «VOO, QQQ,
  // VTI», así que el límite de cuatro (que solo decía el texto de ayuda) no se
  // veía nunca, y lo tecleado se pegaba detrás («VTIINDX») (revisión 12, visual).
  // `?simbolos=SPY,QQQ` (desde Inicio, o al volver de una ficha): llega relleno y se
  // compara solo, una vez.
  const [params, setParams] = useSearchParams()
  const pedidos = params.get('simbolos') ?? ''
  const [input, setInput] = useState(pedidos)
  const [data, setData] = useState<EtfComparison | null>(null)
  const [reco, setReco] = useState<EtfRecommendation | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { simbolos: symbols, descartados } = listaDeSimbolos(input, MAX_ETFS)

  const compare = (e: React.FormEvent) => {
    e.preventDefault()
    // Lo comparado, a la URL: al volver de la ficha de una posición la página salía
    // vacía. Marcado como ya comparado: el efecto de abajo lo pediría otra vez.
    const lista = symbols.join(',')
    comparados.current = lista
    const q = new URLSearchParams(params)
    q.set('simbolos', lista)
    setParams(q, { replace: true })
    void comparar(symbols)
  }
  const comparados = useRef<string | null>(null)
  useEffect(() => {
    const lista = listaDeSimbolos(pedidos, MAX_ETFS).simbolos
    if (lista.length === 0 || comparados.current === pedidos) return
    comparados.current = pedidos
    void comparar(lista)
  }, [pedidos])

  async function comparar(symbols: string[]) {
    if (symbols.length === 0) return
    setBusy(true)
    setError(null)
    try {
      const [comparacion, recomendacion] = await Promise.all([
        api.compareEtfs(symbols),
        api.recomendarEtfs(symbols),
      ])
      setData(comparacion)
      setReco(recomendacion)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Error')
      setData(null)
      setReco(null)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4">
      {incrustada ? (
        <h2 className="text-lg font-semibold text-slate-800">ETFs</h2>
      ) : (
        <h1 className="text-lg font-semibold text-slate-800">ETFs</h1>
      )}

      <form onSubmit={compare} className="space-y-1.5">
        {/* El límite, a la vista también con el campo escrito: el texto de
            ayuda desaparece en cuanto se teclea (revisión 12, visual). */}
        <label htmlFor="etfs-lista" className="block text-xs font-medium text-slate-500">
          ETFs a comparar <span className="font-normal text-slate-400">(hasta {MAX_ETFS}, separados por coma)</span>
        </label>
        <div className="flex flex-wrap gap-2">
          <input
            id="etfs-lista"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={`Hasta ${MAX_ETFS} ETFs separados por coma, por ejemplo: VOO, QQQ, VTI`}
            className="w-96 max-w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-sky-500 focus:outline-none"
          />
          <button
            disabled={busy || symbols.length === 0}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {busy ? 'Analizando…' : 'Analizar y recomendar'}
          </button>
        </div>
        {/* Los que no caben se nombran antes de pulsar: un `.slice(0, 4)` los
            quitaba sin avisar y la grabación enseñaba un ETF en vez de tres. */}
        {descartados.length > 0 && (
          <p role="status" className="text-xs text-amber-800">
            Solo se comparan {MAX_ETFS} a la vez: {descartados.join(', ')}{' '}
            {plural(descartados.length, 'queda', 'quedan')} fuera. Quita alguno para elegir cuáles entran.
          </p>
        )}
      </form>

      {error && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          {error}
        </p>
      )}

      {reco && <EtfPicks reco={reco} />}

      {data && Object.keys(data.errors).length > 0 && (
        <SinDatos
          titulo="No se han podido leer:"
          filas={Object.entries(data.errors).map(([symbol, reason]) => ({ symbol, reason }))}
        />
      )}

      {data && data.etfs.length > 0 && (
        <>
          <section className="rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-sm font-semibold text-slate-700">Comparador lado a lado</h2>
            {/* A 390 px solo se veían el rótulo y el primer ETF, y nada decía que
                hubiera más: el desplazamiento iba en la sección entera (ítem
                2.12). Ahora va en la tabla, con el rótulo fijo y cada ETF con
                un ancho mínimo, así que el segundo asoma. */}
            <MarcoTabla etiqueta="Comparador de ETFs">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs text-slate-400">
                    <th className={`${COLUMNA_FIJA} min-w-[8.5rem] py-1 pr-2 font-normal`}>Métrica</th>
                    {data.etfs.map((etf) => (
                      <th key={etf.symbol} className="min-w-[7.5rem] px-2 py-1 text-right font-normal">
                        {etf.symbol}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {[
                    ['Nombre', (e: (typeof data.etfs)[0]) => e.name ?? '—'],
                    ['Categoría', (e: (typeof data.etfs)[0]) => e.category ?? '—'],
                    ['Coste anual', (e: (typeof data.etfs)[0]) => fmtPct(e.expense_ratio, 2)],
                    ['AUM', (e: (typeof data.etfs)[0]) => fmtCompacto(e.aum)],
                    ['Rentabilidad por dividendo', (e: (typeof data.etfs)[0]) => fmtPct(e.dividend_yield)],
                  ].map(([label, get]) => (
                    <tr key={label as string} className="border-b border-slate-100">
                      <td className={`${COLUMNA_FIJA} py-1.5 pr-2 text-slate-500`}>{label as string}</td>
                      {data.etfs.map((etf) => (
                        <td key={etf.symbol} className="px-2 py-1.5 text-right text-slate-800">
                          {(get as (e: typeof etf) => string)(etf)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </MarcoTabla>
            {/* Cada ETF se pide por separado y puede llegar viejo por su
                cuenta: una sola insignia, la del primero, daba por fresco un
                segundo rescatado de la caché (revisión del 2.1). */}
            <div className="mt-2 flex flex-wrap justify-end gap-2">
              {data.etfs.map((etf) => (
                <span key={etf.symbol} className="flex items-center gap-1 text-xs text-slate-500">
                  {etf.symbol}: <EstadoDato data={etf} />
                </span>
              ))}
            </div>
          </section>

          {data.overlaps.length > 0 && (
            <section className="rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="mb-1 text-sm font-semibold text-slate-700">
                Solapamiento entre ETFs
              </h2>
              <p className="mb-3 text-xs text-slate-400">{data.note}</p>
              <ul className="space-y-3">
                {data.overlaps.map((o) => (
                  <li key={`${o.a}-${o.b}`}>
                    <div className="mb-1 flex items-center justify-between text-sm">
                      <span className="font-medium text-slate-700">
                        {o.a} ↔ {o.b}
                      </span>
                      {o.overlap_weight === null ? (
                        <span
                          className="rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-800"
                          title={o.motivo ?? undefined}
                        >
                          Desconocido
                        </span>
                      ) : (
                        <span className="tabular-nums text-slate-600">
                          {fmtPct(o.overlap_weight)} del peso · {o.shared_count} posiciones
                        </span>
                      )}
                    </div>
                    {/* Sin composición no hay barra: una barra vacía y verde se lee
                        como «no se solapan», que es justo lo que no se sabe. */}
                    {o.overlap_weight === null ? (
                      <p className="text-xs text-amber-800">{o.motivo}</p>
                    ) : (
                      <OverlapBar value={o.overlap_weight} />
                    )}
                    {o.common_holdings.length > 0 && (
                      <p className="mt-1 text-xs text-slate-400">
                        Compartidas:{' '}
                        {o.common_holdings.slice(0, 6).map((c) => c.symbol).join(', ')}
                        {o.common_holdings.length > 6 ? '…' : ''}
                      </p>
                    )}
                    {(o.pesos_desconocidos ?? []).length > 0 && (
                      <p className="mt-1 text-xs text-amber-800">
                        Sin contar {o.pesos_desconocidos!.join(', ')}: la fuente no da su peso, así que el solapamiento es
                        mayor.
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}

          <div className="grid gap-4 lg:grid-cols-2">
            {data.etfs.map((etf) => (
              <section key={etf.symbol} className="rounded-xl border border-slate-200 bg-white p-4">
                <h3 className="mb-2 text-sm font-semibold text-slate-700">
                  {etf.symbol} · mayores posiciones
                </h3>
                {etf.top_holdings.length === 0 ? (
                  <p className="text-sm text-slate-500">{etf.composicion_error ?? 'Sin composición publicada'}.</p>
                ) : (
                  <ul className="space-y-1 text-sm">
                    {etf.top_holdings.map((h) => (
                      <li key={h.symbol} className="flex justify-between border-b border-slate-100 py-1">
                        <Link to={rutaEmpresa(h.symbol)} className="text-slate-700 hover:underline">
                          {h.symbol}
                          <span className="ml-2 text-xs text-slate-400">{h.name ?? ''}</span>
                        </Link>
                        <span className="tabular-nums text-slate-600">{fmtPct(h.weight)}</span>
                      </li>
                    ))}
                  </ul>
                )}
                {Object.keys(etf.sector_weights).length > 0 && (
                  <div className="mt-3">
                    <div className="mb-1 text-xs text-slate-400">Desglose sectorial</div>
                    <ul className="space-y-0.5 text-xs">
                      {Object.entries(etf.sector_weights)
                        .sort((a, b) => b[1] - a[1])
                        .map(([sector, weight]) => (
                          <li key={sector} className="flex justify-between text-slate-600">
                            <span>{etiqueta(sector, { mayuscula: true })}</span>
                            <span className="tabular-nums">{fmtPct(weight)}</span>
                          </li>
                        ))}
                    </ul>
                  </div>
                )}
                {etf.coverage_note && (
                  <p className="mt-2 text-[10px] text-slate-400">{etf.coverage_note}</p>
                )}
              </section>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
