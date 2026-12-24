"""El coste de oportunidad con datos reales: efectivo, cartera y lecturas congeladas.

El motor (`analysis/coste_de_oportunidad.py`) es puro. Aquí se le dan sus
entradas, sin inventar ninguna:

- el **efectivo** que el usuario anotó (el saldo vigente de cada moneda,
  convertida); sin anotación, desconocido;
- el **tamaño máximo** de la idea, del dimensionador de siempre, con la cartera
  abierta y la confianza de la idea como entrada declarada;
- de cada **posición**: su última lectura CONGELADA (acción, tesis, valoración,
  confianza) —no se reanaliza toda la cartera cada vez—, su contribución al
  riesgo, su correlación con la idea, su plusvalía y cuánto lleva en cartera.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import datos
from app import punto_en_el_tiempo as pit
from app import snapshots as sn
from app.analysis import coste_de_oportunidad as motor
from app.analysis import fx, portfolio_risk
from app.analysis.rule_backtest import costes_por_lado
from app.analysis.sizing import (
    MAX_POR_POSICION_PCT,
    aviso_cartera_parcial,
    correlacion,
    dimensionar,
    efecto_cartera_parcial,
)
from app.db.models import CashBalance, DecisionSnapshot
from app.etiquetas import etiqueta
from app.formato import fmt_fecha, plural


def _ultimas_anotaciones(session: Session, ahora: datetime) -> list[CashBalance]:
    """La anotación VIGENTE de cada moneda en `ahora`.

    Cuenta solo lo que ya se sabía en `ahora`: un saldo fechado antes Y anotado
    antes. Antes bastaba la fecha del saldo, y un efectivo anotado hoy con fecha
    del 1 de septiembre aparecía en una reconstrucción del 12, cuando aún no se
    había escrito (auditoría del 19 oct); y lo que no se podía probar (`None`)
    contaba como sabido.

    Entre las que cuentan, manda el saldo MÁS RECIENTE (`as_of`), no la última
    fila: anotar después un saldo antiguo, para la historia, no tapa el de hoy.
    Con el mismo `as_of`, la anotada después corrige a la anterior. Son pocas
    filas: se filtran aquí, con el punto en el tiempo, en vez de en SQL.
    """
    filas = session.execute(select(CashBalance)).scalars().all()
    vigente: dict[str, tuple] = {}
    for c in filas:
        if not (pit.disponible_en(c.as_of, ahora) is True and pit.disponible_en(c.registrado_en, ahora) is True):
            continue
        orden = (pit.marca(c.as_of)[0], pit.marca(c.registrado_en)[0], c.id)
        if c.moneda not in vigente or orden > vigente[c.moneda][0]:
            vigente[c.moneda] = (orden, c)
    return [c for _, c in vigente.values()]


def _tipo_en(serie: list, ahora: datetime, moneda: str | None = None) -> dict | None:
    """El último tipo de la serie que ya se conocía en `ahora`, con su fecha.

    Antes se cogía el último de la serie, fuera de cuando fuera: 130 CAD
    anotados el 11 de septiembre, a 1,30, valían 100 USD; recalculado el 12 con
    la serie ya descargada hasta el 14 (1,50), 86,67 USD (auditoría del 19 oct).
    Un tipo fechado el mismo día de una decisión con hora no se conocía salvo
    prueba (`punto_en_el_tiempo`): FRED lo publica después.

    Con `moneda`, el tipo elegido pasa el detector de inversión
    (`fx.comprobar_banda`, que lanza `fx.SinTipo`), como el tipo de hoy en
    `fx.tipo_desde_observaciones`: la serie solo comprueba su mediana, y un
    último punto de 13 en vez de 1,30 convertía la posición a 10 USD sin aviso
    (revisión de 2f8d84b)."""
    disponibles = pit.filtrar(sorted(serie or []), lambda p: p[0], ahora)["disponibles"]
    utiles = [(fecha, tipo) for fecha, tipo in disponibles if datos.precio(tipo) is not None]
    if not utiles:
        return None
    fecha, tipo = utiles[-1]
    if moneda is not None:
        fx.comprobar_banda(moneda, tipo)
    dias = pit.antiguedad_dias(fecha, ahora)
    return {"por_usd": tipo, "fecha": fecha.isoformat(), "dias": dias, "fresco": dias <= fx.DIAS_FRESCO}


SIN_ANOTAR = "no hay efectivo anotado"


def efectivo_usd(session: Session, ctx: dict, ahora: datetime) -> dict:
    """{usd, estado, detalle}. Una moneda sin tipo de cambio conocido en `ahora`
    deja el total DESCONOCIDO; con un tipo de más de `fx.DIAS_FRESCO` días se
    convierte igual, como en la cartera, pero el estado es «viejo» y se dice."""
    ultimas = _ultimas_anotaciones(session, ahora)
    if not ultimas:
        return {"usd": None, "estado": "desconocido", "motivo": SIN_ANOTAR}
    total, detalle, viejos = 0.0, [], []
    for c in ultimas:
        tipo = None
        # Cero en cualquier moneda son cero dólares: unos CAD puestos a 0 (la pantalla
        # no deja borrar un saldo) sin tipo de cambio dejaban en «desconocido» también
        # los 10.000 USD, y la cartera se medía como invertida del todo (24 dic).
        if c.moneda == "USD" or c.importe == 0:
            usd = c.importe
        else:
            serie = ctx.get("fx_series", {}).get(c.moneda) or []
            try:
                tipo = _tipo_en(serie, ahora, c.moneda)
            except fx.SinTipo as exc:
                return {"usd": None, "estado": "desconocido", "motivo": f"efectivo en {c.moneda}: {exc}"}
            if tipo is None:
                motivo = (f"efectivo en {c.moneda} sin tipo de cambio conocido a esa fecha (la serie empieza "
                          "después): no se supone 1:1") if serie else (
                          f"efectivo en {c.moneda} sin tipo de cambio: no se supone 1:1")
                return {"usd": None, "estado": "desconocido", "motivo": motivo}
            usd = c.importe / tipo["por_usd"]
            if not tipo["fresco"]:
                viejos.append(f"{c.moneda}, del {fmt_fecha(tipo['fecha'])}")
        total += usd
        detalle.append({"moneda": c.moneda, "importe": c.importe, "usd": round(usd, 2),
                        "as_of": sn.iso_utc(c.as_of),
                        **({"tipo_por_usd": tipo["por_usd"], "tipo_fecha": tipo["fecha"],
                            "tipo_fresco": tipo["fresco"]} if tipo else {})})
    salida = {"usd": round(total, 2), "estado": "viejo" if viejos else "valido", "detalle": detalle}
    if viejos:
        salida["motivo"] = (f"tipo de cambio de más de {fx.DIAS_FRESCO} días ({'; '.join(viejos)}): "
                            "se convierte con él y se dice")
    return salida


def efectivo_con_cambio(session: Session, service, ahora: datetime) -> dict:
    """`efectivo_usd` para quien no tiene ya el contexto de cartera (la lista de Hoy).

    Solo pide tipos de cambio si hay efectivo en otra moneda: con todo en dólares
    no cuesta ninguna llamada. Es la misma conversión que usa el coste de
    oportunidad, para que la misma idea no salga con dos tamaños.
    """
    from app.routers.portfolio import _fx_completo

    monedas = {c.moneda for c in _ultimas_anotaciones(session, ahora) if c.importe} - {fx.BASE}
    fx_series = _fx_completo(service, monedas, ahora=ahora)[1] if monedas else {}
    return efectivo_usd(session, {"fx_series": fx_series}, ahora)


def _lectura_congelada(session: Session, symbol: str, ahora: datetime) -> dict:
    """La última lectura de análisis de una posición que ya existía en `ahora`,
    tal como se congeló.

    Se filtra ANTES de elegir la más reciente: antes se cogía la más reciente y,
    si era posterior a `ahora`, se devolvía nada, así que una reconstrucción
    del 12 con una lectura del 15 en la base salía «sin lectura» aunque hubiera
    una válida del 10 (auditoría del 19 oct), como hace `anterior_comparable`."""
    filas = session.execute(
        select(DecisionSnapshot)
        .where(DecisionSnapshot.symbol == symbol, DecisionSnapshot.origen.like(f"{sn.ORIGEN_ANALISIS}:%"))
        .order_by(DecisionSnapshot.creado_en.desc(), DecisionSnapshot.id.desc())
    ).scalars()
    snap = next((s for s in filas if pit.disponible_en(s.creado_en, ahora) is True), None)
    if snap is None:
        return {}
    a = (snap.contexto or {}).get("analisis") or {}
    return {
        "accion": snap.accion,
        "tesis": (a.get("tesis") or {}).get("estado"),
        "valoracion": valoracion_de(a),
        "confianza": (a.get("confianza") or {}).get("nivel"),
        "lectura_de": sn.iso_utc(snap.creado_en),
    }


def valoracion_de(analisis: dict) -> str | None:
    inv = ((analisis.get("valoracion") or {}).get("dcf_inverso") or {}).get("crecimiento_implicito")
    crec = (analisis.get("fundamentales") or {}).get("crecimiento_5a") or {}
    historico = crec.get("fcf_cagr") if crec.get("fcf_cagr") is not None else crec.get("revenue_cagr")
    return motor.lectura_de_valoracion(inv, historico)


def _pct(fraccion) -> float | None:
    v = datos.numero(fraccion)
    return v * 100 if v is not None else None


# Cuánto se mira hacia atrás para decir si dos cosas se mueven juntas AHORA. Del
# calendario y no 252 sesiones: en criptomonedas, que cotizan a diario, eran ocho meses.
VENTANA_DE_CORRELACION = timedelta(days=365)


def correlaciones_por_fecha(series: dict[str, list]) -> dict[tuple[str, str], float]:
    """La matriz del tope por correlación, cada pareja sobre las fechas que comparte.

    Se quitaban las fechas y se casaban los retornos por posición en la lista. La serie
    de la idea es de hace unas horas y la de la cartera puede ser de hace días: con UNA
    sesión de desfase, NVDA y QQQ pasaban de 0,74 a −0,12, el grupo desaparecía y el
    tamaño máximo saltaba del 1,3 % al 10 %, con «todos los límites aplicados». Entre
    Nueva York y Toronto bastaban los festivos: RY y RY.TO, 0,55 en vez de 0,93 (24 dic).
    Por pareja y no con las fechas comunes a todas: una posición con poco histórico
    dejaría a las demás sin medir. Con menos de 20 retornos comunes no hay medida, y
    `dimensionar` lo dice.

    La misma para «se mueve con X» en el coste de oportunidad: medida aparte y con
    décadas, dos que solo se mueven juntas este último año daban 0,09 en el texto y 1,0
    en el tope, y NVDA-QQQ, 0,62 en vez de 0,74 (24 dic)."""
    precios = {s: {d: v for d, v in serie if datos.precio(v) is not None} for s, serie in series.items()}
    simbolos = sorted(precios)
    salida = {}
    for i, a in enumerate(simbolos):
        for b in simbolos[i + 1:]:
            comunes = sorted(precios[a].keys() & precios[b].keys())
            fechas = [d for d in comunes if d >= comunes[-1] - VENTANA_DE_CORRELACION]
            ra, rb = ([p[y] / p[x] - 1 for x, y in zip(fechas, fechas[1:])] for p in (precios[a], precios[b]))
            c = correlacion(ra, rb)
            if c is not None:
                salida[(a, b)] = round(c, 3)
    return salida


def evaluar(
    session: Session,
    analisis: dict,
    ctx: dict,
    serie_candidata: list | None,
    ahora: datetime,
    tipo_impositivo: float | None = None,
) -> dict:
    symbol = analisis["symbol"]
    decision = analisis.get("decision") or {}
    efectivo = efectivo_usd(session, ctx, ahora)
    # Con posiciones abiertas sin valorar (sin precio, sin moneda o sin tipo),
    # el efectivo no se suma, como en Hoy (`signals._cartera_actual`, base
    # «invertido_parcial»): sumarlo a una parte de la cartera inventa una
    # liquidez que no existe y afloja los topes. Con una posición de 100.000 USD
    # sin cotización y 1.000 de efectivo, la ficha decía «Hay efectivo (100 %)»
    # y no nombraba la posición (revisión 5).
    fuera = [x for x in ctx.get("sin_peso") or [] if x["symbol"] != symbol]
    nombres = "; ".join(f"{x['symbol']}, {x['motivo']}" for x in fuera[:5])
    parcial = bool(fuera) and efectivo["usd"] is not None
    if parcial:
        efectivo = {**efectivo, "usd": None, "estado": "desconocido", "motivo": (
            f"el efectivo anotado no se suma: {len(fuera)} "
            f"{plural(len(fuera), 'posición abierta no se pudo valorar', 'posiciones abiertas no se pudieron valorar')} "
            f"({nombres}), y sumarlo a una parte de la cartera inventaría una liquidez que no existe")}
    invertido = ctx.get("total_usd") or 0.0
    capital = invertido + (efectivo["usd"] or 0.0)

    posiciones = [p for p in ctx["posiciones"] if p.get("peso") is not None and p["symbol"] != symbol]
    # Con el efectivo conocido, los pesos son sobre el capital TOTAL. Sin él,
    # sobre lo invertido: pesos más altos, topes más estrictos — el error va
    # hacia el lado prudente y se dice. Salvo con posiciones sin valorar: esas
    # no cuentan en los topes por sector y correlación, que se aflojan, y el
    # veredicto lo dice más abajo (revisión 6).
    for p in posiciones:
        p["peso_capital"] = p["valor_usd"] / capital if capital else None

    contrib = portfolio_risk.contribucion_al_riesgo(posiciones, ctx["series"], mercado=ctx.get("mercado"))
    por_contrib = {x["symbol"]: x for x in contrib.get("posiciones") or []}

    vol_anual = None
    vol_d = datos.numero((analisis.get("mercado") or {}).get("vol_diaria_pct"))
    if vol_d is not None:
        vol_anual = vol_d * (252 ** 0.5)
    correlaciones = correlaciones_por_fecha(
        {**ctx["series"], **({symbol: serie_candidata} if serie_candidata else {})})
    tamano = None
    peso_bruto = ((decision.get("levels") or {}).get("peso_bruto_pct"))
    sizing = None
    if decision.get("action") == "comprar" and peso_bruto:
        sizing = dimensionar(
            [{"symbol": symbol, "sector": analisis.get("sector"), "peso_bruto_pct": peso_bruto,
              "vol_anual_pct": vol_anual, "confianza": (analisis.get("confianza") or {}).get("nivel")}],
            correlaciones=correlaciones,
            cartera=[{"symbol": p["symbol"], "sector": p.get("sector"),
                      "peso_pct": (p["peso_capital"] if efectivo["usd"] is not None else p["peso"]) * 100,
                      "vol_anual_pct": _pct((por_contrib.get(p["symbol"]) or {}).get("volatilidad"))}
                     for p in posiciones],
            base_cartera="capital" if efectivo["usd"] is not None else "invertido_parcial" if parcial else "invertido",
            parcial=bool(fuera),
        )
        tamano = (sizing["pesos"].get(symbol) or 0.0) / 100

    candidata = {
        "symbol": symbol, "accion": decision.get("action"),
        "tesis": (analisis.get("tesis") or {}).get("estado"),
        "valoracion": valoracion_de(analisis),
        "confianza": (analisis.get("confianza") or {}).get("nivel"),
        "riesgo_por_peso": (analisis.get("riesgo") or {}).get("riesgo_por_peso"),
        "escenarios": decision.get("escenarios"),
    }
    comparables = []
    for p in posiciones:
        lectura = _lectura_congelada(session, p["symbol"], ahora)
        c = por_contrib.get(p["symbol"]) or {}
        abierta = pit.marca(p.get("abierta_desde"))
        comparables.append({
            "symbol": p["symbol"], "peso": p["peso_capital"] if efectivo["usd"] is not None else p["peso"],
            "precio": p.get("precio"), "coste_medio": p.get("coste_medio"),
            "contribucion": c.get("contribucion"), "riesgo_por_peso": c.get("riesgo_por_peso"),
            "correlacion_con_candidata": correlaciones.get(tuple(sorted((p["symbol"], symbol)))),
            "dias_en_cartera": (ahora - abierta[0]).days if abierta and abierta[1] else None,
            **lectura,
        })
    moneda_c = ((analisis.get("mercado") or {}).get("precio") or {}).get("moneda")
    resultado = motor.evaluar(
        candidata, comparables,
        tamano_maximo=tamano,
        efectivo=(efectivo["usd"] / capital) if efectivo["usd"] is not None and capital else None,
        coste_por_lado_pct=costes_por_lado(con_divisa=moneda_c not in (None, "USD")),
        tipo_impositivo=tipo_impositivo,
        max_posicion=MAX_POR_POSICION_PCT / 100,
        recortes=(sizing or {}).get("recortes"),
        # Anotado pero sin tipo a esa fecha, o con uno viejo: el veredicto lo dice.
        # Sin anotar y con posiciones sin valorar, «Anota tu efectivo» no llevaba
        # a nada: anotado tampoco se sumaría (revisión 9).
        aviso_efectivo=(
            efectivo.get("motivo") if efectivo["estado"] != "valido" and efectivo.get("motivo") != SIN_ANOTAR
            else (f"aunque lo anotaras no se sumaría mientras {len(fuera)} "
                  f"{plural(len(fuera), 'posición abierta siga sin valorar', 'posiciones abiertas sigan sin valorar')}")
            if fuera and efectivo.get("motivo") == SIN_ANOTAR else None
        ),
    )
    resultado["efectivo"] = efectivo
    resultado["sizing"] = {k: (sizing or {}).get(k) for k in ("controles", "recortes", "todos_los_limites_aplicados")}
    if fuera and sizing is not None:
        # Las posiciones sin valorar se nombran haya efectivo o no: sin efectivo
        # anotado el veredicto solo pedía «Anota tu efectivo», y con un tipo de
        # cambio rechazado un «no cabe» pasaba a un 6,3 % sin decir por qué
        # (revisión 6). Solo si hubo tamaño (una «evitar» hablaba de un tamaño que
        # no se calculó; revisión 7), y con la MISMA frase que el `aviso_cartera`
        # de Hoy, que seguía afirmando «tu concentración real es mayor» (revisión 8).
        hay_valoradas = any(p["symbol"] != symbol for p in posiciones)
        aviso = aviso_cartera_parcial(len(fuera), nombres, hay_valoradas)
        resultado["sizing"]["aviso_cartera"] = aviso
        # Con el efectivo ya desconocido por ellas, su lista ya está en el motivo:
        # no se repite (revisión 7).
        cuantas = plural(len(fuera), "Esa posición abierta sin valorar", "Esas posiciones abiertas sin valorar")
        en_veredicto = f"{cuantas} {efecto_cartera_parcial(len(fuera), hay_valoradas)}" if parcial else aviso
        # Pegada al paréntesis del efectivo que las nombra, delante de «Si no
        # tuvieras nada, se revisaría primero AAA (lista de abajo).»: detrás,
        # «Esa posición abierta sin valorar» se leía como si fuera AAA, que tiene
        # precio y peso en la tabla (revisión 11).
        motivo = resultado["veredicto"].get("motivo", "")
        quien = resultado["veredicto"].get("si_no_hubiera_efectivo")
        cola = motor.frase_si_no_hubiera(quien) if quien else ""
        if cola and motivo.endswith(cola):
            motivo = motivo.removesuffix(cola)
        else:
            cola = ""
        resultado["veredicto"] = {**resultado["veredicto"], "motivo": f"{motivo} {en_veredicto}".strip() + cola}
    # Un tope que no se pudo aplicar llega a la ficha, como en el panel de Hoy y
    # con su forma: con una posición sin histórico, la correlación quedaba sin
    # comprobar y el veredicto decía «Hay efectivo… no hace falta vender nada» sin
    # más (revisión 7; RC1: «un límite no aplicado se ve en pantalla»). Sin
    # ninguna pareja posible (la cartera vacía, o nada valorado) no hay nada que
    # comprobar: toda compra de un usuario nuevo avisaba de «0 de 0 parejas»
    # (revisión 8). Ese control lo marca ya el dimensionador (`no_aplica`), y no
    # se deduce aquí de `parejas_posibles`; la ficha lo dice aparte, «no aplica»,
    # no en el veredicto (decisión de Victor, 30 nov). Van al final, para que
    # «Esa posición…» siga al paréntesis del efectivo que la nombra.
    sin_aplicar = [c for c in (sizing or {}).get("controles") or []
                   if not c.get("aplicado") and not c.get("no_aplica") and c.get("motivo")]
    if sin_aplicar:
        topes = " ".join(f"Tope por {etiqueta(c['limite'])}. {c['motivo']}" for c in sin_aplicar)
        resultado["veredicto"] = {**resultado["veredicto"],
                                  "motivo": f"{resultado['veredicto'].get('motivo', '')} {topes}".strip()}
    resultado["impuestos"] = ({"tipo": tipo_impositivo} if tipo_impositivo is not None
                              else {"tipo": None, "nota": "tipo impositivo no indicado: los impuestos son DESCONOCIDOS, no cero"})
    resultado["huella"] = f"{resultado['veredicto']['accion']}:{resultado['veredicto'].get('revisar')}"
    return resultado
