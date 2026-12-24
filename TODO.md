# Lo que falta

Lo hecho y su porqué está en `docs/HISTORIAL.md`; cómo funciona cada cosa, en `docs/`.

## Solo lo puedes hacer tú

Hace falta tu ordenador, tus claves o tu criterio.

- [ ] **Pasar `./start.sh validar` con tus claves** y mirar cada FAIL y cada UNKNOWN. Yahoo ya se
      contrastó con datos reales (24 dic 2026: cotización, histórico, múltiplos, opciones, ETF,
      desdoblamientos y tipos de cambio); **EDGAR, FRED, Finnhub y Twelve Data, no**: se
      programaron sin acceso a ellas.
- [ ] **Contrastar dos o tres empresas con tu bróker y con su último 10-K**: precio, PER, márgenes,
      deuda neta, caja, capex y acciones en circulación. En los trimestres, el flujo operativo del
      2.º y el 3.º (se deriva de acumulados) y el 4.º (año menos nueve meses).
- [ ] **Volver a ejecutar el backtest de reglas**
      (`cd backend && .venv/bin/python scripts/run_rule_backtest.py --n 110`). Hasta entonces las
      reglas salen «sin calibrar»: los guardados antes del 30 nov medían otra cosa.
- [ ] **Activar los avisos por correo** (`CORREO_*` en `.env`, `./start.sh vigilancia instalar` y
      `probar`) y ver llegar el correo y el globo de escritorio, que aquí no se han podido ver.
- [ ] **Anotar tu efectivo** en Mi cartera: sin él, el coste de oportunidad no puede concluir.
- [ ] **Grabar respuestas reales** para los tests de contrato
      (`scripts/validar_con_datos_reales.py --grabar`); mientras no las haya, se saltan.

## Límites que conviene conocer

### De los datos
- **EDGAR solo cubre a quien presenta cuentas en la SEC.** Una empresa europea o canadiense sin
  cotización en EE. UU. no tiene estados financieros ni documentos.
- **De cada ETF solo se conocen los ~10 mayores valores.** El solapamiento es una cota inferior.
- **Sin intradía.** Barras diarias o semanales, de un mes a diez años.
- **Los céntimos no se convierten** (peniques de Londres, agorot, centavos de Sudáfrica): esas
  posiciones quedan fuera de los totales, y se dice.
- **Sin propiedad institucional (13F).** De los directivos se listan los formularios, sin importes.

### Del análisis
- **El ROIC usa un impuesto fijo del 21 %** (visible en pantalla).
- **La beta se mide siempre contra el SPY**, también la de una empresa canadiense o europea.
- **Los múltiplos históricos usan beneficio y patrimonio anuales**, así que la serie va a
  escalones: sirve para situar el percentil, no para compararla con un terminal profesional.
- **Sin desglose por segmento ni por cliente**: la SEC no lo da estructurado.
- **Los riesgos del informe salen de las cifras.** Competencia, regulación o gestión no; los que
  declara la empresa en sus reportes sí se extraen, con su cita, en Análisis de reportes.
- **El registro de aciertos no calcula significación.** Con pocas observaciones manda el azar.

### Del motor
- **Las reglas son razonables, no están demostradas** hasta que el backtest diga algo.
- **Sesgo de supervivencia**: el universo son empresas que existen hoy.
- **El sentimiento no está validado.** Solo entra en Señales, si marcas la casilla; nunca en la
  lista del día ni en el backtest.

## Mejoras pendientes

- [ ] Editar una tesis, y escribirla al anotar la compra (la API ya la admite).
- [ ] Varias listas de seguimiento, con notas.
- [ ] Exportar la cartera y las tesis.
- [ ] Una vista de qué ha cambiado en todas tus posiciones a la vez.
- [ ] Anotar a mano lo que esperas de unos resultados (la API ya lo admite).
- [ ] Guardar tus propios filtros del screener.
- [ ] Cotizaciones en directo por WebSocket de Finnhub.
- [ ] Revisar la accesibilidad con una herramienta (axe) en cada pantalla.
- [ ] Partir los ficheros más grandes (`routers/signals.py`, `routers/portfolio.py`,
      `TodayPage.tsx`) sin cambiar su comportamiento, y tipos comprobados en el backend.
