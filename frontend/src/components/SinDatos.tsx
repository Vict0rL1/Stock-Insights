/** Las empresas que se quedaron fuera de un cálculo y por qué, juntas las que
 *  comparten motivo: «AAPL, MSFT: Todas las fuentes fallaron…».
 *
 *  Screener, ETFs y Señales pintaban solo los símbolos y tiraban el motivo que
 *  manda el backend: «Sin fundamentales: AAPL, MSFT» se leía como que Apple no
 *  publica cuentas, y un 429 al pedir QQQ, como que no es un ETF (revisión del 24
 *  dic). */
export function SinDatos({ titulo, filas }: { titulo: string; filas: { symbol: string; reason: string }[] }) {
  if (filas.length === 0) return null
  const porMotivo = new Map<string, string[]>()
  for (const { symbol, reason } of filas) porMotivo.set(reason, [...(porMotivo.get(reason) ?? []), symbol])
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs leading-relaxed text-amber-900">
      <p className="font-medium">{titulo}</p>
      <ul className="mt-1 space-y-0.5">
        {[...porMotivo].map(([motivo, simbolos]) => (
          <li key={motivo}>
            <b>{simbolos.join(', ')}</b>: {motivo}
          </li>
        ))}
      </ul>
    </div>
  )
}
