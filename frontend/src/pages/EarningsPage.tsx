import { useCallback, useRef, useState } from 'react'
import { api } from '../api/client'
import { AtajosWatchlist } from '../components/AtajosWatchlist'
import type {
  AnalisisResponse,
  Comparacion,
  ConCita,
  CosteDeComparar,
  CosteEstimado,
  EarningsDisponibles,
  EarningsHistorial,
  Extraccion,
  FilingRef,
  SerieGuidance,
} from '../api/types'
import { etiqueta } from '../lib/etiquetas'
import { fmtDinero, fmtFecha, fmtNum, fmtPct } from '../lib/formato'
import { useLlmEstado } from '../lib/llm'
import { mensajeDeError } from '../lib/useDato'
import { MarcoTabla } from '../components/MarcoTabla'

/** Enlace al documento en la SEC. Cada dato de esta pantalla sale de uno, y sin
 *  el enlace el análisis sería una opinión anónima sobre una empresa. */
function EnlaceSEC({ url, children }: { url: string; children: React.ReactNode }) {
  return (
    <a
      href={url}
      target="_blank"
      rel="noreferrer"
      className="text-sky-700 hover:underline"
    >
      {children} ↗
    </a>
  )
}

/** La cita literal y si se encontró en el documento.
 *
 *  Una cita que no aparece en la fuente no respalda nada, y esconderla dejaría
 *  un resultado más limpio y menos veraz. Por eso se enseña marcada en rojo en
 *  vez de desaparecer. */
function Cita({ item }: { item: ConCita }) {
  const verificada = item.cita_verificada !== false
  return (
    <blockquote
      className={`mt-1 border-l-2 pl-2 text-[11px] leading-relaxed ${
        verificada
          ? 'border-slate-300 text-slate-500'
          : 'border-red-400 bg-red-50 py-1 text-red-800'
      }`}
    >
      «{item.texto_literal}»
      {!verificada && (
        <span className="mt-0.5 block font-medium">
          Esta cita NO se encontró en el documento. El dato que sostiene no está
          respaldado: compruébalo en la fuente antes de usarlo.
        </span>
      )}
    </blockquote>
  )
}

function rango(bajo: number | null, alto: number | null, unidad: string | null) {
  if (bajo === null && alto === null) return 'sin cifra'
  const u = unidad ? ` ${unidad}` : ''
  if (bajo !== null && alto !== null && bajo !== alto)
    return `${fmtNum(bajo, 2)}–${fmtNum(alto, 2)}${u}`
  return `${fmtNum(bajo ?? alto, 2)}${u}`
}

const FLECHA: Record<string, string> = {
  sube: '↑',
  baja: '↓',
  se_mantiene: '=',
  nueva: '＋',
  retirada: '−',
}

const TONO: Record<string, string> = {
  sube: 'text-emerald-700',
  baja: 'text-red-700',
  se_mantiene: 'text-slate-500',
  nueva: 'text-sky-700',
  retirada: 'text-amber-800',
}

function FichaTrimestre({ e }: { e: Extraccion }) {
  const v = e.verificacion
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        {/* Con la empresa: sin ella, un análisis fuera de su lista se leía como el
            de la que estuviera encima. */}
        <h3 className="text-sm font-semibold text-slate-800">
          {e.symbol}: {e.form_type} · {fmtFecha(e.filed_at)}
        </h3>
        <EnlaceSEC url={e.source_url}>Documento en la SEC</EnlaceSEC>
      </div>
      <p className="mt-2 text-sm leading-relaxed text-slate-600">{e.datos.resumen}</p>

      {v && (
        <p
          className={`mt-2 text-[11px] ${
            v.fallidas ? 'font-medium text-red-700' : 'text-slate-400'
          }`}
        >
          Citas verificadas contra el documento: {v.verificadas}/{v.citas}
          {v.fallidas > 0 && ` · ${v.fallidas} no se encontraron`}
        </p>
      )}

      {e.datos.guidance.length > 0 ? (
        <div className="mt-4">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Guidance
          </h4>
          <ul className="mt-2 space-y-2">
            {e.datos.guidance.map((g, i) => (
              <li key={i} className="text-sm">
                <span className="font-medium text-slate-800">{etiqueta(g.metrica, { mayuscula: true })}</span>
                <span className="text-slate-400"> · {g.periodo} · </span>
                <span className="tabular-nums text-slate-900">
                  {rango(g.valor_bajo, g.valor_alto, g.unidad)}
                </span>
                <Cita item={g} />
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="mt-4 text-xs text-slate-400">
          No se encontró ninguna previsión explícita en este {e.form_type}. No quiere
          decir que la empresa no la dé: no todas publican guidance, y las que sí
          suelen ponerlo con cifras en la nota de resultados (8-K), no en el 10-Q.
        </p>
      )}

      {e.datos.riesgos.length > 0 && (
        <div className="mt-4">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Riesgos mencionados
          </h4>
          <ul className="mt-2 space-y-2">
            {e.datos.riesgos.map((r, i) => (
              <li key={i} className="text-sm">
                <span className="font-medium text-slate-800">{r.tema}</span>
                <span className="text-slate-500"> — {r.descripcion}</span>
                <Cita item={r} />
              </li>
            ))}
          </ul>
        </div>
      )}

      {e.datos.temas.length > 0 && (
        <div className="mt-4">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Temas de la dirección
          </h4>
          <ul className="mt-2 space-y-2">
            {e.datos.temas.map((t, i) => (
              <li key={i} className="text-sm">
                <span className="font-medium text-slate-800">{t.tema}</span>
                <span className="ml-2 rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                  {t.prominencia}
                </span>
                <Cita item={t} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

/** `contra` dice con qué reporte se comparó, con su tipo y su fecha: es el anterior
 *  de los que analizaste, y puede haber otros en medio. Una comparación guardada
 *  antes de anotarlo no lo trae, y se dice. El enlace leía `contra.url` y el backend
 *  manda `source_url`: no llevaba a ningún sitio (24 dic). */
function FichaComparacion({ c }: { c: Comparacion }) {
  const d = c.datos
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-800">
          {c.contra
            ? `Qué cambió desde el ${c.contra.form_type} del ${fmtFecha(c.contra.filed_at)}`
            : 'Qué cambió desde un reporte anterior'}
        </h3>
        {c.contra && <EnlaceSEC url={c.contra.source_url}>Trimestre anterior ({c.contra.form_type})</EnlaceSEC>}
      </div>
      {!c.contra && (
        <p className="mt-1 text-[11px] text-amber-800">
          No consta con qué reporte se comparó: se hizo antes de que la app lo guardara.
        </p>
      )}
      <p className="mt-2 text-sm leading-relaxed text-slate-600">
        {d.resumen_del_cambio}
      </p>

      {d.variaciones_calculadas.length > 0 && (
        <div className="mt-4">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Variación del guidance
          </h4>
          <p className="mt-0.5 text-[11px] text-slate-400">
            Calculada por el código a partir de las dos cifras extraídas, no por
            el modelo.
          </p>
          <MarcoTabla etiqueta="Variación del guidance" className="mt-2">
            <table className="w-full min-w-[480px] text-sm">
              <thead className="text-[10px] uppercase tracking-wide text-slate-400">
                <tr className="border-b border-slate-200">
                  <th className="py-1.5 text-left font-medium">Métrica</th>
                  <th className="py-1.5 text-left font-medium">Periodo</th>
                  <th className="py-1.5 text-right font-medium">Antes</th>
                  <th className="py-1.5 text-right font-medium">Ahora</th>
                  <th className="py-1.5 text-right font-medium">Variación</th>
                </tr>
              </thead>
              <tbody>
                {d.variaciones_calculadas.map((v, i) => (
                  <tr key={i} className="border-b border-slate-100 last:border-0">
                    <td className="py-1.5 text-slate-800">{etiqueta(v.metrica, { mayuscula: true })}</td>
                    <td className="py-1.5 text-xs text-slate-500">{v.periodo}</td>
                    <td className="py-1.5 text-right tabular-nums text-slate-500">
                      {rango(v.antes_bajo, v.antes_alto, null)}
                    </td>
                    <td className="py-1.5 text-right tabular-nums text-slate-900">
                      {rango(v.ahora_bajo, v.ahora_alto, v.unidad)}
                    </td>
                    <td
                      className={`py-1.5 text-right tabular-nums ${
                        TONO[v.direccion ?? 'se_mantiene']
                      }`}
                    >
                      {v.variacion_pct === null ? (
                        <span
                          className="text-xs text-slate-400"
                          title={v.motivo_sin_variacion}
                        >
                          sin cifra
                        </span>
                      ) : (
                        <>
                          {FLECHA[v.direccion ?? 'se_mantiene']}{' '}
                          {fmtPct(v.variacion_pct, 1, { signo: true, enPuntos: true })}
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </MarcoTabla>
        </div>
      )}

      {d.cambios_de_guidance.length > 0 && (
        <div className="mt-4">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Cambios de previsión descritos
          </h4>
          <ul className="mt-2 space-y-1 text-sm">
            {d.cambios_de_guidance.map((g, i) => (
              <li key={i}>
                <span className={TONO[g.direccion]}>{FLECHA[g.direccion]}</span>{' '}
                <span className="font-medium text-slate-800">{etiqueta(g.metrica, { mayuscula: true })}</span>
                <span className="text-slate-400"> · {g.periodo}: </span>
                <span className="text-slate-600">
                  {g.antes ?? '—'} → {g.ahora ?? '—'}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <ListaTemas
          titulo="Temas que APARECEN"
          items={d.cambios_de_tema.filter((t) => t.estado === 'aparece')}
          tono="text-emerald-700"
          vacio="Ningún tema nuevo respecto al reporte anterior."
        />
        <ListaTemas
          titulo="Temas que DESAPARECEN"
          items={d.cambios_de_tema.filter((t) => t.estado === 'desaparece')}
          tono="text-amber-800"
          vacio="No dejó de hablarse de nada que estuviera antes."
        />
      </div>

      {(d.riesgos_nuevos.length > 0 || d.riesgos_que_desaparecen.length > 0) && (
        <div className="mt-4 grid gap-4 text-sm sm:grid-cols-2">
          {d.riesgos_nuevos.length > 0 && (
            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Riesgos nuevos
              </h4>
              <ul className="mt-1 text-slate-600">
                {d.riesgos_nuevos.map((r) => (
                  <li key={r}>· {r}</li>
                ))}
              </ul>
            </div>
          )}
          {d.riesgos_que_desaparecen.length > 0 && (
            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Riesgos que ya no se mencionan
              </h4>
              <ul className="mt-1 text-slate-600">
                {d.riesgos_que_desaparecen.map((r) => (
                  <li key={r}>· {r}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      <p className="mt-4 text-[11px] leading-relaxed text-slate-400">{c.nota}</p>
    </section>
  )
}

function ListaTemas({
  titulo,
  items,
  tono,
  vacio,
}: {
  titulo: string
  items: Comparacion['datos']['cambios_de_tema']
  tono: string
  vacio: string
}) {
  return (
    <div>
      <h4 className={`text-xs font-semibold uppercase tracking-wide ${tono}`}>
        {titulo}
      </h4>
      {items.length === 0 ? (
        <p className="mt-1 text-xs text-slate-400">{vacio}</p>
      ) : (
        <ul className="mt-1 space-y-2 text-sm">
          {items.map((t) => (
            <li key={t.tema}>
              <span className="text-slate-800">{t.tema}</span>
              {(t.texto_literal_nuevo ?? t.texto_literal_anterior) && (
                <blockquote className="mt-0.5 border-l-2 border-slate-300 pl-2 text-[11px] text-slate-500">
                  «{t.texto_literal_nuevo ?? t.texto_literal_anterior}»
                </blockquote>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** El guidance de cada métrica trimestre a trimestre.
 *
 *  Es el motivo de que el esquema sea fijo: con campos que cambian cada vez,
 *  esta tabla no se puede construir y lo que queda son informes sueltos. */
function SerieEnElTiempo({ series }: { series: SerieGuidance[] }) {
  const conVarios = series.filter((s) => s.puntos.length > 1)
  if (conVarios.length === 0) return null
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4">
      <h3 className="text-sm font-semibold text-slate-800">
        El guidance a lo largo del tiempo
      </h3>
      <p className="mt-1 text-xs text-slate-500">
        Cada trimestre tiene exactamente los mismos campos, que es lo que permite
        leerlos como una serie en vez de como análisis sueltos.
      </p>
      <div className="mt-3 space-y-4">
        {conVarios.map((s) => (
          <div key={`${s.metrica}|${s.periodo}`}>
            <div className="text-xs font-medium text-slate-700">
              {etiqueta(s.metrica, { mayuscula: true })} <span className="text-slate-400">· {s.periodo}</span>
            </div>
            <ul className="mt-1 space-y-0.5 text-sm">
              {s.puntos.map((p, i) => (
                <li key={i} className="flex flex-wrap items-baseline gap-2">
                  <span className="w-24 text-xs tabular-nums text-slate-400">
                    {fmtFecha(p.filed_at)}
                  </span>
                  <span className="tabular-nums text-slate-900">
                    {rango(p.valor_bajo, p.valor_alto, p.unidad)}
                  </span>
                  {p.cita_verificada === false && (
                    <span className="text-[10px] text-red-700">cita sin verificar</span>
                  )}
                  <EnlaceSEC url={p.source_url}>
                    <span className="text-[10px]">{p.form_type}</span>
                  </EnlaceSEC>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  )
}

/** Lo que se ve de un análisis: el recién hecho o uno guardado. */
type Analisis = Pick<AnalisisResponse, 'extraccion' | 'comparacion' | 'disclaimer'>

/** Un análisis ya guardado, con su comparación si la tiene. */
function guardado(h: EarningsHistorial | null, accession: string): Analisis | null {
  const extraccion = h?.extracciones.find((e) => e.accession_no === accession)
  if (!h || !extraccion) return null
  const comparacion = h.comparaciones.find((c) => c.accession_no === accession) ?? null
  return { extraccion, comparacion, disclaimer: h.disclaimer }
}

/** El reporte ya analizado con el que se puede comparar este y aún no se ha
 *  comparado: `null` si no hay ninguno, si ya es el de su comparación o si la
 *  lista dice que hay que volver a analizarlo. */
function porComparar(d: EarningsDisponibles | null, h: EarningsHistorial | null, accession: string) {
  const anterior = h?.extracciones.find((e) => e.accession_no === accession)?.comparable_con ?? null
  if (!anterior || d?.filings.some((f) => f.accession_no === anterior.accession_no && !f.analizado)) return null
  const hecha = h?.comparaciones.find((c) => c.accession_no === accession)
  return hecha?.contra?.accession_no === anterior.accession_no ? null : anterior
}

/** Los reportes de la SEC y, detrás, los analizados que ya no salen en su lista
 *  (trae los ocho últimos, y los 8-K la llenan en unos meses). */
function reportes(d: EarningsDisponibles | null, h: EarningsHistorial | null): FilingRef[] {
  const lista = d?.filings ?? []
  const deAntes = (h?.extracciones ?? []).filter((e) => !lista.some((f) => f.accession_no === e.accession_no))
  return [
    ...lista,
    ...deAntes.map((e) => ({ type: e.form_type, filed_at: e.filed_at, accession_no: e.accession_no, url: e.source_url, analizado: e.analizado !== false })),
  ]
}

function CifrasDeCoste({ c }: { c: CosteEstimado['coste'] }) {
  return (
    <>
      <div>
        <dt className="text-[10px] uppercase tracking-wide text-sky-700">Tokens de entrada</dt>
        <dd className="tabular-nums text-sky-900">{fmtNum(c.tokens_entrada, 0)}</dd>
      </div>
      <div>
        <dt className="text-[10px] uppercase tracking-wide text-sky-700">Coste estimado</dt>
        <dd className="tabular-nums text-sky-900">{fmtDinero(c.usd_estimado, 'USD', 3)}</dd>
      </div>
    </>
  )
}

export function EarningsPage() {
  // La empresa de la lista que se ve.
  const [symbol, setSymbol] = useState('')
  const [entrada, setEntrada] = useState('')
  const [disponibles, setDisponibles] = useState<EarningsDisponibles | null>(null)
  const [historial, setHistorial] = useState<EarningsHistorial | null>(null)
  const [coste, setCoste] = useState<CosteEstimado | null>(null)
  const [costeComparar, setCosteComparar] = useState<CosteDeComparar | null>(null)
  const [resultado, setResultado] = useState<Analisis | null>(null)
  const [cargando, setCargando] = useState(false)
  const [calculando, setCalculando] = useState<string | null>(null)
  // El análisis de pago en curso, con su empresa: tarda decenas de segundos y se
  // puede mirar otra mientras, pero no lanzar otro.
  const [gastando, setGastando] = useState<{ symbol: string; accession: string; que: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  // Lo que acabó de una empresa que ya no es la que se ve: está pagado, así que
  // se dice en vez de descartarlo en silencio.
  const [aviso, setAviso] = useState<{ symbol: string; texto: string } | null>(null)
  // La empresa elegida y el turno de la última lista o coste pedidos. Las
  // respuestas escribían en la pantalla sin mirar si seguía siendo la suya: con
  // ACME analizándose y OTRA elegida, al acabar salía la lista de ACME bajo la
  // caja de OTRA, y el siguiente «Ver qué costaría» pedía un reporte de ACME a
  // OTRA (24 dic).
  const vigente = useRef('')
  const turno = useRef(0)
  // La extracción la hace la IA. Con la IA apagada la pantalla no lo decía (la
  // barra lateral, que a 390 px ni se ve, era el único aviso) y «Ver qué
  // costaría» acababa en «Error HTTP 500» (revisión 12, visual). Como en
  // Noticias: sin estado conocido no se ofrece, y el motivo se dice arriba.
  const { status: llm, error: errorIa } = useLlmEstado()
  const iaEncendida = llm?.configured === true
  const sinIa = iaEncendida
    ? null
    : llm
      ? 'La extracción la hace la IA, y la capa de IA está desactivada: sin ANTHROPIC_API_KEY no se analiza ningún reporte ni se estima su coste.'
      : errorIa
        ? `La extracción la hace la IA, y no se pudo comprobar si está encendida (${errorIa}): mientras tanto no se ofrece analizar.`
        : null

  const cargar = useCallback(async (s: string) => {
    vigente.current = s
    const mio = ++turno.current
    setCargando(true)
    setCalculando(null)
    setError(null)
    setCoste(null)
    setCosteComparar(null)
    setResultado(null)
    setAviso((a) => (a?.symbol === s ? null : a))
    // Cada una por su lado: con EDGAR caído, o una empresa que ya no está en la
    // SEC, los análisis guardados (y pagados) se siguen pudiendo leer.
    const [d, h] = await Promise.allSettled([api.earningsDisponibles(s), api.earningsHistorial(s)])
    if (mio !== turno.current) return
    setDisponibles(d.status === 'fulfilled' ? d.value : null)
    setHistorial(h.status === 'fulfilled' ? h.value : null)
    setSymbol(s)
    // Otra vez: mientras cargaba seguía en pantalla la lista de antes, con su «Ver
    // análisis». El de ACME, abierto entonces, se quedaba bajo «Reportes de OTRA». El
    // de esta misma empresa no se toca: puede ser uno recién pagado que acaba de llegar.
    setResultado((r) => (r?.extraccion.symbol === s ? r : null))
    const fallo = [d, h].find((r) => r.status === 'rejected')
    if (fallo) setError(mensajeDeError(fallo.reason))
    setCargando(false)
  }, [])

  /** Un coste, antes de gastar: el de analizar un reporte o el de comparar dos. */
  const calcular = async <T,>(accession: string, pedir: () => Promise<T>, guardar: (dato: T) => void) => {
    const mio = ++turno.current
    setCalculando(accession)
    setError(null)
    setCoste(null)
    setCosteComparar(null)
    try {
      const dato = await pedir()
      if (mio === turno.current) guardar(dato)
    } catch (e) {
      if (mio === turno.current) setError(mensajeDeError(e))
    } finally {
      if (mio === turno.current) setCalculando(null)
    }
  }
  const verCoste = (accession: string) => calcular(accession, () => api.earningsCoste(symbol, accession), setCoste)
  const verCosteDeComparar = (accession: string) =>
    calcular(accession, () => api.costeDeComparar(symbol, accession), setCosteComparar)

  /** Una llamada de pago, de la empresa `de` aunque mientras se elija otra. */
  const gastar = async (de: string, accession: string, que: string, pedir: () => Promise<Analisis | null>) => {
    setGastando({ symbol: de, accession, que })
    setError(null)
    try {
      const r = await pedir()
      if (vigente.current !== de) {
        setAviso({ symbol: de, texto: `${que} de ${de} ha terminado y se ha guardado: elige ${de} y pulsa «Ver análisis».` })
        return
      }
      setResultado(r)
      setCoste((c) => (c?.filing.accession_no === accession ? null : c))
      setCosteComparar((c) => (c?.actual.accession_no === accession ? null : c))
      // Está pagado y guardado: la fila no lo vuelve a ofrecer aunque la lista de la
      // SEC no se pueda recargar. Cada una por su lado, como en `cargar`: con las dos a
      // una, EDGAR caído se llevaba también el historial y su «Ver análisis».
      setDisponibles(
        (d) => d && { ...d, filings: d.filings.map((f) => (f.accession_no === accession ? { ...f, analizado: true } : f)) },
      )
      const [h, d] = await Promise.allSettled([api.earningsHistorial(de), api.earningsDisponibles(de)])
      if (vigente.current !== de) return
      if (h.status === 'fulfilled') setHistorial(h.value)
      if (d.status === 'fulfilled') setDisponibles(d.value)
      const fallo = [h, d].find((r) => r.status === 'rejected')
      if (fallo) setError(`${que} se ha guardado, pero la pantalla no se pudo actualizar entera: ${mensajeDeError(fallo.reason)}`)
    } catch (e) {
      if (vigente.current === de) setError(mensajeDeError(e))
      else setAviso({ symbol: de, texto: `${que} de ${de} ha fallado: ${mensajeDeError(e)}` })
    } finally {
      setGastando(null)
    }
  }
  const analizar = (de: string, accession: string) =>
    gastar(de, accession, 'El análisis', () => api.analizarEarnings(de, { accession_no: accession, comparar: true }))
  const comparar = (de: string, accession: string) =>
    gastar(de, accession, 'La comparación', async () => {
      const comparacion = await api.compararEarnings(de, accession)
      if (!comparacion.disponible) throw new Error(comparacion.nota)
      const previo = guardado(historial, accession)
      return previo && { ...previo, comparacion }
    })

  const filas = reportes(disponibles, historial)
  const comparacion = resultado?.comparacion
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold text-slate-800">
        Reportes trimestrales
      </h1>
      <p className="text-xs leading-relaxed text-slate-500">
        Extrae guidance, riesgos y temas del 10-Q/10-K y los compara con el
        reporte anterior que hayas analizado. <strong>Son hechos citados del documento, no
        recomendaciones</strong>: el esquema de salida no tiene ningún campo donde
        quepa una. Cada dato lleva la frase que lo respalda, y esa frase se busca
        en el original.
      </p>
      {sinIa && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-900">
          {sinIa} La lista de reportes de la SEC y los ya analizados se consultan igual.
        </p>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <form
          onSubmit={(e) => {
            e.preventDefault()
            const s = entrada.trim().toUpperCase()
            if (s) void cargar(s)
          }}
          className="flex flex-wrap items-center gap-2"
        >
          <input
            value={entrada}
            onChange={(e) => setEntrada(e.target.value)}
            placeholder="AAPL"
            className="w-36 rounded-lg border border-slate-300 px-3 py-1.5 text-sm uppercase focus:border-sky-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={cargando}
            className="rounded-lg bg-slate-900 px-4 py-1.5 text-sm font-medium text-white disabled:opacity-50"
          >
            {cargando ? 'Cargando…' : 'Ver reportes'}
          </button>
          {error && <span className="text-sm text-red-600">{error}</span>}
        </form>

        <AtajosWatchlist
          actual={symbol}
          elegir={(s) => {
            setEntrada(s)
            void cargar(s)
          }}
        />
      </section>

      {gastando && (
        <p role="status" className="text-xs text-slate-500">
          {gastando.que} de {gastando.symbol} está en marcha: tarda unas decenas de segundos.
        </p>
      )}
      {aviso && (
        <p role="status" className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900">
          {aviso.texto}
        </p>
      )}

      {disponibles && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-900">
          {disponibles.limitacion_transcripciones}
        </p>
      )}
      {(disponibles || filas.length > 0) && (
        <section className="rounded-xl border border-slate-200 bg-white p-4">
          <h2 className="text-sm font-semibold text-slate-700">Reportes de {symbol}</h2>
          <ul className="mt-2 divide-y divide-slate-100">
            {filas.map((f) => {
              const analisis = guardado(historial, f.accession_no)
              const abierto = resultado?.extraccion.accession_no === f.accession_no
              const anterior = porComparar(disponibles, historial, f.accession_no)
              const calculandoEste = calculando === f.accession_no
              const sinCoste = cargando || calculando !== null || !iaEncendida
              const porQue = sinIa ?? (iaEncendida ? undefined : 'Comprobando si la IA está encendida…')
              return (
                <li key={f.accession_no} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm">
                  <span className="w-14 font-medium text-slate-800">{f.type}</span>
                  <span className="w-24 tabular-nums text-slate-500">{fmtFecha(f.filed_at)}</span>
                  <EnlaceSEC url={f.url}>
                    <span className="text-xs">SEC</span>
                  </EnlaceSEC>
                  {f.analizado && (
                    <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] text-emerald-700">
                      analizado
                    </span>
                  )}
                  {/* Está pagado y guardado: se relee sin gastar nada, también con la
                      IA apagada. La fila decía «analizado» y no había nada que pulsar
                      (24 dic). */}
                  {analisis && (
                    <button
                      onClick={() => setResultado(abierto ? null : analisis)}
                      className="text-xs text-sky-700 hover:underline"
                    >
                      {abierto ? 'Ocultar análisis' : 'Ver análisis'}
                    </button>
                  )}
                  {f.analizado && anterior && (
                    <button
                      onClick={() => void verCosteDeComparar(f.accession_no)}
                      disabled={sinCoste}
                      title={porQue ?? `Con el ${anterior.form_type} del ${fmtFecha(anterior.filed_at)}, también analizado.`}
                      className="text-xs text-sky-700 hover:underline disabled:opacity-50"
                    >
                      {calculandoEste ? 'Calculando…' : 'Comparar con el anterior'}
                    </button>
                  )}
                  {!f.analizado && (
                    <button
                      onClick={() => void verCoste(f.accession_no)}
                      disabled={sinCoste}
                      title={porQue}
                      className="text-xs text-sky-700 hover:underline disabled:opacity-50"
                    >
                      {calculandoEste ? 'Calculando…' : 'Ver qué costaría'}
                    </button>
                  )}
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {/* El LLM no se llama solo: primero el coste, luego el botón. */}
      {coste && (
        <section className="rounded-xl border border-sky-200 bg-sky-50 p-4">
          <h3 className="text-sm font-semibold text-sky-900">
            Antes de gastar: {coste.symbol}, {coste.filing.type} del {fmtFecha(coste.filing.filed_at)}
          </h3>
          <dl className="mt-2 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
            <CifrasDeCoste c={coste.coste} />
            <div>
              <dt className="text-[10px] uppercase tracking-wide text-sky-700">
                Secciones
              </dt>
              <dd className="text-xs text-sky-900">
                {Object.values(coste.secciones)
                  .map((s) => s.etiqueta)
                  .join(', ') || 'ninguna'}
              </dd>
            </div>
          </dl>
          {coste.secciones_ausentes.length > 0 && (
            <p className="mt-2 text-xs text-sky-800">
              No se localizaron: {coste.secciones_ausentes.join(', ')}. Se analiza
              lo que hay, y lo que falta queda dicho.
            </p>
          )}
          <p className="mt-2 text-[11px] text-sky-800">{coste.coste.nota}</p>
          <button
            onClick={() => void analizar(coste.symbol, coste.filing.accession_no)}
            disabled={gastando !== null || !coste.presupuesto.cabe}
            className="mt-3 rounded-lg bg-sky-800 px-4 py-1.5 text-sm font-medium text-white disabled:opacity-50"
          >
            {gastando?.accession === coste.filing.accession_no ? 'Analizando…' : 'Analizar este reporte'}
          </button>
        </section>
      )}
      {costeComparar && (
        <section className="rounded-xl border border-sky-200 bg-sky-50 p-4">
          <h3 className="text-sm font-semibold text-sky-900">
            Antes de gastar: {costeComparar.symbol}, comparar el {costeComparar.actual.form_type} del{' '}
            {fmtFecha(costeComparar.actual.filed_at)} con el {costeComparar.contra.form_type} del{' '}
            {fmtFecha(costeComparar.contra.filed_at)}
          </h3>
          <dl className="mt-2 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
            <CifrasDeCoste c={costeComparar.coste} />
          </dl>
          <p className="mt-2 text-[11px] text-sky-800">
            {costeComparar.coste.nota} Se comparan los dos análisis guardados: no se vuelve a leer ningún documento.
          </p>
          <button
            onClick={() => void comparar(costeComparar.symbol, costeComparar.actual.accession_no)}
            disabled={gastando !== null}
            className="mt-3 rounded-lg bg-sky-800 px-4 py-1.5 text-sm font-medium text-white disabled:opacity-50"
          >
            {gastando?.accession === costeComparar.actual.accession_no ? 'Comparando…' : 'Comparar estos dos reportes'}
          </button>
        </section>
      )}

      {resultado && (
        <>
          <FichaTrimestre e={resultado.extraccion} />
          {comparacion &&
            (comparacion.disponible ? (
              <FichaComparacion c={comparacion} />
            ) : (
              <p className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-500">
                {comparacion.nota}
              </p>
            ))}
          <p className="text-[11px] leading-relaxed text-slate-400">
            {resultado.disclaimer}
          </p>
        </>
      )}

      {historial && historial.trimestres > 0 && (
        <SerieEnElTiempo series={historial.serie_guidance} />
      )}
    </div>
  )
}
