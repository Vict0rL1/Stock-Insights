import { useEffect, useRef } from 'react'
import { REVALIDAR_TRAS_MS } from '../hooks/useListaDiaria'
import { fmtAntiguedad } from './formato'
import type { CargaConReintento } from './useDato'
import { usePintarCadaMinuto } from './usePintarCadaMinuto'

/** «hace 3 h», o `null` si lo que se ve llegó hace menos de un minuto (lo que vive
 *  una cotización en la caché del backend) o no se sabe cuándo llegó.
 *
 *  Una pantalla abierta desde las 9:35 seguía diciendo a las 14:05 «Nada urgente:
 *  todas tus posiciones siguen por encima de su límite de pérdida» con KO ya
 *  perforado: el texto se fijaba al llegar la respuesta y nada decía de cuándo era
 *  (revisión del 24 dic; en Explorar, revisión 15, H2). Avanza sola. */
export function useHaceCuanto(recibidaEn: number | null | undefined): string | null {
  usePintarCadaMinuto(typeof recibidaEn === 'number')
  if (typeof recibidaEn !== 'number' || Date.now() - recibidaEn < REVALIDAR_TRAS_MS) return null
  return fmtAntiguedad(new Date(recibidaEn))
}

interface AlVolver {
  carga: Pick<CargaConReintento<unknown>, 'estado' | 'recibidaEn' | 'pidiendo' | 'revalidar' | 'reintentar'>
  /** Cuánto tiene que tener la respuesta para volver a pedirla (ms). */
  tras?: number
}

/** Lo que hay a la vista, de cada componente que usa `useRefrescarAlVolver`. */
const aLaVista = new Set<(aMano: boolean) => void>()

/** «Volver a comprobar»: lo mismo que al volver a la pestaña, y además lo que falló.
 *  De TODO lo que hay a la vista, no solo de quien pinta el botón: en Mi cartera las
 *  alertas de precio cargan aparte, y arriba se leía «Vender KO: cotiza a 44,00» con
 *  la alerta «KO baja de 45» en 60,00 más abajo (revisión del 24 dic). */
export function volverAComprobar(): void {
  for (const pedir of aLaVista) pedir(true)
}

/** Al volver a la pestaña (o a la ventana), pide otra vez lo que tenga más de un
 *  minuto, sin vaciar la página ni apagarla: el clic con que se vuelve cae en lo que
 *  había (`revalidar`). Solo al volver: cada comprobación gasta cuota de cotizaciones,
 *  y con la pantalla a la vista ya se dice de cuándo es. */
export function useRefrescarAlVolver(cargas: AlVolver[]): void {
  const ref = useRef(cargas)
  ref.current = cargas
  useEffect(() => {
    const pedir = (aMano: boolean) => {
      for (const { carga, tras = REVALIDAR_TRAS_MS } of ref.current) {
        if (carga.pidiendo) continue
        if (typeof carga.recibidaEn === 'number' && Date.now() - carga.recibidaEn >= tras) carga.revalidar()
        else if (aMano && carga.estado === 'error') carga.reintentar()
      }
    }
    // Volver a la pestaña lanza los dos avisos: con uno basta.
    let ultima = 0
    const alVolver = () => {
      const ahora = Date.now()
      if (document.visibilityState !== 'visible' || ahora - ultima < 1000) return
      ultima = ahora
      pedir(false)
    }
    aLaVista.add(pedir)
    document.addEventListener('visibilitychange', alVolver)
    window.addEventListener('focus', alVolver)
    return () => {
      aLaVista.delete(pedir)
      document.removeEventListener('visibilitychange', alVolver)
      window.removeEventListener('focus', alVolver)
    }
  }, [])
}

/** Lo que tarda en volver a pedirse la vigilancia de tesis: se mide con las cuentas
 *  trimestrales (EDGAR), que no cambian de un minuto a otro, y con EDGAR caído cada
 *  petición paga sus reintentos. */
export const REVALIDAR_TESIS_MS = 30 * 60_000
