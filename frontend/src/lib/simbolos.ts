/**
 * Finnhub puede mandar en `related` varios tickers separados por comas
 * («AAPL,MSFT»), o una cadena vacía. La API valida un solo ticker por campo,
 * así que mandar `related` tal cual convertía «¿Por qué importa?» en un 422.
 * Se manda el primero; si no hay ninguno, `null`.
 */
export function primerSimbolo(texto: string | null | undefined): string | null {
  return (texto ?? '').split(',').map((s) => s.trim()).find(Boolean) ?? null
}

/**
 * El ticker con la clase de acción como la escribe Yahoo: «BRK.B» → «BRK-B». Para
 * comparar: la lista del día dice BRK.B, y buscar BRK-B, como se anota en la cartera,
 * contestaba que Berkshire no está en el S&P 500 (revisión del 24 dic). Solo A y B,
 * como `con_guion` del backend: tras un punto, otra cosa es una bolsa (SHEL.L, T.TO).
 */
export function conGuion(symbol: string): string {
  return symbol.trim().toUpperCase().replace(/^([A-Z]{1,5})\.([AB])$/, '$1-$2')
}

/**
 * Los tickers de una lista escrita a mano, en mayúsculas, sin repetir y hasta
 * `max`; los que no caben, aparte, para decirlo. Antes un `.slice(0, 4)` los
 * descartaba sin avisar: con «VOO, QQQ, VTI» de valor inicial y tres más
 * tecleados, TOTX desaparecía y la pantalla no lo nombraba (revisión 12,
 * visual). Un repetido no ocupa sitio: dejaría fuera a otro distinto.
 */
export function listaDeSimbolos(texto: string, max: number): { simbolos: string[]; descartados: string[] } {
  const todos = [...new Set(texto.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean))]
  return { simbolos: todos.slice(0, max), descartados: todos.slice(max) }
}
