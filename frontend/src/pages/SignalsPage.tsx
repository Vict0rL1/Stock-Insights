import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Histograma } from '../components/Sparkline'
import { api } from '../api/client'
import type {
  BacktestResponse,
  EstadoReglas,
  QuantSignal,
  RuleBacktestResponse,
  ScanResponse,
  SignalExplanation,
  SignalResponse,
} from '../api/types'
import { BloqueDatos } from '../components/EstadoDato'
import { SinDatos } from '../components/SinDatos'
import { etiqueta, nombreDeSector } from '../lib/etiquetas'
import { fmtFecha, fmtFrente, fmtNum, fmtPct, plural } from '../lib/formato'
import { useLlmStatus } from '../lib/llm'
import { listaDeSimbolos } from '../lib/simbolos'
import { useDato, type CargaConReintento } from '../lib/useDato'
import { BloqueIA, BotonIA, EtiquetaIA } from '../components/ia/ContenidoIA'
import { MarcoTabla } from '../components/MarcoTabla'
import { rutaEmpresa } from '../lib/rutas'

const LABEL_STYLES: Record<string, string> = {
  'muy favorable': 'bg-emerald-100 text-emerald-800',
  favorable: 'bg-emerald-50 text-emerald-700',
  neutral: 'bg-slate-100 text-slate-600',
  desfavorable: 'bg-amber-50 text-amber-800',
  'muy desfavorable': 'bg-red-100 text-red-800',
  'sin datos': 'bg-slate-100 text-slate-400',
}

/** Barra divergente centrada en cero: a la izquierda resta, a la derecha suma. */
function ContributionBar({ value }: { value: number }) {
  const width = Math.min(Math.abs(value) / 1.5, 1) * 50
  return (
    <div className="relative h-2 w-full rounded bg-slate-100">
      <div className="absolute left-1/2 top-0 h-full w-px bg-slate-300" />
      <div
        className={`absolute top-0 h-full ${value >= 0 ? 'bg-emerald-400' : 'bg-red-400'}`}
        style={
          value >= 0
            ? { left: '50%', width: `${width}%` }
            : { right: '50%', width: `${width}%` }
        }
      />
    </div>
  )
}

// La puntuación junto a su etiqueta, frente a las fronteras de esa etiqueta: con
// dos decimales, 0,3496 salía «+0,35 neutral» y 0,3504 «+0,35 favorable»
// (revisión 9).
const puntuacion = (score: number | null, umbrales: number[] = []) =>
  score === null ? '—' : fmtFrente(score, umbrales, { signo: true })

function SignalCard({ signal, umbrales }: { signal: QuantSignal; umbrales?: number[] }) {
  const [explanation, setExplanation] = useState<SignalExplanation | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const llm = useLlmStatus()

  const explain = async () => {
    setBusy(true)
    setError(null)
    try {
      setExplanation(await api.explainSignal(signal.symbol, signal))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <li className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            {signal.rank && (
              <span className="text-xs font-medium text-slate-400">#{signal.rank}</span>
            )}
            <Link
              to={rutaEmpresa(signal.symbol)}
              className="font-semibold text-slate-800 hover:underline"
            >
              {signal.symbol}
            </Link>
            <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${LABEL_STYLES[signal.label] ?? ''}`}>
              {signal.label}
            </span>
          </div>
          <div className="mt-0.5 text-xs text-slate-400">
            {signal.context.name ?? ''}
            {signal.context.sector ? ` · ${nombreDeSector(signal.context.sector) ?? ''}` : ''}
          </div>
        </div>

        <div className="text-right">
          <div className="text-2xl font-semibold tabular-nums text-slate-900">
            {puntuacion(signal.score, umbrales)}
          </div>
          <div className="text-[10px] text-slate-400">
            z-score vs. universo · cobertura {fmtPct(signal.coverage, 0)}
          </div>
        </div>
      </div>

      {/* Probabilidad: solo si el modelo está calibrado */}
      <div className="mt-3 rounded-lg bg-slate-50 p-3">
        {signal.probability !== null && signal.probability_ci ? (
          <>
            <div className="flex items-baseline gap-2">
              <span className="text-lg font-semibold tabular-nums text-slate-800">
                {fmtPct(signal.probability, 0)}
              </span>
              <span className="text-xs text-slate-500">
                IC 95&nbsp;%: {fmtPct(signal.probability_ci[0], 0)} –{' '}
                {fmtPct(signal.probability_ci[1], 0)} · n={signal.sample_size}
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-500">{signal.probability_note}</p>
          </>
        ) : (
          <p className="text-xs text-slate-500">
            <span className="font-medium text-slate-600">Sin probabilidad estimada.</span>{' '}
            {signal.probability_note}
          </p>
        )}
      </div>

      {/* Atribución por familia de factores */}
      {Object.keys(signal.contributions).length > 0 && (
        <div className="mt-3 space-y-1.5">
          <div className="text-xs font-medium text-slate-500">
            De dónde viene la puntuación
          </div>
          {Object.entries(signal.contributions).map(([family, value]) => (
            <div key={family} className="flex items-center gap-2 text-xs">
              <span className="w-24 shrink-0 text-slate-600">
                {etiqueta(family, { mayuscula: true })}
              </span>
              <ContributionBar value={value} />
              <span
                className={`w-14 shrink-0 text-right tabular-nums ${
                  value >= 0 ? 'text-emerald-600' : 'text-red-600'
                }`}
              >
                {value > 0 ? '+' : ''}
                {fmtNum(value)}
              </span>
            </div>
          ))}
        </div>
      )}

      {signal.events.length > 0 && (
        <div className="mt-3">
          <div className="mb-1 flex items-center gap-2">
            <span className="text-xs font-medium text-slate-500">Eventos detectados</span>
            <EtiquetaIA>Clasificado por IA</EtiquetaIA>
          </div>
          <ul className="space-y-0.5 text-xs text-slate-600">
            {signal.events.slice(0, 4).map((ev, i) => (
              <li key={i} className="flex gap-2">
                <span className={ev.weight >= 0 ? 'text-emerald-600' : 'text-red-600'}>
                  {ev.weight > 0 ? '▲' : ev.weight < 0 ? '▼' : '•'}
                </span>
                <span>
                  {etiqueta(ev.category, { mayuscula: true })}{' '}
                  <span className="text-slate-400">(confianza {ev.confidence})</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="mt-3 flex items-center gap-3">
        {!explanation && signal.score !== null && llm?.configured && (
          <BotonIA
            onClick={explain}
            disabled={busy}
            title="Claude explica los factores ya calculados; no genera la puntuación"
          >
            {busy ? 'Explicando…' : 'Explicar esta lectura (IA)'}
          </BotonIA>
        )}
        {error && <span className="text-xs text-red-600">{error}</span>}
      </div>

      {explanation && (
        <BloqueIA className="mt-2" modelo={explanation.model} aviso={explanation.disclaimer}>
          {explanation.content_md}
        </BloqueIA>
      )}
    </li>
  )
}

function BacktestPanel({ result }: { result: BacktestResponse }) {
  const weak = result.reliable_buckets === 0 || result.n_observations === 0
  return (
    <section
      className={`rounded-xl border p-4 ${
        weak ? 'border-amber-300 bg-amber-50' : 'border-slate-200 bg-white'
      }`}
    >
      <h2 className="mb-1 text-sm font-semibold text-slate-700">
        Validación walk-forward ({result.horizon_months} meses)
      </h2>
      <p className="mb-3 text-sm font-medium text-slate-700">{result.verdict}</p>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div>
          <div className="text-xs text-slate-400">Observaciones</div>
          <div className="text-xl font-semibold tabular-nums">{result.n_observations}</div>
        </div>
        <div>
          <div className="text-xs text-slate-400">Rebalanceos</div>
          <div className="text-xl font-semibold tabular-nums">{result.n_rebalances}</div>
        </div>
        <div>
          <div className="text-xs text-slate-400">Acierto global</div>
          <div className="text-xl font-semibold tabular-nums">
            {result.overall_hit_rate !== null ? fmtPct(result.overall_hit_rate, 0) : '—'}
          </div>
        </div>
        <div>
          <div className="text-xs text-slate-400">Rangos calibrados</div>
          <div className="text-xl font-semibold tabular-nums">{result.reliable_buckets}</div>
        </div>
      </div>

      {Object.keys(result.calibration).length > 0 && (
        <MarcoTabla etiqueta="Calibración por rangos de puntuación" className="mt-4">
          <table className="w-full min-w-[480px] text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-left text-xs text-slate-400">
                {['Rango de puntuación', 'n', 'Aciertos', 'Tasa', 'IC 95\u00a0%', 'Fiable'].map((h) => (
                  <th key={h} className="px-2 py-1 font-normal">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {['muy_alto', 'alto', 'medio', 'bajo', 'muy_bajo']
                .filter((b) => result.calibration[b])
                .map((bucket) => {
                  const c = result.calibration[bucket]
                  return (
                    <tr key={bucket} className="border-b border-slate-100">
                      <td className="px-2 py-1.5 text-slate-700">{etiqueta(bucket, { mayuscula: true })}</td>
                      <td className="px-2 py-1.5 tabular-nums">{c.n}</td>
                      <td className="px-2 py-1.5 tabular-nums">{c.hits}</td>
                      <td className="px-2 py-1.5 tabular-nums">
                        {c.rate !== null ? fmtPct(c.rate, 0) : '—'}
                      </td>
                      <td className="px-2 py-1.5 tabular-nums text-slate-500">
                        {fmtPct(c.ci_low, 0)} – {fmtPct(c.ci_high, 0)}
                      </td>
                      <td className="px-2 py-1.5">
                        {c.reliable ? (
                          <span className="text-emerald-600">sí</span>
                        ) : (
                          <span className="text-slate-400">muestra corta</span>
                        )}
                      </td>
                    </tr>
                  )
                })}
            </tbody>
          </table>
        </MarcoTabla>
      )}

      <p className="mt-3 text-xs text-slate-500">{result.methodology}</p>
      {result.missing.length > 0 && (
        <p className="mt-1 text-xs text-amber-800">
          Sin histórico suficiente: {result.missing.join(', ')}
        </p>
      )}
    </section>
  )
}

function UncalibratedBanner() {
  return (
    <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
      <b>Modelo sin calibrar.</b> El ranking muestra solo puntuación relativa. Pulsa{' '}
      <i>Validar modelo</i> en la pestaña <i>Universo propio</i> para ejecutar el backtest
      walk-forward; hasta entonces la app no publica ninguna probabilidad.
    </div>
  )
}

/** Modo automático: la app trae las candidatas y las ordena. */
function ScanMode() {
  // Un fallo al pedir los universos se dice, con «Reintentar». Antes hacía
  // `setUniverses([])` y la lista se quedaba solo con «Mi watchlist», como si
  // el servidor no tuviera ninguno (ítem 2.1).
  const universos = useDato(() => api.universes().then((d) => d.universes), 'universos')
  const [selected, setSelected] = useState('megacaps')
  const [topN, setTopN] = useState(10)
  const [result, setResult] = useState<ScanResponse | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const scan = async () => {
    setBusy(true)
    setError(null)
    try {
      setResult(await api.scanUniverse(selected, topN))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error')
      setResult(null)
    } finally {
      setBusy(false)
    }
  }

  const active = universos.datos?.find((u) => u.key === selected)

  // La watchlist no depende de esa carga: se puede elegir aunque falle.
  const botonWatchlist = (
    <button
      onClick={() => setSelected('watchlist')}
      className={`rounded-lg border p-3 text-left ${
        selected === 'watchlist'
          ? 'border-slate-900 bg-slate-50'
          : 'border-slate-200 hover:border-slate-300'
      }`}
    >
      <div className="text-sm font-medium text-slate-800">Mi watchlist</div>
      <div className="text-xs text-slate-400">las que ya sigues</div>
    </button>
  )

  return (
    <div className="space-y-4">
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <h2 className="mb-2 text-sm font-semibold text-slate-700">Elige un universo</h2>
        <BloqueDatos carga={universos} que="los universos">
          {(lista) => (
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {lista.map((u) => (
                <button
                  key={u.key}
                  onClick={() => setSelected(u.key)}
                  className={`rounded-lg border p-3 text-left ${
                    selected === u.key
                      ? 'border-slate-900 bg-slate-50'
                      : 'border-slate-200 hover:border-slate-300'
                  }`}
                >
                  <div className="text-sm font-medium text-slate-800">{u.name}</div>
                  <div className="text-xs text-slate-400">{u.size} empresas</div>
                </button>
              ))}
              {botonWatchlist}
            </div>
          )}
        </BloqueDatos>
        {universos.estado !== 'listo' && (
          <div className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">{botonWatchlist}</div>
        )}

        {active && (
          <p className="mt-3 rounded-lg bg-slate-50 p-3 text-sm text-slate-600">
            {active.description}
          </p>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-3">
          <button
            onClick={scan}
            disabled={busy}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {busy ? 'Analizando universo…' : 'Buscar las mejor puntuadas'}
          </button>
          <label className="flex items-center gap-2 text-xs text-slate-600">
            Mostrar top
            <select
              value={topN}
              onChange={(e) => setTopN(Number(e.target.value))}
              className="rounded border border-slate-300 px-2 py-1"
            >
              {[5, 10, 15, 20].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
        </div>

        {busy && (
          <p className="mt-2 text-xs text-slate-500">
            La primera pasada tarda ~1 minuto porque descarga los fundamentales de todo el
            universo. Quedan cacheados 24 h, así que las siguientes son inmediatas.
          </p>
        )}
        {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
      </section>

      {result && (
        <>
          {!result.calibrated && <UncalibratedBanner />}

          <section className="rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="text-sm font-semibold text-slate-700">
              {result.universe_name} — top {result.top.length}
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              {result.scored} de {result.requested} empresas puntuadas · momentum de{' '}
              {result.momentum_coverage} vía {result.momentum_source ?? 'n/d'} · pesos:{' '}
              {Object.entries(result.weights)
                .map(([f, w]) => `${etiqueta(f, { mayuscula: true })} ${fmtPct(w, 0)}`)
                .join(' · ')}
            </p>
            {result.unavailable.length > 0 && (
              <div className="mt-2">
                <SinDatos titulo="Sin puntuar:" filas={result.unavailable} />
              </div>
            )}
          </section>

          <ul className="space-y-3">
            {result.top.map((signal) => (
              <SignalCard key={signal.symbol} signal={signal} umbrales={result.label_thresholds} />
            ))}
          </ul>

          <details className="rounded-xl border border-slate-200 bg-white p-4">
            <summary className="cursor-pointer text-sm font-semibold text-slate-700">
              Ranking completo del universo ({result.all_ranked.length})
            </summary>
            <ul className="mt-3 grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
              {result.all_ranked.map((row) => (
                <li
                  key={row.symbol}
                  className="flex items-center justify-between rounded px-2 py-1 text-sm hover:bg-slate-50"
                >
                  <span className="flex items-center gap-2">
                    <span className="w-6 text-xs text-slate-400">{row.rank ?? '—'}</span>
                    <Link to={rutaEmpresa(row.symbol)} className="hover:underline">
                      {row.symbol}
                    </Link>
                  </span>
                  <span className="flex items-center gap-2">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] ${LABEL_STYLES[row.label] ?? ''}`}
                    >
                      {row.label}
                    </span>
                    <span className="w-12 text-right tabular-nums text-slate-600">
                      {puntuacion(row.score, result.label_thresholds)}
                    </span>
                  </span>
                </li>
              ))}
            </ul>
          </details>

          <p className="text-xs text-slate-400">{result.note}</p>
          <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-500">
            {result.disclaimer}
          </p>
        </>
      )}
    </div>
  )
}

/** Modo manual: tú das los tickers. Incluye el backtest. */
/** Una cifra grande con su rótulo. */
function Stat({
  label,
  value,
  hint,
  tone = 'neutral',
}: {
  label: string
  value: string
  hint?: string
  tone?: 'neutral' | 'good' | 'bad'
}) {
  const color =
    tone === 'good' ? 'text-emerald-700' : tone === 'bad' ? 'text-red-600' : 'text-slate-900'
  return (
    <div>
      <div className="text-[10px] uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`text-lg font-semibold tabular-nums ${color}`}>{value}</div>
      {hint && <div className="text-[10px] leading-tight text-slate-400">{hint}</div>}
    </div>
  )
}

/** ¿Ganan dinero las reglas? Es la pregunta que decide si la app sirve.
 *
 *  Se separa a propósito del panel del modelo de factores: son dos preguntas
 *  distintas y una puede salir bien con la otra mal. Confundirlas es cómo se
 *  acaba confiando en un sistema que nunca se probó. */
function RuleBacktestPanel({ result }: { result: RuleBacktestResponse }) {
  const pct = (v: number | null | undefined, d = 2) => fmtPct(v, d, { signo: true, enPuntos: true })

  if (result.n_operaciones === 0) {
    return (
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <h3 className="text-sm font-semibold text-slate-800">Validación de las reglas</h3>
        <p className="mt-2 text-sm text-slate-600">{result.nota ?? result.veredicto}</p>
        <p className="mt-2 text-xs text-slate-400">{result.sesgo_supervivencia}</p>
      </section>
    )
  }

  // Tres desenlaces, como `_confianza` en el backend: una cifra que falta no es
  // ni ganar ni perder. Antes `?? 0` pintaba en rojo, «no rentable», un
  // backtest sin referencia de comprar a ciegas. Y sin muestra fiable no hay
  // conclusión: 12 operaciones con esperanza positiva salían en verde bajo un
  // veredicto que decía «no sirve para concluir nada» (revisión de M2).
  const { esperanza_pct: esperanza, ventaja_pct: ventaja, fiable } = result
  const refutada = fiable && ((esperanza != null && esperanza <= 0) || (ventaja != null && ventaja <= 0))
  const rentable = fiable && !refutada && esperanza != null && ventaja != null
  const tono = (v: number | null | undefined) => (!fiable || v == null ? 'neutral' : v > 0 ? 'good' : 'bad')

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-800">
          Validación de las reglas de compra y venta
        </h3>
        <span className="text-[11px] text-slate-400">
          {fmtFecha(result.periodo.desde)} → {fmtFecha(result.periodo.hasta)} · {result.universo.length} empresas
        </span>
      </div>

      {/* El veredicto va primero y en el color que le toca: es la conclusión,
          no una nota al pie de la tabla. */}
      <p
        className={`mt-3 rounded-lg px-3 py-2 text-sm leading-relaxed ${
          rentable
            ? 'bg-emerald-50 text-emerald-900'
            : refutada
              ? 'bg-red-50 text-red-800'
              : 'bg-slate-100 text-slate-700'
        }`}
      >
        {result.veredicto}
      </p>

      <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Stat
          label="Esperanza / operación"
          value={pct(result.esperanza_pct)}
          hint="neta de costes"
          tone={tono(esperanza)}
        />
        <Stat
          label="Comprar a ciegas"
          value={pct(result.referencia_pct)}
          hint="misma fecha, sin reglas"
        />
        <Stat
          label="Ventaja"
          value={pct(result.ventaja_pct)}
          hint="lo que aportan las reglas"
          tone={tono(ventaja)}
        />
        <Stat
          label="Operaciones"
          value={String(result.n_operaciones)}
          hint={result.fiable ? 'muestra suficiente' : 'muestra insuficiente'}
          tone={result.fiable ? 'neutral' : 'bad'}
        />
        <Stat
          label="Aciertos"
          value={fmtPct(result.tasa_acierto, 0)}
          hint={
            result.tasa_acierto_ic
              ? `IC 95\u00a0%: ${fmtNum(result.tasa_acierto_ic[0] * 100, 0)}–${fmtPct(result.tasa_acierto_ic[1], 0)}`
              : undefined
          }
        />
        {/* Sin operaciones de un lado no hay media de ese lado: llega `null` y
            se pinta «—» sin color, no un «+0,00 %» verde (revisión de M2). */}
        <Stat
          label="Media ganadora"
          value={pct(result.media_ganadora_pct)}
          tone={result.media_ganadora_pct == null ? 'neutral' : 'good'}
        />
        <Stat
          label="Media perdedora"
          value={pct(result.media_perdedora_pct)}
          tone={result.media_perdedora_pct == null ? 'neutral' : 'bad'}
        />
        {/* Sin el dato, «—»: `?? 0` pintaba «0 seguidas», la mejor racha
            posible, para un backtest que no la midió (ítem 2.1). */}
        <Stat
          label="Peor racha"
          value={
            result.racha_perdedora === null || result.racha_perdedora === undefined
              ? '—'
              : `${result.racha_perdedora} ${plural(result.racha_perdedora, 'seguida', 'seguidas')}`
          }
          hint={result.racha_perdedora === null || result.racha_perdedora === undefined ? 'sin dato' : '¿aguantarías eso?'}
        />
      </div>

      {/* La distribución se calculaba y se servía, y la pantalla no la
          enseñaba: media y Sharpe esconden justo las colas, que es de lo que
          va el riesgo. */}
      {result.distribucion?.histograma?.disponible && (
        <div className="mt-4 rounded-lg border border-slate-200 p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h4 className="text-xs font-semibold text-slate-700">
              Distribución de las {result.distribucion.n} operaciones
            </h4>
            <span className="text-[11px] tabular-nums text-slate-400">
              p10 {pct(result.distribucion.p10)} · mediana{' '}
              {pct(result.distribucion.mediana)} · p90 {pct(result.distribucion.p90)}
            </span>
          </div>
          <div className="mt-2">
            <Histograma barras={result.distribucion.histograma.barras ?? []} />
          </div>
          <p className="mt-2 text-[11px] leading-snug text-slate-500">
            {result.distribucion.histograma.nota}
          </p>
          <p className="mt-1 text-[11px] leading-snug text-slate-500">
            {result.distribucion.nota}
          </p>
        </div>
      )}

      {result.salidas && (
        <p className="mt-4 text-xs text-slate-600">
          <strong>Cómo terminaron:</strong> {result.salidas.objetivo} por objetivo,{' '}
          {result.salidas.stop} por stop, {result.salidas.plazo} por vencimiento del año.
          Coste aplicado: {fmtPct(result.coste_total_por_operacion_pct, 2, { enPuntos: true, ceros: false })} por
          operación completa
          {result.coste_por_lado_pct > 1 ? ' (incluye conversión de divisa)' : ''}.
        </p>
      )}

      {result.puntuacion && (
        <p className="mt-2 text-xs text-slate-600">
          <strong>Puntuación por sector, como la lista del día</strong>
          {result.mercado ? ` (sectores de ${result.mercado.name})` : ''}:{' '}
          {Object.entries(result.puntuacion.sectores)
            .map(([sector, n]) => `${sector} ${n}`)
            .join(' · ')}
          {result.puntuacion.sin_sector.length > 0 &&
            `. Sin sector en ese mercado, no se ${plural(result.puntuacion.sin_sector.length, 'puntúa', 'puntúan')}: ${result.puntuacion.sin_sector.join(', ')}`}
          . {result.puntuacion.nota}
        </p>
      )}

      {/* Que el filtro de tendencia aporte o no es comprobable, y por eso se
          comprueba: mantener una regla por intuición es lo contrario de esto. */}
      {result.comparativa_sin_filtro_tendencia.n_operaciones > 0 && (
        <p className="mt-2 text-xs text-slate-600">
          <strong>Sin el filtro de la media de 200 sesiones:</strong>{' '}
          {result.comparativa_sin_filtro_tendencia.n_operaciones} operaciones y una
          esperanza de {pct(result.comparativa_sin_filtro_tendencia.esperanza_pct)}.
        </p>
      )}

      <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-[11px] leading-snug text-amber-900">
        {result.sesgo_supervivencia}
      </p>
      {result.metodologia && (
        <p className="mt-2 text-[11px] leading-snug text-slate-400">{result.metodologia}</p>
      )}
    </section>
  )
}

/** ¿Están validadas las reglas? El backtest de reglas guardado que vale hoy
 *  (`/api/signals/rule-backtest/estado`), con el porqué cuando no calibra y la
 *  orden que lo vuelve a ejecutar. Un backtest medido con la regla anterior
 *  seguía dando «calibrada»; ahora queda «sin calibrar» y aquí se dice por qué
 *  (decisión de Victor, 30 nov).
 *
 *  La carga es de la página: «Validar reglas» guarda su backtest y este panel seguía
 *  diciendo lo de antes, contradiciendo el resultado de debajo (revisión del 24 dic). */
function EstadoDeLasReglas({ estado }: { estado: CargaConReintento<EstadoReglas> }) {
  return (
    <section aria-labelledby="estado-reglas" className="rounded-xl border border-slate-200 bg-white p-4">
      <h2 id="estado-reglas" className="text-sm font-semibold text-slate-800">
        ¿Están validadas las reglas de compra y venta?
      </h2>
      <div className="mt-2">
        <BloqueDatos carga={estado} que="el estado del backtest de reglas">
          {(e) => <ContenidoEstadoReglas estado={e} />}
        </BloqueDatos>
      </div>
    </section>
  )
}

const TONO_ESTADO: Record<EstadoReglas['confianza'], string> = {
  calibrada: 'bg-emerald-50 text-emerald-900',
  refutada: 'bg-red-50 text-red-800',
  sin_calibrar: 'bg-slate-100 text-slate-700',
}

function ContenidoEstadoReglas({ estado }: { estado: EstadoReglas }) {
  const deOtraRegla = estado.vigente === false
  return (
    <>
      <p
        className={`rounded-lg px-3 py-2 text-sm leading-relaxed ${
          deOtraRegla ? 'bg-amber-50 text-amber-900' : TONO_ESTADO[estado.confianza]
        }`}
      >
        <strong>Ahora: {etiqueta(estado.confianza)}.</strong> {estado.frase}
      </p>
      {deOtraRegla && estado.diferencias.length > 0 && (
        <div className="mt-2 text-xs text-slate-600">
          <p>
            El backtest guardado el {fmtFecha(estado.guardado_en)} se midió con otras reglas que
            las que la app ejecuta hoy:
          </p>
          <ul className="mt-1 space-y-0.5">
            {estado.diferencias.map((d) => (
              <li key={d}>· {d}</li>
            ))}
          </ul>
          <p className="mt-1">
            No se borra: sigue guardado, pero ya no calibra ni refuta nada hasta que lo vuelvas a
            ejecutar.
          </p>
        </div>
      )}
      <div className="mt-3 text-xs leading-relaxed text-slate-600">
        <p>
          <strong>{estado.vigente === null ? 'Cómo ejecutarlo' : 'Cómo volver a ejecutarlo'}:</strong>{' '}
          desde la línea de comandos, sobre un universo amplio (docs/MOTOR.md, «¿Y funcionan? El backtest
          de reglas»):
        </p>
        <pre className="mt-1 whitespace-pre-wrap break-all rounded bg-slate-900 px-3 py-2 text-[11px] text-slate-100">
          <code>{estado.como_ejecutar}</code>
        </pre>
        <p className="mt-1">
          Al terminar, la lista del día y la ficha lo leen solas. Cada empresa se puntúa dentro de su
          sector, como en la lista del día, así que el botón «Validar reglas» de «Universo propio»
          (hasta {MAX_UNIVERSO} empresas) solo sirve para probar: necesita al menos 3 de un mismo
          sector y da muy pocas operaciones.
        </p>
      </div>
    </>
  )
}

/** El tope del backend (`MAX_UNIVERSE` en `routers/signals.py`). */
const MAX_UNIVERSO = 15

function ManualMode({ alValidarReglas }: { alValidarReglas: () => void }) {
  // Tres de cada sector: el backtest de reglas puntúa dentro de cada sector
  // (M10), y con uno o dos por sector no puntuaba ninguna.
  const [universe, setUniverse] = useState('AAPL, MSFT, NVDA, JNJ, PFE, MRK, JPM, BAC, WFC, XOM, CVX, COP')
  const [useNews, setUseNews] = useState(false)
  const [result, setResult] = useState<SignalResponse | null>(null)
  const [backtest, setBacktest] = useState<BacktestResponse | null>(null)
  const [rules, setRules] = useState<RuleBacktestResponse | null>(null)
  const [conDivisa, setConDivisa] = useState(true)
  const [busy, setBusy] = useState<'score' | 'backtest' | 'rules' | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Con `listaDeSimbolos`, como Screener y ETFs: un `.slice(0, 15)` dejaba fuera
  // los que pasaban de quince sin decirlo, y un repetido ocupaba el sitio de
  // otro distinto (revisión 13). Los que no caben se nombran antes de pulsar.
  const { simbolos, descartados } = listaDeSimbolos(universe, MAX_UNIVERSO)

  const run = async (what: 'score' | 'backtest' | 'rules') => {
    setBusy(what)
    setError(null)
    try {
      if (what === 'score') setResult(await api.scoreSignals(simbolos, useNews))
      else if (what === 'rules')
        setRules(await api.runRuleBacktest(simbolos, 6, conDivisa))
      else setBacktest(await api.runBacktest(simbolos, 12, 6))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error')
    } finally {
      setBusy(null)
      // También si falló: el backtest puede haberse guardado antes.
      if (what === 'rules') alValidarReglas()
    }
  }

  return (
    <div className="space-y-4">
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <label className="mb-1 block text-xs font-medium text-slate-500">
          Universo a puntuar (3–{MAX_UNIVERSO} tickers, separados por coma)
        </label>
        <textarea
          value={universe}
          onChange={(e) => setUniverse(e.target.value)}
          rows={2}
          className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-sky-500 focus:outline-none"
        />
        {descartados.length > 0 && (
          <p role="status" className="mt-1 text-xs text-amber-800">
            Solo caben {MAX_UNIVERSO} a la vez: {descartados.join(', ')}{' '}
            {plural(descartados.length, 'queda', 'quedan')} fuera de la puntuación y de las validaciones. Quita
            alguno para elegir cuáles entran.
          </p>
        )}
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <button
            onClick={() => run('score')}
            disabled={busy !== null}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {busy === 'score' ? 'Puntuando…' : 'Puntuar universo'}
          </button>
          <button
            onClick={() => run('backtest')}
            disabled={busy !== null}
            title="Descarga estados financieros de EDGAR (gratis) y valida el modelo fuera de muestra"
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            {busy === 'backtest' ? 'Validando…' : 'Validar modelo (backtest)'}
          </button>
          <button
            onClick={() => run('rules')}
            disabled={busy !== null}
            title="Simula las reglas de compra y venta operación a operación, neto de costes"
            className="rounded-lg border border-slate-900 bg-white px-4 py-2 text-sm font-medium text-slate-900 hover:bg-slate-50 disabled:opacity-50"
          >
            {busy === 'rules' ? 'Simulando…' : 'Validar reglas (comprar/vender)'}
          </button>
          <label className="flex items-center gap-1.5 text-xs text-slate-600">
            <input
              type="checkbox"
              checked={conDivisa}
              onChange={(e) => setConDivisa(e.target.checked)}
            />
            Cobrar conversión CAD→USD
          </label>
          <label className="flex items-center gap-1.5 text-xs text-slate-600">
            <input
              type="checkbox"
              checked={useNews}
              onChange={(e) => setUseNews(e.target.checked)}
            />
            Incluir sentimiento de noticias (gasta API de Claude)
          </label>
        </div>
        {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
      </section>

      {rules && <RuleBacktestPanel result={rules} />}

      {backtest && <BacktestPanel result={backtest} />}

      {result && (
        <>
          {!result.calibrated && <UncalibratedBanner />}
          <div className="text-xs text-slate-400">
            {result.universe_size} empresas puntuadas
          </div>
          <SinDatos titulo="Sin puntuar:" filas={result.unavailable} />
          <ul className="space-y-3">
            {result.signals.map((signal) => (
              <SignalCard key={signal.symbol} signal={signal} umbrales={result.label_thresholds} />
            ))}
          </ul>
          <p className="text-xs text-slate-400">{result.note}</p>
          <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-500">
            {result.disclaimer}
          </p>
        </>
      )}
    </div>
  )
}

export function SignalsPage() {
  const [mode, setMode] = useState<'scan' | 'manual'>('scan')
  const reglas = useDato(() => api.estadoReglas('accion'), 'reglas:accion')

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold text-slate-800">Señales cuantitativas</h1>
        <p className="mt-1 text-sm text-slate-500">
          Modelo de factores (valor, calidad, momentum, sentimiento) con horizonte de 6-12
          meses. Puntúa empresas <b>unas contra otras</b>, no contra umbrales absolutos.
        </p>
      </div>

      <div className="rounded-lg border-l-4 border-slate-400 bg-slate-50 p-3 text-sm text-slate-700">
        <b>Cómo leer esto.</b> Encabezar el ranking significa que la empresa sale mejor
        parada que sus comparables en los factores del modelo — no que vaya a subir. La
        probabilidad solo aparece tras validar el modelo con el backtest, y aun entonces es
        una frecuencia histórica con intervalo de confianza, no una predicción sobre esa
        empresa en concreto.
      </div>

      <EstadoDeLasReglas estado={reglas} />

      <nav className="flex gap-1 border-b border-slate-200">
        {(
          [
            ['scan', 'Descubrir automáticamente'],
            ['manual', 'Universo propio'],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            onClick={() => setMode(id)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${
              mode === id
                ? 'border-slate-900 font-medium text-slate-900'
                : 'border-transparent text-slate-500 hover:text-slate-700'
            }`}
          >
            {label}
          </button>
        ))}
      </nav>

      {/* Los dos montados: cambiar de pestaña borraba un resultado que tarda un
          minuto en calcularse y el universo escrito (revisión del 24 dic). */}
      <div hidden={mode !== 'scan'}>
        <ScanMode />
      </div>
      <div hidden={mode !== 'manual'}>
        <ManualMode alValidarReglas={reglas.refrescar} />
      </div>
    </div>
  )
}
