"""Vigilancia de tesis: comprobar los puntos que TÚ escribiste.

Escribir «qué me haría cambiar de opinión» es la mitad fácil. La difícil es
acordarse de mirarlo dentro de ocho meses, cuando la empresa lleva subiendo un
año y la tesis se ha convertido en identidad. Este módulo hace esa mitad: cada
vez que hay datos nuevos comprueba los umbrales que escribiste y avisa cuando se
cruzan.

**Un disparador que salta NO es una señal de venta.** Es un recordatorio de que
tú, en un momento en que pensabas con más calma que ahora, dijiste que esto
importaba. Lo que hay que hacer al verlo es releer la tesis, no vender. La app
no opina sobre qué hacer: solo se acuerda de mirar.

Tres tipos, y el tercero es mucho peor que los otros dos:

- **`metrica`** — un ratio del último ejercicio contra un umbral. Sólido: sale de
  los estados financieros presentados a la SEC.
- **`crecimiento`** — un CAGR contra un umbral. Igual de sólido, más lento en
  reaccionar porque necesita ejercicios completos.
- **`noticia`** — palabras clave en titulares. **Esto es buscar palabras, no
  entender.** Dará falsos positivos («recall» en una noticia sobre otra empresa
  del titular) y se perderá lo que venga dicho de otra forma («revisión
  voluntaria del producto» no contiene «recall»). Sirve como red de arrastre
  gruesa, no como vigilancia. Va escrito en la salida para que nadie lo confunda
  con lo otro.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from app import datos
from app import punto_en_el_tiempo as pit
from app.analysis.fundamentals import aviso_roic
from app.formato import decimales_frente, fmt_antiguedad, fmt_num, fmt_pct, plural

OPERADORES = {
    "lt": ("cae por debajo de", lambda v, u: v < u),
    "lte": ("baja hasta o por debajo de", lambda v, u: v <= u),
    "gt": ("sube por encima de", lambda v, u: v > u),
    "gte": ("sube hasta o por encima de", lambda v, u: v >= u),
}

# Métricas vigilables y cómo se leen. Solo las que salen de estados financieros:
# vigilar un múltiplo sería vigilar el precio, y para eso están las alertas.
METRICAS = {
    "operating_margin": ("Margen operativo", True),
    "net_margin": ("Margen neto", True),
    "gross_margin": ("Margen bruto", True),
    "fcf_margin": ("Margen de flujo de caja libre", True),
    "roe": ("ROE", True),
    "roic": ("ROIC", True),
    "debt_to_equity": ("Deuda / capital", False),
    "current_ratio": ("Ratio corriente", False),
    "interest_coverage": ("Cobertura de intereses", False),
}

CRECIMIENTOS = {
    "revenue_cagr": "Crecimiento de ingresos (CAGR)",
    "eps_cagr": "Crecimiento del beneficio por acción (CAGR)",
    "fcf_cagr": "Crecimiento del flujo de caja libre (CAGR)",
}

# Las que son una fracción y se leen en %: un margen de 0,21 es un 21 %. Las demás
# (deuda/capital, ratio corriente, cobertura de intereses) son «veces»: un ratio
# corriente de 1,2 es 1,2. Antes no se distinguía: el formulario pedía todo en %
# y dividía entre 100, así que «ratio corriente < 1» se guardaba como 0,01 y el
# punto no saltaba nunca; y el detalle escribía «0,210 … por debajo de 0,180»
# junto al «< 18 %» del título (revisión del 2.12).
EN_PORCENTAJE = frozenset({"operating_margin", "net_margin", "gross_margin", "fcf_margin", "roe", "roic",
                           *CRECIMIENTOS})
# El umbral más alto que tiene sentido escribir para cada métrica en «veces». Un
# punto sin `unidad` guardada se lee también ×100 (el formulario viejo dividía
# entre 100) solo si esa lectura cabe aquí. Con un tope común de 100, un
# «Deuda/capital > 0,5» legítimo se leía también como 50 veces de apalancamiento,
# una cifra que nadie vigila, y con D/E 0,6 un punto CRUZADO quedaba sin comprobar
# (revisión 4). Un 0,02 sigue siendo dudoso: puede ser 0,02 o 2.
TOPE_LEGADO = {"debt_to_equity": 10.0, "current_ratio": 10.0, "interest_coverage": 30.0}


def escribir_cifras(metrica: str | None, valor: float, *umbrales: float, ceros: bool = True) -> list[str]:
    """`valor` y sus umbrales en la unidad de la métrica, con los decimales justos
    para que ninguna cifra cambie de lado: cada umbral se escribe entero y el
    valor nunca se escribe igual que un umbral distinto ni como cero sin serlo.
    Con dos decimales fijos, una cobertura de 2,997 frente a «< 3» decía
    «Cobertura de intereses = 3,00: … con 3,00, sí», y un ratio corriente de
    0,996 «= 1,00; salta si cae por debajo de 1,00» (revisión 5). Con los
    decimales de siempre (uno en %, dos en «veces») basta casi siempre, y
    entonces se escribe como siempre."""
    en_pct = unidad_de(metrica) == "pct"
    decimales = decimales_frente(valor, umbrales, en_pct)
    con_ceros = ceros and decimales == (1 if en_pct else 2)
    if en_pct:
        return [fmt_pct(v, decimales, ceros=con_ceros) for v in (valor, *umbrales)]
    return [fmt_num(v, decimales, ceros=con_ceros) for v in (valor, *umbrales)]


def _de_su_lado(v: float, umbral: float | None) -> float:
    """`v` a cuatro decimales, salvo que el redondeo lo deje en el umbral o al otro
    lado: 0,99996 frente a «< 1» se servía 1,0 y la serie de Vigilancia escribía
    «→ 1,00» bajo un detalle que decía 0,99996 (revisión 7). Entonces, entero."""
    r = round(v, 4)
    if umbral is None or v == umbral:
        return r
    return r if (r < umbral) == (v < umbral) and r != umbral else v


def unidad_de(clave: str | None) -> str:
    """«pct» si la métrica se lee en porcentaje; «veces» si es un ratio."""
    return "pct" if clave in EN_PORCENTAJE else "veces"

# Ventana de noticias que se mira. Más atrás sería repetir avisos ya vistos.
DIAS_NOTICIAS = 14
# Una palabra casa al principio de otra, nunca en medio: «recall» no está en
# «precalling».
_NO_PALABRA = r"(?:^|[^0-9a-záéíóúüñ])"
# Hasta estas letras, además entera. Con «SEC» solo por el principio, «second
# quarter» y «sector» cruzaban el punto, y la posición se quedaba en «Revisar» para
# siempre; igual «AI» con «airlines» y «ban» con «bank» (24 dic). Las más largas
# siguen casando por la raíz, que es como se escriben («investiga» → «investigará»,
# «bankrupt» → «bankruptcy»): exigirlas enteras apagaría avisos buenos.
LETRAS_DE_UNA_CORTA = 4


def _patron(palabra: str) -> str:
    """La expresión con que se busca `palabra` (ya normalizada) en un titular."""
    patron = _NO_PALABRA + re.escape(palabra)
    if len(palabra) > LETRAS_DE_UNA_CORTA:
        return patron
    # Entera, con sus formas corrientes: plural («demos», «losses») y pasado o gerundio
    # del inglés («fine» → «fined», «hack» → «hacked», «ban» → «banned»).
    verbo = rf"{re.escape(palabra[-1])}?(?:ed|ing)" + ("|d" if palabra.endswith("e") else "")
    return patron + rf"(?:s|es|{verbo})?(?![0-9a-záéíóúüñ])"


def copia_vieja(antiguedad_segundos, ahora: datetime) -> str:
    """«copia guardada hace 3 h»: por qué una lista de noticias no cubre la
    ventana entera (todas las fuentes fallaron y se sirve la última copia)."""
    if antiguedad_segundos is None:
        return "copia guardada de antigüedad desconocida"
    return f"copia guardada {fmt_antiguedad(ahora - timedelta(seconds=antiguedad_segundos), ahora)}"


def _normalizar(texto: str) -> str:
    """Minúsculas y sin tildes, para que «investigación» case con «investigacion»."""
    t = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def lecturas_de_unidad(config: dict) -> dict | None:
    """Las dos lecturas de un punto viejo en «veces», o None si no tiene esa duda.

    El formulario viejo lo pedía todo en % y dividía entre 100, así que un punto
    en «veces» sin `unidad` guardada puede ser lo guardado o lo guardado ×100 (lo
    que escribiste). Solo si esa lectura ×100 cabe en la métrica (`TOPE_LEGADO`,
    aprobado por Victor el 30 nov): un «D/E > 0,5» no puede ser 50 veces. Se sirve
    con el resultado (`lecturas`) para que la pantalla de tesis pregunte cuál
    escribiste y la confirme sin borrar el punto (decisión de Victor, 30 nov)."""
    metrica = config.get("metrica")
    umbral = config.get("umbral")
    tope = TOPE_LEGADO.get(metrica)
    if (unidad_de(metrica) == "pct" or config.get("unidad") is not None or tope is None
            or isinstance(umbral, bool) or not isinstance(umbral, (int, float))):
        return None
    # ×100 redondeado: en coma flotante 0,07 × 100 es 7,000000000000001, y con
    # una cobertura de 7 exacta las dos lecturas de «< 7» «discrepaban» (revisión 4).
    escrito = round(umbral * 100, 9)
    if abs(escrito) > tope or escrito == umbral:
        return None
    return {"guardado": umbral, "escrito": escrito}


# Los ratios que, sin lectura, están peor que en cualquier cifra: un punto «> X» sobre
# ellos cuenta como cruzado. Con patrimonio cero o negativo no queda capital con que
# comparar la deuda. El ROE y el ROIC no están: ahí el signo no dice si es mejor o peor.
PEOR_SIN_LECTURA = frozenset({"debt_to_equity"})


def _duda_de_unidad(guardado: str, escrito: str) -> str:
    return (f"Punto guardado sin unidad, y el formulario viejo guardaba los ratios divididos entre 100: "
            f"el umbral guardado, {guardado}, puede ser {escrito} escrito por ti.")


def _aviso_de_unidad(guardado: str, escrito: str, salta: bool) -> str:
    return (f"{_duda_de_unidad(guardado, escrito)} Con las dos lecturas {'salta' if salta else 'no salta'}; "
            "para quitar la duda, confirma cuál escribiste.")


def _comprobar_umbral(valor: float | None, config: dict, etiqueta: str,
                      sin_lectura: str | None = None) -> dict | None:
    op = config.get("op")
    umbral = config.get("umbral")
    if op not in OPERADORES or umbral is None:
        return {
            "salta": False,
            "medible": False,
            "motivo": f"Disparador mal configurado: operador «{op}» o umbral ausente.",
        }
    dudosa = lecturas_de_unidad(config)
    # Las dos lecturas viajan aunque falte el dato: confirmar la unidad no
    # depende de que este ejercicio se pueda medir.
    con_lecturas = {"lecturas": dudosa} if dudosa else {}
    if valor is None and sin_lectura and config.get("metrica") in PEOR_SIN_LECTURA and op in ("gt", "gte"):
        # Decisión de Victor, 25 dic. Quedaba sin comprobar, y la posición perdía el
        # «Revisar» justo cuando el dato empeoraba: ABBV pasó de 20,19 veces a deber más
        # de lo que tiene. Sin `valor`: no hay cifra que enseñar, y se dice por qué.
        _, u_txt, e_txt = escribir_cifras(config["metrica"], umbral, umbral, dudosa["escrito"] if dudosa else umbral)
        return {
            "salta": True,
            "medible": True,
            "umbral": umbral,
            "detalle": (
                f"{etiqueta} no tiene lectura en el último ejercicio ({sin_lectura}). Es peor que pasar de cualquier "
                f"umbral, así que cuenta como cruzado; el punto salta si {OPERADORES[op][0]} {u_txt}."
            ),
            **({"aviso": _aviso_de_unidad(u_txt, e_txt, True)} if dudosa else {}),
            **con_lecturas,
        }
    if valor is None and sin_lectura:
        # Con el patrimonio negativo el ratio cambia de signo: ABBV pasó de 20,19 a
        # −20,64, el punto «> 3» decía «todavía no lo cruza» y la tesis volvía sola
        # a «intacta» justo al empeorar (revisión del 24 dic).
        return {
            "salta": False,
            "medible": False,
            "motivo": (
                f"{etiqueta} no tiene lectura en el último ejercicio ({sin_lectura}). Eso no es estar a "
                "salvo del umbral: el disparador queda sin comprobar en vez de darse por bueno."
            ),
            **con_lecturas,
        }
    if valor is None:
        return {
            "salta": False,
            "medible": False,
            "motivo": (
                f"{etiqueta} no se pudo calcular en el último ejercicio. No saber "
                "el dato no es lo mismo que estar por encima del umbral, así que "
                "el disparador queda sin comprobar en vez de darse por bueno."
            ),
            **con_lecturas,
        }
    texto_op, prueba = OPERADORES[op]
    metrica = config.get("metrica")
    salta = prueba(valor, umbral)
    aviso = None
    if dudosa:
        escrito = dudosa["escrito"]
        # Un punto en «veces» sin unidad guardada: el formulario viejo lo pedía
        # todo en % y dividía entre 100, así que lo guardado puede ser lo escrito
        # o su centésima parte. Se lee de las dos formas. Si coinciden, ese es el
        # veredicto (un punto cruzado con las dos no puede quedar sin comprobar),
        # con un aviso de la duda. Si no, queda SIN COMPROBAR y se dice qué daría
        # cada una: antes un corte por valor (≤ 0,1) dejaba sin comprobar también
        # los umbrales nuevos y legítimos y daba por «no cruzados» los viejos de
        # 0,15 (revisión 3). Los puntos nuevos llevan `unidad` y se leen tal cual.
        # Aquí, con todas las cifras enteras: con dos decimales el motivo decía
        # «Deuda / capital = 0,01: con 0,01 saltaría» (revisión 4).
        otra = prueba(valor, escrito)
        v_txt, u_txt, e_txt = escribir_cifras(metrica, valor, umbral, escrito, ceros=False)
        # Se quita la duda confirmando la unidad en Tesis y vigilancia
        # (`PATCH /api/theses/triggers/{id}/unidad`), que conserva el punto y su
        # fecha; antes había que borrarlo y crearlo de nuevo, y el nuevo salía de
        # las reconstrucciones de antes de crearlo (decisión de Victor, 30 nov).
        if otra != salta:
            return {
                "salta": False,
                "medible": False,
                "motivo": (
                    f"{_duda_de_unidad(u_txt, e_txt)} {etiqueta} = {v_txt}: con {u_txt} {'saltaría' if salta else 'no saltaría'} "
                    f"y con {e_txt}, {'sí' if otra else 'no'}. Queda sin comprobar hasta que confirmes cuál "
                    "escribiste."
                ),
                **con_lecturas,
            }
        aviso = _aviso_de_unidad(u_txt, e_txt, salta)

    # El umbral entero (0,015, no «0,02»; revisión 4) y el valor de su lado.
    v_txt, u_txt = escribir_cifras(metrica, valor, umbral)
    resultado = {
        "salta": salta,
        "medible": True,
        "valor": _de_su_lado(valor, umbral),
        "umbral": umbral,
        "detalle": (
            f"{etiqueta} = {v_txt}; el punto salta si {texto_op} {u_txt}."
            + ("" if salta else " Todavía no lo cruza.")
        ),
    }
    if aviso:
        resultado["aviso"] = aviso
    resultado.update(con_lecturas)
    return resultado


def evaluar_metrica(config: dict, ratios: list[dict]) -> dict:
    """Un ratio del último ejercicio contra su umbral."""
    clave = config.get("metrica")
    etiqueta = METRICAS.get(clave, (clave, True))[0]
    if not ratios:
        return {"salta": False, "medible": False,
                "motivo": "Sin estados financieros con los que comprobarlo."}
    sin_lectura = (ratios[-1].get("sin_lectura") or {}).get(clave)
    resultado = _comprobar_umbral(ratios[-1].get(clave), config, etiqueta, sin_lectura)
    resultado["ejercicio"] = ratios[-1].get("fiscal_year")
    if clave == "roic":
        # El ROIC sale con un impuesto supuesto, no con el de la empresa: un punto
        # de tesis saltaba sin decirlo (M16; decisión de Victor, 30 nov). Viaja en
        # `aviso`, que la ficha, «Qué cambió» y lo congelado ya copian.
        resultado["aviso"] = " ".join(a for a in (resultado.get("aviso"), aviso_roic()) if a)
    # La tendencia acompaña al veredicto: cruzar el umbral bajando de tres años
    # de caídas no es lo mismo que cruzarlo tras un año malo aislado.
    ventana = ratios[-4:]
    serie = [r.get(clave) for r in ventana if r.get(clave) is not None]
    # Con un ejercicio sin lectura en la ventana no hay tendencia, como en
    # `deep_dive.debt_section`: los años que quedan se saltan justo el peor. Con un
    # patrimonio de 18.000, 9.000, −1.790 y 20.000 M la deuda/capital salía 3,0, 6,0 y
    # 2,7, «bajando», sin decir que en medio hubo un año en negativo.
    if len(serie) >= 3 and not any((r.get("sin_lectura") or {}).get(clave) for r in ventana):
        umbral = datos.numero(config.get("umbral"))
        resultado["serie"] = [_de_su_lado(v, umbral) for v in serie]
        resultado["tendencia"] = (
            "bajando" if serie[-1] < serie[0] else "subiendo" if serie[-1] > serie[0] else "plana"
        )
    return resultado


def evaluar_crecimiento(config: dict, crecimiento: dict) -> dict:
    clave = config.get("metrica")
    etiqueta = CRECIMIENTOS.get(clave, clave)
    return _comprobar_umbral(crecimiento.get(clave), config, etiqueta)


def evaluar_noticia(
    config: dict, noticias: list[dict] | None, dias: int = DIAS_NOTICIAS, incompletas: str | None = None,
    *, ahora: datetime | None, obtenido_en=None,
) -> dict:
    """Palabras clave en titulares. Búsqueda de palabras, no comprensión.

    Se declara en cada resultado, porque la diferencia con los otros dos tipos es
    grande y no se ve: un disparador de margen que salta es un hecho de los
    estados financieros; este es una coincidencia de texto que puede ser
    cualquier cosa.

    `noticias=None` es «no se pudieron descargar», y no es lo mismo que una lista
    vacía. Antes las dos llegaban como `[]`: con la fuente caída el punto contaba
    como comprobado («Ninguno de los 0 titulares…») y la tesis salía intacta
    justo cuando no se había podido mirar.

    `incompletas` (p. ej. «copia guardada hace 3 h») dice que la lista no cubre
    la ventana entera. Una coincidencia salta igual —ante la duda, avisar—, pero
    «ningún titular» no se puede afirmar: faltan los más recientes.

    Una lista que llegó bien pero sin un solo titular en la ventana tampoco es una
    comprobación (decisión de Victor, 30 nov): no se ha leído nada en que buscar
    las palabras. Queda sin comprobar con su motivo propio, distinto del de la
    fuente que no respondió.

    `ahora` es el momento del análisis y `obtenido_en`, cuándo se descargó la
    lista: la ventana son los `dias` que ACABAN en `ahora`, con lo que ya se
    conocía entonces (`punto_en_el_tiempo.en_ventana`). Sin valor por defecto: antes
    faltaba y se usaba el reloj de la máquina (decisión de Victor, 30 nov).
    """
    palabras = [p for p in (config.get("palabras") or []) if p.strip()]
    if not palabras:
        return {"salta": False, "medible": False,
                "motivo": "El disparador de noticias no tiene palabras que buscar."}
    if noticias is None:
        return {
            "salta": False,
            "medible": False,
            "motivo": (
                "Las noticias no se pudieron descargar, así que no se revisó ningún "
                "titular. El disparador queda sin comprobar en vez de darse por bueno."
            ),
        }

    # La ventana acaba en el `ahora` del análisis, no en el reloj de la máquina:
    # una tesis reconstruida al 12 de septiembre con un titular del 11 salía
    # «intacta» porque el titular quedaba fuera de los 14 días de hoy: un punto
    # no mirado contado como no cruzado (revisión 3). Y con `punto_en_el_tiempo`,
    # no a mano: sin `ahora` se usaba el reloj de la máquina, y un titular
    # posterior a la decisión entraba en ella (decisión de Victor, 30 nov).
    if pit.marca(ahora) is None:
        raise ValueError("evaluar_noticia necesita el momento del análisis (`ahora`)")
    ventana = timedelta(days=dias)
    coincidencias = []
    revisados = 0
    for n in noticias:
        publicado = n.get("published_at")
        # Sin fecha legible se revisa igual si la lista estaba en la mano (en
        # vivo): mejor mirarlo que saltárselo. En una reconstrucción, no se sabe.
        if pit.en_ventana(publicado or None, ahora, ventana, obtenido_en) is not True:
            continue
        revisados += 1
        texto = _normalizar(f"{n.get('headline') or ''} {n.get('summary') or ''}")
        casadas = [
            p for p in palabras
            if re.search(_patron(_normalizar(p).strip()), texto)
        ]
        if casadas:
            coincidencias.append(
                {
                    "headline": n.get("headline"),
                    "url": n.get("url"),
                    "published_at": publicado,
                    "source": n.get("source"),
                    "palabras": casadas,
                }
            )

    if incompletas and not coincidencias:
        return {
            "salta": False,
            "medible": False,
            "titulares_revisados": revisados,
            "motivo": (
                f"Las noticias son una {incompletas}: faltan los titulares más recientes, "
                "así que no se puede decir que ninguno contenga esas palabras."
            ),
        }
    if revisados == 0:
        # La fuente respondió, pero sin titulares en la ventana: no se buscó en
        # nada. Antes contaba como comprobado («Ninguno de los 0 titulares…») y la
        # tesis salía «intacta» sin haber leído un titular; una fuente que cubre
        # mal la empresa devuelve la lista vacía igual que una semana sin noticias
        # (observación alta 050 de la revisión 12; decisión de Victor, 30 nov).
        # El motivo es otro que el de la descarga fallida: aquí sí se preguntó.
        return {
            "salta": False,
            "medible": False,
            "titulares_revisados": 0,
            "motivo": (
                f"La fuente de noticias respondió, pero sin ningún titular de los últimos {dias} días: no se "
                "ha leído nada en que buscar esas palabras, y eso no es comprobar que no aparecen. El "
                "disparador queda sin comprobar en vez de darse por bueno."
            ),
        }
    return {
        "salta": bool(coincidencias),
        "medible": True,
        "coincidencias": coincidencias[:5],
        "titulares_revisados": revisados,
        "palabras": palabras,
        "detalle": (
            f"{len(coincidencias)} {plural(len(coincidencias), 'titular', 'titulares')} de los últimos {dias} días "
            f"{plural(len(coincidencias), 'contiene', 'contienen')} "
            f"{', '.join(sorted({p for c in coincidencias for p in c['palabras']}))}."
            if coincidencias
            else (f"El único titular de los últimos {dias} días no contiene esas palabras." if revisados == 1
                  else f"Ninguno de los {revisados} titulares de los últimos {dias} días contiene esas palabras.")
        ),
        "aviso": (
            "Esto BUSCA PALABRAS, no entiende. Da falsos positivos (la palabra "
            "puede referirse a otra empresa del titular) y se pierde lo que venga "
            "dicho de otra forma («revisión voluntaria» no contiene «recall»). Una "
            f"palabra de hasta {LETRAS_DE_UNA_CORTA} letras se busca entera; una más larga, también al "
            "principio de otra («investiga» encuentra «investigará»). Es "
            "una red de arrastre gruesa, no vigilancia."
        ),
    }


def evaluar(disparador: dict, datos: dict) -> dict:
    """Un disparador contra los datos disponibles. -> el disparador con su veredicto."""
    kind = disparador.get("kind")
    config = disparador.get("config") or {}
    if kind == "metrica":
        r = evaluar_metrica(config, datos.get("ratios") or [])
    elif kind == "crecimiento":
        r = evaluar_crecimiento(config, datos.get("crecimiento") or {})
    elif kind == "noticia":
        # Sin `or []`: una clave ausente o None es un fallo de descarga, no cero titulares.
        r = evaluar_noticia(config, datos.get("noticias"), incompletas=datos.get("noticias_incompletas"),
                            ahora=datos.get("ahora"), obtenido_en=datos.get("noticias_obtenidas_en"))
    else:
        r = {"salta": False, "medible": False, "motivo": f"Tipo desconocido: {kind}"}
    return {**disparador, **r}


def vigilar(disparadores: list[dict], datos: dict) -> dict:
    """Todos los disparadores de una tesis, con el recuento de lo no medible.

    Lo que no se pudo comprobar se cuenta aparte y se dice. Meterlo en el mismo
    saco que «no salta» convertiría un fallo de datos en una tranquilidad: son
    cosas distintas y la diferencia importa justo cuando falta información.
    """
    resultados = [evaluar(d, datos) for d in disparadores if d.get("activo", True)]
    saltan = [r for r in resultados if r.get("salta")]
    sin_medir = [r for r in resultados if not r.get("medible")]

    return {
        "disparadores": resultados,
        "saltan": len(saltan),
        "sin_medir": len(sin_medir),
        "total": len(resultados),
        "nota": _resumen(len(saltan), len(sin_medir), len(resultados)),
    }


def estado_de_la_tesis(vigilancia: dict) -> str:
    """El estado de una tesis por sus puntos, con UNA regla para la ficha
    (`analisis_empresa.seccion_tesis`) y para Vigilancia (`/api/theses/vigilancia`).
    Inicio, Mi cartera y Explorar ponen en «Revisar» la posición cuya tesis
    vigente está en `puntos_cruzados` (decisión de Victor, 30 nov); antes Inicio
    lo deducía en la pantalla de `saltan` y `sin_medir`, y la ficha lo leía del
    análisis.

    `puntos_cruzados` manda sobre `sin_comprobar`: un punto cruzado es un hecho
    aunque otro no se haya podido medir."""
    if not vigilancia.get("total"):
        return "sin_puntos"
    if vigilancia.get("saltan"):
        return "puntos_cruzados"
    if vigilancia.get("sin_medir"):
        return "sin_comprobar"
    return "intacta"


# El patrimonio negativo no es «falta un dato»: el dato está y no tiene lectura, y el
# resumen lo negaba justo encima del punto que lo explicaba (revisión del 24 dic).
POR_QUE_SIN_COMPROBAR = (
    "falta un dato, el ratio no tiene lectura o el punto hay que rehacerlo; cada uno dice por qué"
)


def _resumen(saltan: int, sin_medir: int, total: int) -> str:
    if total == 0:
        return (
            "Esta tesis no tiene ningún punto de invalidación vigilable. El texto "
            "libre sirve para pensar, pero nadie lo mira solo: añade al menos un "
            "umbral para que la app pueda avisarte."
        )
    partes = []
    if saltan:
        partes.append(
            f"{saltan} de {total} {plural(total, 'punto de invalidación', 'puntos de invalidación')} "
            f"{plural(saltan, 'se ha cruzado', 'se han cruzado')}. Eso no es "
            "una señal de venta: es que tú, cuando pensabas con más calma, dijiste "
            "que esto importaba. Toca releer la tesis."
        )
    elif sin_medir == total:
        # Ninguno comprobado: decir «no se ha cruzado» era contar UNKNOWN como
        # PASS en el texto, bajo la insignia «sin medir» (revisión 4).
        partes.append(
            ("El único punto de invalidación no se pudo comprobar" if total == 1
             else f"Los {total} puntos de invalidación no se pudieron comprobar")
            + f" ({POR_QUE_SIN_COMPROBAR}) — que no es lo mismo que estar bien."
        )
        return " ".join(partes)
    elif sin_medir:
        comprobados = total - sin_medir
        partes.append("El único punto comprobado no se ha cruzado." if comprobados == 1
                      else f"Ninguno de los {comprobados} puntos comprobados se ha cruzado.")
    else:
        partes.append("El único punto de invalidación no se ha cruzado." if total == 1
                      else f"Ninguno de los {total} puntos de invalidación se ha cruzado.")
    if sin_medir:
        partes.append(
            f"{sin_medir} {plural(sin_medir, 'no se pudo comprobar', 'no se pudieron comprobar')} "
            f"({POR_QUE_SIN_COMPROBAR}) — que no es lo mismo que estar bien."
        )
    return " ".join(partes)


# --- El registro de decisiones -------------------------------------------------


def instantanea(
    precio: float | None, vigilancia: dict, tesis: dict | None
) -> dict:
    """Lo que la app enseñaba en el momento de decidir.

    Es la parte que hace útil el registro. Reconstruir seis meses después qué
    sabías es imposible: la memoria reescribe el pasado para que encaje con lo
    que pasó, y uno acaba recordando dudas que no tuvo. Esto congela lo que
    había delante.
    """
    return {
        "precio": precio,
        "tesis": (
            {"id": tesis.get("id"), "titulo": tesis.get("title"),
             "creada": tesis.get("created_at")}
            if tesis
            else None
        ),
        "disparadores_saltando": [
            # Con su aviso: la duda de un punto sin unidad se perdía al congelar
            # (revisión 5).
            {"descripcion": d.get("descripcion"), "detalle": d.get("detalle"),
             **({"aviso": d["aviso"]} if d.get("aviso") else {})}
            for d in vigilancia.get("disparadores", [])
            if d.get("salta")
        ],
        # Lo que no se pudo mirar también se congela: sin esto, una decisión
        # tomada con las noticias caídas quedaba como «0 puntos saltando», sin
        # rastro de que no se había comprobado.
        "disparadores_sin_comprobar": [
            {"descripcion": d.get("descripcion"), "motivo": d.get("motivo")}
            for d in vigilancia.get("disparadores", [])
            if not d.get("medible")
        ],
        "disparadores_totales": vigilancia.get("total", 0),
        "capturado_en": datetime.now(timezone.utc).isoformat(),
    }


def coherencia(decisiones: list[dict]) -> dict:
    """Lo que el propio registro dice de quien lo escribe.

    No juzga aciertos —para eso está `track_record`— sino disciplina: si la mitad
    de las compras no tienen tesis detrás, eso es un patrón que conviene ver
    escrito. Es incómodo y por eso vale.
    """
    if not decisiones:
        return {"decisiones": 0, "nota": "Todavía no hay ninguna decisión registrada."}

    sin_tesis = [d for d in decisiones if not d.get("thesis_id")]
    compras = [d for d in decisiones if d.get("accion") in ("comprar", "reforzar")]
    con_disparadores = [
        d for d in decisiones
        if (d.get("contexto") or {}).get("disparadores_saltando")
    ]
    avisos = []
    if sin_tesis:
        avisos.append(
            f"{len(sin_tesis)} de {len(decisiones)} decisiones no tienen una tesis "
            "enlazada. Una decisión sin tesis escrita es una que no se puede "
            "revisar después: dentro de un año no vas a recordar el porqué, vas a "
            "recordar el resultado."
        )
    compras_con_disparadores = [
        d for d in con_disparadores if d.get("accion") in ("comprar", "reforzar")
    ]
    if compras_con_disparadores:
        avisos.append(
            f"{len(compras_con_disparadores)} {plural(len(compras_con_disparadores), 'compra se hizo', 'compras se hicieron')} con puntos de "
            "invalidación ya saltando. Puede estar perfectamente justificado —los "
            "escribiste tú y puedes haber cambiado de opinión— pero conviene que "
            "el porqué esté escrito, porque es justo el caso que después cuesta "
            "explicar."
        )
    return {
        "decisiones": len(decisiones),
        "sin_tesis": len(sin_tesis),
        "compras": len(compras),
        "con_disparadores_activos": len(con_disparadores),
        "avisos": avisos,
        "nota": " ".join(avisos)
        or "Todas las decisiones registradas tienen su tesis y su razonamiento.",
    }
