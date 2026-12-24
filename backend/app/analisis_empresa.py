"""El análisis de UNA empresa, tal como el sistema lo ve ahora, listo para congelar.

Es la pieza que hacen falta para contestar tres de las cuatro preguntas de esta
fase: «¿qué cambió desde la última vez?», «¿por qué el sistema decidió esto?» y
«¿qué sabía el sistema aquel día?». Las tres exigen lo mismo: un documento con
TODO lo que entró en la decisión, cada cifra con su fuente y su fecha, que se
pueda guardar y comparar.

No calcula nada nuevo. Reúne lo que la app ya calcula —el precio y su estado,
los estados financieros de EDGAR con su linaje, el DCF inverso, la tesis y sus
puntos de invalidación, la señal y la decisión del motor— en una forma fija y
versionada (`ESQUEMA`). Si una pieza falla, su sección queda en `desconocido` o
`error` con el motivo, y el resto sigue: un análisis incompleto que lo dice es
útil; uno que rellena huecos no lo es.

Tres reglas:

1. **Cero LLM.** Todo lo que hay aquí es determinista. Si algún día entra
   contenido generado por IA, irá marcado (`generado_por: "ia"`) y fuera de la
   huella material.
2. **Nada sin marca de tiempo.** Cada bloque dice cuándo se publicó lo que
   contiene (`publicado`) y cuándo lo obtuvo el sistema (`obtenido_en`). Con
   eso, `punto_en_el_tiempo` puede comprobar después que nada era posterior.
3. **Nada se descarga de más.** Las noticias y la señal salen de lo que ya hay;
   lo que no está, no está, y se dice.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import datos, desdoblamientos
from app import punto_en_el_tiempo as pit
from app.analysis import calidad_beneficios, confianza, thesis_watch
from app.analysis.decision import clase_del_simbolo, decide
from app.analysis.fundamentals import (
    SALTO_DE_ACCIONES,
    deuda_total,
    derive_ratio_series,
    free_cash_flow,
    growth_summary,
    mismo_trimestre_un_ano_antes,
    nota_deuda_parcial,
    partida,
)
from app.analysis.reverse_dcf import curva_de_crecimiento_implicito
from app.analysis.signal import FAVORABLE_MIN, UNFAVORABLE_MAX
from app.analysis.valuation import PERFIL_DE_OTRA_FECHA, SIN_PERFIL, base_de_acciones
from app.db.models import Instrument, Thesis, ThesisTrigger
from app.etiquetas import etiqueta
from app.formato import fmt_pct, plural
from app.instrumentos import buscar_instrumento
from app.providers.base import DataNotFoundError
from app.providers.router import TODAS_FALLARON, AllProvidersFailedError
from app.registro import log
from app.simbolos import con_guion

# Versión de la FORMA del documento. Cambia si cambian sus claves; dos
# análisis con esquemas distintos no se comparan como si fueran lo mismo.
ESQUEMA = 2

# Supuestos del DCF inverso que se congelan con el análisis. Hoy valen lo mismo
# que el escenario base del módulo de valoración, pero son SUYOS a propósito
# (decisión de Victor, 24 nov): unirlos haría que retocar los supuestos del
# módulo cambiara en silencio el crecimiento implícito, y con él decisiones y
# comparaciones con instantáneas viejas. El crecimiento implícito no es un dato
# de la empresa, es una función de estos supuestos, y por eso viajan.
DESCUENTO_BASE = 0.09
TERMINAL_BASE = 0.025
ANOS_DCF = 5

DIAS_RESULTADOS = 7     # «presenta resultados pronto»: la misma ventana que /today
DIAS_NOTICIAS = 14
MAX_NOTICIAS = 10
MAX_CUERPO_TESIS = 4000

VALIDO, DESCONOCIDO, VIEJO, ERROR = "valido", "desconocido", "viejo", "error"


# --- Utilidades ---------------------------------------------------------------


def _iso(valor) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return (valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)).isoformat()
    return str(valor)


def _traer(service, tipo: str, **kw) -> tuple[dict | None, str | None]:
    """(payload, motivo del fallo). Nunca lanza: una sección rota no tumba el resto."""
    try:
        return service.get(tipo, **kw), None
    except (DataNotFoundError, AllProvidersFailedError) as exc:
        return None, str(exc)[:200]
    except Exception as exc:  # noqa: BLE001 — se aísla por sección y se registra
        log("dato").exception("análisis: fallo inesperado al pedir %s", tipo)
        return None, f"{type(exc).__name__}: {exc}"[:200]


def _partida(periodo: dict, campo: str, obtenido_en: str | None) -> dict:
    return partida(periodo, campo, obtenido_en)


def _metrica(valor, unidad: str, metodo: str, entradas: dict) -> dict:
    """Una métrica DERIVADA: nunca sin sus entradas. Si falta una, es None."""
    return {
        "valor": None if valor is None else round(valor, 6),
        "unidad": unidad,
        "metodo": metodo,
        "entradas": entradas,
        "estado": VALIDO if valor is not None else DESCONOCIDO,
    }


def _cociente(a: dict, b: dict) -> float | None:
    va, vb = a.get("valor"), b.get("valor")
    if va is None or vb is None or vb == 0:
        return None
    return va / vb


def _crecimiento(nuevo: dict, viejo: dict) -> float | None:
    vn, vv = nuevo.get("valor"), viejo.get("valor")
    if vn is None or vv is None or vv <= 0:
        # Crecer «desde» cero o desde negativo no es un porcentaje: es otra cosa.
        return None
    return vn / vv - 1


# --- Secciones ----------------------------------------------------------------


def barras_de_hoy(service, symbol: str, historia: dict | None, barras: list[dict],
                   cotizacion: float | None) -> tuple[list[dict], bool]:
    """(las barras en la escala de acciones de hoy, si no se sabe que lo estén).

    El histórico vive 6 horas y la cotización un minuto: abierta la ficha a las 8:00 de
    Nueva York y otra vez tras abrir un 10×1, el precio era 90, su media de 200 sesiones
    830, y la app sugería «Reducir» lo que Inicio decía mantener (revisión de las
    costuras, 24 dic). Sin poder comprobarlo, solo se duda si la cotización y el último
    cierre se separan como en un desdoblamiento."""
    from app.contexto_cartera import desdoblamientos_desde

    bajado = (historia or {}).get("fetched_at") or (historia or {}).get("as_of")
    if not barras or not bajado:
        return barras, False
    consulta = desdoblamientos_desde(service, symbol, bajado)
    factor = desdoblamientos.factor_desde(consulta.splits, bajado)
    if factor != 1.0:
        barras = [{**b, **{c: desdoblamientos.por_accion(datos.numero(b[c]), factor)
                           for c in ("open", "high", "low", "close", "close_sin_dividendos") if b.get(c) is not None}}
                  for b in barras]
    if consulta.al_dia or cotizacion is None:
        return barras, False
    salto = cotizacion / float(barras[-1]["close"])
    return barras, not 1 / SALTO_DE_ACCIONES < salto < SALTO_DE_ACCIONES


def seccion_mercado(service, symbol: str, ahora: datetime) -> tuple[dict, dict]:
    """(sección de mercado, bloque de precio para el motor)."""
    from app.providers.yfinance_provider import _price_summary

    quote, fallo_q = _traer(service, "quote", symbol=symbol)
    historia, fallo_h = _traer(service, "price_history", symbol=symbol, interval="1day", outputsize=252)
    barras = [b for b in (historia or {}).get("bars") or [] if datos.precio(b.get("close")) is not None]
    # Solo el pasado: una barra fechada después del análisis no existe todavía,
    # y la del mismo día solo si se descargó antes (su cierre llega por la tarde).
    obtenida = (historia or {}).get("as_of")
    barras = [b for b in barras if pit.barra_disponible(b.get("ts"), ahora, obtenida)]
    barras, dudoso = barras_de_hoy(service, symbol, historia, barras, datos.precio((quote or {}).get("price")))
    resumen = _price_summary(pd.Series([float(b["close"]) for b in barras], dtype="float64")) if barras else None

    if quote is not None and pit.descargado_a_tiempo(quote.get("as_of"), ahora) is False:
        # Una cotización fechada DESPUÉS del análisis (un análisis a una fecha
        # pasada, o un reloj adelantado) es información futura: fuera.
        quote, fallo_q = None, "cotización posterior al momento del análisis"
    precio = datos.precio((quote or {}).get("price"))
    estado = (quote or {}).get("estado", VALIDO) if precio is not None else DESCONOCIDO
    antiguedad = (quote or {}).get("antiguedad_segundos")
    fuente, publicado = (quote or {}).get("source"), (quote or {}).get("as_of")
    if precio is None and resumen:
        # Sin cotización, el último cierre: es un precio real con fecha, pero
        # viejo. El motor lo trata como tal (no compra sobre él).
        ultimo = barras[-1]
        precio, estado = resumen["last"], VIEJO
        fuente, publicado = (historia or {}).get("source"), str(ultimo.get("ts"))[:10]
        try:
            antiguedad = (ahora - pit.fin_del_dia(date.fromisoformat(publicado))).total_seconds()
            antiguedad = max(antiguedad, 0)
        except ValueError:
            antiguedad = None

    # El último cruce de algo que ya no se negocia: sale de la cotización o, sin ella,
    # del último cierre, y en los dos casos no es que fallara una fuente.
    ya_no_cotiza = estado == VIEJO and pit.sin_cotizar(publicado, ahora)

    seccion = {
        "estado": estado,
        "precio": {
            "valor": precio,
            "moneda": (quote or {}).get("currency"),
            "fuente": fuente,
            "publicado": publicado,
            "obtenido_en": (quote or {}).get("as_of"),
            "estado": estado,
            "antiguedad_segundos": antiguedad,
            "motivo": None if precio is not None else (fallo_q or "sin cotización"),
            **({"ya_no_cotiza": True} if ya_no_cotiza else {}),
        },
        "historico": {
            "fuente": (historia or {}).get("source"),
            "sesiones": len(barras),
            "hasta": str(barras[-1].get("ts"))[:10] if barras else None,
            "ultimo_cierre": (resumen or {}).get("last"),
            "obtenido_en": (historia or {}).get("as_of"),
            "motivo": None if barras else (fallo_h or "sin histórico"),
        },
        # Servida redondeada, como cualquier nivel; el motor decide con la entera.
        "sma200": None if dudoso else datos.redondear_precio((resumen or {}).get("sma200")),
        "vol_diaria_pct": (resumen or {}).get("daily_vol_pct"),
        "drawdown_pct": (resumen or {}).get("drawdown_pct"),
        "cambio_pct": (quote or {}).get("change_pct"),
    }
    bloque = {
        "last": precio,
        # En otra escala que el precio, quizá: la tendencia no se sabe, que no es «perdida».
        "sma200": None if dudoso else (resumen or {}).get("sma200"),
        "above_sma200": None if dudoso else (resumen or {}).get("above_sma200"),
        "daily_vol_pct": seccion["vol_diaria_pct"],
        "drawdown_pct": seccion["drawdown_pct"],
        "estado": estado,
        "antiguedad_segundos": antiguedad,
        "source": fuente,
        "as_of": publicado,
        **({"ya_no_cotiza": True} if ya_no_cotiza else {}),
    }
    return seccion, bloque


def seccion_fundamentales(financials: dict | None, fallo: str | None, ahora: datetime | None = None) -> dict:
    """El último ejercicio y el último trimestre, cada cifra con su linaje.

    Solo lo PUBLICADO en `ahora`: un ejercicio presentado después no existía.
    """
    obtenido = (financials or {}).get("as_of")
    periodos = (financials or {}).get("periods") or []
    trimestres = (financials or {}).get("quarters") or []
    excluidos = 0
    if ahora is not None:
        def publicado(p):
            return pit.disponible_en(p.get("filed_at"), ahora, obtenido) is not False
        antes = len(periodos) + len(trimestres)
        periodos = [p for p in periodos if publicado(p)]
        trimestres = [q for q in trimestres if publicado(q)]
        excluidos = antes - len(periodos) - len(trimestres)
    if not periodos:
        return {"estado": DESCONOCIDO, "motivo": fallo or "sin estados financieros publicados", "metricas": {}}
    ultimo = periodos[-1]
    previo = periodos[-2] if len(periodos) >= 2 else {}

    p = {c: _partida(ultimo, c, obtenido) for c in (
        "revenue", "gross_profit", "operating_income", "net_income", "cfo", "capex",
        "eps_diluted", "shares_outstanding", "cash", "long_term_debt", "short_term_debt",
    )}
    a = {c: _partida(previo, c, obtenido) for c in ("revenue", "cfo", "capex")} if previo else {}

    fcf = free_cash_flow(ultimo)
    fcf_prev = free_cash_flow(previo) if previo else None
    m = {
        "revenue": {**p["revenue"], "unidad": "USD"},
        "revenue_growth": _metrica(
            _crecimiento(p["revenue"], a.get("revenue", {})), "fracción",
            "ingresos del ejercicio / ingresos del anterior − 1",
            {"ingresos": p["revenue"], "ingresos_anterior": a.get("revenue")},
        ),
        "gross_margin": _metrica(_cociente(p["gross_profit"], p["revenue"]), "fracción",
                                 "beneficio bruto / ingresos",
                                 {"beneficio_bruto": p["gross_profit"], "ingresos": p["revenue"]}),
        "operating_margin": _metrica(_cociente(p["operating_income"], p["revenue"]), "fracción",
                                     "resultado operativo / ingresos",
                                     {"resultado_operativo": p["operating_income"], "ingresos": p["revenue"]}),
        "net_margin": _metrica(_cociente(p["net_income"], p["revenue"]), "fracción",
                               "beneficio neto / ingresos",
                               {"beneficio_neto": p["net_income"], "ingresos": p["revenue"]}),
        "fcf": _metrica(fcf, "USD", "flujo operativo − capex",
                        {"cfo": p["cfo"], "capex": p["capex"]}),
        "fcf_growth": _metrica(
            (fcf / fcf_prev - 1) if fcf is not None and fcf_prev and fcf_prev > 0 else None,
            "fracción", "FCF del ejercicio / FCF del anterior − 1",
            {"cfo": p["cfo"], "capex": p["capex"], "cfo_anterior": a.get("cfo"), "capex_anterior": a.get("capex")},
        ),
        "eps_diluted": {**p["eps_diluted"], "unidad": "USD/acción"},
    }
    deuda = deuda_total(ultimo)
    m["deuda_neta"] = _metrica(
        (deuda["valor"] - (datos.numero(ultimo.get("cash")) or 0.0)) if deuda["valor"] is not None else None,
        "USD", "deuda a largo + a corto − caja (caja ausente = 0: error en dirección prudente)",
        {"deuda_largo": p["long_term_debt"], "deuda_corto": p["short_term_debt"], "caja": p["cash"]},
    )
    if deuda["parcial"]:
        # Una pata ausente cuenta como cero, pero en dirección imprudente: se dice.
        m["deuda_neta"]["parcial"] = deuda["falta"]
        m["deuda_neta"]["nota"] = nota_deuda_parcial(deuda["falta"])

    trimestre = _ultimo_trimestre(trimestres, obtenido)
    cuentas = {**(financials or {}), "periods": periodos}
    comparables = desdoblamientos.para_comparar(cuentas)
    sin_comprobar = cuentas.get("desdoblamientos_sin_comprobar")
    return {
        "estado": VALIDO,
        "excluidos_por_fecha": excluidos,
        "ejercicios_disponibles": len(periodos),
        "fuente": (financials or {}).get("source", "edgar"),
        "ejercicio": ultimo.get("fiscal_year"),
        "periodo_fin": ultimo.get("end_date"),
        "publicado": ultimo.get("filed_at"),
        "obtenido_en": obtenido,
        "partidas_descartadas": (financials or {}).get("partidas_descartadas"),
        "metricas": m,
        "trimestre": trimestre,
        "crecimiento_5a": growth_summary(comparables),
        # El BPA congelado no es el del filing que cita, o no se sabe si debería serlo: se
        # dice. Sin la marca, un día con Yahoo caído congelaba para siempre un BPA de 161
        # junto a un precio de 150, igual que si no hubiera habido desdoblamiento.
        **({"desdoblamientos_sin_comprobar": True} if sin_comprobar else {}),
        **({"nota_escala": n} if (n := desdoblamientos.nota(periodos[-1:], sin_comprobar)) else {}),
        "_periodos": periodos,  # para otras secciones; no se congela
        "_comparables": comparables,
        "_cuentas": cuentas,
        "_trimestres": trimestres,
    }


def _ultimo_trimestre(trimestres: list[dict], obtenido: str | None) -> dict | None:
    if not trimestres:
        return None
    q = trimestres[-1]
    try:
        date.fromisoformat(q["end_date"])
    except (KeyError, ValueError):
        return None
    # El mismo trimestre del año anterior (el informe a fondo usa el mismo).
    hace_un_ano = mismo_trimestre_un_ano_antes(trimestres)
    rev = _partida(q, "revenue", obtenido)
    oi = _partida(q, "operating_income", obtenido)
    rev_prev = _partida(hace_un_ano, "revenue", obtenido) if hace_un_ano else {}
    return {
        "periodo": q.get("periodo"),
        "periodo_fin": q.get("end_date"),
        "publicado": q.get("filed_at"),
        "revenue": rev,
        "revenue_yoy": _metrica(
            _crecimiento(rev, rev_prev), "fracción",
            "ingresos del trimestre / mismo trimestre del año anterior − 1",
            {"ingresos": rev, "ingresos_hace_un_ano": rev_prev or None},
        ),
        "operating_margin": _metrica(_cociente(oi, rev), "fracción", "resultado operativo / ingresos (trimestre)",
                                     {"resultado_operativo": oi, "ingresos": rev}),
    }


def seccion_valoracion(fund: dict, precio: float | None, base: dict | None = None) -> dict:
    """Múltiplos y DCF inverso a precio de ahora. Sin precio objetivo.

    `base` (`valuation.base_de_acciones`): si la acción que cotiza es la de las cuentas."""
    if fund.get("estado") != VALIDO:
        return {"estado": DESCONOCIDO, "motivo": "sin estados financieros"}
    m = fund["metricas"]
    eps = m["eps_diluted"]
    otra_accion, aviso = (base or {}).get("motivo"), (base or {}).get("aviso")
    precio_d = {"valor": precio, "fuente": "cotización"}
    pe = precio / eps["valor"] if precio and not otra_accion and eps.get("valor") and eps["valor"] > 0 else None
    acciones = None if otra_accion else (fund["_periodos"][-1] or {}).get("shares_outstanding")
    market_cap = precio * acciones if precio and acciones else None
    fcf = m["fcf"]["valor"]
    seccion = {
        "estado": VALIDO,
        "pe": {**_metrica(pe, "veces", "precio / BPA diluido del último ejercicio",
                          {"precio": precio_d, "bpa": eps}),
               **({"motivo": otra_accion} if otra_accion else {}), **({"nota": aviso} if aviso and pe is not None else {})},
        "fcf_yield": _metrica(fcf / market_cap if fcf is not None and market_cap else None, "fracción",
                              "FCF / (precio × acciones en circulación)",
                              {"fcf": m["fcf"], "precio": precio_d}),
    }
    neta = m["deuda_neta"]["valor"]
    supuestos = {"descuento": DESCUENTO_BASE, "terminal": TERMINAL_BASE, "anos": ANOS_DCF}
    if not market_cap or fcf is None or fcf <= 0 or neta is None:
        motivo = (
            otra_accion if otra_accion
            else "sin precio o sin acciones" if not market_cap
            else "FCF no positivo o desconocido" if fcf is None or fcf <= 0
            else "deuda neta desconocida"
        )
        seccion["dcf_inverso"] = {"estado": DESCONOCIDO, "motivo": motivo, "supuestos": supuestos}
        return seccion
    curva = curva_de_crecimiento_implicito(
        market_cap=market_cap, base_fcf=fcf, terminal_growth=TERMINAL_BASE,
        years=ANOS_DCF, net_debt=neta,
    )
    base = next((p for p in curva.get("puntos", []) if p["discount_rate"] == DESCUENTO_BASE), None)
    implicito = (base or {}).get("crecimiento_implicito")
    # Con la curva disponible, el punto del 9 % puede no tener valor: una acción
    # tan cara que ni creciendo al 60 % anual se justifica su precio. Iba sin
    # motivo, y la tarjeta de la ficha decía «faltan las cuentas o el precio» con
    # las dos delante, justo en las acciones más caras (revisión 14, H6).
    if not curva.get("disponible"):
        motivo = curva.get("nota")
    elif implicito is not None:
        motivo = None
    elif base is None:
        motivo = f"la curva no tiene el punto del {fmt_pct(DESCUENTO_BASE, 0)}"
    else:
        motivo = base.get("motivo")
    seccion["dcf_inverso"] = {
        "estado": VALIDO if curva.get("disponible") else DESCONOCIDO,
        "crecimiento_implicito": implicito,
        "rango": curva.get("rango"),
        "supuestos": supuestos,
        "motivo": motivo,
        "nota": "Crecimiento anual del FCF que justifica el precio de hoy CON estos supuestos. No es un dato de la empresa.",
    }
    if m["deuda_neta"].get("parcial"):
        seccion["dcf_inverso"]["deuda_parcial"] = m["deuda_neta"]["parcial"]
        seccion["dcf_inverso"]["nota"] += (
            " Deuda PARCIAL: si existe la que falta, el crecimiento que exige el precio es mayor que este."
        )
    return seccion


def _base_de_acciones(service, symbol: str, fund: dict, mercado: dict, ahora: datetime) -> dict | None:
    """¿Cotiza la misma acción que la de las cuentas? Con el perfil de hoy, que en una
    reconstrucción del pasado no dice nada de entonces: queda sin comprobar."""
    if fund.get("estado") != VALIDO:
        return None
    perfil, _ = _traer(service, "profile", symbol=symbol)
    sin_perfil = SIN_PERFIL
    if perfil is not None and pit.descargado_a_tiempo(perfil.get("as_of"), ahora) is False:
        perfil, sin_perfil = None, PERFIL_DE_OTRA_FECHA
    precio = mercado["precio"]
    return base_de_acciones(fund["_cuentas"], {"price": precio["valor"], "currency": precio["moneda"]}, perfil, sin_perfil)


def tesis_vigente(session: Session, instrument_id: int, ahora: datetime) -> Thesis | None:
    """La tesis vigente de un instrumento en `ahora`: la última actualizada de las
    que ya existían. La misma para la ficha y para Vigilancia, que marca con ella
    cuál cuenta para el aviso de la posición (decisión de Victor, 30 nov)."""
    candidatas = session.execute(
        select(Thesis).where(Thesis.instrument_id == instrument_id)
        .order_by(Thesis.updated_at.desc(), Thesis.id.desc())
    ).scalars().all()
    candidatas = [t for t in candidatas if pit.disponible_en(t.created_at, ahora) is not False]
    return candidatas[0] if candidatas else None


def puntos_de_la_tesis(session: Session, tesis_id: int, ahora: datetime | None = None) -> list[ThesisTrigger]:
    """Los puntos de vigilancia de una tesis que existían en `ahora`: creados
    ya y sin quitar todavía (`punto_en_el_tiempo.existia_en`). Sin `ahora`, los
    de hoy: los que no se han quitado.

    Quitar un punto ya no borra la fila (migración 0013): lo marca con su fecha
    (`borrado_en`). Borrarlo lo sacaba también de las reconstrucciones de
    cuando existía (decisión de Victor, 30 nov). Por eso todo el que lee los
    puntos pasa por aquí: uno que leyera la tabla a pelo resucitaría en la
    vigilancia de hoy los puntos quitados.
    """
    consulta = select(ThesisTrigger).where(ThesisTrigger.thesis_id == tesis_id).order_by(ThesisTrigger.id)
    if ahora is None:
        return list(session.execute(consulta.where(ThesisTrigger.borrado_en.is_(None))).scalars())
    return [d for d in session.execute(consulta).scalars() if pit.existia_en(d.created_at, d.borrado_en, ahora)]


def seccion_tesis(
    session: Session, instrument: Instrument | None, fund: dict, noticias: list[dict] | None,
    ahora: datetime, noticias_incompletas: str | None = None, noticias_obtenidas_en=None,
) -> dict:
    """La tesis vigente, congelada por contenido: si luego se edita, esto no cambia.

    `noticias=None` cuando no se pudieron descargar: el punto de noticias queda
    sin comprobar en vez de pasar con cero titulares. `noticias_incompletas`
    dice por qué la lista no cubre la ventana (una copia vieja de la caché);
    `noticias_obtenidas_en`, cuándo se descargó (`punto_en_el_tiempo.en_la_mano`).
    """
    if instrument is None:
        return {"estado": "sin_tesis"}
    tesis = tesis_vigente(session, instrument.id, ahora)
    if tesis is None:
        return {"estado": "sin_tesis"}
    if pit.disponible_en(tesis.updated_at, ahora) is False:
        # La tesis existía, pero se editó después: su texto de ENTONCES no se
        # guardó en ningún sitio. No se enseña el de hoy como si fuera aquel.
        return {"estado": DESCONOCIDO, "id": tesis.id,
                "motivo": "la tesis se modificó después de este momento; su contenido de entonces no se conserva"}
    # Solo los puntos que existían: añadir uno no toca `updated_at`, y uno del
    # 15 de octubre con la palabra «demanda» cruzaba en la reconstrucción del 12
    # una tesis que entonces no tenía puntos (revisión de A4, la misma clase); y
    # uno quitado después sigue contando antes de quitarlo (decisión de Victor,
    # 30 nov).
    disparadores = puntos_de_la_tesis(session, tesis.id, ahora)
    periodos = fund.get("_periodos") or []
    vigilancia = thesis_watch.vigilar(
        [
            {"id": d.id, "kind": d.kind, "descripcion": d.descripcion,
             "config": d.config, "activo": d.activo}
            for d in disparadores
        ],
        {
            "ratios": derive_ratio_series(periodos) if periodos else [],
            "crecimiento": growth_summary(fund.get("_comparables", periodos)) if periodos else {},
            "noticias": noticias,
            "noticias_incompletas": noticias_incompletas,
            "noticias_obtenidas_en": noticias_obtenidas_en,
            "ahora": ahora,
        },
    )
    estado = thesis_watch.estado_de_la_tesis(vigilancia)
    cuerpo = tesis.body_md or ""
    return {
        "estado": estado,
        "id": tesis.id,
        "titulo": tesis.title,
        "creada": _iso(tesis.created_at),
        "actualizada": _iso(tesis.updated_at),
        "cuerpo": cuerpo[:MAX_CUERPO_TESIS],
        "cuerpo_truncado": len(cuerpo) > MAX_CUERPO_TESIS,
        "cuerpo_sha256": hashlib.sha256(cuerpo.encode()).hexdigest(),
        "invalidacion": tesis.invalidation_criteria,
        "disparadores": [
            {
                "id": d.get("id"), "kind": d.get("kind"), "descripcion": d.get("descripcion"),
                "config": d.get("config"), "salta": bool(d.get("salta")),
                "medible": bool(d.get("medible")), "valor": d.get("valor"),
                "umbral": d.get("umbral"), "detalle": d.get("detalle") or d.get("motivo"),
                # La duda de un punto sin unidad guardada: solo la enseñaba
                # Vigilancia, y la ficha, «Qué cambió» y lo congelado decían solo
                # la centésima (revisión 5).
                **({"aviso": d["aviso"]} if d.get("aviso") else {}),
            }
            for d in vigilancia["disparadores"]
        ],
        "resumen": vigilancia["nota"],
    }


def seccion_noticias(service, symbol: str, ahora: datetime) -> tuple[dict, dict | None]:
    """Titulares ya publicados en el momento del análisis. Solo hechos de la API.

    Devuelve (sección para enseñar, lo que necesita la tesis). La sección lleva
    los MAX_NOTICIAS más recientes y sin resumen; la tesis, todos los de la
    ventana con su resumen. Antes la tesis recibía la lista de la pantalla: con
    más de diez titulares en 14 días miraba solo los diez últimos, sin resumen,
    y congelaba «intacta» mientras Vigilancia lo daba por cruzado (revisión de
    M1). Va aparte, y no dentro de la sección, porque la instantánea solo quita
    las claves internas del primer nivel del análisis.

    Una copia vieja de la caché (todas las fuentes fallaron) se marca VIEJO:
    antes contaba como una comprobación completa de los últimos 14 días.

    En una reconstrucción del pasado se piden los días que ACABAN en `ahora`
    (`hasta`), no los últimos de hoy: con la ventana de hoy, todo lo que traía la
    fuente era posterior y se tiraba, y la tesis de un análisis a dos meses vista
    quedaba sin un titular que mirar (decisión de Victor, 30 nov). En vivo se
    pide como siempre, sin `hasta`: la misma petición y la misma entrada de caché.
    """
    reconstruccion = pit.descargado_a_tiempo(datetime.now(timezone.utc), ahora) is False
    hasta = {"hasta": pit.dia_utc(ahora).isoformat()} if reconstruccion else {}
    payload, fallo = _traer(service, "news", symbol=symbol, days=DIAS_NOTICIAS, **hasta)
    items = (payload or {}).get("items") or []
    separadas = pit.filtrar(items, lambda n: n.get("published_at"), ahora)
    disponibles = sorted(separadas["disponibles"], key=lambda n: str(n.get("published_at")), reverse=True)
    vieja = payload is not None and payload.get("estado") == VIEJO
    if payload is None:
        para_tesis = None
    else:
        para_tesis = {
            "items": disponibles,
            "incompletas": thesis_watch.copia_vieja(payload.get("antiguedad_segundos"), ahora) if vieja else None,
            "obtenido_en": payload.get("as_of"),
        }
    seccion = {
        "estado": DESCONOCIDO if payload is None else VIEJO if vieja else VALIDO,
        "fuente": (payload or {}).get("source"),
        "obtenido_en": (payload or {}).get("as_of"),
        "motivo": fallo,
        "items": [
            {"headline": n.get("headline"), "url": n.get("url"), "source": n.get("source"),
             "published_at": _iso(n.get("published_at"))}
            for n in disponibles[:MAX_NOTICIAS]
        ],
        # Lo que la API trajo con fecha posterior o sin fecha NO entra: no se
        # puede probar que se conociera.
        "excluidas_futuras": len(separadas["futuros"]),
        "excluidas_sin_fecha": len(separadas["sin_fecha"]),
    }
    if vieja:
        seccion["antiguedad_segundos"] = payload.get("antiguedad_segundos")
    return seccion, para_tesis


def _senal_cacheada(service, symbol: str) -> dict | None:
    """La señal de la última lista diaria calculada, si incluye la empresa.

    La puntuación es RELATIVA al sector dentro de ese barrido: se dice de qué
    lista sale y de cuándo es. No se recalcula aquí porque puntuar una empresa
    sola no tiene sentido — los factores se miden contra sus comparables.
    """
    from app.analysis.markets import MARKETS, parametros_lista_diaria

    cache = getattr(service, "cache", None)
    if cache is None:
        return None
    for clave in MARKETS:
        try:
            lista = cache.get("daily_picks", parametros_lista_diaria(clave))
        except Exception:  # noqa: BLE001 — una caché ilegible no es una señal
            log("cache").exception("análisis: lista diaria ilegible (%s)", clave)
            continue
        for s in (lista or {}).get("signals") or []:
            if s.get("symbol") == symbol and s.get("score") is not None:
                return {
                    "score": s.get("score"), "label": s.get("label"), "coverage": s.get("coverage"),
                    "probability": s.get("probability"), "families": s.get("families"),
                    "origen": f"lista diaria «{etiqueta(clave)}»", "publicado": lista.get("as_of"),
                    "sector": (s.get("context") or {}).get("sector_name"),
                }
    return None


def seccion_senal(service, symbol: str, con_pares: bool, ahora: datetime) -> dict:
    s = _senal_cacheada(service, symbol)
    if s is not None and pit.disponible_en(s.get("publicado"), ahora) is not False:
        return {"estado": VALIDO, **s}
    if con_pares:
        from app.routers.deep_dive import _peer_signal

        fund, _ = _traer(service, "fundamentals", symbol=symbol)
        # Los fundamentales de los pares son los de HOY: para un análisis a una
        # fecha pasada serían información futura.
        if fund and fund.get("metrics") and pit.descargado_a_tiempo(fund.get("as_of"), ahora) is not False:
            try:
                p = _peer_signal(service, symbol, dict(fund["metrics"]))
            except Exception:  # noqa: BLE001 — sin señal se decide «sin datos», no se cae
                log("calculo").exception("análisis: no se pudo puntuar %s contra sus pares", symbol)
                p = None
            if p and p.get("score") is not None:
                return {
                    "estado": VALIDO, "score": p["score"], "label": p.get("label"),
                    "coverage": p.get("coverage"), "probability": None, "families": p.get("families"),
                    "origen": f"pares de Finnhub ({', '.join(p.get('peer_group') or [])})",
                    "publicado": fund.get("as_of"), "sector": None,
                }
    return {
        "estado": DESCONOCIDO,
        "score": None,
        "motivo": (
            "La empresa no está en ninguna lista diaria calculada y no se pudo "
            "puntuar contra sus pares. Sin puntuación, el motor no decide."
        ),
    }


def _posicion(session: Session, instrument: Instrument | None, ahora: datetime, service=None) -> dict | None:
    """La posición abierta en `ahora`, con los lotes agregados por la misma regla
    que la lista diaria (el stop más protector de sus lotes: en vivo, también el
    recalculado de los que no tienen stop guardado, como el repaso)."""
    from app.contexto_cartera import posiciones_para_decidir

    if instrument is None:
        return None
    return posiciones_para_decidir(session, ahora, service).get(instrument.symbol)


def _resultados_proximos(service, symbol: str, ahora: datetime) -> tuple[str | None, str | None]:
    """(fecha, por qué no se sabe). Las dos None: se consultó y no presenta.

    El motivo se tiraba: con Finnhub caído o sin su clave —es la única fuente— una
    empresa que publicaba pasado mañana pasaba de «vigilar» a «comprar», y la
    confianza daba por bueno «sin resultados en los próximos 7 días» (24 dic)."""
    if clase_del_simbolo(symbol) == "cripto":
        return None, None  # no presenta cuentas: no hay nada que consultar
    hoy = ahora.date()
    payload, fallo = _traer(
        service, "earnings_calendar",
        start=hoy.isoformat(), end=(hoy + timedelta(days=DIAS_RESULTADOS)).isoformat(),
    )
    if payload is None:
        return None, fallo or "el calendario de resultados no respondió"
    return next(
        (e.get("date") for e in payload.get("events") or []
         if e.get("symbol") and con_guion(e["symbol"]) == con_guion(symbol)),
        None,
    ), None


def contexto(session: Session, service, ahora: datetime) -> dict | None:
    """La cartera para las secciones que la necesitan. Solo caché: abrir una
    empresa no descarga décadas de precios de toda la cartera."""
    from app import contexto_cartera

    try:
        return contexto_cartera.construir(session, service, descargar=False, ahora=ahora)
    except Exception:  # noqa: BLE001 — secciones aisladas
        log("calculo").exception("análisis: no se pudo construir el contexto de cartera")
        return None


def serie_en_dolares(service, symbol: str, moneda: str | None, ctx: dict, ahora: datetime) -> list | None:
    from app import contexto_cartera

    if symbol in (ctx or {}).get("series", {}):
        return ctx["series"][symbol]
    if moneda is None:
        return None
    historia, _ = _traer(service, "price_history", symbol=symbol, interval="1day", outputsize=252)
    serie = [(date.fromisoformat(str(b["ts"])[:10]), float(b["close"]))
             for b in (historia or {}).get("bars") or [] if datos.precio(b.get("close")) is not None
             and pit.barra_disponible(b.get("ts"), ahora, (historia or {}).get("as_of"))]
    return contexto_cartera.convertir_serie(serie, moneda, (ctx or {}).get("fx_series") or {}) if serie else None


def _aviso_parcial(desconocidas: list[dict], symbol: str) -> dict:
    """El riesgo se mide sobre las posiciones con precio e histórico: se dice
    cuáles faltan. Con XYZ (~100.000 USD) sin precio y AAPL (10.000) sí, la
    ficha decía «pesa el 100 % y aporta el 100 % del riesgo» (revisión 6); y
    con XYZ con precio pero sin histórico en caché, igual, porque solo se
    miraban las sin precio (revisión 7). Salen de las `desconocidas` del propio
    cálculo y de las sin precio del contexto, cada una con su motivo."""
    vistas: set[str] = set()
    fuera = [d for d in desconocidas if d["symbol"] != symbol and not (d["symbol"] in vistas or vistas.add(d["symbol"]))]
    if not fuera:
        return {}
    nombres = "; ".join(f"{d['symbol']}, {d.get('motivo')}" for d in fuera[:5])
    return {"aviso": (f"Medido solo sobre las posiciones con precio e histórico: {len(fuera)} "
                      f"{plural(len(fuera), 'posición abierta no cuenta', 'posiciones abiertas no cuentan')} "
                      f"({nombres}).")}


def seccion_riesgo(session: Session, service, symbol: str, mercado: dict, decision: dict, ahora: datetime,
                   ctx: dict | None = None, serie: list | None = None) -> dict:
    """Su riesgo DENTRO de tu cartera: lo que aporta si la tienes, o lo que
    aportaría al peso que el motor propone si no."""
    from app.analysis import portfolio_risk
    from app.analysis.sizing import MAX_POR_POSICION_PCT

    if ctx is None:
        return {"estado": ERROR, "motivo": "no se pudo leer la cartera", "huella": None}
    propia_sin_peso = next((p for p in ctx["posiciones"] if p["symbol"] == symbol and p.get("peso") is None), None)
    if propia_sin_peso is not None:
        # La propia empresa está en cartera y sin valorar: su riesgo es
        # desconocido. Antes, si era la única, salía «sin cartera» (revisión 6).
        return {"estado": DESCONOCIDO, "en_cartera": True, "huella": "desconocido",
                "motivo": propia_sin_peso.get("motivo")}
    fuera = [p for p in ctx["posiciones"] if p["symbol"] != symbol and p.get("peso") is None]
    if not any(p.get("peso") for p in ctx["posiciones"]):
        if fuera:
            # Hay posiciones, pero ninguna valorada: el riesgo es desconocido, no
            # «no hay cartera» (revisión 5).
            nombres = "; ".join(f"{p['symbol']}, {p.get('motivo')}" for p in fuera[:5])
            return {"estado": DESCONOCIDO, "en_cartera": False, "huella": "desconocido",
                    "motivo": f"ninguna posición abierta se pudo valorar ({nombres})"}
        return {"estado": "sin_cartera", "huella": None,
                "nota": "No hay posiciones valoradas: no hay riesgo de cartera que medir."}

    total = portfolio_risk.contribucion_al_riesgo(ctx["posiciones"], ctx["series"], mercado=ctx["mercado"])
    propia = next((x for x in total.get("posiciones") or [] if x["symbol"] == symbol), None)
    en_cartera = any(p["symbol"] == symbol for p in ctx["posiciones"])
    if en_cartera:
        if propia is None:
            motivo = next((d["motivo"] for d in total.get("desconocidas") or [] if d["symbol"] == symbol), None)
            return {"estado": DESCONOCIDO, "en_cartera": True, "motivo": motivo, "huella": "desconocido"}
        return {
            **_aviso_parcial([*fuera, *(total.get("desconocidas") or [])], symbol),
            "estado": VALIDO, "en_cartera": True, "peso": propia["peso"], "contribucion": propia["contribucion"],
            "volatilidad": propia["volatilidad"], "correlacion_con_cartera": propia["correlacion_con_cartera"],
            "beta_mercado": propia["beta_mercado"], "cluster_nivel": propia["cluster_nivel"],
            "riesgo_por_peso": propia["riesgo_por_peso"], "cobertura_peso": total.get("cobertura_peso"),
            "desde": total.get("desde"), "hasta": total.get("hasta"),
            "huella": f"{round(propia['contribucion'], 2)}:{propia['cluster_nivel']}",
        }
    # No la tienes: ¿qué aportaría al peso propuesto (o al tope por posición)?
    moneda = (mercado.get("precio") or {}).get("moneda")
    if moneda is None:
        return {"estado": DESCONOCIDO, "en_cartera": False, "huella": "desconocido",
                "motivo": "moneda de cotización desconocida: no se supone dólar"}
    peso = min((((decision.get("levels") or {}).get("peso_bruto_pct")) or MAX_POR_POSICION_PCT), MAX_POR_POSICION_PCT) / 100
    if not serie:
        return {"estado": DESCONOCIDO, "en_cartera": False, "huella": "desconocido",
                "motivo": f"sin histórico en {moneda} convertible a dólares"}
    hipotesis = portfolio_risk.riesgo_de_anadir(ctx["posiciones"], ctx["series"], symbol, serie, peso)
    if not hipotesis.get("disponible"):
        return {"estado": DESCONOCIDO, "en_cartera": False, "motivo": hipotesis.get("motivo"), "huella": "desconocido"}
    return {
        **_aviso_parcial([*fuera, *(hipotesis.get("desconocidas") or [])], symbol),
        "estado": VALIDO, "en_cartera": False, "peso_supuesto": peso,
        "contribucion": hipotesis["contribucion_del_candidato"],
        "correlacion_con_cartera": hipotesis["correlacion_con_cartera"],
        "cluster_nivel": hipotesis["cluster_nivel"], "riesgo_por_peso": hipotesis["riesgo_por_peso"],
        "volatilidad_cartera_antes": hipotesis["volatilidad_antes"],
        "volatilidad_cartera_despues": hipotesis["volatilidad_despues"],
        "nota": f"Si la añadieras al {fmt_pct(peso)} (lo que propone el motor, con el tope por posición).",
        "huella": f"{round(hipotesis['contribucion_del_candidato'], 2)}:{hipotesis['cluster_nivel']}",
    }


# --- El análisis --------------------------------------------------------------


def analizar(
    symbol: str,
    service,
    session: Session,
    *,
    ahora: datetime | None = None,
    con_pares: bool = True,
    tipo_impositivo: float | None = None,
) -> dict:
    """El análisis completo de una empresa, con todo lo que entra en la decisión."""
    from app.routers.signals import _stored_rule_backtest

    ahora = ahora or datetime.now(timezone.utc)
    symbol = symbol.strip().upper()
    instrument = buscar_instrumento(session, symbol)
    if instrument is not None:
        # Como está anotada: su posición, su repaso y sus instantáneas van con ese símbolo.
        symbol = instrument.symbol

    mercado, bloque_precio = seccion_mercado(service, symbol, ahora)
    financials, fallo_f = _traer(service, "financials", symbol=symbol)
    escala = desdoblamientos.consultar(service, symbol) if financials else desdoblamientos.Consulta()
    splits = escala.splits
    fund = seccion_fundamentales(
        desdoblamientos.ajustar_cuentas(financials, splits, al_dia=escala.al_dia), fallo_f, ahora)
    base = _base_de_acciones(service, symbol, fund, mercado, ahora)
    if fund.get("desdoblamientos_sin_comprobar") and base["estado"] == "cuadra":
        # La marca se queda: de los ejercicios anteriores sigue sin saberse (`cambios`).
        fund["nota_escala"] = desdoblamientos.CUADRA_SIN_CONSULTAR
    valoracion = seccion_valoracion(fund, mercado["precio"]["valor"], base)
    noticias, noticias_tesis = seccion_noticias(service, symbol, ahora)
    tesis = seccion_tesis(
        session, instrument, fund,
        noticias_tesis["items"] if noticias_tesis else None, ahora,
        noticias_incompletas=noticias_tesis["incompletas"] if noticias_tesis else None,
        noticias_obtenidas_en=noticias_tesis["obtenido_en"] if noticias_tesis else None,
    )
    senal = seccion_senal(service, symbol, con_pares, ahora)
    posicion = _posicion(session, instrument, ahora, service)
    resultados_en, sin_calendario = _resultados_proximos(service, symbol, ahora)

    clase = "cripto" if symbol.endswith("-USD") else "accion"
    reglas = _stored_rule_backtest(session, hasta=ahora, clase=clase)
    decision = decide(
        {"score": senal.get("score"), "probability": senal.get("probability")},
        bloque_precio,
        posicion,
        favorable_min=FAVORABLE_MIN,
        desfavorable_max=UNFAVORABLE_MAX,
        reglas=reglas,
        clase=clase,
        resultados_en=resultados_en,
        sin_calendario=sin_calendario is not None,
    )

    analisis = {
        "esquema": ESQUEMA,
        "symbol": symbol,
        "nombre": instrument.name if instrument else None,
        "sector": (instrument.sector if instrument else None) or senal.get("sector"),
        "analizado_en": ahora.isoformat(),
        "mercado": mercado,
        "fundamentales": {k: v for k, v in fund.items() if not k.startswith("_")},
        "valoracion": valoracion,
        "tesis": tesis,
        "noticias": noticias,
        "senal": senal,
        "posicion": posicion,
        "resultados_proximos": resultados_en,
        # Solo si no se sabe: con ella, `resultados_proximos` None no es «no presenta».
        **({"calendario_sin_consultar": sin_calendario} if sin_calendario else {}),
        "decision": decision,
        "generado_por": "app",  # determinista: ninguna línea de esto sale de un LLM
    }
    if splits:
        # Para comparar con un análisis de antes de un desdoblamiento (`cambios`).
        analisis["desdoblamientos"] = splits
    ctx = contexto(session, service, ahora)
    serie_usd = serie_en_dolares(service, symbol, mercado["precio"].get("moneda"), ctx, ahora) if ctx else None
    analisis["riesgo"] = seccion_riesgo(session, service, symbol, mercado, decision, ahora, ctx, serie_usd)
    analisis["calidad"] = calidad_beneficios.analizar(
        fund.get("_periodos") or [], fund.get("_trimestres") or [], fund.get("obtenido_en"))

    # Resultados frente a lo esperado: solo lo registrado hasta `ahora`.
    from app import expectativas as seguimiento

    try:
        analisis["expectativas"] = seguimiento.resumen_para_analisis(session, symbol, ahora)
    except Exception:  # noqa: BLE001 — sección aislada: su fallo no tumba el análisis
        log("calculo").exception("análisis: no se pudo leer el seguimiento de expectativas de %s", symbol)
        analisis["expectativas"] = {"estado": ERROR, "huella": None}
    analisis["faltan"] = datos_desconocidos(analisis)
    # La confianza se mide sobre la evidencia que hay, después de saber qué falta.
    analisis["confianza"] = confianza.evaluar(analisis, ahora, reglas)
    # ¿Es mejor que lo que ya tienes? Con la confianza ya medida: entra en el tamaño.
    if ctx is None:
        analisis["coste_oportunidad"] = {"estado": ERROR, "motivo": "no se pudo leer la cartera", "huella": None}
    else:
        from app import oportunidad

        try:
            analisis["coste_oportunidad"] = oportunidad.evaluar(
                session, analisis, ctx, serie_usd, ahora, tipo_impositivo=tipo_impositivo)
        except Exception:  # noqa: BLE001 — sección aislada
            log("calculo").exception("análisis: fallo en el coste de oportunidad de %s", symbol)
            analisis["coste_oportunidad"] = {"estado": ERROR, "motivo": "fallo al evaluar", "huella": None}
    analisis["marcas"] = marcas_de_tiempo(analisis)
    analisis["_fund"] = fund  # para secciones posteriores; no se congela
    return analisis


def sin_ningun_dato(analisis: dict) -> str | None:
    """Por qué no se debe congelar este análisis, o `None` si se puede.

    Una instantánea es inmutable (triggers de la migración 0004): la de un
    símbolo que ninguna fuente conoce —un error de tecleo, «AAPLL»— no se puede
    borrar nunca. Antes bastaba abrir «Qué cambió» o evaluar una idea en Cartera
    para dejarla en la base (segunda revisión del 2.1). Se decide con lo que el
    análisis ya trae, sin volver a pedir nada: sin precio (ni cotización ni
    último cierre) y sin estados financieros no registra nada que la app
    supiera. Preguntar otra vez a las fuentes costaba, en una caída, una
    veintena de llamadas con sus esperas (tercera pasada).

    El motivo distingue «ninguna fuente lo tiene» de «no respondieron»: decir
    «quizá no existe» de una empresa real durante una caída era un fallo
    contado como ausencia.
    """
    precio = analisis["mercado"]["precio"]
    fund = analisis.get("_fund") or {}
    if precio.get("valor") is not None or fund.get("_periodos"):
        return None
    symbol = analisis["symbol"]
    motivos = {"la cotización": precio.get("motivo"), "los estados financieros": fund.get("motivo")}
    cayeron = [nombre for nombre, m in motivos.items() if m and m.startswith(TODAS_FALLARON)]
    if cayeron:
        return (f"No se guarda una instantánea de {symbol}: no hay precio ni estados financieros, y "
                f"{' ni '.join(cayeron)} no se pudieron descargar (las fuentes no respondieron). "
                "Se guardará cuando respondan.")
    detalle = "; ".join(f"{nombre}: {m}" for nombre, m in motivos.items() if m)
    return (f"Ninguna fuente tiene precio ni estados financieros de {symbol} ({detalle}): "
            "no se guarda una instantánea de algo que quizá no existe.")


def datos_desconocidos(a: dict) -> list[dict]:
    """Todo lo que el análisis NO sabe, con su motivo. Se congela tal cual."""
    faltan = []
    if a["mercado"]["precio"]["valor"] is None:
        faltan.append({"dato": "precio", "seccion": "mercado", "motivo": a["mercado"]["precio"]["motivo"]})
    elif a["mercado"]["precio"]["estado"] == VIEJO:
        faltan.append({"dato": "precio actual", "seccion": "mercado",
                       "motivo": f"solo hay un precio viejo ({confianza.por_que_es_viejo(a['mercado']['precio'])})"})
    if a["mercado"]["sma200"] is None:
        faltan.append({"dato": "media de 200 sesiones", "seccion": "mercado",
                       "motivo": a["mercado"]["historico"]["motivo"] or "histórico insuficiente"})
    fund = a["fundamentales"]
    if fund.get("estado") != VALIDO:
        faltan.append({"dato": "estados financieros", "seccion": "fundamentales", "motivo": fund.get("motivo")})
    else:
        for clave, m in fund["metricas"].items():
            if m.get("valor") is None:
                metodo = m.get("metodo")
                faltan.append({"dato": clave, "seccion": "fundamentales",
                               "motivo": f"falta una entrada ({metodo})" if metodo else "no reportado en el filing"})
            elif m.get("parcial"):
                faltan.append({"dato": f"{etiqueta(clave)} (parcial)", "seccion": "fundamentales", "motivo": m.get("nota")})
    val = a["valoracion"]
    if (val.get("dcf_inverso") or {}).get("estado") == DESCONOCIDO:
        faltan.append({"dato": "DCF inverso", "seccion": "valoracion", "motivo": val["dcf_inverso"].get("motivo")})
    if a["senal"].get("score") is None:
        faltan.append({"dato": "puntuación", "seccion": "senal", "motivo": a["senal"].get("motivo")})
    if a["tesis"].get("estado") == "sin_comprobar":
        faltan.append({"dato": "puntos de la tesis", "seccion": "tesis",
                       "motivo": "algún punto de invalidación no se pudo medir"})
    return faltan


def marcas_de_tiempo(a: dict) -> list[dict]:
    """Cada dato fechado del análisis: qué es, cuándo se publicó, cuándo se obtuvo.

    Es la lista que `punto_en_el_tiempo` recorre para probar que nada era
    posterior a la decisión. Se genera desde el propio documento, así que no
    puede haber un dato dentro sin su marca aquí.
    """
    marcas = []
    p = a["mercado"]["precio"]
    if p.get("valor") is not None:
        marcas.append({"dato": "precio", "publicado": p.get("publicado"), "obtenido_en": p.get("obtenido_en")})
    h = a["mercado"]["historico"]
    if h.get("hasta"):
        marcas.append({"dato": "histórico de precios", "publicado": h["hasta"], "obtenido_en": h.get("obtenido_en")})
    fund = a["fundamentales"]
    for clave, m in (fund.get("metricas") or {}).items():
        for nombre, e in ({clave: m} if "publicado" in m else (m.get("entradas") or {})).items():
            if isinstance(e, dict) and e.get("valor") is not None and e.get("fuente") == "edgar":
                marcas.append({"dato": f"{clave}:{nombre}", "publicado": e.get("publicado"),
                               "obtenido_en": e.get("obtenido_en")})
    tri = fund.get("trimestre") or {}
    if (tri.get("revenue") or {}).get("valor") is not None:
        marcas.append({"dato": f"trimestre {tri.get('periodo')}", "publicado": tri.get("publicado"),
                       "obtenido_en": fund.get("obtenido_en")})
    for n in a["noticias"].get("items") or []:
        marcas.append({"dato": f"noticia: {(n.get('headline') or '')[:60]}", "publicado": n.get("published_at"),
                       "obtenido_en": a["noticias"].get("obtenido_en")})
    s = a["senal"]
    if s.get("score") is not None:
        marcas.append({"dato": "puntuación", "publicado": s.get("publicado"), "obtenido_en": s.get("publicado")})
    return marcas
