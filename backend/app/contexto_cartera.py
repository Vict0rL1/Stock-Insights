"""La cartera como entrada de cálculo: pesos en moneda base y series convertidas.

La contribución al riesgo, el riesgo de añadir una idea y el coste de
oportunidad necesitan lo mismo: cada posición abierta con su peso sobre el
total (en dólares, al precio y al tipo que ya se conocían en la fecha del
cálculo; hoy, los últimos) y su histórico de cierres EN
DÓLARES (convertido con el tipo de CADA fecha: con el de hoy, el riesgo de
divisa de una acción canadiense desaparecería). Se construye aquí una vez, con
las reglas de la cartera:

- sin precio → sin peso, fuera, nombrada; no vale cero;
- sin moneda o sin tipo de cambio → fuera, nombrada; no se supone dólar;
- varios lotes del mismo símbolo → una posición.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Callable
from weakref import WeakKeyDictionary

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import datos, desdoblamientos
from app import punto_en_el_tiempo as pit
from app.analysis import fx
from app.analysis import historial as hist
from app.analysis.decision import clase_del_simbolo, stop_guardado
from app.db.models import Instrument, Position
from app.desdoblamientos import Consulta
from app.formato import plural
from app.providers.base import DataNotFoundError
from app.providers.router import SIN_CUOTA, AllProvidersFailedError
from app.snapshots import iso_utc

INDICE_MERCADO = "SPY"


# --- Los lotes, en la escala de acciones de hoy ----------------------------------


@dataclass(frozen=True)
class Lote:
    """Un lote de `positions` tal como se lee HOY, desdoblamientos incluidos.

    Diez NVDA a 397,70 anotadas antes del 10×1 son hoy cien a 39,77, y así viene el
    precio: comparado con lo guardado, ganar un 254 % salía como un −64,6 %, «stop
    perforado» y un aviso de vender (24 dic). La fila no se reescribe: se ajusta al
    leerla, y por eso esto es una copia y no el objeto de SQLAlchemy, que el próximo
    `commit` guardaría ya ajustado y volvería a ajustar en la lectura siguiente."""

    id: int | None
    quantity: float
    cost_basis: float
    stop: float | None
    stop_provisional: bool | None
    opened_at: datetime
    closed_at: datetime | None
    registrado_en: datetime | None
    # Entre lo que se dividen el coste y el stop guardados, y por lo que se multiplican
    # las acciones: solo difieren tras una escisión (`desdoblamientos.es_desdoblamiento`).
    factor: float = 1.0
    factor_acciones: float = 1.0
    # «se desdobló 10×1 el 10 jun 2024», para decirlo en la fila. None: ninguno.
    desdoblamiento: str | None = None
    # No se pudo comprobar si hubo alguno: van las cifras con los que se conocen, y se
    # dice. Perforado sigue avisando; «por encima» no se puede afirmar (`estado_del_stop`).
    desdoblamientos_sin_comprobar: bool = False
    # Hubo uno y no se sabe si el lote se anotó antes o después: la frase que lo dice.
    escala_dudosa: str | None = None


def escala_de(lote) -> datetime | date:
    """Cuándo se escribieron las cifras del lote: al anotarlo (`registrado_en`), que no es
    cuando se compró (`opened_at`).

    Los anteriores a esa columna no lo guardan. Con microsegundos, su `opened_at` es la
    hora que puso la app al anotarlos (la pantalla nunca mandó una fecha), y vale igual.
    Sin ellos es un día que tecleó alguien por la API: se compró entonces, y de cuándo se
    anotó no dice nada (`_se_sabe_la_escala`)."""
    if lote.registrado_en is not None:
        return lote.registrado_en
    return lote.opened_at if lote.opened_at.microsecond else pit.dia_utc(lote.opened_at)


def _se_sabe_la_escala(lote) -> bool:
    return lote.registrado_en is not None or bool(lote.opened_at.microsecond)


def _escala_mas_protectora(splits: list[dict] | None, desde: date) -> date:
    """De todas las escalas en que pudo escribirse un lote, el día de la que deja el
    stop más alto. Por encima de ese stop, lo está en cualquiera de ellas.

    Cien NVDA a 39,77 con el stop en 35, compradas en 2023 y anotadas ya tras el 10×1:
    ajustadas otra vez eran mil a 3,977 con el stop en 3,50, y a 30 salían «por encima»
    y ganando un 654 % (24 dic)."""
    dias = [desde, *(d for d, _ in desdoblamientos.lista(splits) if d > desde)]
    return min(dias, key=lambda d: desdoblamientos.factor_desde(splits, d))


# --- Preguntar por los desdoblamientos --------------------------------------------------

# Cuánto se recuerda lo contestado, también un fallo. Una carga de Mi cartera lee los
# lotes cuatro veces, y ni un fallo de Yahoo (tres intentos y 3 s de espera) ni un
# símbolo que no conoce se guardan en la caché de datos.
RECORDAR_SEGUNDOS = 900
# Con tantos fallos seguidos, de símbolos distintos, es la fuente la que no contesta, y no
# se pregunta por los demás hasta pasado ese rato: con diez posiciones y Yahoo dando 401,
# Mi cartera tardaba 30 s más (24 dic). Dos y no uno: si no, un solo símbolo que falle
# siempre dejaría a todos los demás sin comprobar.
FALLOS_PARA_CALLAR = 2


class _Memoria:
    """Lo que ha contestado UN servicio hace un momento."""

    def __init__(self):
        self.cerrojo = threading.Lock()  # Mi cartera pide tres cosas a la vez
        self.vistos: dict[str, tuple[float, date, Consulta]] = {}
        self.fallos_seguidos = 0
        self.callada_desde: float | None = None


_consultados: WeakKeyDictionary = WeakKeyDictionary()
_AL_CREAR = threading.Lock()


def _memoria_de(service) -> _Memoria:
    with _AL_CREAR:
        try:
            return _consultados.setdefault(service, _Memoria())
        except TypeError:  # un servicio que no admite referencias débiles
            return _Memoria()


def renovar(service, tipo: str, symbol: str) -> dict | None:
    """Vuelve a pedir un dato aunque su copia siga vigente, y la cambia por la nueva. Si
    falla, la copia se queda: tirarla antes dejaría sin ella a quien la usa. None si el
    servicio no tiene fuentes (los que solo leen lo guardado)."""
    cache, fuentes = getattr(service, "cache", None), getattr(service, "router", None)
    if cache is None or fuentes is None:
        return None
    payload = fuentes.fetch(tipo, symbol=symbol)
    cache.set(tipo, {"symbol": symbol}, payload)
    return {**payload, "fetched_at": iso_utc(datetime.now(timezone.utc))}


def _copia_guardada(service, symbol: str) -> dict | None:
    """La última copia de sus desdoblamientos, vigente o caducada."""
    cache = getattr(service, "cache", None)
    if cache is None:
        return None
    vencido = getattr(cache, "get_vencido", None)
    return cache.get("splits", {"symbol": symbol}) or (vencido("splits", {"symbol": symbol}) if vencido else None)


def _leer(copia: dict | None, apertura: date) -> Consulta:
    """Una copia llega hasta hoy si se pidió después de la última apertura, y no por estar
    dentro de sus 24 h: la de ayer por la tarde no sabe del desdoblamiento de esta mañana."""
    if copia is None:
        return Consulta()
    pedida = copia.get("fetched_at")
    al_dia = (copia.get("estado") != datos.Estado.VIEJO.value if pedida is None
              else not desdoblamientos.abrio_despues(apertura, pedida))
    return Consulta(list(copia.get("splits") or []), al_dia)


def _consultar(service, symbol: str, apertura: date, memoria: _Memoria, insistir: bool) -> Consulta:
    visto = memoria.vistos.get(symbol)
    reciente = visto is not None and visto[1] == apertura and time.monotonic() - visto[0] <= RECORDAR_SEGUNDOS
    if reciente and visto[2].al_dia:
        return visto[2]
    guardada = _leer(_copia_guardada(service, symbol), apertura)
    if guardada.al_dia:
        return guardada
    callada = memoria.callada_desde is not None and time.monotonic() - memoria.callada_desde <= RECORDAR_SEGUNDOS
    if (reciente or callada) and not insistir:
        return guardada
    try:
        payload = renovar(service, "splits", symbol)
        consulta = _leer(service.get("splits", symbol=symbol) if payload is None else payload, apertura)
    except DataNotFoundError:
        consulta = Consulta([], True)
    except AllProvidersFailedError as exc:
        if exc.reasons and all(m == SIN_CUOTA for m in exc.reasons.values()):
            return guardada  # el tope de cada minuto: no costó nada y se recupera solo
        consulta = guardada
    except (KeyError, AttributeError):
        consulta = guardada
    memoria.fallos_seguidos = 0 if consulta.al_dia else memoria.fallos_seguidos + 1
    memoria.callada_desde = time.monotonic() if memoria.fallos_seguidos >= FALLOS_PARA_CALLAR else None
    memoria.vistos[symbol] = (time.monotonic(), apertura, consulta)
    return consulta


def desdoblamientos_desde(service, symbol: str, momento, *, insistir: bool = False) -> Consulta:
    """Los desdoblamientos de `symbol`, si pudo haber alguno después de `momento`.

    No se pregunta si no ha abierto ninguna sesión desde entonces, que es lo normal al
    anotar: lo escrito hoy está en la escala de hoy. `al_dia` a False si no se pudo
    comprobar hasta hoy, que no es «no hubo ninguno»; quien juzga un stop sigue avisando
    y no da nada por bueno. `insistir`: vuelve a preguntar aunque la fuente acabe de
    fallar, para lo que se va a GUARDAR."""
    apertura = desdoblamientos.ultima_apertura(datetime.now(timezone.utc))
    pudo_haber = desdoblamientos.abrio_despues(apertura, momento)
    if service is None:
        return Consulta() if pudo_haber else Consulta([], True)
    memoria = _memoria_de(service)
    with memoria.cerrojo:
        if pudo_haber:
            return _consultar(service, symbol, apertura, memoria, insistir)
        # Lo ya sabido, sin preguntar: antes de abrir, Yahoo puede dar ya el de hoy. Si
        # contara para el lote y no para la lista de ayer por la tarde, uno perforaría al otro.
        visto = memoria.vistos.get(symbol)
        sabidos = visto[2].splits if visto else (_copia_guardada(service, symbol) or {}).get("splits")
        return Consulta(list(sabidos or []), True)


def _sin_ruido(valor: float | None) -> float | None:
    """Quita el error de coma flotante de multiplicar y dividir: con un 3×1, un stop de
    75,1 puede volver como 75,10000000000001, y la rejilla, que redondea hacia arriba,
    lo dejaría en 75,11."""
    return None if valor is None else round(valor, 9)


def lote_de_hoy(lote: Position, symbol: str, consulta: Consulta) -> Lote:
    """`lote` en la escala de hoy: el único sitio que ajusta una posición. Puro."""
    desde, splits = escala_de(lote), consulta.splits
    dicho, dudosa = desdoblamientos.describir(splits, desde), None
    if dicho and not _se_sabe_la_escala(lote):
        desde, dudosa = _escala_mas_protectora(splits, desde), f"{dicho} y no se sabe si la anotaste antes o después"
    factor = desdoblamientos.factor_desde(splits, desde)
    de_acciones = desdoblamientos.factor_de_acciones_desde(splits, desde)
    quantity, coste, stop, provisional = lote.quantity, lote.cost_basis, lote.stop, lote.stop_provisional
    if factor != 1.0:
        if provisional is None:
            # Si un lote antiguo es provisional se deduce de que su stop sea EXACTAMENTE
            # el punto medio de su clase: ajustado, un redondeo lo volvería «fijado».
            provisional = stop_guardado(stop, coste, clase_del_simbolo(symbol))["provisional"]
        quantity = _sin_ruido(desdoblamientos.acciones(quantity, de_acciones))
        coste = _sin_ruido(desdoblamientos.por_accion(coste, factor))
        stop = _sin_ruido(desdoblamientos.por_accion(stop, factor))
    return Lote(
        id=lote.id, quantity=quantity, cost_basis=coste, stop=stop, stop_provisional=provisional,
        opened_at=lote.opened_at, closed_at=lote.closed_at, registrado_en=lote.registrado_en, factor=factor,
        factor_acciones=de_acciones,
        desdoblamiento=(f"{dudosa}: comprueba las acciones y el precio de compra" if dudosa else
                        f"{dicho}: tus acciones siguen como las anotaste, compruébalas en tu broker"
                        if dicho and de_acciones != factor else dicho),
        desdoblamientos_sin_comprobar=not consulta.al_dia, escala_dudosa=dudosa,
    )


def leer_lote(service, lote: Position, symbol: str, *, insistir: bool = False) -> Lote:
    return lote_de_hoy(lote, symbol, desdoblamientos_desde(service, symbol, escala_de(lote), insistir=insistir))


def leer_lote_guardado(service, lote: Position, symbol: str) -> Lote:
    """El lote con los desdoblamientos que ya se conocen, sin preguntar por más: para los
    vendidos, que no se vigilan y son uno por cada venta que se anotó nunca."""
    copia = _copia_guardada(service, symbol)
    return lote_de_hoy(lote, symbol, Consulta(list((copia or {}).get("splits") or []), copia is not None))


# Lo que del bloque `price` de una señal va en la escala de la acción; lo demás son
# porcentajes y posiciones relativas, que un desdoblamiento no mueve.
_CIFRAS_DEL_PRECIO = ("last", "low_52w", "high_52w", "sma50", "sma200")


def senal_de_hoy(service, senal: dict | None) -> dict | None:
    """Una señal de la lista con su precio en la escala de hoy, como los lotes.

    La lista se sirve seis horas, y caducada hasta siete días, con los precios de cuando
    se calculó. Con el lote ya ajustado, GE a 14,08 en la lista de ayer y agrupada 1×10
    esta mañana «perforaba» el stop de 120, el correo mandaba vender y la acción estaba
    a 140,80; tras un 10×1, «llevas un +1.025 %» (24 dic). `escala`, el día del último
    desdoblamiento aplicado, evita contarlo dos veces: la misma señal pasa por la decisión
    y por el repaso. Una copia, nunca en su sitio."""
    precio = (senal or {}).get("price")
    if not precio:
        return senal
    escrito = precio.get("escala") or precio.get("as_of")
    splits = desdoblamientos_desde(service, senal.get("symbol"), escrito).splits
    factor = desdoblamientos.factor_desde(splits, escrito)
    if factor == 1.0:
        return senal

    def hoy(valor):
        return _sin_ruido(desdoblamientos.por_accion(datos.numero(valor), factor))

    return {**senal, "price": {
        **precio, **{c: hoy(precio[c]) for c in _CIFRAS_DEL_PRECIO if c in precio},
        **({"spark": [hoy(v) for v in precio["spark"]]} if precio.get("spark") else {}),
        "escala": desdoblamientos.lista(splits)[-1][0].isoformat(),
    }}


def leer_lotes(session: Session, service, cuales: Callable[[Position], bool] | None = None) -> list[tuple[Lote, Instrument]]:
    """Las filas de `positions` que pasan `cuales`, en la escala de hoy, con su
    instrumento. Por aquí pasan todos los que leen posiciones (la cartera, su riesgo,
    la curva, el motor, los avisos y el coste de oportunidad): con una lectura propia
    en cada uno, el que se olvidara de ajustar volvería a decir «vende»."""
    filas = session.execute(
        select(Position, Instrument).join(Instrument, Position.instrument_id == Instrument.id)
    ).all()
    return [(leer_lote(service, p, i.symbol), i) for p, i in filas if cuales is None or cuales(p)]


def agregar_lotes(lotes: list, stops: list[dict] | None = None, clase: str = "accion") -> dict | None:
    """Varios lotes abiertos del mismo símbolo, como UNA posición para decidir.

    - cantidad: la suma; coste: el medio ponderado;
    - stop: el MÁS PROTECTOR de los fijados (el más alto), cada uno leído como lo
      lee el Portafolio (`decision.stop_guardado`: en la rejilla hacia arriba, y
      el provisional de un lote abierto sin histórico, como no fijado). Si un lote
      de 95 está perforado a 93, la posición tiene un stop perforado aunque otro
      lote no tenga stop guardado. Los lotes sin stop se cuentan y se dicen.

    Con `stops` (el de cada lote, `portfolio.stop_del_lote`: el fijado o, sin él,
    el recalculado desde SU coste, el mismo que mira el repaso), y varios lotes
    con alguno sin stop guardado, el más protector de TODOS, y se marca
    (`stop_recalculado`) si es el de un lote sin stop guardado. Con solo los
    fijados, KO con un lote de coste 100 y stop 70 y otro viejo sin stop y coste
    130 decidía con 70 a 104: Inicio decía «KO bajó de tu límite de pérdida»
    (119,60, el del lote viejo) y la ficha «Mantener… ni ha llegado a tu stop»
    (revisión 15, costuras H1). Un solo lote sin stop no cambia: el motor lo
    recalcula desde su coste con su propia volatilidad.
    """
    if not lotes:
        return None
    cantidad = sum(l.quantity for l in lotes)
    leidos = [stop_guardado(l.stop, l.cost_basis, clase, l.stop_provisional) for l in lotes]
    fijados = [x["stop"] for x in leidos if x["stop"] is not None]
    stop = max(fijados) if fijados else None
    recalculado = False
    # Provisional si el stop que decide es el de un lote abierto sin histórico:
    # recalculado (con `stops`) o, sin ningún fijado, el que el motor recalcula.
    provisional = stop is None and any(x["provisional"] for x in leidos)
    if stops is not None and len(lotes) > 1 and len(fijados) < len(lotes):
        con_stop = [s for s in stops if datos.precio(s["stop"]) is not None]
        if con_stop:
            mas = max(con_stop, key=lambda s: (s["stop"], s["stop_fijado_al_abrir"]))
            stop, recalculado = mas["stop"], not mas["stop_fijado_al_abrir"]
            provisional = bool(mas.get("stop_provisional"))
    return {
        "quantity": cantidad,
        "cost_basis": sum(l.quantity * l.cost_basis for l in lotes) / cantidad if cantidad else None,
        "stop": stop,
        "lotes": len(lotes),
        "lotes_sin_stop": sum(1 for x in leidos if x["stop"] is None),
        "abierta_desde": iso_utc(min(l.opened_at for l in lotes)),
        # Solo si lo es: sin la clave, la posición es la de antes (golden master).
        **({"stop_recalculado": True} if recalculado else {}),
        **({"stop_provisional": True} if provisional else {}),
    }


def lote_abierto_en(lote: Position | Lote, ahora: datetime | None) -> bool:
    """¿Estaba abierto el lote en `ahora` (None: hoy), con lo que la app sabía entonces?

    Comprado ya (`opened_at`), ANOTADO ya (`registrado_en`) y sin cerrar. La
    fecha de compra la escribe el usuario: sin la de registro, un lote anotado
    hoy con fecha de hace un mes entraba en la reconstrucción de ayer, cuando la
    app no sabía nada de él (decisión de Victor, 30 nov). Un lote anotado antes
    de que existiera la columna (`registrado_en` NULL) no se puede comprobar y
    entra como hasta ahora, por su fecha de compra; la reconstrucción lo dice
    (`lotes_sin_registro`). La misma regla para decidir y para la cartera del
    contexto: antes eran dos copias.
    """
    if ahora is None:
        return lote.closed_at is None
    if pit.disponible_en(lote.opened_at, ahora) is False or pit.disponible_en(lote.registrado_en, ahora) is False:
        return False
    return lote.closed_at is None or pit.disponible_en(lote.closed_at, ahora) is False


def _es_reconstruccion(ahora: datetime | None) -> bool:
    """¿Se reconstruye el pasado? Con el margen de lo que tarda el propio
    cálculo, para que un análisis en vivo que empezó hace unos segundos no lo
    parezca."""
    return ahora is not None and pit.descargado_a_tiempo(datetime.now(timezone.utc), ahora) is False


def sin_registro(lotes: list[Lote], ahora: datetime | None) -> dict:
    """Lo que una reconstrucción del pasado no pudo comprobar de estos lotes:
    cuántos se anotaron antes de que la app guardara cuándo (`registrado_en`
    NULL), con su aviso. Entran por su fecha de compra, como antes, pero quizá
    se anotaron después de `ahora` (decisión de Victor, 30 nov: «se tratan como
    hasta ahora, dicho»). En vivo, nada: lo anotado ya se sabe. Sin la clave,
    la posición es la de antes (golden master)."""
    n = sum(1 for lote in lotes if lote.registrado_en is None) if _es_reconstruccion(ahora) else 0
    if not n:
        return {}
    return {
        "lotes_sin_registro": n,
        "aviso_registro": (
            f"{n} {plural(n, 'lote anotado', 'lotes anotados')} antes de que la app guardara cuándo se anota "
            f"cada uno: {plural(n, 'entra', 'entran')} por su fecha de compra, aunque quizá "
            f"{plural(n, 'se anotó', 'se anotaron')} después de esta fecha."
        ),
    }


def lotes_abiertos(session: Session, ahora: datetime | None = None, service=None) -> dict[str, list[Lote]]:
    """{símbolo: sus lotes} de lo abierto en `ahora` (por defecto, hoy), con
    la regla de `lote_abierto_en` y en la escala de hoy (`leer_lotes`; sin
    `service` no hay con qué ajustarlos: solo para saber qué hay abierto).

    También al reconstruir el pasado: los cierres de entonces los da la fuente en
    la escala de hoy, así que el lote tiene que estar en esa misma."""
    por_simbolo: dict[str, list] = {}
    for lote, instrumento in leer_lotes(session, service, lambda p: lote_abierto_en(p, ahora)):
        por_simbolo.setdefault(instrumento.symbol, []).append(lote)
    return por_simbolo


def posiciones_para_decidir(session: Session, ahora: datetime | None = None, service=None) -> dict[str, dict]:
    """{símbolo: posición agregada} de lo abierto en `ahora` (por defecto, hoy).

    Antes la lista diaria hacía un dict por símbolo sobre las filas de lotes y
    se quedaba con el último: con dos lotes, el coste y el stop del otro se
    perdían en silencio.

    Con `service` y en vivo, el stop de los lotes sin stop guardado entra en el
    agregado (`agregar_lotes`, con `portfolio.stop_del_lote`, el del repaso). En
    una reconstrucción del pasado no: el recalculado usaría la volatilidad de la
    caché de hoy, información posterior a la fecha.
    """
    from app.routers.portfolio import stop_del_lote

    en_vivo = not _es_reconstruccion(ahora)
    salida = {}
    for s, l in lotes_abiertos(session, ahora, service).items():
        clase = clase_del_simbolo(s)
        sin_fijar = any(stop_guardado(lote.stop, lote.cost_basis, clase, lote.stop_provisional)["stop"] is None
                        for lote in l)
        stops = ([stop_del_lote(service, s, lote.stop, lote.cost_basis, lote.stop_provisional) for lote in l]
                 if service is not None and en_vivo and len(l) > 1 and sin_fijar else None)
        salida[s] = {**agregar_lotes(l, stops, clase), **sin_registro(l, ahora),
                     # Para que la traza no dé por comprobado un stop que podría ir en otra escala.
                     **({"desdoblamientos_sin_comprobar": True}
                        if any(lote.desdoblamientos_sin_comprobar for lote in l) else {})}
    return salida


# Lo urgente arriba; lo que no se sabe, antes que lo que está bien.
_ORDEN_DEL_STOP = {"perforado": 0, "sin_comprobar": 1, "por_encima": 2}

# De dónde sale cada precio con que se mira un stop (`precio_fuente`).
FUENTES_DEL_PRECIO = {"cotizacion": "la cotización", "cierre_de_la_lista": "el último cierre de la lista"}

SIN_ESCALA = ("no se pudo comprobar si se ha desdoblado desde que la anotaste: su stop podría ir en otra escala que "
              "el precio")


def _precios_para_el_stop(service, symbol: str, senal: dict | None) -> tuple[list[dict], str | None]:
    """Los precios con que mirar el stop de `symbol`, el más reciente primero, y
    la moneda de la cotización.

    La cotización (`_cotizacion`, la misma de 60 s que usa el Portafolio) para
    todas, y el último cierre de la lista como reserva si la empresa está en ella.
    Con solo el de la lista, KO a 112 con el stop en 116 salía «por encima» en
    Hoy (el cierre de la descarga masiva, 117, de hasta 12 h: 6 de caché de la
    descarga y 6 de la lista) y perforada en el Portafolio; y en NASDAQ, donde KO
    no está, perforada también: la misma posición cambiaba de estado según el
    mercado elegido (revisión 13)."""
    from app.routers.portfolio import _cotizacion

    precios = []
    cotizado, moneda, estado = _cotizacion(service, symbol)
    if datos.precio(cotizado) is not None:
        precios.append({"precio": datos.precio(cotizado), "fuente": "cotizacion", "estado": estado["estado"],
                        "proveedor": estado.get("fuente"), "fecha": estado.get("publicado"),
                        **({"obtenido": estado["obtenido"]} if estado.get("obtenido") else {}),
                        **({"ya_no_cotiza": True} if estado.get("ya_no_cotiza") else {})})
    bloque = (senal or {}).get("price") or {}
    if datos.precio(bloque.get("last")) is not None:
        precios.append({"precio": datos.precio(bloque["last"]), "fuente": "cierre_de_la_lista",
                        "estado": bloque.get("estado") or "valido", "proveedor": bloque.get("source"),
                        # `fecha`: cuándo se descargó, que es lo que dice si el lote ya
                        # existía. `fecha_cierre`: de qué día es, que es lo que se escribe, y
                        # `sesion_cerrada`: si ese día había acabado (`pit.sesion_cerrada`).
                        "fecha": bloque.get("as_of"),
                        **{k: bloque[k] for k in ("fecha_cierre", "sesion_cerrada") if bloque.get(k) is not None}})
    return precios, moneda


def precios_del_lote(precios: list[dict], abierto_en) -> list[dict]:
    """De los precios de un símbolo, los que dicen algo del stop de UN lote: los
    de cuando ese lote ya existía (`punto_en_el_tiempo.descargado_a_tiempo`, con
    el margen de lo que se pide durante el cálculo: la cotización de la caché
    de 60 s pedida un momento antes de anotar la compra es la de ahora).

    El último cierre de la lista guardada (118) es de antes de comprar NVDA a 130
    con el stop en 119,60: perforaba el stop de un lote abierto hace una hora y Mi
    cartera, Inicio y la fila decían «Vender» por un precio de antes de tenerla,
    hasta 7 días con la lista caducada (revisión 15, cartera H4). Sin fecha no se
    puede probar que sea anterior: cuenta (fail-safe, un stop perforado no se
    calla por falta de un dato).

    La cotización se compara por cuándo se PIDIÓ (`obtenido`), no por la hora del
    precio (`fecha`, la que se enseña): con el mercado cerrado, la de ahora es la del
    último cruce. AAPL anotada un domingo a 400 con el stop en 380 y cotizando a
    342,43 salía «sin comprobar» en vez de «perforado» hasta la sesión del lunes
    (24 dic). El cierre de la lista no: puede llevar días guardado."""
    return [p for p in precios if pit.descargado_a_tiempo(abierto_en, p.get("obtenido") or p.get("fecha")) is not False]


def _clave_del_stop(lote: dict) -> tuple:
    return (lote["stop"], lote["stop_fijado_al_abrir"])


def estado_del_stop(precios: list[dict], lotes: list[dict], ahora: datetime, moneda: str | None = None) -> dict:
    """El estado del stop de una posición (todos sus lotes) o de UN lote, con una
    sola regla para el repaso por símbolo y para la fila de cada lote.

    `precios`: los de `_precios_para_el_stop`, el más reciente primero. `lotes`:
    el stop de cada lote (`portfolio.stop_del_lote`) con su `abierto_en`.
    `moneda`: la de esos precios, para escribirlos en el motivo.
    Devuelve `{estado, elegido, lote, motivo}`: el precio que decide el estado y
    el lote cuyo stop se sirve (el perforado más alto, o el más alto de todos).

    Fail-safe: `perforado` si algún precio de cuando el lote existía
    (`precios_del_lote`) está en o por debajo de su stop (regla del motor,
    `stop_perforado`); `por_encima` solo con todos los lotes con stop y, para
    cada uno, una COTIZACIÓN válida de cuando existía por encima; si no,
    `sin_comprobar` con su motivo. También si no se pudo comprobar que el stop vaya en
    la escala del precio (`desdoblamientos_sin_comprobar` del lote).

    Solo la cotización puede dar `por_encima`; el último cierre de la lista,
    perforar sí. Con la cotización rescatada de hace 20 min (`viejo`), el cierre
    de hace 10 h (`valido`: su reloj es el de la lista, 6 h) daba «por encima»
    con un precio más antiguo que el viejo; Inicio decía «Nada urgente» y la fila
    del mismo lote, «sin comprobar» (revisión 15, cartera H1). Y sin ninguna
    cotización, ni siquiera vieja, el cierre de la lista daba `por_encima`
    (revisión 13): un cierre de hace horas no dice dónde está el precio ahora.
    Ahora es `sin_comprobar`, citando ese cierre y su fecha (decisión de Victor,
    30 nov), en Inicio, Mi cartera, la fila, la ficha, Explorar y los correos,
    que leen esta regla.
    """
    from app.analysis.decision import stop_perforado
    from app.formato import GUION, ZONA_MERCADO, fmt_antiguedad, fmt_fecha, fmt_precio

    hay_cotizacion = any(p["fuente"] == "cotizacion" for p in precios)

    def prueban(ps: list[dict]) -> list[dict]:
        return [p for p in ps if p["estado"] == datos.Estado.VALIDO.value and p["fuente"] == "cotizacion"]

    por_lote = [(lote, precios_del_lote(precios, lote.get("abierto_en"))) for lote in lotes]
    con_stop = [(lote, ps) for lote, ps in por_lote if datos.precio(lote["stop"]) is not None]
    mayor = max((lote for lote, _ in con_stop), key=_clave_del_stop) if con_stop else None
    perforados = [
        (lote, perfora) for lote, ps in con_stop
        if (perfora := next((p for p in ps if stop_perforado(p["precio"], lote["stop"])), None)) is not None
    ]
    if perforados:
        lote, elegido = max(perforados, key=lambda x: _clave_del_stop(x[0]))
        return {"estado": "perforado", "elegido": elegido, "lote": lote, "motivo": None}
    if not precios:
        return {"estado": "sin_comprobar", "elegido": None, "lote": mayor,
                "motivo": "sin precio (ninguna fuente dio su cotización)"}
    if len(con_stop) < len(lotes):
        faltan = len(lotes) - len(con_stop)
        return {"estado": "sin_comprobar", "elegido": (prueban(precios) or precios)[0], "lote": mayor,
                "motivo": ("sin stop" if len(lotes) == 1 else f"{faltan} de sus {len(lotes)} lotes sin stop")
                + " (ni fijado al abrir ni coste con que calcularlo)"}
    sin_prueba = [(lote, ps) for lote, ps in con_stop if not prueban(ps)]
    if not sin_prueba:
        de_mayor = next(ps for lote, ps in con_stop if lote is mayor)
        if any(lote.get("desdoblamientos_sin_comprobar") for lote, _ in con_stop):
            # Tras un agrupamiento que aún no se conoce, 110 está «por encima» de un stop
            # de 12 que en la escala de hoy es 120.
            return {"estado": "sin_comprobar", "elegido": prueban(de_mayor)[0], "lote": mayor, "motivo": SIN_ESCALA}
        return {"estado": "por_encima", "elegido": prueban(de_mayor)[0], "lote": mayor, "motivo": None}
    if all(not ps for _, ps in sin_prueba):
        # Todo lo que hay es de antes de abrirlo: el último cierre de la lista.
        cierre = precios[0]
        edad = fmt_antiguedad(cierre["fecha"], ahora)
        lotes_sin = "el lote" if len(lotes) == 1 else f"{len(sin_prueba)} de sus {len(lotes)} lotes"
        return {"estado": "sin_comprobar", "elegido": cierre, "lote": mayor,
                "motivo": f"sin precio desde que abriste {lotes_sin}: {FUENTES_DEL_PRECIO[cierre['fuente']]} "
                          f"({'sin fecha' if edad == GUION else edad}) es de antes de la compra"}
    if not hay_cotizacion:
        # Solo el último cierre de la lista: por encima del stop no prueba nada.
        cierre = precios[0]
        dia = cierre.get("fecha_cierre") or cierre.get("fecha")
        fecha = f" el {fmt_fecha(dia, zona=ZONA_MERCADO)}" if dia else ", sin fecha"
        que = FUENTES_DEL_PRECIO[cierre["fuente"]]
        if cierre.get("sesion_cerrada") is False:
            # Descargado a media sesión: es el precio de entonces, no el cierre del día.
            que = "un precio de la lista de antes del cierre"
            fecha += f" ({fmt_antiguedad(cierre.get('fecha'), ahora)})"
        return {"estado": "sin_comprobar", "elegido": cierre, "lote": mayor,
                "motivo": f"solo {que}, {fmt_precio(cierre['precio'], moneda)}{fecha}: sin cotización de ahora"}
    elegido = precios[0]
    if elegido.get("ya_no_cotiza"):
        return {"estado": "sin_comprobar", "elegido": elegido, "lote": mayor,
                "motivo": f"no ha vuelto a cotizar desde el {fmt_fecha(elegido['fecha'], zona=ZONA_MERCADO)} "
                          "(la han comprado, la han excluido de la bolsa o está suspendida)"}
    edad = fmt_antiguedad(elegido["fecha"], ahora)
    return {"estado": "sin_comprobar", "elegido": elegido, "lote": mayor,
            "motivo": (f"solo hay un precio viejo ({FUENTES_DEL_PRECIO[elegido['fuente']]}, "
                       f"{'sin fecha' if edad == GUION else edad}): estaba por encima del stop, pero no se "
                       "puede afirmar que lo siga")}


def pendientes_de_la_lista(lista: dict | None) -> set[str]:
    """Las empresas del mercado de una lista PARCIAL que aún no ha puntuado.

    La primera pasada del día puntúa 40 o 120 de 502: KO (Consumer Staples, el
    tercer sector) quedaba sin puntuar y el repaso la servía `en_lista: False`,
    como una de otro mercado; Explorar la pintaba «Fuera de EE. UU. — S&P 500» e
    Inicio afirmaba «la regla no manda vender ni reducir ninguna» de una empresa
    que la regla aún no había mirado (revisión 15, costuras H2). Vacío con la
    lista completa o sin lista: entonces lo que no está es de fuera o sin datos."""
    from app.analysis.markets import load_market

    if not lista or lista.get("complete") is not False:
        return set()
    try:
        mercado = load_market(lista.get("market_key") or lista.get("market") or "")
    except KeyError:
        return set()
    universo = {c["symbol"] for companias in mercado["sectors"].values() for c in companias}
    vistas = {s.get("symbol") for s in lista.get("signals") or []} | {
        u.get("symbol") for u in lista.get("unavailable") or []}
    return universo - vistas


def senales_para_el_stop(lista: dict | None, estado: str | None) -> list[dict]:
    """Las señales de la lista, con su precio VIEJO si la lista es vieja.

    El repaso usa el último cierre de la lista como reserva y lo trata según su
    `estado`; en una lista caducada ese bloque seguía diciendo «valido» (lo era
    cuando se calculó) y un cierre de hace días por encima del stop habría dado
    «por encima». Viejo, el repaso lo deja `sin_comprobar`.

    Vivía en `pregunta_ia` y solo lo usaba la IA: Hoy, con la copia caducada que
    sirve `vencida=aceptar` (hasta 7 días), repasaba con el cierre «valido» y
    daba «por encima» con yfinance caído, STALE → PASS (revisión 14). Aquí, una
    vez, para todos los que repasan con una lista guardada."""
    senales = list((lista or {}).get("signals") or [])
    if estado != datos.Estado.VIEJO.value:
        return senales
    return [
        {**s, "price": {**(s.get("price") or {}), "estado": datos.Estado.VIEJO.value}} if s.get("price") else s
        for s in senales
    ]


def stops_de_la_cartera(session: Session, service, senales: list[dict], *,
                        pendientes: set[str] | None = None, simbolos: set[str] | None = None) -> dict:
    """El stop de CADA posición abierta, esté o no en la lista del día.

    Hoy solo miraba las posiciones del mercado barrido: STOP (fuera del S&P 500,
    stop en 110 y cotizando a 104) salía como «sin valorar» en el aviso del
    tamaño, que no habla de stops, y la cabecera decía «Para vender 0 · nada
    urgente» y «1 en cartera» con tres abiertas (revisión 12, visual). Se calcula
    en cada petición y no viaja en la caché de la lista: una posición abierta o
    un stop subido después de calcularla también cuentan.

    El stop, el de CADA lote (`portfolio.stop_del_lote`, el mismo del
    Portafolio): el fijado al abrir o, sin él, el recalculado desde el coste de
    ese lote. Con el agregado de los lotes (el más alto de los fijados), un lote
    viejo sin stop y coste 130 estaba perforado a 104 en el Portafolio y Hoy
    decía «por encima» con el stop 70 del otro lote; y en la lista, sin
    `levels` en su decisión, «sin stop» aunque hubiera coste (revisión 13). El
    símbolo está perforado si lo está cualquiera de sus lotes; se sirve el stop
    del perforado más alto o, si ninguno lo está, el más alto de todos.

    El estado, con `estado_del_stop` (la misma regla que la fila de cada lote en
    `/api/portfolio`): fail-safe, con los precios de cuando cada lote existía;
    lo que no se puede comprobar es `sin_comprobar` con su motivo (sin precio, un
    lote sin stop, solo un precio viejo o solo precios de antes de la compra). Un
    precio viejo por encima del stop daba `por_encima` y la tarjeta, «nada
    urgente»: lo que no se puede comprobar pasaba por lo que está bien (revisión 13).

    `pendientes` (`pendientes_de_la_lista`): las del mercado que una lista parcial
    aún no ha puntuado; se marcan (`pendiente`) para no servirlas como de otro
    mercado (revisión 15, costuras H2). `simbolos`: solo esos (la ficha).

    Coste: una cotización por posición, de la caché de 60 s (la del Portafolio).
    Con las fuentes caídas, la primera petición paga los reintentos (tres por
    fuente, 3 s de espera por fuente y posición) y el fallo se recuerda un
    minuto (`cache.RECORDAR_FALLO`): las pasadas que encadena la pantalla no
    vuelven a llamar.
    """
    from app.routers.portfolio import stop_del_lote

    ahora = datetime.now(timezone.utc)
    lotes = lotes_abiertos(session, service=service)
    if simbolos is not None:
        lotes = {s: l for s, l in lotes.items() if s in simbolos}
    por_simbolo = {s.get("symbol"): s for s in senales or []}
    monedas = dict(session.execute(
        select(Instrument.symbol, Instrument.currency).where(Instrument.symbol.in_(list(lotes)))
    ).all()) if lotes else {}
    filas = []
    for symbol, del_simbolo in lotes.items():
        senal = senal_de_hoy(service, por_simbolo.get(symbol))
        precios, moneda_cotizada = _precios_para_el_stop(service, symbol, senal)
        stops = [{**stop_del_lote(service, symbol, lote.stop, lote.cost_basis, lote.stop_provisional),
                  "abierto_en": lote.opened_at, "desdoblamientos_sin_comprobar": lote.desdoblamientos_sin_comprobar}
                 for lote in del_simbolo]
        con_stop = [s for s in stops if datos.precio(s["stop"]) is not None]
        moneda = moneda_cotizada or monedas.get(symbol)
        e = estado_del_stop(precios, stops, ahora, moneda)
        elegido, servido = e["elegido"], e["lote"]
        filas.append({
            "symbol": symbol,
            "en_lista": senal is not None,
            # Del mercado de la lista, pero la lista (parcial) aún no la ha puntuado.
            "pendiente": senal is None and symbol in (pendientes or set()),
            "precio": elegido["precio"] if elegido else None,
            "precio_estado": elegido["estado"] if elegido else "desconocido",
            # De dónde y de cuándo es ese precio, para escribirlo junto a la cifra.
            "precio_fuente": elegido["fuente"] if elegido else None,
            "precio_proveedor": elegido["proveedor"] if elegido else None,
            "precio_fecha": elegido["fecha"] if elegido else None,
            # Todos los que se miraron, el más reciente primero: perforada por el
            # cierre de la lista, la cotización de ahora puede estar por encima.
            "precios": precios,
            "moneda": moneda,
            # Hacia abajo, como lo sirve el motor: es el umbral de «en o por debajo de».
            "stop": datos.redondear_precio(servido["stop"], hacia="abajo") if servido else None,
            "stop_fijado_al_abrir": bool(servido and servido["stop_fijado_al_abrir"]),
            "stop_por_clase": bool(servido and servido["stop_por_clase"]),
            # Abierto sin histórico: no fijado, se recalcula (decisión de Victor, 30 nov).
            "stop_provisional": bool(servido and servido["stop_provisional"]),
            "lotes": len(stops),
            # Lotes sin stop guardado: el suyo se recalcula desde su coste, como en
            # el Portafolio, y sin histórico es el punto medio de su clase.
            "lotes_recalculados": sum(1 for s in con_stop if not s["stop_fijado_al_abrir"]),
            "lotes_por_clase": sum(1 for s in con_stop if s["stop_por_clase"]),
            "lotes_provisionales": sum(1 for s in con_stop if s["stop_provisional"]),
            "lotes_sin_stop": len(stops) - len(con_stop),
            "estado": e["estado"],
            "motivo": e["motivo"],
            # Un «perforado» puede ser falso, y quien lo escribe lo dice
            # (`avisos._descripcion_del_stop`).
            **({"desdoblamientos_sin_comprobar": True}
               if any(lote.desdoblamientos_sin_comprobar for lote in del_simbolo) else {}),
            **({"escala_dudosa": dudosa}
               if (dudosa := next((lote.escala_dudosa for lote in del_simbolo if lote.escala_dudosa), None)) else {}),
        })
    filas.sort(key=lambda f: (_ORDEN_DEL_STOP[f["estado"]], f["symbol"]))
    return {
        "abiertas": len(lotes),
        "en_lista": sum(1 for f in filas if f["en_lista"]),
        "posiciones": filas,
    }


def repaso_con_la_lista_guardada(session: Session, service, simbolos: set[str] | None = None) -> dict:
    """El estado de CADA posición por símbolo, de la misma fuente que Explorar.

    Mi cartera e Inicio contaban con `stop_perforado` por lote y solo la
    cotización, y Explorar con el repaso (`contexto_cartera.stops_de_la_cartera`,
    que también mira el último cierre de la lista) y las decisiones de la lista
    (`avisos.ts`, `avisosDeCartera`): KO era «Vender» en Explorar y «en orden» en
    las otras dos; una venta por puntuación no salía en ninguna de ellas; y dos
    lotes eran dos posiciones en Inicio (revisión 14). Aquí se sirve el MISMO
    repaso, con la lista del día que Explorar enseña al abrir —la guardada de
    `vencida=aceptar`, la vigente o la última caducada con su precio VIEJO
    (`senales_para_el_stop`)—, sin calcular nada, y las filas de esa lista de las
    posiciones abiertas. Las tres pantallas pasan esto por `avisosDeCartera`.

    El mercado, el de Inicio y el que abre Explorar (`DEFAULT_MARKET`): el cierre
    de reserva y la decisión de la lista son de ese mercado, como en Explorar con
    él elegido. Sin lista guardada, `lista: None`: solo la cotización, y la
    pantalla dice que no se ha mirado la decisión de la lista. Un fallo no se
    calla ni cuesta la cartera: `error`, como en Hoy (`_repaso_de_stops`).

    La decisión de cada posición, recalculada con tu cartera de ahora, como la
    sirve Explorar (`signals.decisiones_con_la_cartera_de_ahora`, decisión de
    Victor del 30 nov, M3): con la de la lista guardada, un stop subido después o
    una posición abierta después decían en Inicio otra cosa que en Explorar.

    `lista` dice también si la lista es parcial (`completa`, `puntuadas` de
    `pedidas`) y cada posición del mercado aún sin puntuar va `pendiente`: con
    la primera pasada del día (40 de 502), Inicio afirmaba «la regla no manda
    vender ni reducir ninguna» de posiciones que la regla no había mirado y
    nada en la respuesta permitía saberlo (revisión 15, costuras H2).
    `simbolos`: solo esas posiciones (la ficha de una empresa).

    Vivía en el router de la cartera (`_repaso_con_la_lista_guardada`); está
    aquí, sin cambiar nada, para que la vigilancia con la app cerrada
    (`scripts/revisar_alertas.py`) avise de los stops con el MISMO repaso que
    Inicio y Mi cartera, y no con una regla suya.
    """
    from fastapi import HTTPException

    from app.analysis.markets import DEFAULT_MARKET
    from app.registro import log
    from app.routers.signals import _lista_guardada, decisiones_con_la_cartera_de_ahora

    try:
        try:
            lista = _lista_guardada(DEFAULT_MARKET, service)
        except HTTPException:
            lista = None  # ninguna guardada esta semana: un 404, no un fallo
        estado = (lista or {}).get("estado") or datos.Estado.VALIDO.value
        if lista is not None:
            lista = {**lista, "signals": decisiones_con_la_cartera_de_ahora(
                lista.get("signals") or [], posiciones_para_decidir(session, service=service), session, service,
                lista.get("asset_class", "accion"))}
        senales = senales_para_el_stop(lista, estado)
        repaso = stops_de_la_cartera(session, service, senales, pendientes=pendientes_de_la_lista(lista),
                                     simbolos=simbolos)
    except Exception:  # noqa: BLE001 — la cartera sigue y lo dice
        log("riesgo").exception("Cartera: no se pudo repasar el stop de las posiciones")
        return {
            "abiertas": None, "en_lista": None, "posiciones": [], "senales": [], "lista": None,
            "error": "No se pudo repasar el stop de tus posiciones: ninguna se ha comprobado "
                     "(el motivo está en el log del backend).",
        }
    abiertas = {p["symbol"] for p in repaso["posiciones"]}
    return {
        **repaso,
        "senales": [s for s in senales if s.get("symbol") in abiertas],
        "lista": None if lista is None else {
            "mercado": DEFAULT_MARKET,
            "as_of": lista.get("as_of"),
            "estado": estado,
            "antiguedad_segundos": lista.get("antiguedad_segundos") if estado == datos.Estado.VIEJO.value else None,
            # Sin el campo (una lista guardada sin él), None: no se sabe, no «completa».
            "completa": lista.get("complete"),
            "puntuadas": lista.get("scored"),
            "pedidas": lista.get("requested"),
        },
    }


def convertir_serie(serie: list[tuple[date, float]], moneda: str | None, fx_series: dict) -> list[tuple[date, float]] | None:
    """Cierres en moneda local → en dólares, con el tipo vigente en cada fecha."""
    if moneda == fx.BASE:
        return serie
    tipos = fx.puntos_en_banda(moneda, fx_series.get(moneda))
    if not tipos:
        return None
    fechas, valores = [f for f, _ in sorted(tipos)], [v for _, v in sorted(tipos)]
    salida = []
    for d, p in serie:
        t = hist._vigente(fechas, valores, d)
        if t:
            salida.append((d, p / t))
    return salida or None


def construir(session: Session, service, *, descargar: bool = False, ahora: datetime | None = None) -> dict:
    """{posiciones, series (en USD), sin_peso, mercado, total_usd}. Nunca lanza
    por una posición: la que falla queda fuera con su motivo."""
    from app.routers.portfolio import (
        _cotizacion,
        _fx_completo,
        _payloads_largos,
        _puntos,
        _resolver_divisa,
        _serie_de_hoy,
    )

    from app.oportunidad import _tipo_en, _ultimas_anotaciones

    ahora = ahora or datetime.now(timezone.utc)
    agregadas: dict[str, dict] = {}
    # Abierta en `ahora`, con la misma regla que `posiciones_para_decidir`
    # (`lote_abierto_en`). Antes se filtraba en SQL por `closed_at IS NULL`:
    # en una reconstrucción, una posición abierta ese día y cerrada después
    # desaparecía del capital y de los comparables, mientras el mismo
    # análisis la daba por abierta (revisión de A5).
    for pos, inst in leer_lotes(session, service, lambda p: lote_abierto_en(p, ahora)):
        a = agregadas.setdefault(inst.symbol, {"symbol": inst.symbol, "nombre": inst.name, "sector": inst.sector,
                                               "industria": inst.industry, "cantidad": 0.0, "coste": 0.0,
                                               "stops": [], "abierta_desde": pos.opened_at, "instrument": inst,
                                               "lotes": []})
        a["lotes"].append(pos)
        a["cantidad"] += pos.quantity
        a["coste"] += pos.quantity * pos.cost_basis
        # Como lo lee el Portafolio: en la rejilla y, el provisional, sin fijar.
        a["stops"].append(stop_guardado(pos.stop, pos.cost_basis, clase_del_simbolo(inst.symbol),
                                        pos.stop_provisional)["stop"])
        a["abierta_desde"] = min(a["abierta_desde"], pos.opened_at)

    # Las cotizaciones antes que el histórico largo: el margen de descarga va
    # anclado a `ahora`, y pedir primero el histórico de todas las posiciones lo
    # consumía (revisión de 2f8d84b).
    cotizaciones = {s: _cotizacion(service, s) for s in agregadas}
    largos, fallos = _payloads_largos(service, list(agregadas) + [INDICE_MERCADO], descargar)
    crudas = {s: _puntos(p["bars"]) for s, p in largos.items()}
    reconstruccion = _es_reconstruccion(ahora)
    sin_peso, valoradas = [], []
    monedas = set()
    for a in agregadas.values():
        precio, moneda, estado = cotizaciones[a["symbol"]]
        sin_precio = "sin precio: fuera de los pesos (no vale cero)"
        posterior = precio is not None and pit.descargado_a_tiempo(estado.get("publicado"), ahora) is False
        if posterior or (precio is None and reconstruccion):
            # Sin cotización de entonces, el último cierre que ya existía: un
            # precio viejo, y se dice, como en `seccion_mercado`. Una cotización
            # posterior a la fecha es información futura (la reconstrucción del
            # 12 pesaba cada posición con el precio del 15), y que hoy no haya
            # cotización no cambia lo que valía entonces (revisión de A5).
            # Solo al reconstruir: en vivo, sin cotización la posición queda
            # fuera y nombrada, como en /api/portfolio. Con el cierre viejo de la
            # caché entraba en los pesos, el coste de oportunidad y el tamaño sin
            # que nada lo dijera, y los dos totales no cuadraban (revisión 4).
            # El que se vio ese día: el ajustado por los dividendos de después es menor.
            # En la escala de hoy, como las acciones del lote: con un largo de hace cinco
            # días y un 10×1 de hace dos, cien acciones a 900 «valían» 90.000 (24 dic).
            cierres = (_serie_de_hoy(service, a["symbol"], largos.get(a["symbol"]), "close_sin_dividendos")
                       or _serie_de_hoy(service, a["symbol"], largos.get(a["symbol"]), "close"))
            previos = [c for d, c in cierres if pit.barra_disponible(d, ahora)]
            if previos:
                precio, estado = previos[-1], {"estado": "viejo"}
            else:
                precio, estado = None, {"estado": "desconocido"}
                if posterior:
                    sin_precio = ("sin precio en esa fecha: la cotización es posterior y no hay un cierre "
                                  "anterior en caché (no vale cero)")
        cruda = _resolver_divisa(session, service, a["instrument"], moneda)
        # Una moneda en peniques (GBX) se sabe cuál es: decir «desconocida»
        # escondía el motivo (auditoría del 19 oct, hermano del 500 de la cartera).
        try:
            moneda, sin_moneda = fx.normalizar(cruda), "moneda desconocida: no se supone dólar"
        except fx.SinTipo as exc:
            moneda, sin_moneda = None, str(exc)
        a.update(precio=datos.precio(precio), moneda=moneda, precio_estado=estado.get("estado"))
        if a["precio"] is None:
            sin_peso.append({"symbol": a["symbol"], "motivo": sin_precio})
            continue
        if moneda is None:
            sin_peso.append({"symbol": a["symbol"], "motivo": sin_moneda})
            continue
        monedas.add(moneda)
        valoradas.append(a)

    # También las monedas del efectivo anotado: con toda la cartera en dólares y
    # efectivo en CAD, la ficha no tenía con qué convertirlo y lo daba por
    # desconocido mientras Hoy sí lo sumaba; dos tamaños para la misma idea
    # (revisión de M3).
    monedas_efectivo = {c.moneda for c in _ultimas_anotaciones(session, ahora)}
    # Con el momento del análisis: sin él, la serie llegaba hasta hoy y
    # `fx_series` (que también lee el efectivo) llevaba los tipos posteriores
    # (decisión de Victor, 30 nov).
    _, fx_series, _ = _fx_completo(service, monedas | monedas_efectivo, ahora=ahora)
    for a in valoradas:
        # Con el tipo que ya se conocía en `ahora`, el mismo que usa el efectivo
        # (`oportunidad._tipo_en`). Con el último de la serie, una reconstrucción
        # del 12 convertía los CAD de la posición a 1,50 (el tipo del 14) y los
        # del efectivo a 1,30: dos tipos para la misma divisa en el mismo capital
        # (revisión de A2).
        motivo = f"sin tipo de cambio para {a['moneda']}"
        try:
            tipo = None if a["moneda"] == fx.BASE else _tipo_en(fx_series.get(a["moneda"]), ahora, a["moneda"])
        except fx.SinTipo as exc:
            tipo, motivo = None, str(exc)
        por_usd = 1.0 if a["moneda"] == fx.BASE else (tipo or {}).get("por_usd")
        a["valor_usd"] = a["precio"] * a["cantidad"] / por_usd if por_usd else None
        if a["valor_usd"] is None:
            sin_peso.append({"symbol": a["symbol"], "motivo": motivo})
    valoradas = [a for a in valoradas if a.get("valor_usd")]
    total = sum(a["valor_usd"] for a in valoradas)

    series = {}
    for a in valoradas:
        s = crudas.get(a["symbol"])
        conv = convertir_serie(s, a["moneda"], fx_series) if s else None
        if conv:
            series[a["symbol"]] = [(d, p) for d, p in conv if pit.barra_disponible(d, ahora)]

    posiciones = [
        {
            "symbol": a["symbol"], "nombre": a["nombre"], "sector": a["sector"], "industria": a["industria"],
            "moneda": a["moneda"], "peso": a["valor_usd"] / total if total else None,
            "valor_usd": round(a["valor_usd"], 2), "cantidad": a["cantidad"],
            "coste_medio": a["coste"] / a["cantidad"] if a["cantidad"] else None,
            "precio": a["precio"], "precio_estado": a["precio_estado"],
            "stop": max(a["stops"]) if a["stops"] and all(s is not None for s in a["stops"]) else None,
            "abierta_desde": iso_utc(a["abierta_desde"]),
            **sin_registro(a["lotes"], ahora),
            **({"motivo": f"sin histórico: {fallos.get(a['symbol'])}"} if a["symbol"] not in series else {}),
        }
        for a in valoradas
    ] + [{"symbol": x["symbol"], "peso": None, "motivo": x["motivo"],
          **sin_registro(agregadas[x["symbol"]]["lotes"], ahora)} for x in sin_peso]
    return {
        "posiciones": posiciones,
        "series": series,
        "mercado": crudas.get(INDICE_MERCADO),
        "total_usd": round(total, 2) if total else None,
        "sin_peso": sin_peso,
        "fx_series": fx_series,
    }
