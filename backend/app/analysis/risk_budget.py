"""Riesgo total abierto: la suma que nadie hacía.

El motor de decisión dimensiona cada idea para arriesgar un 1 % del capital. Lo
que no hacía nadie es **sumar**. Ocho posiciones al 1 % son un 8 % en riesgo
simultáneo, y esa cifra —no la de cada operación— es la que decide si una mala
semana es un contratiempo o un agujero.

Y sumar sin más tampoco basta, porque las posiciones no se mueven
independientemente. Cinco tecnológicas no son cinco apuestas: en una caída
sectorial bajan juntas. Cripto es el caso extremo — las grandes se correlacionan
casi por completo entre sí, así que cinco criptos son **una sola apuesta con
cinco tickets**. Por eso aquí el riesgo se agrega dos veces: el total, y el de
cada grupo que se mueve junto.

Los topes son convención de gestión de riesgo, no un resultado empírico de esta
app, y se dicen como lo que son. Lo que no es opinable es la aritmética: si
tienes un 12 % en riesgo y todo va en la misma dirección, pierdes un 12 %.
"""

from __future__ import annotations
from app.analysis.decision import stop_perforado
from app.etiquetas import nombre_de_sector
from app.formato import fmt_frente, fmt_pct, plural

# Topes. Convención habitual entre gestores; ajustables y discutibles.
HEAT_MAXIMO_PCT = 6.0        # riesgo abierto total
HEAT_GRUPO_MAXIMO_PCT = 3.0  # riesgo de un grupo que se mueve junto

# Cripto se agrupa entero: las grandes se correlacionan casi por completo, así
# que separarlas por "sector" fingiría una diversificación que no existe.
GRUPO_CRIPTO = "Cripto (se mueven juntas)"


# Los dos rótulos con que llega una posición sin sector: el de aquí y el que pone
# la cartera. No es un grupo que caiga junto: es que no se sabe.
SIN_SECTOR = frozenset({"Sin sector", "Sin clasificar"})


def _grupo(posicion: dict) -> str:
    if (posicion.get("asset_class") or "").lower() == "cripto":
        return GRUPO_CRIPTO
    return posicion.get("sector") or "Sin sector"


def riesgo_de_posicion(posicion: dict, total_cartera: float | None) -> dict | None:
    """Cuánto pierdes en esta posición si salta su stop, en % de la cartera.

    Devuelve None cuando falta un dato en vez de asumir cero: una posición sin
    precio o sin stop no tiene riesgo *conocido*, que no es lo mismo que no
    tener riesgo, y contarla como cero maquillaría justo el total que importa.
    """
    valor = posicion.get("market_value")
    stop = posicion.get("stop")
    precio = posicion.get("price")
    if not valor or not stop or not precio or not total_cartera:
        return None
    if stop_perforado(precio, stop):
        # Stop ya perforado: lo que arriesgas desde aquí no es la distancia al
        # stop, es todo lo que queda. Decirlo así evita un falso alivio. Con la
        # regla del motor (en o por debajo), no con una comparación propia.
        perdida = valor
        nota = "stop ya perforado: en riesgo la posición entera"
    else:
        perdida = valor * (precio - stop) / precio
        nota = None
    return {
        "symbol": posicion.get("symbol"),
        "grupo": _grupo(posicion),
        "riesgo_pct": round(perdida / total_cartera * 100, 2),
        # Sin redondear, para sumar y comparar con los topes (revisión 11).
        "_crudo": perdida / total_cartera * 100,
        "peso_pct": round(valor / total_cartera * 100, 2),
        "nota": nota,
    }


def presupuesto_de_riesgo(posiciones: list[dict], total_cartera: float | None) -> dict:
    """Riesgo abierto total y por grupo correlacionado, con sus avisos."""
    detalle = [
        r
        for p in posiciones
        if (r := riesgo_de_posicion(p, total_cartera)) is not None
    ]
    sin_calcular = len(posiciones) - len(detalle)

    # Se suma y se compara con los topes SIN redondear, y se sirve así (sin el
    # ruido de coma flotante): la pantalla lo escribe de su lado del tope. Con la
    # suma de cifras ya redondeadas, tres posiciones de 2,004 % daban «6,0 %,
    # quedan 0,0 % de margen» y ningún aviso, con un 6,012 % en riesgo
    # (revisión 11).
    crudo_grupo: dict[str, float] = {}
    for r in detalle:
        crudo_grupo[r["grupo"]] = crudo_grupo.get(r["grupo"], 0.0) + r.pop("_crudo")
    por_grupo = {grupo: round(v, 12) for grupo, v in crudo_grupo.items()}

    total = round(sum(crudo_grupo.values()), 12)
    avisos: list[str] = []

    if total > HEAT_MAXIMO_PCT:
        avisos.append(
            # De su lado del tope: con 6,03 decía «un 6,0 %… por encima del 6 %»
            # (revisión 10).
            f"Tienes un {fmt_frente(total / 100, HEAT_MAXIMO_PCT / 100, pct=True)} de la cartera en riesgo a la vez, por "
            f"encima del {fmt_pct(HEAT_MAXIMO_PCT, 0, en_puntos=True)} que se suele considerar el "
            "tope. Si todo se gira en tu contra, eso es lo que pierdes."
        )

    for grupo, riesgo in sorted(por_grupo.items(), key=lambda kv: -kv[1]):
        if riesgo > HEAT_GRUPO_MAXIMO_PCT:
            cuanto = fmt_frente(riesgo / 100, HEAT_GRUPO_MAXIMO_PCT / 100, pct=True)
            if grupo in SIN_SECTOR:
                # Avisa igual, pero sin afirmar lo que no se sabe: con Apple, NVIDIA
                # y un ETF sin clasificar se leía que «caen juntas».
                avisos.append(
                    f"Un {cuanto} de riesgo está en posiciones sin sector conocido (un ETF no tiene uno; de una "
                    "empresa puede que aún no haya llegado): no se sabe si se mueven juntas, así que ese riesgo no "
                    "se puede dar por repartido."
                )
                continue
            # El grupo es el sector como lo trae la fuente; se escribe en español
            # (decisión de Victor, 30 nov). «Sin sector» y el de cripto no están
            # en la tabla y salen tal cual.
            avisos.append(
                f"«{nombre_de_sector(grupo)}» concentra un {cuanto} de riesgo. Las posiciones "
                "de un mismo grupo caen juntas, así que cuentan como una sola "
                f"apuesta grande, no como varias pequeñas (tope sugerido: "
                f"{fmt_pct(HEAT_GRUPO_MAXIMO_PCT, 0, en_puntos=True)})."
            )

    if sin_calcular:
        avisos.append(
            f"{sin_calcular} {plural(sin_calcular, 'posición', 'posiciones')} sin precio o sin stop no "
            f"{plural(sin_calcular, 'entra', 'entran')} en el "
            "total. El riesgo real es mayor que el que ves aquí."
        )

    return {
        "riesgo_total_pct": total,
        "tope_pct": HEAT_MAXIMO_PCT,
        "por_grupo": por_grupo,
        "tope_grupo_pct": HEAT_GRUPO_MAXIMO_PCT,
        "posiciones": sorted(detalle, key=lambda r: -r["riesgo_pct"]),
        "sin_calcular": sin_calcular,
        "avisos": avisos,
        "margen_pct": round(max(0.0, HEAT_MAXIMO_PCT - total), 12),
        "nota": (
            "El riesgo abierto es lo que perderías si TODAS tus posiciones "
            "tocaran su stop. Se agrupa por sector —y cripto en bloque, porque "
            "las grandes se correlacionan casi por completo— ya que lo que se "
            "mueve junto no diversifica. Los topes son convención de gestión de "
            "riesgo, no un resultado medido en esta app; la aritmética sí es "
            "exacta."
        ),
    }
