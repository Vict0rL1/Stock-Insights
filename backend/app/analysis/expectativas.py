"""Expectativas frente a realidad: la parte pura, sin base de datos ni red.

Tres preguntas, por orden:

1. **¿Se cumplió lo que se esperaba?** Métrica a métrica y fuente a fuente. El
   consenso, el guidance de la dirección, el modelo interno, las reglas de la
   tesis y lo que anote el usuario NO se mezclan nunca: cada uno tiene su propia
   lectura y su propia calibración.
2. **¿Fue mejor o peor, en conjunto?** No basta con «batió o no batió». Batir
   en ingresos con el margen por debajo y el guidance a la baja no es un buen
   trimestre: es uno MIXTO, y se dice.
3. **¿Qué le pasó a la tesis?** Cada punto vigilado queda confirmado, debilitado,
   invalidado o sin resolver.

Y una cuarta, a lo largo del tiempo: **¿acierta quien espera?** Error medio,
sesgo y qué métricas y empresas se prevén peor.

La regla anti-anticipación es la común (`punto_en_el_tiempo`) y se aplica sobre
`registrado_en`, que es la única prueba que tiene el sistema de cuándo conoció
una expectativa. Lo que la fuente dice de sí misma (`informacion_hasta`) se
guarda, pero no prueba nada.
"""

from __future__ import annotations

import re
import statistics
from datetime import date, timedelta

from app import datos, desdoblamientos
from app import punto_en_el_tiempo as pit
from app.etiquetas import etiqueta
from app.formato import fmt_cifras, fmt_fecha, fmt_frente, fmt_num, fmt_pct

# --- Métricas y tolerancias ----------------------------------------------------
#
# Dentro de la tolerancia, el resultado está «en línea». Relativa para importes
# (1 % de ingresos), absoluta para márgenes (medio punto). Son convenciones y
# viajan en cada lectura.
METRICAS = {
    "revenue": {"etiqueta": "Ingresos", "unidad": "USD", "tolerancia": ("relativo", 0.01)},
    "eps_diluted": {"etiqueta": "BPA diluido", "unidad": "USD/acción", "tolerancia": ("relativo", 0.02)},
    "gross_margin": {"etiqueta": "Margen bruto", "unidad": "fracción", "tolerancia": ("absoluto", 0.005)},
    "operating_margin": {"etiqueta": "Margen operativo", "unidad": "fracción", "tolerancia": ("absoluto", 0.005)},
    "net_income": {"etiqueta": "Beneficio neto", "unidad": "USD", "tolerancia": ("relativo", 0.03)},
    "fcf": {"etiqueta": "Flujo de caja libre", "unidad": "USD", "tolerancia": ("relativo", 0.05)},
}
TOLERANCIA_POR_DEFECTO = ("relativo", 0.02)

# Prioridad de fuentes para la lectura de CONJUNTO, métrica a métrica: la
# primera que tenga expectativa válida para esa métrica decide. Las demás se
# enseñan igual, cada una en su columna; solo no votan dos veces.
PRIORIDAD_FUENTES = ("consenso", "guidance", "usuario", "modelo_interno")

SUPERA, EN_LINEA, POR_DEBAJO = "supera", "en_linea", "por_debajo"
CUMPLE, NO_CUMPLE, DESCONOCIDO = "cumple", "no_cumple", "desconocido"

MEJORA, DETERIORO, NEUTRAL, MIXTO = "mejora_fundamental", "deterioro", "neutral", "mixto"


def _tolerancia(metrica: str) -> tuple[str, float]:
    return (METRICAS.get(metrica) or {}).get("tolerancia", TOLERANCIA_POR_DEFECTO)


OPS = {"gte": lambda v, u: v >= u, "gt": lambda v, u: v > u,
       "lte": lambda v, u: v <= u, "lt": lambda v, u: v < u}


# --- Una métrica ----------------------------------------------------------------


def comparar_metrica(exp: dict, real: float | None) -> dict:
    """Lo esperado frente a lo real. Sin real, `desconocido`: nunca un cero."""
    metrica = exp.get("metrica")
    base = {
        "metrica": metrica,
        "etiqueta": (METRICAS.get(metrica) or {}).get("etiqueta", metrica),
        "fuente_tipo": exp.get("fuente_tipo"),
        "fuente": exp.get("fuente"),
        "esperado": {k: exp.get(k) for k in ("valor", "bajo", "alto", "operador")},
        "real": real,
        "unidad": exp.get("unidad"),
    }
    real = datos.numero(real)
    if real is None:
        return {**base, "lectura": DESCONOCIDO, "motivo": "sin resultado real para esta métrica"}

    op = exp.get("operador")
    if op in OPS:
        umbral = datos.numero(exp.get("valor"))
        if umbral is None:
            return {**base, "lectura": DESCONOCIDO, "motivo": "umbral ilegible"}
        return {**base, "lectura": CUMPLE if OPS[op](real, umbral) else NO_CUMPLE,
                "distancia": round(real - umbral, 6)}

    tipo, tol = _tolerancia(metrica)
    bajo, alto, punto = (datos.numero(exp.get(k)) for k in ("bajo", "alto", "valor"))
    if punto is None and bajo is not None and alto is not None:
        if bajo <= real <= alto:
            return {**base, "lectura": EN_LINEA, "sorpresa": 0.0, "tipo_sorpresa": "dentro del rango",
                    "tolerancia": {"tipo": "rango"}}
        referencia = alto if real > alto else bajo
    else:
        referencia = punto if punto is not None else (bajo if bajo is not None else alto)
    if referencia is None:
        return {**base, "lectura": DESCONOCIDO, "motivo": "expectativa sin cifra"}

    if tipo == "relativo" and referencia > 0:
        sorpresa = real / referencia - 1
        tipo_s = "relativa"
    else:
        # Con una referencia negativa o cero, un porcentaje no significa nada
        # (batir un BPA de −0,10 con −0,05 sería «−50 %»). Se da la diferencia.
        sorpresa = real - referencia
        tipo_s = "absoluta" if tipo == "absoluto" else "absoluta (referencia no positiva)"
    umbral = tol if tipo_s != "absoluta (referencia no positiva)" else abs(referencia) * tol
    lectura = EN_LINEA if abs(sorpresa) <= umbral else SUPERA if sorpresa > 0 else POR_DEBAJO
    return {**base, "lectura": lectura, "sorpresa": round(sorpresa, 6), "tipo_sorpresa": tipo_s,
            "tolerancia": {"tipo": tipo, "valor": tol}}


# --- El evento entero --------------------------------------------------------------

# De qué trimestre es un evento. El 10-Q se publica con los resultados o semanas
# después, nunca meses antes: el trimestre ANTERIOR cae en la misma ventana desde su
# cierre (el 31 mar está a 105 días del 14 jul) y se distingue por cuándo se publicó.
MAXIMO_DESDE_EL_CIERRE_DIAS = 120
ANTICIPO_DIAS = 5
# Con el mismo periodo que el evento se admite más adelanto: la empresa publicó antes
# de la fecha prevista y el calendario no la corrigió. Medio trimestre, para que una
# etiqueta corrida (cada fuente numera los ejercicios a su manera) no cuele el anterior.
ANTICIPO_CON_EL_MISMO_PERIODO_DIAS = 45


def _dia(valor) -> date | None:
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def es_el_trimestre_del_evento(evento: dict, *, periodo: str | None, cierre, publicado) -> bool:
    """¿Es este trimestre el que publica el evento, por su cierre y su publicación?

    JPM presenta su 2026-Q2 el 14 de julio y el 10-Q llega a EDGAR en agosto. Al
    registrar esa noche se guardaban las cifras del Q1, publicadas el 1 de mayo, como
    las reales del Q2, en filas inmutables; el corte del evento pasaba a mayo y todas
    las expectativas quedaban excluidas (24 dic). Sin fecha prevista no se puede
    juzgar por fechas: solo cuenta que el periodo o el cierre sean los del evento."""
    fin, salio = _dia(cierre), _dia(publicado)
    mismo = (periodo is not None and periodo == evento.get("periodo")) or (
        fin is not None and fin == _dia(evento.get("periodo_fin")))
    prevista = _dia(evento.get("fecha_prevista"))
    if prevista is None:
        return mismo
    if fin is not None and not 0 <= (prevista - fin).days <= MAXIMO_DESDE_EL_CIERRE_DIAS:
        return False
    anticipo = ANTICIPO_CON_EL_MISMO_PERIODO_DIAS if mismo else ANTICIPO_DIAS
    return salio is not None and (prevista - salio).days <= anticipo


def reales_del_evento(evento: dict, reales: list[dict]) -> tuple[list[dict], list[dict]]:
    """(los que son de este evento, los que se registraron de otro trimestre).

    Las filas no se pueden corregir, así que los eventos a los que ya se les guardó el
    trimestre anterior se arreglan al leerlos. Sin fecha prevista no se descarta nada:
    es como se registraron."""
    if not evento.get("fecha_prevista"):
        return list(reales), []
    suyos, ajenos = [], []
    for r in reales:
        d = r.get("detalle") or {}
        es = es_el_trimestre_del_evento(evento, periodo=d.get("periodo"), cierre=d.get("periodo_fin"),
                                        publicado=r.get("publicado"))
        (suyos if es else ajenos).append(r)
    return suyos, ajenos


def corte_del_evento(evento: dict, reales: list[dict]) -> str | None:
    """Desde cuándo se CONOCE el resultado: la fecha prevista o la primera
    publicación de un dato real, lo que llegue antes."""
    fechas = [evento.get("fecha_prevista")] + [r.get("publicado") for r in reales]
    fechas = [str(f)[:10] for f in fechas if f]
    return min(fechas) if fechas else None


def validez_temporal(exp: dict, corte: str | None) -> dict:
    """¿Se registró esta expectativa ANTES de que se conociera el resultado?

    Se mira `registrado_en`, no lo que la fuente diga de sí misma. El mismo día
    del evento no basta: los resultados se publican antes de abrir o después de
    cerrar y una fecha no dice cuál.
    """
    if corte is None:
        return {"valida": True, "motivo": "evento sin fecha conocida todavía"}
    conocido = pit.disponible_en(corte, exp.get("registrado_en"))
    if conocido is False:
        return {"valida": True}
    if conocido is None:
        return {"valida": False, "motivo": f"registrada el mismo día del evento ({fmt_fecha(corte)}) o sin fecha: "
                                          "no se puede probar que fuera antes"}
    # La fecha para una persona: este motivo llega a la pantalla en el 409 de
    # «Capturar expectativas» (revisión 6).
    return {"valida": False, "motivo": f"registrada después de conocerse el resultado ({fmt_fecha(corte)})"}


# Medio trimestre: dos cierres a menos distancia son el mismo trimestre (un año de
# 52 o 53 semanas mueve el cierre unos días; el trimestre de al lado está a 13
# semanas).
MEDIO_TRIMESTRE_DIAS = 45


def periodo_distinto(exp: dict, real: dict | None) -> dict | None:
    """¿Estimó la expectativa otro trimestre que el del real con que se compara?

    Solo se puede saber cuando la expectativa dice qué trimestre estimó (el modelo
    interno guarda `trimestre_objetivo_fin`) y el real dice cuál es. Las capturas
    anteriores a la revisión 12 estimaban «el siguiente al último conocido» aunque
    el evento fuera otro, y sus filas son inmutables: se detecta al leerlas."""
    objetivo = (exp.get("detalle") or {}).get("trimestre_objetivo_fin")
    detalle_real = (real or {}).get("detalle") or {}
    try:
        estimado = date.fromisoformat(str(objetivo)[:10])
        cierre = date.fromisoformat(str(detalle_real.get("periodo_fin"))[:10])
    except ValueError:
        return None
    if abs((estimado - cierre).days) <= MEDIO_TRIMESTRE_DIAS:
        return None
    periodo = detalle_real.get("periodo")
    de = f"de {periodo}, que cierra" if periodo else "del trimestre que cierra"
    return {
        "estimado_fin": estimado.isoformat(), "real_fin": cierre.isoformat(), "real_periodo": periodo,
        "motivo": f"estimó el trimestre que cierra el {fmt_fecha(estimado)}, y el real es {de} el {fmt_fecha(cierre)}",
    }


def en_la_escala_del_real(exp: dict, real: dict | None) -> dict:
    """Una expectativa de BPA en la escala del BPA publicado.

    Si la acción se desdobla entre la captura y los resultados, el consenso guardado
    (5,50) y el BPA que se publica (0,55) hablan de acciones distintas: salía «−90 %,
    por debajo» y esa sorpresa entraba en la calibración de la fuente. La fila no se
    toca; los desdoblamientos los trae el real (`detalle.desdoblamientos`). El
    guidance está en la escala del día de su documento; lo demás, en la de su registro."""
    if exp.get("metrica") != "eps_diluted":
        return exp
    splits = ((real or {}).get("detalle") or {}).get("desdoblamientos")
    cuando = exp.get("informacion_hasta") if exp.get("fuente_tipo") == "guidance" else exp.get("registrado_en")
    # El BPA publicado no baja porque se separe una filial, y el precio sí: cuentan las
    # acciones. Con el factor del precio, Corteva «sorprendía» con 6,7 veces lo esperado.
    factor = desdoblamientos.factor_de_acciones_desde(splits, cuando)
    if factor == 1.0:
        return exp
    return {**exp, **{k: desdoblamientos.por_accion(datos.numero(exp.get(k)), factor) for k in ("valor", "bajo", "alto")},
            "desdoblamiento": desdoblamientos.describir(splits, cuando)}


def evaluar_evento(evento: dict, expectativas: list[dict], reales: list[dict], tesis: list[dict] | None = None) -> dict:
    """Lectura completa de un evento, separada por fuente."""
    reales, ajenos = reales_del_evento(evento, reales)
    corte = corte_del_evento(evento, reales)
    por_metrica_real = {}
    for r in sorted(reales, key=lambda r: str(r.get("publicado"))):
        por_metrica_real.setdefault(r["metrica"], r)  # la publicación PRIMERA manda
    guidance = (por_metrica_real.get("guidance") or {}).get("detalle") or {}

    por_fuente: dict[str, list[dict]] = {}
    excluidas = []
    for e in expectativas:
        v = validez_temporal(e, corte)
        if not v["valida"]:
            excluidas.append({"metrica": e.get("metrica"), "fuente_tipo": e.get("fuente_tipo"),
                              "fuente": e.get("fuente"), "motivo": v["motivo"]})
            continue
        if e.get("fuente_tipo") == "reglas":
            continue  # las reglas de la tesis se leen en `impacto_en_tesis`
        real = por_metrica_real.get(e.get("metrica"))
        e = en_la_escala_del_real(e, real)
        c = comparar_metrica(e, (real or {}).get("valor"))
        if e.get("desdoblamiento"):
            c["desdoblamiento"] = e["desdoblamiento"]
        otro = periodo_distinto(e, real)
        if otro is not None:
            # Las cifras se enseñan, pero no hay lectura: una estimación de otro
            # trimestre no «supera» ni queda «por debajo» de nada (revisión 12,
            # visual: el Q1 del modelo interno contra el real del Q2).
            c = {**{k: v for k, v in c.items() if k not in ("sorpresa", "tipo_sorpresa", "tolerancia", "distancia")},
                 "lectura": DESCONOCIDO, "motivo": otro["motivo"], "periodo_distinto": otro}
        por_fuente.setdefault(e["fuente_tipo"], []).append(c)

    lectura = clasificar(por_fuente, guidance.get("direccion"))
    validas_reglas = [e for e in expectativas if e.get("fuente_tipo") == "reglas"
                      and validez_temporal(e, corte)["valida"]]
    return {
        "evento": evento,
        "corte": corte,
        "por_fuente": por_fuente,
        "excluidas_por_fecha": excluidas,
        "reales": list(por_metrica_real.values()),
        # Registradas de otro trimestre: no se leen, pero se dice que están.
        "reales_de_otro_trimestre": [
            {"metrica": r.get("metrica"), "periodo": (r.get("detalle") or {}).get("periodo"),
             "publicado": r.get("publicado")} for r in ajenos],
        "guidance": guidance.get("direccion"),
        "guidance_detalle": guidance or None,
        **lectura,
        "impacto_en_tesis": impacto_en_tesis(validas_reglas, por_metrica_real, tesis or []),
        "generado_por": "app",
    }


def clasificar(por_fuente: dict[str, list[dict]], direccion_guidance: str | None) -> dict:
    """Mejora, deterioro, neutral, mixto o desconocido — con la regla escrita.

    Por cada métrica vota UNA fuente (la primera de `PRIORIDAD_FUENTES` con
    lectura conocida). Supera suma a favor; por debajo, en contra. El guidance
    a la baja cuenta en contra y al alza a favor. Si hay votos en las dos
    direcciones, el resultado es MIXTO: no se compensan.
    """
    votos: dict[str, dict] = {}
    for fuente in PRIORIDAD_FUENTES:
        for c in por_fuente.get(fuente) or []:
            if c["lectura"] != DESCONOCIDO and c["metrica"] not in votos:
                votos[c["metrica"]] = c
    a_favor = [f"{c['etiqueta']} supera ({etiqueta(c['fuente_tipo'])})" for c in votos.values() if c["lectura"] == SUPERA]
    en_contra = [f"{c['etiqueta']} por debajo ({etiqueta(c['fuente_tipo'])})" for c in votos.values() if c["lectura"] == POR_DEBAJO]
    if direccion_guidance == "sube":
        a_favor.append("guidance al alza")
    elif direccion_guidance == "baja":
        en_contra.append("guidance a la baja")
    elif direccion_guidance == "mixta":
        a_favor.append("guidance al alza en alguna métrica")
        en_contra.append("guidance a la baja en otra")

    esperadas = {c["metrica"] for lista in por_fuente.values() for c in lista}
    # Una métrica cuyo real llegó pero cuya única expectativa era de otro
    # trimestre no es «sin resultado»: es «sin expectativa comparable».
    otro_trimestre = {c["metrica"] for lista in por_fuente.values() for c in lista if c.get("periodo_distinto")}
    no_comparables = sorted(otro_trimestre - set(votos))
    sin_real = sorted(esperadas - set(votos) - otro_trimestre)
    if not votos and direccion_guidance is None:
        clasificacion = DESCONOCIDO
    elif a_favor and en_contra:
        clasificacion = MIXTO
    elif a_favor:
        clasificacion = MEJORA
    elif en_contra:
        clasificacion = DETERIORO
    else:
        clasificacion = NEUTRAL
    return {
        "clasificacion": clasificacion,
        "a_favor": a_favor,
        "en_contra": en_contra,
        "parcial": bool(sin_real or no_comparables),
        "sin_resultado": sin_real,
        "no_comparables": no_comparables,
        "regla_clasificacion": (
            "una fuente vota por métrica (consenso > guidance > usuario > modelo interno); "
            "votos en las dos direcciones = MIXTO, sin compensar"
        ),
    }


def impacto_en_tesis(reglas: list[dict], reales: dict[str, dict], tesis: list[dict]) -> list[dict]:
    """Cada punto vigilado: confirmado, debilitado, invalidado o sin resolver.

    `reglas` son expectativas con operador (lo que la tesis exige, p. ej.
    margen operativo ≥ 18 %). Debilitado = se cumple, pero el trimestre real está
    al menos un punto MÁS CERCA del umbral que el último conocido al registrarla.

    Cada punto lleva `tesis_id` y `disparador_id` (el id del punto de la tesis,
    el mismo que `tesis.disparadores[].id` del análisis). «Qué cambió» contaba dos
    veces el mismo punto cruzado: la vigilancia lo mira con el ejercicio anual y
    esto con el trimestre; y las reglas se capturan de TODAS las tesis del
    símbolo mientras la pantalla enseña la más reciente (revisión 13). Con los
    dos ids, la pantalla agrupa por punto y filtra por la tesis que enseña.
    `tesis`: [{id, descripcion, tesis_id}] de los puntos conocidos.
    """
    tesis_de = {t.get("id"): t.get("tesis_id") for t in tesis}
    salida = []
    for e in reglas:
        real = (reales.get(e.get("metrica")) or {}).get("valor")
        c = comparar_metrica(e, real)
        detalle = e.get("detalle") or {}
        estado = {"cumple": "confirmado", "no_cumple": "invalidado"}.get(c["lectura"], "sin_resolver")
        previo, umbral = datos.numero(detalle.get("valor_previo")), datos.numero(e.get("valor"))
        if estado == "confirmado" and previo is not None and umbral is not None and real is not None:
            if abs(previo - umbral) - abs(real - umbral) >= 0.01:
                estado = "debilitado"
        disparador = detalle.get("trigger_id")
        salida.append({"punto": detalle.get("descripcion") or e.get("fuente"), "metrica": e.get("metrica"),
                       "estado": estado, "real": real, "umbral": umbral, "operador": e.get("operador"),
                       "previo": previo, "disparador_id": disparador,
                       "tesis_id": detalle.get("tesis_id", tesis_de.get(disparador))})
    medidos = {e.get("detalle", {}).get("trigger_id") for e in reglas}
    for t in tesis:
        if t.get("id") not in medidos:
            salida.append({"punto": t.get("descripcion"), "metrica": None, "estado": "sin_resolver",
                           "motivo": "no se puede medir con los resultados del trimestre (p. ej. noticias o crecimiento plurianual)",
                           "disparador_id": t.get("id"), "tesis_id": t.get("tesis_id")})
    return salida


# --- Modelo interno ---------------------------------------------------------------


def _fin(q: dict) -> date | None:
    return _dia(q.get("end_date"))


def estimacion_interna(trimestres: list[dict], fin_objetivo: str) -> list[dict]:
    """Lo que la app espera de un trimestre, con su método. Determinista e ingenuo.

    - Ingresos y BPA: el mismo trimestre del año anterior × (1 + la mediana del
      crecimiento interanual de los últimos cuatro trimestres).
    - Márgenes: la media de los últimos cuatro trimestres.

    No pretende ser una previsión buena: pretende ser una vara FIJA contra la que
    medir. Su calibración dice cuánto vale.
    """
    try:
        objetivo = date.fromisoformat(fin_objetivo)
    except (TypeError, ValueError):
        return []
    previos = sorted((q for q in trimestres if _fin(q) and _fin(q) < objetivo), key=_fin)
    if not previos:
        return []

    def hace_un_ano(fin: date) -> dict | None:
        return next((q for q in reversed(previos) if 350 <= (fin - _fin(q)).days <= 380), None)

    def yoy(campo: str) -> list[float]:
        out = []
        for q in previos[-4:]:
            p = hace_un_ano(_fin(q))
            v, vp = datos.numero(q.get(campo)), datos.numero((p or {}).get(campo))
            if v is not None and vp and vp > 0:
                out.append(v / vp - 1)
        return out

    estimaciones = []
    base = hace_un_ano(objetivo)
    for campo in ("revenue", "eps_diluted"):
        crec = yoy(campo)
        vb = datos.numero((base or {}).get(campo))
        if base is None or vb is None or vb <= 0 or not crec:
            continue
        g = statistics.median(crec)
        estimaciones.append({
            "metrica": campo, "valor": round(vb * (1 + g), 6), "unidad": METRICAS[campo]["unidad"],
            "detalle": {"metodo": "mismo trimestre del año anterior × (1 + mediana del crecimiento interanual de los últimos 4 trimestres)",
                        "base": {"periodo": base.get("periodo"), "valor": vb},
                        "crecimiento_mediano": round(g, 6), "observaciones": len(crec)},
        })
    for campo, num in (("gross_margin", "gross_profit"), ("operating_margin", "operating_income")):
        margenes = [datos.numero(q.get(num)) / datos.numero(q.get("revenue"))
                    for q in previos[-4:]
                    if datos.numero(q.get(num)) is not None and datos.numero(q.get("revenue"))]
        if len(margenes) >= 2:
            estimaciones.append({
                "metrica": campo, "valor": round(sum(margenes) / len(margenes), 6), "unidad": "fracción",
                "detalle": {"metodo": f"media de los últimos {len(margenes)} trimestres",
                            "valores": [round(m, 6) for m in margenes]},
            })
    return estimaciones


# --- Guidance extraído (IA) a métricas canónicas -----------------------------------

_SINONIMOS = {
    "revenue": ("ingreso", "revenue", "ventas", "net sales", "sales"),
    "eps_diluted": ("eps", "bpa", "beneficio por acción", "earnings per share"),
    "gross_margin": ("margen bruto", "gross margin"),
    "operating_margin": ("margen operativo", "operating margin"),
}
_ORDINALES = {"primer": 1, "primero": 1, "segundo": 2, "tercer": 3, "tercero": 3, "cuarto": 4,
              "first": 1, "second": 2, "third": 3, "fourth": 4}


def metrica_canonica(texto: str | None) -> str | None:
    t = (texto or "").lower()
    if "margen" in t or "margin" in t:
        for clave in ("gross_margin", "operating_margin"):
            if any(s in t for s in _SINONIMOS[clave]):
                return clave
        return None
    for clave in ("eps_diluted", "revenue"):
        for s in _SINONIMOS[clave]:
            # Por inicio de palabra («ingreso» casa con «ingresos»); las siglas
            # cortas, enteras («eps» no debe casar con «epsilon»).
            fin = r"(\W|$)" if len(s) <= 3 else ""
            if re.search(rf"(^|\W){re.escape(s)}{fin}", t):
                return clave
    return None


def periodo_canonico(texto: str | None) -> str | None:
    """«Q3 2026», «2026 Q3», «T3 2026», «tercer trimestre de 2026» → «2026-Q3»."""
    t = (texto or "").lower()
    ano = re.search(r"(20\d\d)", t)
    if not ano:
        return None
    q = re.search(r"\b(?:q|t)\s*([1-4])\b", t) or re.search(r"\b([1-4])\s*(?:q|t)\b", t)
    if q:
        return f"{ano.group(1)}-Q{q.group(1)}"
    for palabra, n in _ORDINALES.items():
        if re.search(rf"\b{palabra}\b", t) and ("trimestre" in t or "quarter" in t):
            return f"{ano.group(1)}-Q{n}"
    return None


def valor_en_unidad(valor, unidad: str | None, metrica: str) -> float | None:
    v = datos.numero(valor)
    if v is None:
        return None
    u = (unidad or "").lower()
    if metrica in ("gross_margin", "operating_margin"):
        return v / 100 if "%" in u or v > 1 else v
    if "miles de millones" in u or "billion" in u or re.search(r"\bbn\b|\bmmm\b", u):
        return v * 1e9
    if "millones" in u or "million" in u or re.search(r"\bmm\b|\bm\b", u):
        return v * 1e6
    return v


# --- Escala del dato ------------------------------------------------------------------
#
# Un consenso o un guidance en otra escala (miles frente a unidades, céntimos
# frente a dólares, «billion» leído como «million») no es una expectativa: es un
# error de unidades que la lectura convertiría en una «sorpresa» del ±99 % y que
# envenenaría la calibración de la fuente. Antes de registrarlo se compara con el
# último trimestre conocido de la misma métrica. Las bandas son anchas a
# propósito: detectan escalas, no juzgan previsiones.
ESCALA_PLAUSIBLE = {"revenue": (0.2, 5.0), "eps_diluted": (0.02, 50.0)}


def _proporcion(ratio: float, banda: tuple[float, float]) -> str:
    """La proporción con tres cifras significativas («0,0000012 veces», no «0»), y
    frente al límite que incumple si con ellas se escribiría igual que él: un
    0,01998 decía «0,02 veces, fuera de 0,02–50» (revisión 7)."""
    limite = banda[0] if ratio < banda[0] else banda[1]
    texto = fmt_cifras(ratio)
    return fmt_frente(ratio, limite, ceros=False) if texto == fmt_num(limite, 2, ceros=False) else texto


def comprobar_escala(x: dict, trimestres: list[dict]) -> dict:
    """¿Está la cifra en la escala de lo último publicado? → `ok`, `dudosa` o
    `sin_referencia` (sin trimestre comparable, o un BPA con signo que no se
    puede comparar: un BPA que pasa de pérdida a beneficio es legítimo)."""
    metrica = x.get("metrica")
    banda = ESCALA_PLAUSIBLE.get(metrica)
    if banda is None:
        return {"estado": "sin_referencia", "motivo": "métrica sin banda de escala"}
    bajo, alto = datos.numero(x.get("bajo")), datos.numero(x.get("alto"))
    cifra = datos.numero(x.get("valor"))
    if cifra is None:
        cifra = (bajo + alto) / 2 if bajo is not None and alto is not None else (bajo if bajo is not None else alto)
    if cifra is None:
        return {"estado": "sin_referencia", "motivo": "sin cifra"}
    if metrica == "revenue" and cifra <= 0:
        return {"estado": "dudosa", "cifra": cifra, "motivo": "unos ingresos esperados no positivos no son una escala posible"}
    ref = next(((q, v) for q in reversed(trimestres) if (v := datos.numero(q.get(metrica))) is not None), None)
    if ref is None:
        return {"estado": "sin_referencia", "cifra": cifra, "motivo": "ningún trimestre publicado con esta métrica"}
    q, v = ref
    if v <= 0 or cifra <= 0:
        return {"estado": "sin_referencia", "cifra": cifra, "referencia": v, "periodo_referencia": q.get("end_date"),
                "motivo": "con pérdidas en un lado la proporción no mide escala"}
    ratio = cifra / v
    estado = "ok" if banda[0] <= ratio <= banda[1] else "dudosa"
    r = {"estado": estado, "cifra": cifra, "referencia": v, "periodo_referencia": q.get("end_date"),
         "ratio": round(ratio, 4), "banda": list(banda)}
    if estado == "dudosa":
        # Con cifras significativas: con decimales fijos, el error de escala más
        # típico (millones o miles de millones perdidos) decía «0 veces», y un BPA
        # de 0,00004, «0» (revisión 6).
        r["motivo"] = (f"{fmt_cifras(cifra, 4)} frente a {fmt_cifras(v, 4)} del trimestre "
                       f"cerrado el {fmt_fecha(q.get('end_date'))} ({_proporcion(ratio, banda)} veces, fuera de "
                       f"{fmt_num(banda[0], 2, ceros=False)}–{fmt_num(banda[1], 2, ceros=False)}): parece otra escala")
    return r


def guidance_como_expectativas(extracciones: list[dict], periodo: str) -> dict:
    """Las previsiones de la dirección para `periodo`, de extracciones ya hechas.

    Solo entran las que tienen la cita VERIFICADA en el documento. Viajan
    marcadas: las cifras las extrajo una IA; la conversión de unidades y la
    asignación a métrica y periodo las hace este código.
    """
    validas, descartadas = [], []
    for ext in extracciones:
        for g in (ext.get("datos") or {}).get("guidance") or []:
            metrica = metrica_canonica(g.get("metrica"))
            p = periodo_canonico(g.get("periodo"))
            motivo = (
                None if g.get("cita_verificada") else "cita no verificada en el documento"
            ) or (None if metrica else f"métrica no asignable: «{g.get('metrica')}»") or (
                None if p == periodo else f"periodo «{g.get('periodo')}» no es {periodo}")
            if motivo:
                descartadas.append({"metrica": g.get("metrica"), "periodo": g.get("periodo"), "motivo": motivo})
                continue
            bajo = valor_en_unidad(g.get("valor_bajo"), g.get("unidad"), metrica)
            alto = valor_en_unidad(g.get("valor_alto"), g.get("unidad"), metrica)
            if bajo is None and alto is None:
                descartadas.append({"metrica": g.get("metrica"), "periodo": g.get("periodo"), "motivo": "sin cifra"})
                continue
            validas.append({
                "metrica": metrica,
                "bajo": bajo, "alto": alto,
                "valor": bajo if bajo is not None and bajo == alto else None,
                "unidad": METRICAS[metrica]["unidad"],
                "fuente": f"{ext.get('form_type')} {ext.get('accession_no')}",
                "informacion_hasta": ext.get("filed_at"),
                "detalle": {"generado_por": "ia", "nota": "cifra extraída por IA con cita verificada; unidades y periodo asignados por código",
                            "texto_literal": g.get("texto_literal"), "unidad_original": g.get("unidad"),
                            "model": ext.get("model"), "source_url": ext.get("source_url")},
            })
    return {"expectativas": validas, "descartadas": descartadas}


# --- Calibración ---------------------------------------------------------------------


def calibrar(pares: list[dict], minimo: int = 5) -> dict:
    """¿Acierta quien espera? Por fuente, por métrica y por empresa.

    `pares`: [{symbol, metrica, fuente_tipo, esperado, real}]. `esperado` es el
    punto (o el centro del rango). El error es relativo para importes y absoluto
    para márgenes; el SESGO conserva el signo — positivo = lo real salió por
    encima de lo esperado, es decir, se esperaba de menos.
    """
    filas = []
    for p in pares:
        esp, real = datos.numero(p.get("esperado")), datos.numero(p.get("real"))
        if esp is None or real is None:
            continue
        tipo, tol = _tolerancia(p["metrica"])
        if tipo == "relativo" and esp > 0:
            err = real / esp - 1
        elif tipo == "relativo":
            continue  # error relativo sobre una base no positiva: no significa nada
        else:
            err = real - esp
        filas.append({**p, "error": err, "cerca": abs(err) <= tol})

    def resumen(grupo: list[dict]) -> dict:
        n = len(grupo)
        if not n:
            return {"n": 0}
        return {
            "n": n,
            "error_medio_abs": round(sum(abs(f["error"]) for f in grupo) / n, 6),
            "sesgo": round(sum(f["error"] for f in grupo) / n, 6),
            "cerca_pct": round(sum(f["cerca"] for f in grupo) / n, 4),
            "suficiente": n >= minimo,
        }

    por_fuente: dict[str, dict] = {}
    for fuente in sorted({f["fuente_tipo"] for f in filas}):
        de_fuente = [f for f in filas if f["fuente_tipo"] == fuente]
        metricas = {m: resumen([f for f in de_fuente if f["metrica"] == m])
                    for m in sorted({f["metrica"] for f in de_fuente})}
        empresas = {s: resumen([f for f in de_fuente if f["symbol"] == s])
                    for s in sorted({f["symbol"] for f in de_fuente})}
        por_fuente[fuente] = {
            "total": resumen(de_fuente),
            "por_metrica": metricas,
            "mejor_prevista": min(metricas, key=lambda m: metricas[m]["error_medio_abs"]) if metricas else None,
            "empresas_menos_previsibles": sorted(empresas, key=lambda s: -empresas[s]["error_medio_abs"])[:5],
            "por_empresa": empresas,
        }
    return {
        "por_fuente": por_fuente,
        "pares": len(filas),
        "nota": (
            "Cada fuente se calibra por separado: mezclar el consenso con el modelo "
            "interno daría la calibración de nadie. Con menos de "
            f"{minimo} pares, el número describe la muestra, no a la fuente."
        ),
        "definiciones": _definiciones({f["metrica"] for f in filas}),
    }


def _definiciones(metricas: set[str]) -> str:
    """Qué miden «Error medio» y «Cerca», con las tolerancias de las métricas que
    hay. La pantalla decía «Cerca 0 %» y «25 %» sin decir de qué (revisión 12,
    visual). Las tolerancias salen de `METRICAS`, las mismas que deciden «en línea»."""
    tolerancias = []
    for m in [m for m in METRICAS if m in metricas] + sorted(metricas - set(METRICAS)):
        tipo, tol = _tolerancia(m)
        cifra = fmt_pct(tol, 1, ceros=False) if tipo == "relativo" else f"{fmt_num(tol * 100, 1, ceros=False)} pp"
        tolerancias.append(f"±{cifra} en {etiqueta(m)}")
    return (
        "Error medio: la media del error sin signo, relativo en importes y BPA y en puntos en los márgenes. "
        "Cerca: la parte de los pares que cayó dentro de la tolerancia con que la lectura dice «en línea»"
        + (f" ({', '.join(tolerancias)})" if tolerancias else "")
        + "; un rango se mide desde su centro."
    )


def ventana(fecha: str, dias: int) -> tuple[str, str]:
    d = date.fromisoformat(fecha)
    return (d - timedelta(days=dias)).isoformat(), (d + timedelta(days=dias)).isoformat()
