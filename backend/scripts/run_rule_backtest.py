"""Ejecuta el backtest de reglas sobre un universo amplio y guarda el resultado.

Por qué existe además del botón de la interfaz: el endpoint acepta como mucho
15 tickers, que es el tope pensado para el formulario manual. Un backtest con 15
empresas produce pocas operaciones y un intervalo de confianza tan ancho que no
concluye nada. Aquí se puede correr sobre 40, 60 o las que quieras.

Guarda el resultado igual que el endpoint, así que al terminar la vista **Hoy**
deja de decir «sin validar» y pasa a decir si las reglas están **calibradas** o
**refutadas**.

Cada empresa se puntúa dentro de su sector, el de la lista del día de su mercado
(M10, decisión de Victor, 30 nov): con `--simbolos`, las que no están en
`--mercado` no tienen sector y no se puntúan. Un backtest guardado antes de eso
(o con «precio > media», o con la volatilidad anterior) ya no calibra nada: la
app dice «sin calibrar» y por qué hasta que se vuelve a ejecutar este script.

    cd backend
    .venv/bin/python scripts/run_rule_backtest.py                # 40 grandes del S&P 500
    .venv/bin/python scripts/run_rule_backtest.py --n 110 --anos 8  # 10 por sector
    .venv/bin/python scripts/run_rule_backtest.py --sin-divisa   # sin coste CAD→USD
    .venv/bin/python scripts/run_rule_backtest.py --simbolos AAPL,MSFT,NVDA,JNJ,PFE,MRK
    .venv/bin/python scripts/run_rule_backtest.py --mercado nasdaq --n 60

Coste de API: los estados financieros salen de EDGAR (gratis) y el histórico de
precios de Twelve Data o yfinance. Todo queda cacheado 24 h, así que repetirlo
el mismo día no vuelve a descargar nada.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import datos_de_backtest as datos_bt  # noqa: E402
from app.analysis.markets import MARKETS, load_market, sectores_de  # noqa: E402
from app.analysis.baselines import comparar  # noqa: E402
from app.analysis.experiments import (  # noqa: E402
    HoldoutBloqueado,
    abrir_holdout,
    corregir_multiples,
    historial,
    corte_fijo,
    partir_con_corte,
    registrar,
    sharpe_deflactado,
)
from app.analysis.rule_backtest import (  # noqa: E402
    rebalance_dates_mensuales,
    run_rule_backtest,
)
from app.db.engine import Base, SessionLocal, engine  # noqa: E402
from app.db.models import LlmOutput  # noqa: E402
from app.deps import get_service  # noqa: E402
from app.validacion import FALTAN_COMO_MUCHO  # noqa: E402

# Cuando lo que falta es la cuota propia (60 llamadas por minuto a Yahoo), basta con
# esperar: aquí no hay nadie delante de una pantalla.
ESPERA_DE_CUOTA_S = 30
ESPERAS = 3


def _con_paciencia(pedir, dormir=time.sleep):
    """`pedir()`, esperando si se agotó la cuota propia. Lo demás que falle, sube.

    Con las cuentas ya en la caché, el script iba más deprisa que la cuota y las
    empresas que no cabían en la ventana se quedaban fuera: la validación que enseña
    la app se medía con 72 de 110 (revisión del motor, 24 dic)."""
    for _ in range(ESPERAS):
        try:
            return pedir()
        except datos_bt.NoEntra as exc:
            if not exc.sin_cuota:
                raise
        print(f"  (cuota de llamadas agotada: se espera {ESPERA_DE_CUOTA_S} s)")
        dormir(ESPERA_DE_CUOTA_S)
    return pedir()


def _faltan_demasiadas(fallidas: int, pedidas: int) -> bool:
    """Más de una de cada tres fuera por un fallo de las fuentes (el mismo listón que
    la descarga masiva). Las que no tienen datos no cuentan: eso no se arregla
    repitiéndolo."""
    return fallidas > pedidas * FALTAN_COMO_MUCHO


def _universo_por_defecto(n: int, mercado: str = "us_sp500") -> list[str]:
    """Las primeras `n` del mercado, repartidas entre sectores.

    Se toman alternando sectores en vez de las primeras alfabéticamente: un
    backtest sobre 40 empresas del mismo sector mide ese sector, no las reglas.
    Y como cada una se puntúa dentro de su sector (M10), alternar es también lo
    que da a cada sector el máximo de pares: con 40 y once sectores, 3 o 4; con
    110, 10. Con menos de 3 con datos en una fecha, el sector queda fuera.
    """
    sectores = load_market(mercado)["sectors"]
    listas = [list(v) for v in sectores.values()]
    salida: list[str] = []
    i = 0
    while len(salida) < n and any(i < len(l) for l in listas):
        for lista in listas:
            if i < len(lista) and len(salida) < n:
                salida.append(lista[i]["symbol"])
        i += 1
    return salida


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--n", type=int, default=40, help="cuántas empresas (por defecto 40)")
    p.add_argument("--anos", type=int, default=6, help="años de histórico (por defecto 6)")
    p.add_argument("--simbolos", help="lista propia separada por comas")
    p.add_argument(
        "--mercado",
        default="us_sp500",
        choices=[k for k in MARKETS if k != "cripto"],
        help="el mercado cuyos sectores puntúan, como su lista del día (por defecto us_sp500)",
    )
    p.add_argument(
        "--cripto",
        action="store_true",
        help="valida el mercado de cripto (solo momentum, sin fundamentales)",
    )
    p.add_argument(
        "--sin-divisa",
        action="store_true",
        help="no cobrar la conversión CAD→USD (p. ej. si usas Norbert's Gambit)",
    )
    p.add_argument(
        "--hipotesis",
        default="Las reglas de compra/venta baten a comprar y mantener tras costes.",
        help="qué se está probando; queda escrito en el registro",
    )
    p.add_argument(
        "--abrir-holdout",
        metavar="CONFIRMACION",
        help=(
            'evalúa sobre el tramo reservado. Exige la frase exacta '
            '"SI, QUEMAR EL HOLDOUT" — solo la primera vez es fuera de muestra'
        ),
    )
    p.add_argument(
        "--no-guardar",
        action="store_true",
        help="solo imprimir; no alimentar las ideas de Explorar con el resultado",
    )
    args = p.parse_args()

    Base.metadata.create_all(engine)
    service = get_service()

    mercado = "cripto" if args.cripto else args.mercado
    if args.cripto:
        simbolos = [c["symbol"] for c in load_market("cripto")["companies"]]
    elif args.simbolos:
        simbolos = [s.strip().upper() for s in args.simbolos.split(",") if s.strip()]
    else:
        simbolos = _universo_por_defecto(args.n, mercado)
    solo_momentum = args.cripto
    clase = "cripto" if args.cripto else "accion"
    # El sector de la lista del día de ese mercado: el backtest puntúa igual (M10).
    sector_de = sectores_de(mercado)
    fuera_del_mercado = [s for s in simbolos if s not in sector_de]
    if fuera_del_mercado:
        print(f"Sin sector en {mercado} (no se puntúan): {', '.join(fuera_del_mercado)}")

    print(f"Universo: {len(simbolos)} empresas · {args.anos} años de histórico")
    print("Descargando (EDGAR gratis + histórico de precios). Cacheado 24 h.\n")

    universo: dict[str, dict] = {}
    sin_datos: list[str] = []
    fallidas: list[str] = []
    for i, symbol in enumerate(simbolos, start=1):
        # Cripto no tiene estados financieros que pedir: exigirlos dejaría
        # este mercado imposible de validar por construcción.
        try:
            datos_suyos = _con_paciencia(lambda s=symbol: datos_bt.leer(service, s, solo_momentum))
        except datos_bt.NoEntra as exc:
            sin_datos.append(symbol)
            if exc.fallo:
                fallidas.append(symbol)
            print(f"  [{i:3}/{len(simbolos)}] {symbol:6} fuera: {exc.motivo}{' (falló una fuente)' if exc.fallo else ''}")
            continue
        universo[symbol] = {**datos_suyos, "sector": sector_de.get(symbol)}
        print(f"  [{i:3}/{len(simbolos)}] {symbol:6} ok")
    if not args.no_guardar and _faltan_demasiadas(len(fallidas), len(simbolos)):
        # Antes de simular: mirar el resultado ya cuenta como una prueba, y con
        # --abrir-holdout lo quemaría para una parte del universo.
        print(f"\nNo se ejecuta: {len(fallidas)} de {len(simbolos)} empresas se quedan fuera por un fallo de las fuentes, "
              "y lo medido no sería el universo que has pedido. Repítelo cuando respondan (lo descargado queda en la "
              "caché) o añade --no-guardar para verlo sin que cuente como validación.")
        return 1

    if len(universo) < 3:
        print(
            f"\nSolo {len(universo)} empresas con histórico. Hacen falta 3 o más.\n"
            "Revisa que las API keys estén en .env y que quede cuota."
        )
        return 1

    # Se deja un año al final para que las operaciones abiertas al borde del
    # periodo puedan cerrarse; si no, solo contarían las que se resuelven rápido.
    fin = date.today() - timedelta(days=365)
    inicio = fin - timedelta(days=365 * args.anos)
    fechas = rebalance_dates_mensuales(inicio, fin)

    # El último tramo queda reservado y ningún experimento lo toca. Se abre
    # con una frase exacta y la apertura queda registrada para siempre: no se
    # puede impedir por código que alguien mire, pero sí que mire sin dejar
    # huella y sin saber que ha quemado el conjunto.
    with SessionLocal() as s_hist:
        previo = historial(s_hist)

    # Corte FIJO: el guardado la primera vez, o se fija ahora. Antes se partía
    # cada ventana por su cuenta y el corte se movía con los años pedidos.
    with SessionLocal() as s_corte:
        particion = partir_con_corte(fechas, corte_fijo(s_corte, fechas))
    if particion["corte"] is None:
        print(f"\n{particion['nota']}")
        return 1
    usando_holdout = False
    if args.abrir_holdout is not None:
        try:
            apertura = abrir_holdout(args.abrir_holdout, previo["veces_holdout_abierto"])
        except HoldoutBloqueado as exc:
            print(f"\n{exc}")
            return 1
        if not particion["holdout"]:
            # Antes caía a TODAS las fechas: abrir un holdout vacío acababa
            # mirando el desarrollo y registrándolo como holdout.
            print("\nEsta ventana no llega al holdout: no hay nada que abrir.")
            return 1
        fechas_uso = particion["holdout"]
        usando_holdout = True
        print(f"\n*** HOLDOUT ABIERTO ***\n{apertura['aviso']}")
    else:
        fechas_uso = particion["desarrollo"]
        if particion["suficiente"]:
            print(f"\n{particion['nota']}")

    fechas = fechas_uso
    if not fechas:
        print(f"\nCon {args.anos} años no queda ninguna fecha de desarrollo antes del holdout. Pide más (--anos).")
        return 1
    print(f"\nSimulando desde {fechas[0]} hasta {fechas[-1]} ({len(fechas)} fechas de entrada)…")
    con_divisa = not args.sin_divisa
    comun = dict(con_divisa=con_divisa, solo_momentum=solo_momentum, clase=clase)
    resultado = run_rule_backtest(universo, fechas, **comun)
    sin_filtro = run_rule_backtest(universo, fechas, exigir_tendencia=False, **comun)

    _imprimir(resultado, sin_filtro, sin_datos, con_divisa)

    # La pregunta que ordena todo lo demás: ¿bate esto a lo simple? Se compara
    # con el MISMO motor, las mismas fechas y los mismos costes.
    if resultado["n_operaciones"] > 0:
        from app.analysis.rule_backtest import costes_por_lado

        # El top del momentum se escala al universo: con "top 10" sobre 8
        # empresas, el baseline 3 selecciona a todas y deja de ser un baseline
        # distinto del 2 — dos filas idénticas no comparan nada.
        top = max(3, min(10, len(universo) // 4))
        # Índice externo: la única vara que no comparte el sesgo de supervivencia
        # del universo (las empresas que existen hoy). Si no se puede bajar, se
        # compara sin él y se dice.
        simbolo_indice = "BTC-USD" if clase == "cripto" else "SPY"
        try:
            indice = _con_paciencia(lambda: datos_bt.historico(service, simbolo_indice))
        except datos_bt.NoEntra:
            indice = None
            print(f"\n  (sin histórico de {simbolo_indice}: la comparación va sin índice externo)")
        bases = comparar(
            universo,
            fechas,
            resultado["operaciones"],
            costes_por_lado(con_divisa),
            top_momentum=top,
            referencia=indice,
        )
        _imprimir_baselines(bases)
        _imprimir_rigor(bases, previo, usando_holdout)

        # Se registra SIEMPRE, salga bien o mal: si las pruebas fallidas no se
        # anotan, el recuento sale corto y el Sharpe deflactado se infla.
        if not args.no_guardar:
            with SessionLocal() as s_reg:
                registrar(
                    s_reg,
                    hipotesis=args.hipotesis,
                    estrategia=f"reglas/{clase}",
                    parametros={
                        "anos": args.anos,
                        "n_universo": len(universo),
                        "con_divisa": con_divisa,
                        "solo_momentum": solo_momentum,
                        "top_momentum": top,
                        "mercado": mercado,
                        "version_metodo": resultado["version_metodo"],
                    },
                    desde=fechas[0].isoformat(),
                    hasta=fechas[-1].isoformat(),
                    universo=list(universo),
                    resultado=bases["tabla"]["estrategia"],
                    sharpe=_sharpe_por_periodo(bases),
                    uso_holdout=usando_holdout,
                )

    if resultado["n_operaciones"] > 0 and not args.no_guardar:
        with SessionLocal() as session:
            session.add(
                LlmOutput(
                    kind="rule_backtest",
                    content_md=json.dumps(
                        {
                            **{k: v for k, v in resultado.items() if k != "operaciones"},
                            # Sin esto, la lista diaria no lo acepta como validación.
                            "particion": {"corte": particion["corte"],
                                          "holdout_mirado": usando_holdout},
                            "mercado": mercado,
                        }
                    ),
                    model=f"reglas/{clase}/{args.anos}a",
                )
            )
            session.commit()
        print("\nGuardado. Recarga Explorar: cada idea dirá ahora si sus")
        print("reglas están validadas o refutadas, en vez de «sin validar».")
    return 0


def _sharpe_por_periodo(bases: dict) -> float | None:
    """Sharpe mensual sin anualizar: es la unidad que usa el DSR."""
    import math

    fila = bases["tabla"]["estrategia"]
    if fila.get("sharpe") is None:
        return None
    return round(fila["sharpe"] / math.sqrt(12), 4)


def _imprimir_rigor(bases: dict, previo: dict, usando_holdout: bool) -> None:
    """Cuántas veces has mirado, y qué queda en pie después de descontarlo."""
    linea = "═" * 78
    print(f"\n{linea}\nRIGOR: ¿CUÁNTAS VECES HAS MIRADO?\n{linea}")

    n_pruebas = previo["n_pruebas"] + 1
    print(f"  Pruebas registradas (incluida esta): {n_pruebas}")
    if previo["veces_holdout_abierto"]:
        print(f"  Holdout abierto antes: {previo['veces_holdout_abierto']} vez/veces")

    # Sharpe deflactado sobre los retornos de la estrategia.
    retornos = bases.get("_retornos_estrategia") or []
    if retornos:
        dsr = sharpe_deflactado(
            retornos, n_pruebas=n_pruebas, sharpes_probados=previo["sharpes"] or None
        )
        if dsr.get("suficiente"):
            print(f"\n  Sharpe observado (mensual)  {dsr['sharpe_observado']:+.4f}")
            print(f"  Umbral por haber mirado     {dsr['sharpe_umbral']:+.4f}")
            print(f"  Sharpe deflactado (DSR)     {dsr['dsr']:.3f}"
                  f"   {'HALLAZGO' if dsr['es_hallazgo'] else 'NO llega a hallazgo'}")
            print(f"\n  {dsr['nota']}")

    # Corrección por comparaciones múltiples sobre los tres baselines.
    pvalores = {}
    for clave, c in bases["comparaciones"].items():
        if c.get("suficiente") and c.get("prob_supera") is not None:
            p = 2 * min(c["prob_supera"], 1 - c["prob_supera"])
            pvalores[clave] = round(min(1.0, p), 4)
    if pvalores:
        corr = corregir_multiples(pvalores)
        print(f"\n  Comparaciones múltiples ({corr['n']} baselines, alfa {corr['alfa']}):")
        for clave, p in pvalores.items():
            print(
                f"    {clave:22} p={p:.4f}"
                f"   Bonferroni {'pasa' if corr['bonferroni'][clave] else 'NO'}"
                f"   Benjamini-Hochberg {'pasa' if corr['benjamini_hochberg'][clave] else 'NO'}"
            )
        print(f"\n  {corr['nota']}")

    if not usando_holdout:
        print(
            "\n  El tramo final sigue reservado y sin mirar. Cuando creas que has "
            "terminado de ajustar, ábrelo UNA vez con --abrir-holdout: ese será "
            "el único resultado realmente fuera de muestra que vas a tener."
        )


def _imprimir_baselines(b: dict) -> None:
    """La tabla comparativa y el veredicto, sin adornos."""
    linea = "═" * 78
    print(f"\n{linea}\nCONTRA LOS BASELINES\n{linea}")
    print(f"  {'':22} {'Retorno':>9} {'Volat.':>8} {'Sharpe':>7} {'Máx.caída':>10}"
          f" {'Rotación':>9} {'Costes':>7} {'Expos.':>7}")
    etiquetas = {
        "estrategia": "TU ESTRATEGIA",
        "comprar_y_mantener": "1· Comprar y mantener",
        "equiponderada": "2· Equiponderada",
        "momentum_12m": "3· Momentum 12 meses",
        "indice_referencia": "4· Índice externo",
    }
    for clave, etiqueta in etiquetas.items():
        f = b["tabla"].get(clave) or {}
        num = lambda v, s="": "—" if v is None else f"{v:{s}}"  # noqa: E731
        print(
            f"  {etiqueta:22} {num(f.get('cagr_pct'), '+8.2f'):>9}"
            f" {num(f.get('vol_pct'), '7.1f'):>8}"
            f" {num(f.get('sharpe'), '6.2f'):>7}"
            f" {num(f.get('max_drawdown_pct'), '9.1f'):>10}"
            f" {num(f.get('rotacion_media'), '8.2f'):>9}"
            f" {num(f.get('costes_pagados_pct'), '6.1f'):>7}"
            f" {num(f.get('exposicion_media_pct'), '5.0f'):>6}%"
        )
    if b["operaciones_sin_representar"]:
        print(f"\n  {b['operaciones_sin_representar']} operaciones de la última señal quedan fuera de TU ESTRATEGIA: "
              "se compran cuando la comparación ya ha acabado.")

    print("\n  Diferencia anual frente a cada baseline (bootstrap por bloques):")
    for clave, c in b["comparaciones"].items():
        if not c.get("suficiente"):
            print(f"    {etiquetas[clave]:22} muestra insuficiente para un intervalo")
            continue
        marca = "SÍ" if c["distinguible_del_azar"] else "no"
        print(
            f"    {etiquetas[clave]:22} {c['diferencia_anual_pct']:+7.2f} %"
            f"   IC95 [{c['ic95'][0]:+.2f}, {c['ic95'][1]:+.2f}]"
            f"   ¿fuera del azar? {marca}"
        )

    print(f"\n{linea}\nVEREDICTO FRENTE A LO SIMPLE\n{linea}")
    print(f"  {b['veredicto']}")
    print(f"\n  {b['metodologia']}")


def _imprimir(r: dict, sin_filtro: dict, sin_datos: list[str], con_divisa: bool) -> None:
    linea = "─" * 66
    print(f"\n{linea}\nRESULTADO\n{linea}")
    if r["n_operaciones"] == 0:
        print(r.get("nota", "Ninguna operación cumplió las condiciones."))
        return

    pct = lambda v: "—" if v is None else f"{v:+.2f} %"  # noqa: E731
    print(f"  Operaciones simuladas   {r['n_operaciones']}")
    print(f"  Tasa de acierto         {r['tasa_acierto'] * 100:.0f} %"
          f"  (IC 95 %: {r['tasa_acierto_ic'][0] * 100:.0f}–{r['tasa_acierto_ic'][1] * 100:.0f} %)")
    print(f"  Esperanza por operación {pct(r['esperanza_pct'])}   (neta de costes)")
    print(f"  Comprar a ciegas daba   {pct(r['referencia_pct'])}")
    print(f"  Ventaja de las reglas   {pct(r['ventaja_pct'])}")
    print(f"  Media ganadora          {pct(r['media_ganadora_pct'])}")
    print(f"  Media perdedora         {pct(r['media_perdedora_pct'])}")
    print(f"  Peor racha perdedora    {r['racha_perdedora']} seguidas")
    salidas = r["salidas"]
    print(f"  Cómo terminaron         {salidas['objetivo']} objetivo · "
          f"{salidas['stop']} stop · {salidas['plazo']} plazo")
    print(f"  Coste aplicado          {r['coste_total_por_operacion_pct']} % por operación"
          f"{' (incluye divisa CAD→USD)' if con_divisa else ' (sin divisa)'}")
    puntuacion = r.get("puntuacion") or {}
    if puntuacion.get("sectores"):
        descartes = r.get("descartes") or {}
        print(f"  Puntuación              dentro de cada sector, como la lista del día "
              f"({len(puntuacion['sectores'])} sectores; {descartes.get('sector_pequeno', 0)} "
              "veces una empresa en un sector con menos de 3)")
    if sin_filtro["n_operaciones"] > 0:
        print(f"  Sin filtro de tendencia {sin_filtro['n_operaciones']} operaciones, "
              f"esperanza {pct(sin_filtro.get('esperanza_pct'))}")
    d = r.get("distribucion") or {}
    if d.get("n"):
        print("\n  Distribución del resultado (percentiles reales, no supuestos):")
        print(f"    bajista (p10) {pct(d['p10']):>9}   una de cada diez fue peor")
        print(f"    base   (p50)  {pct(d['mediana']):>9}   la operación corriente")
        print(f"    alcista (p90) {pct(d['p90']):>9}   una de cada diez fue mejor")

    v = r.get("ventanas") or {}
    if v.get("ventanas"):
        print("\n  Por ventanas (¿la ventaja es estable o sale de un tramo?):")
        for w in v["ventanas"]:
            print(f"    {w['desde']} → {w['hasta']}  n={w['n']:<4} "
                  f"esperanza {pct(w['esperanza_pct']):>9}  aciertos {w['tasa_acierto']*100:.0f} %")
        print(f"    {v['nota']}")

    dc = r.get("desglose_costes") or {}
    if dc.get("por_lado"):
        partes = " + ".join(f"{k} {v}" for k, v in dc["por_lado"].items())
        print(f"\n  Costes por lado: {partes} = {dc['total_por_lado_pct']} %")

    if sin_datos:
        print(f"  Sin datos               {len(sin_datos)}: {', '.join(sin_datos[:8])}"
              f"{'…' if len(sin_datos) > 8 else ''}")

    print(f"\n{linea}\nVEREDICTO\n{linea}")
    from app.routers.signals import _rule_verdict

    print(_rule_verdict(r, sin_filtro))
    print(f"\n{r['sesgo_supervivencia']}")


if __name__ == "__main__":
    raise SystemExit(main())
