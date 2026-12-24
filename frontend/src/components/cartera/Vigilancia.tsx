import { useState, type ReactNode } from 'react'
import { api, ApiError } from '../../api/client'
import { BloqueDatos, ErrorDeCarga } from '../EstadoDato'
import type {
  DecisionesResponse,
  DecisionRegistrada,
  DisparadorVigilado,
  MetricasVigilables,
  SinTesisResponse,
  ThesisRecord,
  UnidadMetrica,
  VigilanciaResponse,
  VigilanciaTesis,
} from '../../api/types'
import { etiqueta } from '../../lib/etiquetas'
import { fmtAntiguedad, fmtCifras, fmtFrente, fmtNum, fmtPct, fmtPrecio, signoLeido } from '../../lib/formato'
import { conGuion } from '../../lib/simbolos'
import { mensajeDeError, useDato, type CargaConReintento } from '../../lib/useDato'

const ACCIONES = ['comprar', 'reforzar', 'mantener', 'reducir', 'vender', 'descartar']

/** El color del cambio de precio desde la decisión, según el signo que se lee
 *  (`signoLeido`): un cero en neutro. */
const TONO_CAMBIO = { '1': 'text-emerald-700', '0': 'text-slate-500', '-1': 'text-red-700' } as const

const TONO_ACCION: Record<string, string> = {
  comprar: 'bg-emerald-100 text-emerald-800',
  reforzar: 'bg-emerald-100 text-emerald-800',
  mantener: 'bg-slate-100 text-slate-700',
  reducir: 'bg-amber-100 text-amber-800',
  vender: 'bg-red-100 text-red-800',
  descartar: 'bg-slate-100 text-slate-600',
}

/** Un punto de invalidación con su veredicto.
 *
 *  Tres estados, y el tercero importa tanto como los otros: cruzado, no
 *  cruzado, y NO SE PUDO MEDIR. Pintar el tercero como el segundo convertiría
 *  un fallo de datos en tranquilidad. */
export type Lectura = 'guardado' | 'escrito'

/** Un punto viejo en «veces» (sin unidad guardada) se lee de las dos formas y,
 *  si discrepan, queda sin comprobar. La salida era quitarlo y crearlo de nuevo,
 *  y el nuevo nacía hoy: las reconstrucciones de antes ya no lo veían. Aquí se
 *  confirma cuál escribiste y el punto se conserva con su fecha (decisión de
 *  Victor, 30 nov; `PATCH /api/theses/triggers/{id}/unidad`). */
function ConfirmarUnidad({ lecturas, confirmar }: { lecturas: NonNullable<DisparadorVigilado['lecturas']>; confirmar: (l: Lectura) => void }) {
  const opciones: [Lectura, number][] = [
    ['guardado', lecturas.guardado],
    ['escrito', lecturas.escrito],
  ]
  return (
    <div className="mt-2 rounded-md border border-amber-200 bg-white p-2">
      <p className="text-[11px] leading-relaxed text-slate-700">
        ¿Qué umbral escribiste? El formulario viejo guardaba los ratios divididos entre 100. Confirmarlo quita la duda
        y conserva el punto con su fecha.
      </p>
      <div className="mt-1 flex flex-wrap gap-2">
        {opciones.map(([lectura, valor]) => (
          <button
            key={lectura}
            type="button"
            onClick={() => confirmar(lectura)}
            className="min-h-11 rounded-lg border border-amber-300 px-3 text-xs font-medium text-amber-900 hover:bg-amber-50"
          >
            Escribí {fmtCifras(valor)} veces
          </button>
        ))}
      </div>
    </div>
  )
}

function Disparador({
  d,
  accion,
  unidad,
  confirmar,
}: {
  d: DisparadorVigilado
  accion?: ReactNode
  unidad?: UnidadMetrica
  confirmar?: (l: Lectura) => void
}) {
  // La serie, en la unidad de la métrica (un margen en %, un ratio en veces) y
  // de su lado del umbral: con decimales fijos, un ratio corriente de 0,996 que
  // cruzaba «< 1» se escribía «1,00» debajo del detalle que decía 0,996 (revisión 6).
  const cifra = (v: number) =>
    unidad === 'pct' || unidad === 'veces'
      ? fmtFrente(v, d.umbral ?? null, { pct: unidad === 'pct' })
      : fmtNum(v, 3)
  const estado = !d.medible ? 'sin_medir' : d.salta ? 'salta' : 'ok'
  const borde =
    estado === 'salta'
      ? 'border-amber-300 bg-amber-50'
      : estado === 'sin_medir'
        ? 'border-slate-300 bg-slate-50'
        : 'border-slate-200'
  return (
    <li className={`rounded-lg border p-3 ${borde}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-sm text-slate-800">{d.descripcion}</span>
        <span
          className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
            // Tonos 100/800, no 200/900: el tema oscuro invierte 50, 100, 800
            // y 900, pero NO el 200 — así que `bg-amber-200 text-amber-900`
            // pinta texto claro sobre fondo claro y la insignia sale como un
            // rectángulo amarillo sin letras. Ver el comentario en index.css.
            estado === 'salta'
              ? 'bg-amber-100 text-amber-800'
              : estado === 'sin_medir'
                ? 'bg-slate-200 text-slate-600'
                : 'bg-emerald-100 text-emerald-800'
          }`}
        >
          {estado === 'salta'
            ? 'CRUZADO'
            : estado === 'sin_medir'
              ? 'sin medir'
              : 'no cruzado'}
        </span>
      </div>

      <p className="mt-1 text-xs leading-relaxed text-slate-600">
        {d.detalle ?? d.motivo}
      </p>

      {d.serie && d.serie.length > 1 && (
        <p className="mt-1 text-[11px] tabular-nums text-slate-500">
          Últimos ejercicios: {d.serie.map(cifra).join(' → ')}
          {d.tendencia && (
            <span
              className={
                d.tendencia === 'bajando' ? ' text-red-700' : ' text-emerald-700'
              }
            >
              {' '}
              ({etiqueta(d.tendencia)})
            </span>
          )}
        </p>
      )}

      {d.coincidencias && d.coincidencias.length > 0 && (
        <ul className="mt-2 space-y-1">
          {d.coincidencias.map((c) => (
            <li key={c.url} className="text-xs">
              <a
                href={c.url}
                target="_blank"
                rel="noreferrer"
                className="text-sky-700 hover:underline"
              >
                {c.headline} ↗
              </a>
              <span className="ml-1 text-[10px] text-slate-400">
                ({c.palabras.join(', ')})
              </span>
            </li>
          ))}
        </ul>
      )}

      {d.aviso && (
        <p className="mt-2 text-[11px] leading-relaxed text-amber-800">{d.aviso}</p>
      )}
      {d.lecturas && confirmar && <ConfirmarUnidad lecturas={d.lecturas} confirmar={confirmar} />}
      {accion && <div className="mt-1 flex justify-end">{accion}</div>}
    </li>
  )
}

/** La tesis a la que se le añade un punto. */
type TesisAbierta = { id: number; symbol: string; title: string }

function TarjetaTesis({
  t,
  onBorrar,
  onAñadir,
  onConfirmar,
  unidadDe,
}: {
  t: VigilanciaTesis
  onBorrar: (d: DisparadorVigilado) => void
  onAñadir: (tesis: TesisAbierta) => void
  onConfirmar: (id: number, lectura: Lectura) => void
  unidadDe: (clave: unknown) => UnidadMetrica | undefined
}) {
  const v = t.vigilancia
  return (
    <section
      className={`rounded-xl border bg-white p-4 ${
        v.saltan ? 'border-amber-300' : 'border-slate-200'
      }`}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <span className="font-medium text-slate-800">{t.symbol}</span>
          <span className="ml-2 text-sm text-slate-600">{t.title}</span>
        </div>
        <button
          onClick={() => onAñadir({ id: t.thesis_id, symbol: t.symbol, title: t.title })}
          className="text-xs text-sky-700 hover:underline"
        >
          + punto de invalidación
        </button>
      </div>

      {t.invalidation_criteria && (
        <p className="mt-2 border-l-2 border-slate-200 pl-2 text-xs italic leading-relaxed text-slate-500">
          «{t.invalidation_criteria}»
        </p>
      )}

      {v.total > 0 ? (
        <ul className="mt-3 space-y-2">
          {v.disparadores.map((d) => (
            // «quitar» va en el flujo de la tarjeta: con `absolute`, a 390 px
            // caía encima del detalle y tapaba «por» en «…si cae por debajo de
            // 0,180» (ítem 2.12).
            <Disparador
              key={d.id}
              d={d}
              unidad={unidadDe(d.config.metrica)}
              confirmar={(lectura) => onConfirmar(d.id, lectura)}
              accion={
                <button
                  onClick={() => onBorrar(d)}
                  className="text-[10px] text-slate-400 hover:text-red-600"
                  title="Quitar este punto"
                >
                  quitar
                </button>
              }
            />
          ))}
        </ul>
      ) : null}

      <p className="mt-2 text-[11px] leading-relaxed text-slate-500">{v.nota}</p>
    </section>
  )
}

/** El formulario de un punto nuevo. Dice de qué tesis es y se lleva el foco: se
 *  abría arriba de la sección sin nombrar la empresa, así que desde la quinta
 *  tarjeta parecía que el botón no hacía nada; al pulsar entonces el de otra, lo
 *  escrito para KO se guardaba en la tesis de PEP (24 dic). */
function FormularioDisparador({
  tesis,
  metricas,
  onHecho,
  onCancelar,
}: {
  tesis: TesisAbierta
  metricas: MetricasVigilables | null
  onHecho: () => void
  onCancelar: () => void
}) {
  const [kind, setKind] = useState<'metrica' | 'crecimiento' | 'noticia'>('metrica')
  const [descripcion, setDescripcion] = useState('')
  const [metrica, setMetrica] = useState('operating_margin')
  const [op, setOp] = useState('lt')
  const [umbral, setUmbral] = useState('18')
  const [palabras, setPalabras] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [guardando, setGuardando] = useState(false)

  const opciones =
    kind === 'crecimiento' ? (metricas?.crecimientos ?? []) : (metricas?.metricas ?? [])
  // Solo lo que es un porcentaje se divide entre 100. Antes se dividía todo, y
  // «ratio corriente < 1» se guardaba como 0,01: el punto no saltaba nunca
  // (revisión del 2.12). Sin catálogo con unidad, se mantiene el % de siempre.
  const enPct = (opciones.find((m) => m.clave === metrica)?.unidad ?? 'pct') === 'pct'
  // El ROIC sale con un impuesto supuesto: se dice al elegirlo (M16).
  const avisoDeLaMetrica = kind === 'metrica' ? metricas?.metricas.find((m) => m.clave === metrica)?.aviso : undefined

  const enviar = async () => {
    if (guardando) return
    setError(null)
    // `Number('') / 100` daba 0: un umbral borrado se guardaba como «0 %», un
    // punto que nadie escribió (segunda revisión del 2.1). Ausente no es cero.
    // El campo es `type="number"`: el navegador ya entrega el valor con punto
    // decimal, así que no se reinterpreta con la convención de la app (con
    // `leerNumero`, «0.125» llegaba como 125 %; tercera pasada). Lo que no es
    // un número también llega vacío.
    const u = umbral.trim() === '' ? null : Number(umbral)
    if (kind !== 'noticia' && (u === null || !Number.isFinite(u))) {
      setError(
        enPct
          ? 'Escribe el umbral como número (p. ej. 18 o 18,5): vacío no es 0\u00a0%.'
          : 'Escribe el umbral como número (p. ej. 1,5): vacío no es 0.',
      )
      return
    }
    setGuardando(true)
    try {
      const config =
        kind === 'noticia'
          ? { palabras: palabras.split(',').map((p) => p.trim()).filter(Boolean) }
          : { metrica, op, umbral: enPct ? (u as number) / 100 : (u as number) }
      await api.addTrigger(tesis.id, { kind, descripcion, config })
      onHecho()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error')
    } finally {
      setGuardando(false)
    }
  }

  return (
    <div className="rounded-xl border border-sky-200 bg-sky-50 p-4">
      <h3 className="text-sm font-semibold text-sky-900">
        Qué tendría que pasar para cambiar de opinión sobre {tesis.symbol}
      </h3>
      <p className="mt-0.5 text-xs font-medium text-sky-900">Tesis: {tesis.title}</p>
      <p className="mt-1 text-xs leading-relaxed text-sky-800">
        Escríbelo ahora, que es cuando piensas con calma. Dentro de ocho meses,
        con la empresa subiendo, la tesis se habrá convertido en identidad y este
        umbral será lo único que te haga mirar.
      </p>

      <div className="mt-3 flex flex-wrap gap-2">
        {(['metrica', 'crecimiento', 'noticia'] as const).map((k) => (
          <button
            key={k}
            onClick={() => {
              setKind(k)
              setMetrica(k === 'crecimiento' ? 'revenue_cagr' : 'operating_margin')
            }}
            className={`rounded-lg px-3 py-1 text-xs ${
              kind === k
                ? 'bg-sky-800 text-white'
                : 'border border-sky-300 text-sky-800'
            }`}
          >
            {etiqueta(k, { mayuscula: true })}
          </button>
        ))}
      </div>

      <input
        autoFocus
        value={descripcion}
        onChange={(e) => setDescripcion(e.target.value)}
        placeholder="Por qué esto invalidaría la tesis"
        className="mt-3 w-full rounded-lg border border-sky-300 bg-white px-3 py-1.5 text-sm focus:border-sky-500 focus:outline-none"
      />

      {kind === 'noticia' ? (
        <>
          <input
            value={palabras}
            onChange={(e) => setPalabras(e.target.value)}
            placeholder="palabras separadas por coma: recall, investigación, demanda"
            className="mt-2 w-full rounded-lg border border-sky-300 bg-white px-3 py-1.5 text-sm focus:border-sky-500 focus:outline-none"
          />
          <p className="mt-1 text-[11px] leading-relaxed text-amber-800">
            Esto busca palabras en titulares, no entiende. Dará falsos positivos y
            se perderá lo que venga dicho de otra forma. Una palabra de hasta cuatro
            letras («SEC») se busca entera; una más larga, también al principio
            de otra: «investiga» encuentra «investigará». Es una red de arrastre
            gruesa, no vigilancia — los umbrales de métrica sí son sólidos.
          </p>
        </>
      ) : (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <select
            value={metrica}
            onChange={(e) => setMetrica(e.target.value)}
            className="rounded-lg border border-sky-300 bg-white px-2 py-1.5 text-sm"
          >
            {opciones.map((m) => (
              <option key={m.clave} value={m.clave}>
                {m.etiqueta}
              </option>
            ))}
          </select>
          <select
            value={op}
            onChange={(e) => setOp(e.target.value)}
            className="rounded-lg border border-sky-300 bg-white px-2 py-1.5 text-sm"
          >
            {(metricas?.operadores ?? []).map((o) => (
              <option key={o.clave} value={o.clave}>
                {o.etiqueta}
              </option>
            ))}
          </select>
          <input
            type="number"
            step={0.1}
            value={umbral}
            onChange={(e) => setUmbral(e.target.value)}
            className="w-20 rounded-lg border border-sky-300 bg-white px-2 py-1.5 text-sm tabular-nums"
          />
          <span className="text-sm text-sky-800">{enPct ? '%' : 'veces'}</span>
          {avisoDeLaMetrica && <p className="w-full text-[11px] leading-relaxed text-amber-800">{avisoDeLaMetrica}</p>}
        </div>
      )}

      <div className="mt-3 flex items-center gap-2">
        <button
          onClick={enviar}
          disabled={guardando || !descripcion.trim()}
          className="rounded-lg bg-sky-800 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          {guardando ? 'Guardando…' : 'Guardar'}
        </button>
        <button onClick={onCancelar} className="text-xs text-sky-800 hover:underline">
          Cancelar
        </button>
        {error && <span className="text-xs text-red-600">{error}</span>}
      </div>
    </div>
  )
}

function Decision({ d }: { d: DecisionRegistrada }) {
  const ctx = d.contexto
  const sinComprobar = ctx?.disparadores_sin_comprobar ?? []
  return (
    <li className="rounded-lg border border-slate-200 bg-white p-3">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span
          className={`rounded-full px-2 py-0.5 text-[10px] font-medium uppercase ${
            TONO_ACCION[d.accion] ?? 'bg-slate-100 text-slate-700'
          }`}
        >
          {etiqueta(d.accion)}
        </span>
        <span className="font-medium text-slate-800">{d.symbol}</span>
        <span className="text-xs text-slate-400">
          {fmtAntiguedad(d.created_at)}
        </span>
        {d.price_at_decision !== null && (
          <span className="ml-auto text-xs tabular-nums text-slate-500">
            {fmtPrecio(d.price_at_decision)}
            {d.precio_actual !== null && (
              <>
                {' → '}
                {fmtPrecio(d.precio_actual)}{' '}
                {d.cambio_pct !== null && (
                  // Del signo que se lee: con `>= 0`, un «(+0,0 %)» salía en
                  // verde, como una subida (revisión 13).
                  <span className={TONO_CAMBIO[signoLeido(fmtPct(d.cambio_pct, 1, { signo: true, enPuntos: true }))]}>
                    ({fmtPct(d.cambio_pct, 1, { signo: true, enPuntos: true })})
                  </span>
                )}
              </>
            )}
          </span>
        )}
      </div>

      {d.aviso_escala && <p className="mt-1 text-right text-[11px] text-slate-500">{d.aviso_escala}</p>}

      <p className="mt-2 border-l-2 border-slate-300 pl-2 text-sm leading-relaxed text-slate-700">
        {d.razonamiento}
      </p>

      {/* Lo que la app enseñaba al decidir, no lo que recuerdas que sabías. */}
      {ctx && (ctx.disparadores_saltando.length > 0 || sinComprobar.length > 0 || !d.thesis_id) && (
        <div className="mt-2 space-y-1">
          {ctx.disparadores_saltando.map((x, i) => (
            <p key={i} className="text-[11px] leading-relaxed text-amber-800">
              Al decidir ya estaba cruzado: «{x.descripcion}»
              {/* La duda de un punto sin unidad guardada, congelada con la decisión (revisión 6). */}
              {x.aviso && <span className="block">{x.aviso}</span>}
            </p>
          ))}
          {/* No comprobado no es «no cruzado»: se dice aparte. */}
          {sinComprobar.map((x, i) => (
            <p key={`s${i}`} className="text-[11px] leading-relaxed text-slate-500">
              Al decidir no se pudo comprobar: «{x.descripcion}»
            </p>
          ))}
          {!d.thesis_id && (
            <p className="text-[11px] text-slate-400">
              Sin tesis enlazada: esto no se podrá revisar contra nada.
            </p>
          )}
        </div>
      )}
    </li>
  )
}

/** Lo urgente de la pestaña Tesis y vigilancia, arriba de todo: puntos de
 *  invalidación cruzados, tesis sin puntos y posiciones sin tesis. Si no se
 *  pudo comprobar qué posiciones no tienen tesis, se dice: callar el aviso
 *  justo entonces era fallar abierto (ítem 2.1). */
export function AvisosDeTesis({
  vigilancia,
  sin,
}: {
  vigilancia: VigilanciaResponse | null
  sin: CargaConReintento<SinTesisResponse>
}) {
  return (
    <>
      {vigilancia && vigilancia.total_saltan > 0 && (
        <p className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm leading-relaxed text-amber-900">
          {vigilancia.nota}
        </p>
      )}
      {vigilancia && vigilancia.aviso_sin_disparadores && (
        <p className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
          {vigilancia.aviso_sin_disparadores}
        </p>
      )}
      {sin.estado === 'error' && (
        <ErrorDeCarga que="el recuento de posiciones sin tesis" error={sin.error} reintentar={sin.reintentar} />
      )}
      {sin.estado === 'listo' && (sin.datos.posiciones_sin_tesis.length > 0 || sin.datos.watchlist_sin_tesis.length > 0) && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-900">
          {sin.datos.nota}
        </p>
      )}
    </>
  )
}

/** Los puntos de vigilancia de cada tesis (era la pantalla Vigilancia).
 *
 *  Los puntos de invalidación seguían con `useState` y `setError`: sin
 *  «Cargando», el fallo salía suelto y sin «Reintentar», compartía `error` con
 *  el registro de decisiones (que lo borraba al empezar) y, si fallaba la
 *  recarga tras quitar un punto, el punto quitado seguía pintado como actual
 *  (revisión del 2.1). `alCambiar` refresca la pestaña entera sin vaciarla. */
export function PuntosDeVigilancia({
  vigilancia,
  alCambiar,
}: {
  vigilancia: CargaConReintento<VigilanciaResponse>
  alCambiar: () => void
}) {
  // El catálogo de métricas hacía `() => setX(null)`: un fallo lo borraba sin
  // decir nada (ítem 2.1).
  const metricas = useDato(() => api.metricasVigilables(), 'metricas')
  const catalogo = [...(metricas.datos?.metricas ?? []), ...(metricas.datos?.crecimientos ?? [])]
  const unidadDe = (clave: unknown) => catalogo.find((m) => m.clave === clave)?.unidad
  const [añadiendoA, setAñadiendoA] = useState<TesisAbierta | null>(null)
  // «quitar» un punto hacía `await` sin capturar: un rechazo no decía nada y el
  // punto seguía ahí (revisión del 2.1).
  const [fallo, setFallo] = useState<string | null>(null)

  const quitar = async (d: DisparadorVigilado) => {
    // Como al borrar una tesis: la pantalla no deja recuperarlo, y uno nuevo
    // nacería con la fecha de hoy (24 dic).
    if (!window.confirm(`¿Quitar el punto «${d.descripcion}»? Si lo vuelves a escribir, contará desde ese día.`)) return
    setFallo(null)
    try {
      await api.deleteTrigger(d.id)
      alCambiar()
    } catch (e) {
      // Un 404 es que ya no existía (otro clic, otra pestaña): no es un fallo.
      if (e instanceof ApiError && e.status === 404) alCambiar()
      else setFallo(`No se pudo quitar el punto de invalidación: ${mensajeDeError(e)}`)
    }
  }

  const confirmarUnidad = async (id: number, lectura: Lectura) => {
    setFallo(null)
    try {
      await api.confirmarUnidad(id, lectura)
      alCambiar()
    } catch (e) {
      // Un 409 es que ya no tenía la duda (confirmado en otra pestaña): se refresca.
      if (e instanceof ApiError && e.status === 409) alCambiar()
      else setFallo(`No se pudo confirmar la unidad del punto de invalidación: ${mensajeDeError(e)}`)
    }
  }

  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-base font-semibold text-slate-800">Puntos de vigilancia</h2>
        <p className="text-xs leading-relaxed text-slate-500">
          Escribir «qué me haría cambiar de opinión» es la mitad fácil. La difícil es
          acordarse de mirarlo dentro de ocho meses: aquí se comprueba con los datos de hoy.
        </p>
      </div>

      {añadiendoA !== null && metricas.estado === 'error' && (
        <ErrorDeCarga que="el catálogo de métricas vigilables" error={metricas.error} reintentar={metricas.reintentar} />
      )}
      {añadiendoA !== null && (
        <FormularioDisparador
          // Uno nuevo por tesis: lo escrito para una no se queda para otra.
          key={añadiendoA.id}
          tesis={añadiendoA}
          metricas={metricas.datos}
          onHecho={() => {
            setAñadiendoA(null)
            alCambiar()
          }}
          onCancelar={() => setAñadiendoA(null)}
        />
      )}

      {fallo && (
        <p role="alert" className="text-sm text-red-600">
          {fallo}
        </p>
      )}

      <BloqueDatos carga={vigilancia} que="la vigilancia de tesis">
        {(v) =>
          v.tesis.length === 0 ? (
            <p className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-500">
              Todavía no hay ninguna tesis escrita. Se crean al anotar una compra o al añadir
              algo a la lista de seguimiento, o con «Nueva tesis», arriba.
            </p>
          ) : (
            <div className="space-y-4">
              {v.tesis.map((t) => (
                <TarjetaTesis
                  key={t.thesis_id}
                  t={t}
                  onAñadir={setAñadiendoA}
                  onBorrar={quitar}
                  onConfirmar={confirmarUnidad}
                  unidadDe={unidadDe}
                />
              ))}
            </div>
          )
        }
      </BloqueDatos>
    </section>
  )
}

/** El diario de decisiones: registrar una y releer las pasadas, con el
 *  razonamiento de entonces. Las decisiones y las tesis enlazables llegan de la
 *  pestaña: con `() => setX(null)` / `[]` un fallo las borraba sin decir nada
 *  (ítem 2.1). */
export function DiarioDeDecisiones({
  tesis,
  dec,
  alCambiar,
}: {
  tesis: CargaConReintento<ThesisRecord[]>
  dec: CargaConReintento<DecisionesResponse>
  alCambiar: () => void
}) {
  const [form, setForm] = useState({ symbol: '', accion: 'comprar', razonamiento: '', thesis_id: '' })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // Solo las de la empresa escrita: con todas, se podía dejar elegida la de otra y la
  // decisión quedaba con los puntos de aquella comprobados con las cuentas de esta.
  const symbol = form.symbol.trim().toUpperCase()
  const suyas = (tesis.datos ?? []).filter((t) => conGuion(t.symbol) === conGuion(symbol))

  const registrar = async () => {
    setBusy(true)
    setError(null)
    try {
      await api.registrarDecision({
        symbol,
        accion: form.accion,
        razonamiento: form.razonamiento,
        thesis_id: form.thesis_id ? Number(form.thesis_id) : null,
      })
      setForm({ symbol: '', accion: 'comprar', razonamiento: '', thesis_id: '' })
      alCambiar()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-4">
      <h2 className="text-base font-semibold text-slate-800">Diario de decisiones</h2>
      <div className="rounded-xl border border-slate-200 bg-white p-4">
        <h3 className="text-sm font-semibold text-slate-800">Registrar una decisión</h3>
        <p className="mt-1 text-xs leading-relaxed text-slate-500">
          Con el razonamiento de ahora. Dentro de seis meses no vas a recordar lo
          que sabías: vas a recordar lo que pasó, y la memoria reescribe el pasado
          para que encaje.
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          <input
            value={form.symbol}
            onChange={(e) => setForm({ ...form, symbol: e.target.value, thesis_id: '' })}
            placeholder="AAPL"
            className="w-28 rounded-lg border border-slate-300 px-3 py-1.5 text-sm uppercase focus:border-sky-500 focus:outline-none"
          />
          <select
            value={form.accion}
            onChange={(e) => setForm({ ...form, accion: e.target.value })}
            className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm"
          >
            {ACCIONES.map((a) => (
              <option key={a} value={a}>
                {etiqueta(a, { mayuscula: true })}
              </option>
            ))}
          </select>
          <select
            value={form.thesis_id}
            onChange={(e) => setForm({ ...form, thesis_id: e.target.value })}
            className="max-w-full rounded-lg border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="">
              {tesis.estado === 'listo' && symbol && suyas.length === 0 ? `Sin tesis de ${symbol}` : 'Sin tesis enlazada'}
            </option>
            {suyas.map((t) => (
              <option key={t.id} value={t.id}>
                {t.symbol} — {t.title}
              </option>
            ))}
          </select>
        </div>
        {tesis.estado === 'error' && (
          <div className="mt-2">
            <ErrorDeCarga que="las tesis que se pueden enlazar" error={tesis.error} reintentar={tesis.reintentar} />
          </div>
        )}
        <textarea
          value={form.razonamiento}
          onChange={(e) => setForm({ ...form, razonamiento: e.target.value })}
          rows={3}
          placeholder="Por qué lo haces. Esto es lo que vas a releer dentro de un año."
          className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-sky-500 focus:outline-none"
        />
        <button
          onClick={registrar}
          disabled={busy || form.razonamiento.trim().length < 10 || !form.symbol.trim()}
          className="mt-2 rounded-lg bg-slate-900 px-4 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          {busy ? 'Guardando…' : 'Registrar'}
        </button>
        {error && <span className="ml-3 text-sm text-red-600">{error}</span>}
      </div>

      {dec.estado === 'error' && (
        <ErrorDeCarga que="las decisiones pasadas" error={dec.error} reintentar={dec.reintentar} />
      )}
      {dec.estado === 'listo' && dec.datos.decisiones.length > 0 && (
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <h3 className="text-sm font-semibold text-slate-800">
            Decisiones pasadas, con el razonamiento de entonces
          </h3>
          {dec.datos.coherencia.avisos && dec.datos.coherencia.avisos.length > 0 && (
            <ul className="mt-2 space-y-1">
              {dec.datos.coherencia.avisos.map((a) => (
                <li key={a} className="text-xs leading-relaxed text-amber-800">
                  {a}
                </li>
              ))}
            </ul>
          )}
          <ul className="mt-3 space-y-2">
            {dec.datos.decisiones.map((d) => (
              <Decision key={d.id} d={d} />
            ))}
          </ul>
          <p className="mt-3 text-[11px] leading-relaxed text-slate-400">{dec.datos.nota}</p>
        </div>
      )}
    </section>
  )
}
