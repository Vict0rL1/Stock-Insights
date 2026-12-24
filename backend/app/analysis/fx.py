"""Divisas. Sumar dólares con euros sin convertir es la peor clase de error.

Hasta ahora la app sumaba `market_value` de todas las posiciones sin mirar en
qué moneda estaba cada una. Una posición canadiense y otra estadounidense se
sumaban como si un dólar fuera lo mismo que el otro, y eso no daba un aviso ni
un hueco: daba **un número perfectamente creíble y equivocado**, del que luego
cuelgan los pesos, el presupuesto de riesgo y la concentración.

## La trampa de FRED, que es donde se rompe esto de verdad

FRED publica los tipos de cambio pero **NO con una dirección uniforme**:

    DEXCAUS  =  dólares canadienses por UN dólar estadounidense   (1,37)
    DEXUSEU  =  dólares estadounidenses por UN euro               (1,08)

Los dos son «el cambio con el dólar» y van en sentidos opuestos. Invertir uno
sin darse cuenta convierte 1,37 en 0,73: la cartera no falla, no avisa, y sale
casi el doble o casi la mitad. Por eso aquí la dirección va **escrita a mano en
cada entrada, con el título literal de la serie al lado**, y no deducida de un
patrón que parece regular hasta que deja de serlo.

## Cuando no se puede convertir, no se suma

La alternativa —convertir con un tipo inventado, o peor, sumar sin convertir—
produce un total que parece completo. Aquí lo que no se puede convertir queda
FUERA del total y se nombra, igual que hace `estres_en_crisis` con la cobertura.
Un total parcial que se sabe parcial sirve; uno que se cree completo, no.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from app import punto_en_el_tiempo as pit
from app.etiquetas import etiqueta
from app.formato import fmt_fecha, fmt_num, plural

# Serie de FRED por divisa, con su dirección explícita.
#
# `por_usd=True`  -> la serie da UNIDADES DE ESA MONEDA por un dólar (CAD/USD).
# `por_usd=False` -> la serie da DÓLARES por una unidad de esa moneda (USD/EUR).
#
# El título es el de FRED, copiado tal cual: es lo que hace comprobable la
# dirección sin salir de este fichero.
SERIES: dict[str, dict] = {
    "CAD": {"serie": "DEXCAUS", "por_usd": True,
            "titulo": "Canadian Dollars to One U.S. Dollar"},
    "EUR": {"serie": "DEXUSEU", "por_usd": False,
            "titulo": "U.S. Dollars to One Euro"},
    "GBP": {"serie": "DEXUSUK", "por_usd": False,
            "titulo": "U.S. Dollars to One U.K. Pound Sterling"},
    "AUD": {"serie": "DEXUSAL", "por_usd": False,
            "titulo": "U.S. Dollars to One Australian Dollar"},
    "JPY": {"serie": "DEXJPUS", "por_usd": True,
            "titulo": "Japanese Yen to One U.S. Dollar"},
    "CHF": {"serie": "DEXSZUS", "por_usd": True,
            "titulo": "Swiss Francs to One U.S. Dollar"},
    "MXN": {"serie": "DEXMXUS", "por_usd": True,
            "titulo": "Mexican Pesos to One U.S. Dollar"},
    "SEK": {"serie": "DEXSDUS", "por_usd": True,
            "titulo": "Swedish Kronor to One U.S. Dollar"},
    "NOK": {"serie": "DEXNOUS", "por_usd": True,
            "titulo": "Norwegian Kroner to One U.S. Dollar"},
    "DKK": {"serie": "DEXDNUS", "por_usd": True,
            "titulo": "Danish Kroner to One U.S. Dollar"},
    "HKD": {"serie": "DEXHKUS", "por_usd": True,
            "titulo": "Hong Kong Dollars to One U.S. Dollar"},
    "SGD": {"serie": "DEXSIUS", "por_usd": True,
            "titulo": "Singapore Dollars to One U.S. Dollar"},
    "CNY": {"serie": "DEXCHUS", "por_usd": True,
            "titulo": "Chinese Yuan Renminbi to One U.S. Dollar"},
    "INR": {"serie": "DEXINUS", "por_usd": True,
            "titulo": "Indian Rupees to One U.S. Dollar"},
    "BRL": {"serie": "DEXBZUS", "por_usd": True,
            "titulo": "Brazilian Reals to One U.S. Dollar"},
    "KRW": {"serie": "DEXKOUS", "por_usd": True,
            "titulo": "South Korean Won to One U.S. Dollar"},
}

# Rango de 30 años de cada divisa, en unidades de la moneda por un dólar: el
# mínimo y el máximo de su serie diaria de FRED (H.10, el cambio de mediodía en
# Nueva York) de 1996 a 2025 —el euro, desde que existe, en 1999—, redondeados
# hacia fuera. La fecha de cada extremo, al lado. La tabla vive solo aquí: la
# banda, el detector de inversión, la coherencia y los tests salen de ella.
#
# Sustituye a las bandas de antes, puestas a ojo y tan anchas que no veían una
# inversión cerca de la paridad (decisión de Victor, 30 nov; propuesta del
# revisor B6). La libra a 0,75 por dólar, leída del revés, da 1,33: dentro de su
# vieja banda (0,4–1,5) y fuera de esta (0,43–1,03). El euro (0,92 → 1,09) y el
# franco (0,80 → 1,25) se quedan dentro también con la banda de 30 años, porque
# en 30 años los dos han estado a un lado y al otro de la paridad: es su
# `zona_ciega`, dicha, y ahí la dirección la protege solo `SERIES`, escrita a mano.
#
# Cifras de FRED tal como las recuerda quien escribió la tabla, sin descargarlas
# al escribirla (la sesión no tenía red): `coherencia.rango_historico` las
# compara con la serie real en `./start.sh validar`. Una divisa que salga de su
# rango y del margen no se convierte (`SinTipo`, con su motivo): si es un
# movimiento real y no una serie del revés, se amplía AQUÍ, a mano y con la fecha.
RANGOS_30_ANOS: dict[str, tuple[float, float]] = {
    "CAD": (0.91, 1.62),        # nov 2007 / ene 2002
    "EUR": (0.62, 1.21),        # jul 2008 (1,60 USD por euro) / oct 2000 (0,83)
    "GBP": (0.47, 0.94),        # nov 2007 (2,11 USD por libra) / sep 2022 (1,07)
    "AUD": (0.90, 2.08),        # jul 2011 (1,10 USD por AUD) / abr 2001 (0,48)
    "CHF": (0.70, 1.83),        # ago 2011 / oct 2000
    "JPY": (75.0, 162.0),       # oct 2011 / jul 2024
    "MXN": (7.2, 25.5),         # 1996 / mar 2020
    "SEK": (5.8, 11.4),         # abr 2008 / sep 2022
    "NOK": (4.9, 12.0),         # jul 2008 / mar 2020
    "DKK": (4.6, 9.1),          # jul 2008 / oct 2000
    "HKD": (7.69, 7.85),        # 2003 / el lado débil del corredor desde 2005
    "SGD": (1.19, 1.86),        # jul 2011 / 2001
    "CNY": (6.0, 8.35),         # ene 2014 / 1996
    "INR": (34.5, 91.0),        # 1996 / dic 2025
    "BRL": (0.95, 6.3),         # 1996 / dic 2024
    "KRW": (760.0, 1970.0),     # 1996 / dic 1997
}
# Desde dónde mide la tabla, para pedirle a FRED la misma serie al comprobarla.
INICIO_RANGOS = "1996-01-01"

# Cuánto se ensancha el rango por cada lado: un 10 % (el suelo, ÷1,1; el techo,
# ×1,1). Lo bastante para que un extremo nuevo no se rechace al día siguiente,
# y lo bastante poco para que la libra del revés quede fuera en todo su rango
# (en su mínimo de 2022, 0,94 por dólar: del revés, 1,06, y el techo es 1,03) y
# el dólar canadiense a 1,37, del revés (0,73), también (el suelo es 0,83).
MARGEN_BANDA = 0.10


def banda(moneda: str) -> tuple[float, float] | None:
    """La banda de cordura de una divisa: su rango de 30 años con el margen.

    NO es una validación de mercado: es un detector de inversión. Una divisa sin
    rango propio no tiene banda y no se comprueba, como antes las que no la
    tenían, y la nota de la cartera y `./start.sh validar` lo dicen: mejor sin
    guarda que con una que rechace un tipo legítimo por estar puesta a ojo."""
    rango = RANGOS_30_ANOS.get(moneda)
    if rango is None:
        return None
    bajo, alto = rango
    return bajo / (1 + MARGEN_BANDA), alto * (1 + MARGEN_BANDA)


def zona_ciega(moneda: str) -> tuple[float, float] | None:
    """Los tipos cuya inversa también cae en la banda: ahí, una serie leída del
    revés pasaría el detector. None si no hay ninguno (o no hay banda).

    Es la intersección de la banda con su inversa. El euro y el franco, a sus
    niveles de 2025, viven dentro de la suya; el dólar canadiense, el
    australiano y el real solo entraron en sus años cerca de la paridad."""
    b = banda(moneda)
    if b is None:
        return None
    bajo, alto = max(b[0], 1 / b[1]), min(b[1], 1 / b[0])
    return (bajo, alto) if bajo <= alto else None


BASE = "USD"
# Un tipo de hace una semana no mueve una decisión de cartera; uno de hace un
# año sí. Por encima de esto se sigue usando pero se dice la fecha.
DIAS_FRESCO = 7


_MONEDA_DE_SERIE = {info["serie"]: moneda for moneda, info in SERIES.items()}


def moneda_de_serie(serie: str) -> str | None:
    """«DEXCAUS» → «CAD». None si la serie no es un tipo de cambio de la tabla."""
    return _MONEDA_DE_SERIE.get(serie)


class SinTipo(Exception):
    """No hay tipo utilizable. El motivo va en el mensaje y acaba en pantalla."""


# Céntimos que algunas fuentes dan como si fueran la moneda, con la moneda de
# la que son la centésima parte.
SUBUNIDADES = {"GBX": "GBP", "GBP.": "GBP", "ZAC": "ZAR", "ILA": "ILS"}
# Yahoo los escribe con la última letra en minúscula: «GBp» son peniques y
# «GBP», libras. Pasarlo a mayúsculas a ciegas convertía 72 peniques en 72
# libras, un valor cien veces mayor y sin aviso (revisión de A3).
_SUBUNIDADES_EN_MINUSCULA = {"GBp": "GBX", "GBx": "GBX", "ZAc": "ZAC"}


def codigo(moneda) -> str | None:
    """El código de una moneda tal como llega de una fuente, en mayúsculas y sin
    confundir una subunidad con su moneda. La única forma de leerlo: la
    cotización, el perfil y lo que se guarda en el instrumento pasan por aquí."""
    if not isinstance(moneda, str) or not moneda.strip():
        return None
    m = moneda.strip()
    return _SUBUNIDADES_EN_MINUSCULA.get(m, m.upper())


def normalizar(moneda: str | None) -> str | None:
    m = codigo(moneda)
    # Convertir céntimos como si fueran la moneda daría un valor cien veces
    # mayor, así que se rechazan en vez de adivinar. El motivo no pide corregir
    # la divisa: no hay dónde, viene del proveedor y se vuelve a leer en cada
    # consulta (revisión de A3).
    if m in SUBUNIDADES:
        madre = SUBUNIDADES[m]
        raise SinTipo(
            f"«{m}» son céntimos de {madre}, no una moneda: sumarlos como {madre} daría un valor cien "
            "veces mayor. Es la divisa que da el proveedor de la cotización y la app no convierte "
            "céntimos, así que la posición queda fuera de los totales."
        )
    return m


def a_por_usd(moneda: str, valor: float) -> float:
    """Pasa la observación de FRED a «unidades de `moneda` por un dólar».

    Es la única función que toca la dirección, y por eso está sola: si la
    inversión estuviera repartida por varios sitios, arreglarla en uno y no en
    otro daría una cartera que cuadra a medias.
    """
    info = SERIES.get(moneda)
    if info is None:
        raise SinTipo(f"No hay serie de FRED configurada para {moneda}.")
    # Un NaN pasa por `<= 0` (es False) y antes solo lo paraba la banda: en una
    # divisa sin banda propia, entraba (decisión de Victor, 30 nov).
    if not math.isfinite(valor):
        raise SinTipo(f"Tipo no numérico para {moneda}.")
    if valor <= 0:
        raise SinTipo(f"Tipo no positivo para {moneda}: {fmt_num(valor, 4, ceros=False)}.")
    return valor if info["por_usd"] else 1.0 / valor


def comprobar_banda(moneda: str, por_usd: float) -> None:
    """Detector de inversión: fuera de la banda de la divisa (`banda`), `SinTipo`."""
    b = banda(moneda)
    if b is None:
        return
    bajo, alto = b
    if not (bajo <= por_usd <= alto):
        raise SinTipo(
            # Corto: quien lo enseña lo recorta a 200 caracteres, y lo que importa va primero.
            f"El tipo de {moneda} sale {fmt_num(por_usd, 4)} por dólar, fuera de su banda de 30 años "
            f"({fmt_num(bajo, 2, ceros=False)}–{fmt_num(alto, 2, ceros=False)}): casi seguro que la serie "
            f"{SERIES[moneda]['serie']} está leída del revés (si fuera un movimiento real, se amplía a mano). "
            "No se convierte."
        )


def en_banda(moneda: str, por_usd: float) -> bool:
    """`comprobar_banda` como pregunta, para filtrar los puntos de una serie."""
    try:
        comprobar_banda(moneda, por_usd)
    except SinTipo:
        return False
    return True


def puntos_en_banda(moneda: str, serie: list[tuple[date, float]] | None) -> list[tuple[date, float]]:
    """La serie sin los puntos fuera de banda, para convertir el pasado fecha a
    fecha: un punto así cuenta como un día sin publicar y vale el anterior.

    `serie_por_usd` solo mira la mediana (un valor raro suelto no es una serie
    del revés) y conservaba el punto: la serie en dólares de una candidata en CAD
    salía con la volatilidad cien veces mayor con un 13 por 1,30, y un punto
    intermedio inventaba un salto del −90 % (revisión 4). El tipo de una fecha
    concreta (`oportunidad._tipo_en`, `tipo_desde_observaciones`) no se filtra:
    se rechaza con su motivo."""
    return [(f, v) for f, v in serie or [] if en_banda(moneda, v)]


def comprobar_serie(serie_id: str | None, valores: list[float | None]) -> None:
    """La serie de FRED de una moneda, dentro de su banda (ítem 1.12).

    La usa `validacion` al recibir la respuesta del proveedor: una serie leída
    del revés (CAD a 0,73 por dólar) es un fallo del proveedor, como un NaN, y
    no un dato. Antes solo se detectaba al convertir, con la respuesta ya
    guardada en caché, así que se rechazaba en cada lectura sin probar otra
    fuente. Se mira la mediana, como en `serie_por_usd`: un valor raro suelto
    no es una inversión. Una serie que no es de tipo de cambio pasa sin mirar."""
    moneda = _MONEDA_DE_SERIE.get(serie_id or "")
    utiles = sorted(v for v in valores if v is not None and v > 0)
    if moneda is None or not utiles:
        return
    comprobar_banda(moneda, a_por_usd(moneda, utiles[len(utiles) // 2]))


def de_donde(tipo: dict) -> str:
    """De dónde salió un tipo, para escribirlo: «FRED DEXCAUS» o «Yahoo Finance».

    Sin clave de FRED lo da Yahoo, y la pantalla lo seguía firmando con la serie de FRED
    (24 dic)."""
    fuente = tipo.get("fuente")
    return etiqueta(fuente) if fuente and fuente != "fred" else f"FRED {tipo.get('serie')}"


def tipo_desde_observaciones(moneda: str, puntos: list[dict], ahora, obtenido_en=None, fuente: str | None = None) -> dict:
    """La última observación de FRED que ya se conocía en `ahora` -> tipo por dólar.

    FRED publica huecos como `.` en días de fiesta, así que se busca hacia atrás
    hasta encontrar un número. Si el más reciente es viejo se usa igual y se
    dice su fecha: un tipo de hace tres días es información; uno sin fecha es un
    número suelto.

    `ahora` es el momento del análisis y `obtenido_en`, cuándo se descargó la
    serie (`conocidos_en`). Antes se contaba desde `date.today()` y se cogía la
    última observación de la serie aunque fuera posterior: un análisis a una
    fecha pasada convertía con el tipo de hoy (decisión de Victor, 30 nov). En
    vivo, con la serie recién descargada, es la misma observación.
    """
    for punto in sorted(conocidos_en(puntos, ahora, obtenido_en), key=lambda p: str(p.get("ts") or ""),
                        reverse=True):
        valor = punto.get("value")
        if valor is None:
            continue
        try:
            crudo = float(valor)
        except (TypeError, ValueError):
            continue
        if crudo <= 0:
            continue
        por_usd = a_por_usd(moneda, crudo)
        comprobar_banda(moneda, por_usd)
        fecha = _fecha_de(punto)
        antiguedad = pit.antiguedad_dias(fecha, ahora) if fecha else None
        return {
            "moneda": moneda,
            "por_usd": por_usd,
            "fecha": fecha,
            "dias": antiguedad,
            "fresco": antiguedad is not None and antiguedad <= DIAS_FRESCO,
            "serie": SERIES[moneda]["serie"],
            **({"fuente": fuente} if fuente else {}),
        }
    raise SinTipo(f"La serie {SERIES[moneda]['serie']} no trae ninguna observación con valor.")


def _fecha_de(punto: dict) -> str | None:
    """El día ISO de una observación de FRED; None si no se puede leer."""
    try:
        return date.fromisoformat(str(punto["ts"])[:10]).isoformat()
    except (KeyError, TypeError, ValueError):
        return None


def conocidos_en(puntos: list[dict], ahora, obtenido_en=None) -> list[dict]:
    """Las observaciones de una respuesta de FRED que ya se conocían en `ahora`
    (`punto_en_el_tiempo.en_la_mano`, con `obtenido_en`, la hora de la descarga).

    Para el tipo y para la serie entera de un análisis a una fecha pasada: la
    serie descargada hoy trae los tipos de después, y quien la leyera para
    convertir «el último» se llevaba uno del futuro (decisión de Victor, 30
    nov). En vivo no quita nada: lo que está en la mano se conocía."""
    return [p for p in puntos if pit.en_la_mano(_fecha_de(p), ahora, obtenido_en) is True]


def serie_por_usd(moneda: str, puntos: list[dict]) -> list[tuple[date, float]]:
    """Toda la serie de FRED como (fecha, unidades por dólar).

    La curva de valor necesita el tipo VIGENTE en cada fecha, no el de hoy: con
    el actual aplicado a todo el histórico, una depreciación de la divisa
    desaparece del gráfico y lo que movió el cambio parece que lo movió la
    acción. Pasa por la misma comprobación de banda que el tipo puntual — una
    serie del revés lo está en todas sus observaciones, no solo en la última.
    """
    salida: list[tuple[date, float]] = []
    for punto in puntos:
        valor = punto.get("value")
        if valor is None:
            continue
        try:
            crudo = float(valor)
            fecha = date.fromisoformat(str(punto["ts"])[:10])
        except (TypeError, ValueError, KeyError):
            continue
        if not math.isfinite(crudo) or crudo <= 0:
            continue
        por_usd = a_por_usd(moneda, crudo)
        salida.append((fecha, por_usd))

    if salida:
        # Basta comprobar una: si la dirección está mal, lo está entera.
        comprobar_banda(moneda, salida[len(salida) // 2][1])
    return sorted(salida)


def convertir(
    importe: float, desde: str, hacia: str, tipos: dict[str, dict]
) -> float:
    """Convierte entre dos monedas cualesquiera pasando por el dólar.

    `tipos` son «unidades por dólar» por moneda, que es la forma en que quedan
    tras `a_por_usd`. El dólar no necesita tipo: es la pata común.
    """
    if desde == hacia:
        return importe
    en_usd = importe if desde == BASE else importe / _por_usd(desde, tipos)
    return en_usd if hacia == BASE else en_usd * _por_usd(hacia, tipos)


def convertir_con_traza(
    importe: float, desde: str, hacia: str, tipos: dict[str, dict]
) -> dict:
    """Como `convertir`, pero devuelve también CÓMO se convirtió.

    Cada conversión deja escrito el par, el tipo efectivo aplicado, la fecha de
    ese tipo y su fuente. Sin esto, un total en dólares no se puede auditar: no
    hay forma de saber, meses después, si una posición canadiense se convirtió a
    1,37 o a 0,73 — que es justo el error de dirección que este módulo existe
    para impedir, y el único modo de comprobarlo a posteriori es tener la traza.
    """
    if desde == hacia:
        return {
            "importe": importe,
            "traza": {"desde": desde, "hacia": hacia, "tipo": 1.0,
                      "fecha_tipo": None, "fuente": "misma moneda"},
        }
    convertido = convertir(importe, desde, hacia, tipos)
    # La fuente es la serie de la moneda que no es el dólar; en un cruce entre
    # dos monedas no-USD se nombran las dos, porque se usan las dos.
    patas = [m for m in (desde, hacia) if m != BASE]
    fuentes = [de_donde(tipos[m]) for m in patas if tipos.get(m, {}).get("serie")]
    fechas = [tipos[m].get("fecha") for m in patas if tipos.get(m, {}).get("fecha")]
    return {
        "importe": convertido,
        "traza": {
            "desde": desde,
            "hacia": hacia,
            # Tipo EFECTIVO: unidades de destino por unidad de origen. Es el que
            # se puede comparar con lo que marca un broker.
            "tipo": convertir(1.0, desde, hacia, tipos),
            # Si hay dos patas, la fecha que manda es la más vieja: la
            # conversión no es más fresca que su tipo más antiguo.
            "fecha_tipo": min(fechas) if fechas else None,
            "fuente": " + ".join(fuentes) if fuentes else None,
        },
    }


def _por_usd(moneda: str, tipos: dict[str, dict]) -> float:
    info = tipos.get(moneda)
    if not info or not info.get("por_usd"):
        raise SinTipo(f"No hay tipo de cambio disponible para {moneda}.")
    return float(info["por_usd"])


def convertir_cartera(
    posiciones: list[dict], tipos: dict[str, dict], base: str = BASE
) -> dict:
    """Pasa cada posición a la moneda base, dejando fuera lo que no se pueda.

    Devuelve las posiciones con `market_value_base` e `invested_base`, y la
    lista de las que quedaron sin convertir con su motivo. Quien sume después
    debe sumar SOLO las convertidas — y decir cuántas no lo están.
    """
    convertidas, sin_convertir = [], []
    monedas: dict[str, float] = {}

    for p in posiciones:
        try:
            moneda = normalizar(p.get("currency"))
        except SinTipo as exc:
            # Con su código y su id: sin el código, una fila en peniques entre
            # filas en USD no contaba como otra divisa («Toda la cartera está en
            # USD») y los importes salían sin código; sin el id, dos lotes del
            # mismo símbolo se reponían los dos con el primero (revisión de A3).
            sin_convertir.append({"id": p.get("id"), "symbol": p.get("symbol"), "moneda": codigo(p.get("currency")),
                                  "motivo": str(exc)})
            continue
        if moneda is None:
            # La moneda desconocida NO es la base. Antes se suponía dólar, y el
            # proveedor principal de cotizaciones (Finnhub) no devuelve moneda
            # nunca: una acción canadiense se sumaba en dólares canadienses
            # como si fueran estadounidenses. Sin moneda no hay conversión
            # posible, así que queda fuera del total y se nombra.
            sin_convertir.append({
                "id": p.get("id"),
                "symbol": p.get("symbol"),
                "moneda": None,
                "motivo": (
                    "Moneda desconocida: ni la cotización, ni el instrumento ni el "
                    "perfil la dicen. No se supone el dólar — sumar una posición en "
                    "otra moneda como si fuera dólares es el error que esto evita."
                ),
            })
            continue

        fila = {**p, "currency": moneda}
        try:
            for campo in ("market_value", "invested"):
                valor = p.get(campo)
                if valor is None:
                    fila[f"{campo}_base"] = None
                    continue
                r = convertir_con_traza(float(valor), moneda, base, tipos)
                fila[f"{campo}_base"] = r["importe"]
                fila["conversion"] = r["traza"]
        except SinTipo as exc:
            sin_convertir.append({"id": p.get("id"), "symbol": p.get("symbol"), "moneda": moneda, "motivo": str(exc)})
            continue

        if fila.get("market_value_base") is not None:
            monedas[moneda] = monedas.get(moneda, 0.0) + fila["market_value_base"]
        convertidas.append(fila)

    # «Mezcla» es lo que ve la persona: cada fila en su moneda y los totales en
    # la base. Antes contaba solo las posiciones convertidas y con valor, así
    # que una cartera toda en CAD (filas en CAD, totales en USD) o una fila CAD
    # sin tipo entre filas USD salían sin código de moneda (revisión de la
    # Fase 1). Cualquier divisa distinta de la base en pantalla es mezcla.
    divisas = set(monedas) | {f["currency"] for f in convertidas} | {
        s["moneda"] for s in sin_convertir if s.get("moneda")}
    mezcla = bool(divisas - {base})
    return {
        "base": base,
        "posiciones": convertidas,
        "sin_convertir": sin_convertir,
        "monedas": {k: round(v, 2) for k, v in sorted(monedas.items(), key=lambda x: -x[1])},
        "mezcla_de_divisas": mezcla,
        "tipos_usados": {
            m: {"por_usd": round(t["por_usd"], 6), "fecha": t.get("fecha"), "serie": t.get("serie"),
                "fuente": de_donde(t)}
            for m, t in tipos.items()
            if m in monedas
        },
        "nota": _nota(base, sorted(divisas), sin_convertir, mezcla, tipos),
    }


def _nota(
    base: str, monedas: list[str], sin_convertir: list[dict], mezcla: bool, tipos: dict
) -> str:
    partes = []
    if mezcla:
        partes.append(
            f"La cartera tiene {len(monedas)} {plural(len(monedas), 'divisa', 'divisas')} "
            f"({', '.join(monedas)}) y todo se convierte a {base} antes de sumar."
        )
    else:
        partes.append(f"Toda la cartera está en {base}: no hay nada que convertir.")

    viejos = [
        f"{m} ({fmt_fecha(t['fecha'])})"
        for m, t in tipos.items()
        if m in monedas and not t.get("fresco") and t.get("fecha")
    ]
    if viejos:
        partes.append(
            f"Tipos con más de {DIAS_FRESCO} días: {', '.join(viejos)}. FRED publica "
            "con retraso y no publica fines de semana."
        )
    # Una divisa sin rango propio se convierte como antes, sin detector de
    # inversión, y se dice (decisión de Victor, 30 nov).
    sin_banda = [m for m in tipos if m in monedas and m != base and tipos[m].get("por_usd") and banda(m) is None]
    if sin_banda:
        partes.append(
            f"Sin banda de cordura para {', '.join(sorted(sin_banda))}: no se comprueba que su serie no "
            "esté leída del revés; su dirección es solo la escrita a mano para su serie."
        )
    if sin_convertir:
        nombres = ", ".join(str(s.get("symbol")) for s in sin_convertir[:5])
        partes.append(
            f"{len(sin_convertir)} {plural(len(sin_convertir), 'posición queda', 'posiciones quedan')} FUERA del total por no poder "
            f"convertirse ({nombres}). Un total parcial que se sabe parcial sirve; "
            "uno que se cree completo, no."
        )
    return " ".join(partes)


def inicio_de_ventana(ahora, dias: int = 30) -> str:
    """Desde cuándo pedirle observaciones a FRED: `dias` antes del día (UTC) de `ahora`.

    Un mes cubre de sobra puentes, fiestas y el retraso de publicación, y sigue
    siendo una respuesta pequeña. Antes se contaba desde `date.today()`, el día
    de la máquina y no el del análisis (decisión de Victor, 30 nov).
    """
    dia = pit.dia_utc(ahora)
    if dia is None:
        raise ValueError("inicio_de_ventana necesita el momento del análisis")
    return (dia - timedelta(days=dias)).isoformat()
