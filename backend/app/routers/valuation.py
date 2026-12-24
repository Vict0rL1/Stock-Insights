"""Módulo de valoración: DCF por escenarios, DCF inverso y comparables ajustados.

Las cuatro piezas contestan preguntas distintas y ninguna es suficiente sola:

1. **DCF por escenarios** — «¿cuánto vale si pasa esto?». Supuestos visibles y
   editables, y cada escenario devuelve un RANGO.
2. **DCF inverso** — «¿qué hay que creerse para que el precio de hoy sea
   correcto?». Es la más útil de las cuatro, porque no exige acertar un número:
   exige juzgar si lo que el precio descuenta es plausible.
3. **Comparables ajustados por crecimiento y calidad** — «¿cotiza donde cotizan
   empresas parecidas *de verdad*?», que no es lo mismo que compararla con la
   mediana del sector.
4. **Sensibilidad ordenada** — «¿qué supuesto decide el resultado?». Casi
   siempre es el WACC o el crecimiento a perpetuidad, y saberlo cambia dónde se
   pone el esfuerzo.

**Ningún endpoint de este módulo devuelve un precio objetivo único.** No es una
convención de presentación: no existe en el código ningún campo que contenga uno.
Los escenarios devuelven `bajo/centro/alto`, los comparables devuelven un
intervalo de predicción y el DCF inverso devuelve una curva. Si algún día alguien
quiere enseñar un número solo, tendrá que escribir la línea que lo colapse, y
entonces será una decisión visible en un diff en vez de un descuido.

Coste: el DCF y el inverso son aritmética local. Las cuentas se llevan a la escala del
precio y se contrastan con la capitalización, con `splits` y `profile` (24 h, los
mismos que ya pide la ficha). Los comparables reutilizan `peers` (cacheado 7 días) y
`fundamentals` de hasta 6 pares (24 h).

Es el único DCF de la app (ítem 3.3): la pestaña Valoración de la ficha enseña
un resumen de esta misma respuesta y el informe completo calcula sus escenarios
con las mismas funciones (`app/analysis/valuation.py`). La lógica de dominio
vive allí; aquí solo se reúnen los datos y se arma la respuesta.
"""

from __future__ import annotations

from app import desdoblamientos
from app.datos import numero as datos_numero


from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.analysis.fundamentals import nota_deuda_parcial
from app.analysis.health import es_financiera
from app.analysis.relative_value import (
    ajustar_por_crecimiento_y_calidad,
    rango_de_precio_implicito,
)
from app.analysis.reverse_dcf import (
    curva_de_crecimiento_implicito,
    juzgar_contra_el_pasado,
    margen_implicito,
    resumen as resumen_inverso,
)
from app.analysis.valuation import (
    ANOS,
    CRECIMIENTO_MAXIMO,
    CRECIMIENTO_MINIMO,
    CRECIMIENTO_SUPUESTO,
    aviso_de_financiera,
    aviso_de_orden,
    base_de_acciones,
    cimientos,
    escenarios_con_rango,
    rango_global,
    sensibilidad_ordenada,
    sin_activo_corriente,
    supuestos_con_procedencia,
)
from app.cache.cache import MarketDataService
from app.db.engine import get_session
from app.deps import get_service
from app.formato import fmt_pct
from app.providers.base import DataNotFoundError
from app.providers.router import AllProvidersFailedError
from app.simbolos import SimboloRuta, validar_simbolo

router = APIRouter(prefix="/api/valuation", tags=["valuation"])

MAX_PARES = 6

# Qué entrada del filing falta en un 422 de «dato que falta»: el nombre del campo
# del cuerpo (`base_fcf`, `net_debt`, `shares_outstanding`). Va en una cabecera y
# no en el cuerpo para no cambiar el `detail`, que es el texto que se enseña. Sin
# ella el módulo no sabía qué campo no trae el filing, y la ayuda del campo vacío
# de la deuda decía «la del filing» al lado del 422 que dice que no la trae
# (revisión 15, H8).
CABECERA_DATO_QUE_FALTA = "X-Dato-Que-Falta"


class Escenario(BaseModel):
    # El mismo suelo con que se proponen: lo que la app propone, la app lo acepta.
    growth_rate: float = Field(ge=CRECIMIENTO_MINIMO, le=1.0)
    discount_rate: float = Field(gt=0.0, le=0.40)
    terminal_growth: float = Field(ge=-0.02, le=0.06)


class ValoracionRequest(BaseModel):
    """Todo opcional: sin cuerpo, la app propone supuestos desde el histórico."""

    escenarios: dict[str, Escenario] | None = None
    years: int = Field(ANOS, ge=3, le=10)
    base_fcf: float | None = None
    net_debt: float | None = None
    # Unas acciones escritas tienen que ser positivas: un 0 enviado se cambiaba en
    # silencio por las del filing (`x or valor`) y se valoraba con ellas como si
    # fueran las tuyas (revisión 14, H11).
    shares_outstanding: float | None = Field(None, gt=0)



def _traer(service: MarketDataService, tipo: str, **kw):
    try:
        return service.get(tipo, **kw)
    except (DataNotFoundError, AllProvidersFailedError):
        return None


def _aviso_de_financiera(service: MarketDataService, symbol: str, periodos: list[dict]) -> str | None:
    """`aviso_de_financiera` con el sector del perfil, que solo se pide si el balance lo sugiere."""
    if not sin_activo_corriente(periodos):
        return None
    perfil = _traer(service, "profile", symbol=symbol) or {}
    return aviso_de_financiera(periodos, es_financiera(perfil.get("sector"), perfil.get("industry")))


def _cimientos(service: MarketDataService, symbol: str) -> dict:
    """Los datos reales sobre los que se monta todo, con su procedencia."""
    # 404 solo si EDGAR no lo tiene; si no respondió, 502, como el informe
    # completo. `_traer` se tragaba los dos, y con EDGAR caído la pestaña
    # Valoración de la ficha decía que la empresa «no presenta 10-K»: una
    # ausencia, sin «Reintentar». El alias viejo de la ficha ya daba 502
    # (revisión 14, H2; la misma clase que la segunda revisión del 2.1).
    try:
        financials = service.get("financials", symbol=symbol)
    except DataNotFoundError:
        financials = None
    except AllProvidersFailedError as exc:
        raise HTTPException(
            status_code=502, detail=f"No se pudieron descargar los estados financieros de EDGAR: {exc}"
        ) from exc
    if not financials or not financials.get("periods"):
        raise HTTPException(
            status_code=404,
            detail=(
                f"Sin estados financieros de la SEC para {symbol}. Las empresas no "
                "estadounidenses y los ETFs no presentan 10-K, así que la valoración "
                "por DCF no las cubre."
            ),
        )
    # El precio viene ajustado por los desdoblamientos y las cuentas, como se
    # presentaron: se llevan a la misma escala antes de cruzarlos.
    financials = desdoblamientos.cuentas_de_hoy(service, symbol, financials)
    quote = _traer(service, "quote", symbol=symbol)
    base = base_de_acciones(financials, quote, _traer(service, "profile", symbol=symbol))
    # Con otra acción en las cuentas, ni sus acciones ni su BPA sirven con este precio.
    por_accion = {} if base["motivo"] else financials["periods"][-1]
    return {
        **cimientos(desdoblamientos.para_comparar(financials)),
        "shares_outstanding": por_accion.get("shares_outstanding"),
        "eps": por_accion.get("eps_diluted"),
        "base_de_acciones": base,
        "nota_escala": desdoblamientos.nota(financials["periods"][-1:]),
        "precio": (quote or {}).get("price"),
        "source": financials.get("source", "edgar"),
        # La moneda que declaran los estados (EDGAR solo lee los hechos en USD):
        # rotula el FCF de partida y la deuda neta. Una copia en caché de antes,
        # sin ella, la deja en None: no se supone (decisión de Victor, 30 nov).
        "moneda": financials.get("moneda"),
        "aviso_financiera": _aviso_de_financiera(service, symbol, financials["periods"]),
    }


def _comparables(service: MarketDataService, symbol: str, precio: float | None, eps: float | None) -> dict:
    """Valoración relativa ajustada, con los pares que se puedan reunir."""
    peers = _traer(service, "peers", symbol=symbol)
    if not peers or not peers.get("peers"):
        return {
            "disponible": False,
            "nota": f"Sin lista de comparables para {symbol}.",
        }

    filas = []
    for sym in [symbol, *peers["peers"][:MAX_PARES]]:
        f = _traer(service, "fundamentals", symbol=sym)
        if not f:
            continue
        m = f["metrics"]
        filas.append(
            {
                "symbol": sym,
                "multiplo": m.get("pe_ttm"),
                "crecimiento": m.get("revenue_growth_5y"),
                "calidad": m.get("roe"),
            }
        )

    objetivo = next((f for f in filas if f["symbol"] == symbol), None)
    if objetivo is None:
        return {"disponible": False, "nota": f"Sin fundamentales del propio {symbol}."}

    ajuste = ajustar_por_crecimiento_y_calidad(filas, objetivo, etiqueta_multiplo="P/E")
    salida = {**ajuste, "fuente_pares": peers.get("source")}

    # El BPA tiene que ser el COHERENTE con el múltiplo, no el de otra fuente.
    #
    # Los P/E de los pares vienen del proveedor de fundamentales (TTM, ajustado);
    # el BPA de EDGAR es anual y GAAP. Mezclarlos daba un resultado que se
    # contradecía a sí mismo dentro del mismo panel: el P/E salía FUERA del
    # intervalo y el precio implícito, DENTRO. Los dos números eran correctos por
    # separado y juntos no querían decir nada, porque cada uno vivía en un espacio
    # de múltiplos distinto. Se despeja el BPA del propio múltiplo del objetivo,
    # y entonces las dos lecturas coinciden siempre por construcción.
    eps_coherente = (
        precio / objetivo["multiplo"]
        if precio and objetivo.get("multiplo")
        else eps
    )

    if ajuste.get("disponible") and ajuste.get("fiable"):
        # Fiable y sin intervalo (la relación da un múltiplo negativo para este perfil):
        # no hay precio que dar, y la nota dice por qué. Caer a los cuartiles de abajo lo
        # achacaba a un ajuste «no fiable» con R² 0,99 y cambiaba el lado: 250–341 para
        # una acción a 90, «por debajo», cuando sus pares dicen que le toca muy poco.
        if ajuste.get("intervalo"):
            salida["precio_implicito"] = rango_de_precio_implicito(
                ajuste["intervalo"]["bajo"], ajuste["intervalo"]["alto"], eps_coherente, precio
            )
    elif ajuste.get("crudo") and eps_coherente:
        # Sin ajuste fiable, el rango sale de los cuartiles crudos de los pares y
        # se marca como NO ajustado. Enseñar el cuartil disfrazado de ajuste sería
        # lo mismo que no tener el módulo.
        salida["precio_implicito"] = {
            **rango_de_precio_implicito(
                ajuste["crudo"]["p25"], ajuste["crudo"]["p75"], eps_coherente, precio
            ),
            "ajustado": False,
            "aviso": (
                "Este rango sale del cuartil 25-75 de los múltiplos de los pares SIN "
                "ajustar por crecimiento ni calidad, porque el ajuste no salió "
                "fiable. Vale menos que uno ajustado y conviene leerlo sabiéndolo."
            ),
        }
    return salida


@router.post("/{symbol}")
def valorar(
    symbol: SimboloRuta,
    request: ValoracionRequest = Body(default_factory=ValoracionRequest),
    service: MarketDataService = Depends(get_service),
    session: Session = Depends(get_session),
):
    """Las cuatro valoraciones a la vez, con supuestos visibles y editables.

    Sin cuerpo, la app propone los escenarios desde el histórico de la empresa.
    Con cuerpo, manda lo que envíes: es tu tesis, no la suya. Los escenarios que
    no envíes los propone la app con las entradas de esta llamada.
    """
    symbol = validar_simbolo(symbol)
    datos = _cimientos(service, symbol)

    base_fcf = request.base_fcf if request.base_fcf is not None else datos["base_fcf"]
    net_debt = request.net_debt if request.net_debt is not None else datos["net_debt"]
    acciones = (
        request.shares_outstanding if request.shares_outstanding is not None
        else datos_numero(datos["shares_outstanding"])
    )
    if base_fcf is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "No se pudo calcular el flujo de caja libre del último ejercicio "
                "(faltan flujo operativo o capex en el filing). Puedes escribirlo tú "
                "en el campo de FCF de partida si lo tienes."
            ),
            headers={CABECERA_DATO_QUE_FALTA: "base_fcf"},
        )
    # Mismo patrón para la deuda y las acciones: sin ellas no hay valor por
    # acción, y lo honesto es decirlo y ofrecer el arreglo, no rellenar el
    # hueco con el supuesto más favorable.
    if net_debt is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "No se conoce la deuda neta de la empresa (el filing no trae deuda "
                "a largo ni a corto plazo). Sin ella no hay valor por acción: "
                "suponerla cero la valoraría como si no debiera nada. Puedes "
                "escribirla tú en el campo de deuda neta si la conoces."
            ),
            headers={CABECERA_DATO_QUE_FALTA: "net_debt"},
        )
    # Las del filing pueden faltar o venir a cero: sin acciones no hay valor por acción.
    # O ser las de otra acción (un ADR): las tuyas mandan, y entonces no se contrasta.
    accion = datos["base_de_acciones"] if request.shares_outstanding is None else {"motivo": None, "aviso": None}
    nota_escala = datos["nota_escala"] if request.shares_outstanding is None else None
    if accion["motivo"]:
        raise HTTPException(
            status_code=422,
            detail=(
                f"No hay valor por acción que dar: {accion['motivo']}. Puedes escribir tú las acciones en circulación, "
                "en la misma escala que el precio, en su campo."
            ),
            headers={CABECERA_DATO_QUE_FALTA: "shares_outstanding"},
        )
    if acciones is None or acciones <= 0:
        raise HTTPException(
            status_code=422,
            detail=(
                "No se conoce el número de acciones en circulación, así que no hay "
                "valor por acción. Puedes escribirlo tú en el campo de acciones en "
                "circulación si lo conoces."
            ),
            headers={CABECERA_DATO_QUE_FALTA: "shares_outstanding"},
        )

    supuestos = supuestos_con_procedencia(
        datos["crecimiento"],
        {k: v.model_dump() for k, v in request.escenarios.items()} if request.escenarios else None,
        base_fcf,
    )

    # 1) Escenarios, cada uno con su RANGO, y el rango global de todos.
    escenarios = escenarios_con_rango(supuestos, base_fcf, net_debt, acciones, request.years)
    global_ = rango_global(escenarios, datos["precio"], base_fcf)
    # Si tus escenarios no van de menos a más, se dice (revisión 15, H1). Solo
    # cuando pasa: lo propuesto siempre va en orden.
    aviso_orden = aviso_de_orden(escenarios, base_fcf)
    # El de un banco, junto al rango. Con tu propio FCF no hay nada que avisar: manda el tuyo.
    aviso_financiera = datos["aviso_financiera"] if request.base_fcf is None else None
    # La frase del intercambio, siempre que el bajista o el alcista que se usan
    # sean los propuestos e intercambiados, no solo sin cuerpo: «Recalcular con
    # mis supuestos» tras escribir la deuda neta la borraba con el bajista aún en
    # 15 % / 8 % y el alcista en 4 % / 11 % (revisión 15, H2).
    intercambiados = base_fcf < 0 and any(
        supuestos[n]["propuesto"] for n in ("bajista", "alcista") if n in supuestos
    )

    # 2) Sensibilidad ordenada sobre el escenario base.
    base = supuestos.get("base") or next(iter(supuestos.values()))
    sensibilidad = sensibilidad_ordenada(
        base_fcf, base["growth_rate"], base["discount_rate"], base["terminal_growth"],
        request.years, net_debt, acciones,
    )

    # 3) DCF inverso.
    market_cap = (datos["precio"] * acciones) if datos["precio"] and acciones else None
    if market_cap:
        curva = curva_de_crecimiento_implicito(
            market_cap=market_cap, base_fcf=base_fcf,
            terminal_growth=base["terminal_growth"], years=request.years, net_debt=net_debt,
        )
        contraste = juzgar_contra_el_pasado(curva, datos["crecimiento"])
        # El crecimiento de ingresos con el que se despeja el margen: el MEDIDO,
        # y si no lo hay, el supuesto DECLARADO. Antes era `revenue_cagr or 0.03`:
        # un 0,0 real se convertía en 3 % por ser *falsy*, y la ausencia del dato
        # en un 3 % que nadie veía.
        medido = datos_numero(datos["crecimiento"].get("revenue_cagr"))
        crecimiento_ingresos = (
            {"valor": medido, "supuesto": False}
            if medido is not None
            else {"valor": CRECIMIENTO_SUPUESTO, "supuesto": True,
                  "motivo": "sin crecimiento histórico de ingresos medible: supuesto del 3\u00a0%"}
        )
        margen = (
            margen_implicito(
                market_cap=market_cap, revenue=datos["revenue"],
                margen_actual=base_fcf / datos["revenue"],
                revenue_growth=crecimiento_ingresos["valor"],
                discount_rate=base["discount_rate"],
                terminal_growth=base["terminal_growth"],
                years=request.years, net_debt=net_debt,
            )
            if datos["revenue"]
            else {"disponible": False, "motivo": "Sin ingresos en el último ejercicio."}
        )
        if margen.get("disponible"):
            margen["crecimiento_de_ingresos"] = crecimiento_ingresos
            if crecimiento_ingresos["supuesto"]:
                margen["nota"] += " Ese crecimiento es un SUPUESTO: la empresa no tiene histórico de ingresos medible."
        inverso = {
            "disponible": True,
            "market_cap": market_cap,
            "curva": curva,
            "contraste": contraste,
            "margen": margen,
            "resumen": resumen_inverso(curva, margen, contraste),
        }
    else:
        inverso = {
            "disponible": False,
            "nota": (
                "Sin precio o sin número de acciones no hay capitalización, y sin "
                "capitalización no hay nada que invertir."
            ),
        }

    return {
        "symbol": symbol,
        "entradas": {
            "base_fcf": base_fcf,
            "net_debt": net_debt,
            # Si mandas tu deuda neta, manda la tuya y no hay nada parcial que avisar.
            "deuda_parcial": datos["deuda_parcial"] if request.net_debt is None else None,
            "nota_deuda": (
                nota_deuda_parcial(datos["deuda_parcial"])
                if request.net_debt is None and datos["deuda_parcial"] else None
            ),
            "shares_outstanding": acciones,
            "revenue": datos["revenue"],
            "eps": datos["eps"],
            "precio_actual": datos["precio"],
            "fiscal_year": datos["fiscal_year"],
            "crecimiento_historico": datos["crecimiento"],
            "years": request.years,
            "source": datos["source"],
            # La de los estados, también para lo que escribas: el DCF no convierte,
            # así que tu FCF o tu deuda se leen en esa misma moneda.
            "moneda": datos["moneda"],
        },
        "escenarios": escenarios,
        "rango_global": global_,
        "sensibilidad": sensibilidad,
        "dcf_inverso": inverso,
        "comparables": _comparables(service, symbol, datos["precio"], datos["eps"]),
        "nota_supuestos": (
            "Los supuestos de partida salen del crecimiento histórico REAL de la "
            f"empresa, acotado al {fmt_pct(CRECIMIENTO_MAXIMO, 0)} — extrapolar a "
            "perpetuidad el mejor quinquenio es el error más común del DCF casero. "
            "Cámbialos: son un punto de arranque, no una opinión de la app."
            + (
                " Con el FCF de partida negativo, crecer es quemar más caja: la app propone "
                "el bajista con los supuestos que más agrandan la quema (más crecimiento, "
                "menos descuento) y el alcista con los que menos."
                if intercambiados
                else ""
            )
            # De dónde salen las acciones con que se divide, si no son las del filing
            # tal cual o no se pudo comprobar que fueran las de este precio.
            + "".join(f" {n}" for n in (nota_escala, accion["aviso"]) if n)
        ),
        **({"aviso_orden": aviso_orden} if aviso_orden else {}),
        **({"aviso_financiera": aviso_financiera} if aviso_financiera else {}),
        # Suelto además de en la nota: la ficha pinta el rango sin ella, y un ADR salía
        # «dentro del rango» sin decir que el rango quizá sea por acción ordinaria.
        **({"aviso_acciones": a} if (a := " ".join(n for n in (nota_escala, accion["aviso"]) if n)) else {}),
        "disclaimer": (
            "Aquí no hay ningún precio objetivo, y no por estilo: no existe en el "
            "código un campo donde quepa uno. Los escenarios dan rangos, los "
            "comparables dan un intervalo de predicción y el DCF inverso da una "
            "curva. Un DCF no dice cuánto vale una empresa; dice qué implican unos "
            "supuestos, y los supuestos son tuyos."
        ),
        "computed_by": "app",  # aritmética local, sin LLM
    }
