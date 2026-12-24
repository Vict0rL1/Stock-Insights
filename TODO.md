# Lo que falta

Lo hecho y su porqué está en `docs/HISTORIAL.md`; cómo funciona cada cosa, en `docs/`.

## Solo lo puedes hacer tú

Hace falta tu ordenador, tus claves o tu criterio.

- [ ] **Pasar `./start.sh validar` con tus claves** y mirar cada FAIL y cada UNKNOWN. Yahoo ya se
      contrastó con datos reales (24 dic 2026: cotización, histórico, múltiplos, opciones, ETF,
      desdoblamientos y tipos de cambio); **EDGAR, FRED, Finnhub y Twelve Data, no**: se
      programaron sin acceso a ellas.
- [ ] **Mirar con tus claves lo que `validar` no mira.** EDGAR: «Ver qué costaría» en un 8-K de AAPL
      (con la clave de Anthropic; contar no gasta) tiene que dar el coste y la sección «Comunicado
      de resultados»; si dice que no encuentra el anexo EX-99.1, el índice del filing no tiene el
      formato supuesto. Finnhub: en qué moneda da la capitalización de un ADR (PDD, BABA) y si su
      calendario escribe BRK.B y trae empresas de Toronto. Twelve Data: si resta los dividendos; el
      cierre de Verizon del 1 abr 2019 tiene que salir a 59,09.
- [ ] **Contrastar dos o tres empresas con tu bróker y con su último 10-K**: precio, PER, márgenes,
      deuda neta, caja, capex y acciones en circulación (las de la portada; si la acción se desdobló
      después, multiplicadas, y la pantalla lo dice). En los trimestres, el flujo operativo del
      2.º y el 3.º (se deriva de acumulados) y el 4.º (año menos nueve meses). Que haya una que
      cierre en enero (Home Depot), una de 52 o 53 semanas (Johnson & Johnson) y una que presente su
      deuda como `LongTermDebt`, a la que se le resta la parte que vence en un año.
- [ ] **Volver a ejecutar los dos backtests.** El de reglas
      (`cd backend && .venv/bin/python scripts/run_rule_backtest.py --n 110`) y el del modelo
      («Validar modelo», en Señales › Universo propio). Hasta entonces, las reglas salen «sin
      calibrar» y Señales no da probabilidad: los guardados antes del 24 dic usaban precios y
      cuentas en escalas distintas. Con clave de Twelve Data, comprueba antes lo de Verizon: parte de
      los históricos sale de ahí.
- [ ] **Regenerar las listas de empresas** (`scripts/refresh_universes.py`): son del 6 ago 2026, y el
      script no se ha podido ejecutar desde que comprueba en Yahoo qué sigue cotizando.
- [ ] **Activar los avisos por correo** (`CORREO_*` en `.env`, `./start.sh vigilancia instalar` y
      `probar`) y ver llegar el correo y el globo de escritorio, que aquí no se han podido ver.
- [ ] **Anotar tu efectivo** en Mi cartera: sin él, el coste de oportunidad no puede concluir.
- [ ] **Grabar respuestas reales** para los tests de contrato
      (`scripts/validar_con_datos_reales.py --grabar`); mientras no las haya, se saltan.

## Límites que conviene conocer

### De los datos
- **EDGAR solo cubre a quien presenta cuentas en la SEC.** Una empresa europea o canadiense sin
  cotización en EE. UU. no tiene estados financieros ni documentos.
- **Un ADR suele quedarse sin PER ni valor por acción**: sus cuentas van por acción ordinaria. En
  Valoración se puede, escribiendo tú las acciones en la escala del ADR. Si no se puede comprobar
  que lo sea (falta la capitalización del perfil, o viene en otra moneda), salen con un aviso.
- **Sin festivos ni medias sesiones.** La app no tiene el calendario de la bolsa: un festivo se
  vigila como un día más, y el resumen puede contar como «sin vigilar» horas sin mercado.
- **De cada ETF solo se conocen los ~10 mayores valores.** El solapamiento es una cota inferior.
- **Sin intradía.** Barras diarias o semanales, de un mes a diez años.
- **Los céntimos no se convierten** (peniques de Londres, agorot, centavos de Sudáfrica): esas
  posiciones quedan fuera de los totales, y se dice.
- **Sin propiedad institucional (13F).** De los directivos se listan los formularios, sin importes.

### Del análisis
- **El ROIC usa un impuesto fijo del 21 %** (visible en pantalla).
- **La beta se mide siempre contra el SPY**, también la de una empresa canadiense o europea.
- **La volatilidad anual de una cripto sale baja**: se anualiza con 252 sesiones, y cotiza 365.
- **Los múltiplos históricos usan beneficio y patrimonio anuales**, así que la serie va a
  escalones: sirve para situar el percentil, no para compararla con un terminal profesional.
- **Sin desglose por segmento ni por cliente**: la SEC no lo da estructurado.
- **Los riesgos del informe salen de las cifras.** Competencia, regulación o gestión no; los que
  declara la empresa en sus reportes sí se extraen, con su cita, en Análisis de reportes.
- **El registro de aciertos no calcula significación.** Con pocas observaciones manda el azar.

### Del motor
- **Con patrimonio negativo, las más endeudadas puntúan como las de menos deuda** (McDonald's,
  Boeing): deuda/capital y ROE cambian de signo. La ficha y el informe ya lo dicen; quitarlos de
  la puntuación mueve la lista del día y espera la decisión de Victor.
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
- [ ] Que el Screener, el Multifactor y Señales no pierdan el resultado al entrar en una ficha y
      volver. La lista del día ya vuelve a donde estabas.
- [ ] Cotizaciones en directo por WebSocket de Finnhub.
- [ ] Revisar la accesibilidad con una herramienta (axe) en cada pantalla.
- [ ] Partir los ficheros más grandes (`routers/signals.py`, `routers/portfolio.py`,
      `TodayPage.tsx`) sin cambiar su comportamiento, y tipos comprobados en el backend.
