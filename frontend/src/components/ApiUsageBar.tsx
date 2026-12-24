import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import type { ProviderUsage } from '../api/types'
import { useLlmEstado } from '../lib/llm'
import { mensajeDeError } from '../lib/useDato'
import { etiqueta } from '../lib/etiquetas'

function windowLabel(seconds: number): string {
  if (seconds <= 60) return 'min'
  if (seconds <= 3600) return 'h'
  return 'día'
}

// Contador visible de llamadas restantes por API: con tiers gratuitos,
// saber cuánto queda es parte del flujo de trabajo, no un adorno.
export function ApiUsageBar() {
  const [usage, setUsage] = useState<ProviderUsage[]>([])
  // El contador nunca rompe la UI, pero un fallo tampoco se calla: antes, si la
  // primera consulta fallaba, la barra desaparecía sin decir nada (ítem 2.1).
  // Si ya había cifras, se quedan las últimas y se dice que lo son.
  const [errorUso, setErrorUso] = useState<string | null>(null)
  const { status: llm, error: errorIa, reintentar: reintentarIa } = useLlmEstado()
  // La barra vive en el Layout y se monta una vez: si el estado de la IA no se
  // pudo consultar al abrir la app, se vuelve a pedir con el uso, cada 30 s,
  // hasta que se sepa (revisión del 2.1).
  const iaSabida = useRef(false)
  useEffect(() => {
    iaSabida.current = llm !== null
  }, [llm])

  useEffect(() => {
    let alive = true
    const load = () => {
      api.usage().then(
        (data) => {
          if (!alive) return
          setUsage(data)
          setErrorUso(null)
        },
        (e: unknown) => alive && setErrorUso(mensajeDeError(e)),
      )
    }
    load()
    const timer = setInterval(() => {
      load()
      if (!iaSabida.current) reintentarIa()
    }, 30_000)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [reintentarIa])

  if (usage.length === 0 && !errorUso) return null
  return (
    <div
      className="flex flex-wrap items-center gap-1 text-[10px] text-slate-400"
      title={errorUso && usage.length ? `Últimas cifras conocidas: la consulta del uso falló (${errorUso}).` : undefined}
    >
      {/* `slate-400`, no `slate-300`: a 10 px daba un contraste de 1,9:1 y en el
          cajón de móvil apenas se leía (revisión del 2.12). */}
      <span className="w-full uppercase tracking-wider text-slate-400">APIs</span>
      {usage.length === 0 && errorUso && (
        <span className="rounded-full bg-amber-50 px-2 py-0.5 text-amber-800" title={errorUso}>
          uso desconocido: no se pudo consultar
        </span>
      )}
      {/* Unas cifras que no se pudieron actualizar se dicen a la vista: solo
          en el `title` parecían las de ahora (revisión del 2.1). */}
      {usage.length > 0 && errorUso && (
        <span className="rounded-full bg-amber-50 px-2 py-0.5 text-amber-800" title={errorUso}>
          últimas cifras: no se pudo actualizar
        </span>
      )}
      {usage.map((u) => (
        <span
          key={u.provider}
          title={
            u.configured
              ? `${u.used} usadas de ${u.limit} por ${windowLabel(u.window_seconds)}`
              : 'Sin API key configurada (.env)'
          }
          className={`rounded-full px-2 py-0.5 ${
            !u.configured
              ? 'bg-slate-100 text-slate-400 line-through'
              : u.remaining < u.limit * 0.2
                ? 'bg-red-50 text-red-700'
                : 'bg-slate-100 text-slate-600'
          }`}
        >
          {etiqueta(u.provider)} {u.remaining}/{u.limit}
        </span>
      ))}
      {/* Qué significa el tachado, a la vista: solo estaba en el `title`, y en
          una pantalla táctil no hay `hover` (revisión del 2.12). */}
      {usage.some((u) => !u.configured) && (
        <span className="w-full text-slate-400">Tachado: sin API key en .env.</span>
      )}
      {llm && (
        <span
          title={
            llm.configured
              ? `Capa de IA activa (${llm.model ?? 'modelo sin nombre'}). Se factura por tokens: solo corre cuando pulsas un botón de interpretación.`
              : 'Sin ANTHROPIC_API_KEY en .env. La app funciona igual; solo faltan las interpretaciones escritas.'
          }
          className={`rounded-full px-2 py-0.5 ${
            llm.configured
              ? 'bg-(--ai-bg) text-(--ai)'
              : 'bg-slate-100 text-slate-400 line-through'
          }`}
        >
          IA {llm.configured ? 'activa' : 'apagada'}
        </span>
      )}
      {!llm && errorIa && (
        <span className="rounded-full bg-amber-50 px-2 py-0.5 text-amber-800" title={`No se pudo comprobar la capa de IA: ${errorIa}. Mientras tanto no se ofrecen interpretaciones; se vuelve a comprobar cada 30 s.`}>
          IA sin comprobar
        </span>
      )}
    </div>
  )
}
