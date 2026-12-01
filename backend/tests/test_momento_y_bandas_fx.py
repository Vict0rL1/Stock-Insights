"""Decisiones 11 y 12 de Victor (30 nov): el momento del análisis y una banda por divisa.

11. Las noticias de una tesis y el tipo de cambio se leían con la hora real: un
    análisis a una fecha pasada (el replay, `docs/DECISION_REPLAY.md`) miraba los
    titulares de los 14 días anteriores a HOY y convertía con el tipo de hoy.
    Ahora el momento del análisis llega a toda la cadena —proveedor de noticias,
    `thesis_watch`, `fx` y `_fx_completo`— y se filtra con `punto_en_el_tiempo`.
    En vivo no cambia nada: los tests de «en vivo» lo fijan.
12. Las bandas de cordura eran iguales de anchas para todas las divisas y no
    veían una inversión cerca de la paridad (la libra a 0,75 del revés da 1,33,
    dentro de 0,4–1,5). Ahora cada divisa tiene su rango de 30 años con un margen;
    el euro y el franco siguen dentro de su zona ciega, y se dice.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
import time_machine

from app import analisis_empresa, contexto_cartera
from app import coherencia as co
from app.analysis import fx, thesis_watch
from tests.fakes_empresa import AHORA, ServicioFalso
from tests.fixtures import extremos as ex

# La fuente se consulta hoy, mucho después del análisis.
CONSULTADO = AHORA + timedelta(days=80)


def _titular(texto: str, publicado) -> dict:
    return {"headline": texto, "summary": "", "url": "https://x/1", "source": "fake",
            "published_at": publicado.isoformat() if publicado else None}


# --- 11. Noticias con el momento del análisis -------------------------------------------------


def test_un_titular_posterior_al_analisis_no_entra_en_su_ventana():
    """Antes la ventana solo se cortaba por abajo: el titular del recall publicado
    dos días DESPUÉS del análisis invalidaba la tesis de aquel día."""
    despues = _titular("Acme anuncia un recall", AHORA + timedelta(days=2))
    antes = _titular("Resultados en línea", AHORA - timedelta(days=2))
    r = thesis_watch.evaluar_noticia({"palabras": ["recall"]}, [despues, antes], ahora=AHORA)
    assert r["salta"] is False and r["medible"] is True
    assert r["titulares_revisados"] == 1


def test_sin_el_momento_del_analisis_las_noticias_no_se_evaluan_con_el_reloj():
    """Sin `ahora`, la ventana se contaba desde el reloj de la máquina."""
    with pytest.raises((TypeError, ValueError)):
        thesis_watch.evaluar_noticia({"palabras": ["recall"]}, [_titular("recall", AHORA)], ahora=None)


def test_un_titular_sin_fecha_solo_se_revisa_si_la_lista_estaba_en_la_mano():
    """En vivo se revisa (mejor mirarlo que saltárselo); en una reconstrucción la
    lista se descargó después y no hay forma de saber si ya existía."""
    sin_fecha = [_titular("Acme anuncia un recall", None)]
    # Sin saber cuándo se descargó, tampoco: no se puede probar.
    desconocido = thesis_watch.evaluar_noticia({"palabras": ["recall"]}, sin_fecha, ahora=AHORA)
    assert desconocido["salta"] is False and desconocido["medible"] is False
    pasado = thesis_watch.evaluar_noticia({"palabras": ["recall"]}, sin_fecha, ahora=AHORA,
                                          obtenido_en=CONSULTADO.isoformat())
    assert pasado["salta"] is False and pasado["medible"] is False
    vivo = thesis_watch.evaluar_noticia({"palabras": ["recall"]}, sin_fecha, ahora=AHORA,
                                        obtenido_en=(AHORA - timedelta(minutes=3)).isoformat())
    assert vivo["salta"] is True


def test_finnhub_pide_la_ventana_que_acaba_en_el_dia_pedido(monkeypatch):
    from app.providers.finnhub import FinnhubProvider

    pedidos = []
    p = FinnhubProvider(api_key="x")
    monkeypatch.setattr(p, "_get", lambda ruta, params: pedidos.append((ruta, params)) or [])
    p.get_news("ACME", 14, hasta="2026-09-12")
    assert pedidos[-1] == ("/company-news", {"symbol": "ACME", "from": "2026-08-29", "to": "2026-09-12"})
    # Sin `hasta`, como siempre: los días que acaban hoy.
    p.get_news("ACME", 14)
    assert pedidos[-1][1]["to"] == datetime.now(timezone.utc).date().isoformat()


def _analizar_con_tesis(session_factory, sv, symbol):
    with session_factory() as s:
        ex.montar_cartera("vacia", s, sv)
        ex.tesis_con_punto(s, symbol)
        return analisis_empresa.analizar(symbol, sv, s, ahora=AHORA, con_pares=False)


def test_un_analisis_a_fecha_pasada_lee_los_titulares_de_entonces(session_factory):
    """La fuente consultada hoy devolvía los 14 días que acaban hoy, todos
    posteriores al análisis: el punto de noticias de la tesis se quedaba sin un
    titular que mirar y el recall de tres días antes no saltaba."""
    sv, symbol = ex.montar_empresa("completa", ServicioFalso(CONSULTADO))
    sv.noticias[symbol] = [_titular("Acme anuncia un recall", AHORA - timedelta(days=3))]
    a = _analizar_con_tesis(session_factory, sv, symbol)
    punto = next(d for d in a["tesis"]["disparadores"] if d["kind"] == "noticia")
    assert punto["salta"] is True
    assert ("news", {"symbol": symbol, "days": 14, "hasta": "2026-09-12"}) in sv.llamadas


def test_en_vivo_las_noticias_se_piden_como_siempre(session_factory):
    """Con el reloj en el momento del análisis: la misma petición (y la misma
    entrada de caché) que antes, sin `hasta`."""
    sv, symbol = ex.montar_empresa("completa", ServicioFalso(AHORA))
    sv.noticias[symbol] = [_titular("Acme anuncia un recall", AHORA - timedelta(days=3))]
    with time_machine.travel(AHORA, tick=False):
        a = _analizar_con_tesis(session_factory, sv, symbol)
    assert ("news", {"symbol": symbol, "days": 14}) in sv.llamadas
    assert next(d for d in a["tesis"]["disparadores"] if d["kind"] == "noticia")["salta"] is True


# --- 11. Tipo de cambio con el momento del análisis -------------------------------------------


SERIE = [{"ts": "2026-09-10", "value": "1.36"}, {"ts": "2026-09-11", "value": "1.37"},
         {"ts": "2026-09-12", "value": "1.38"}, {"ts": "2026-11-30", "value": "1.45"}]


def test_el_tipo_de_un_analisis_pasado_es_el_que_ya_se_conocia():
    """Antes se cogía la última observación de la serie (la del 30 de noviembre)
    y se contaba su edad desde `date.today()`."""
    t = fx.tipo_desde_observaciones("CAD", SERIE, date(2026, 9, 11))
    assert t["por_usd"] == pytest.approx(1.37) and t["fecha"] == "2026-09-11"
    assert t["dias"] == 0 and t["fresco"] is True


def test_la_observacion_del_mismo_dia_solo_cuenta_si_se_descargo_a_tiempo():
    """FRED la fecha por día: a las 14:35 del 12 la del 12 solo se conocía si la
    serie se descargó antes (en vivo). En una reconstrucción, la del 11."""
    vivo = fx.tipo_desde_observaciones("CAD", SERIE[:3], AHORA, (AHORA - timedelta(minutes=1)).isoformat())
    assert vivo["fecha"] == "2026-09-12"
    pasado = fx.tipo_desde_observaciones("CAD", SERIE, AHORA, CONSULTADO.isoformat())
    assert pasado["fecha"] == "2026-09-11" and pasado["dias"] == 1


def test_la_ventana_de_fred_se_cuenta_desde_el_dia_del_analisis():
    assert fx.inicio_de_ventana(AHORA) == "2026-08-13"
    # Un instante con zona: cuenta su día UTC, no el de la máquina.
    assert fx.inicio_de_ventana(datetime(2026, 9, 12, 23, 30, tzinfo=timezone(timedelta(hours=-5)))) == "2026-08-14"


def test_la_cartera_de_un_analisis_pasado_no_lleva_tipos_posteriores(session_factory):
    """`contexto_cartera` pedía la serie sin el momento del análisis y la servía
    entera en `fx_series`, con los tipos de después."""
    sv = ServicioFalso(CONSULTADO)
    with session_factory() as s:
        ex.montar_cartera("cad_en_usd", s, sv)
        sv.macro["DEXCAUS"] = [{"ts": (AHORA.date() + timedelta(days=d)).isoformat(), "value": 1.37}
                               for d in range(-900, 80)]
        ctx = contexto_cartera.construir(s, sv, ahora=AHORA)
    assert max(f for f, _ in ctx["fx_series"]["CAD"]) < AHORA.date()


def test_en_vivo_el_tipo_y_la_serie_de_cambio_no_cambian():
    """Con la serie recién descargada, el tipo es la última observación, también
    la de hoy, y la serie llega entera: como antes."""
    from app.routers.portfolio import _fx_completo

    ahora = datetime.now(timezone.utc)
    sv = ServicioFalso(ahora)
    hoy = ahora.date()
    sv.macro["DEXCAUS"] = [{"ts": (hoy - timedelta(days=d)).isoformat(), "value": round(1.37 + d / 10000, 4)}
                           for d in range(400, -1, -1)]
    tipos, series, fallos = _fx_completo(sv, {"CAD"}, ahora=ahora)
    assert not fallos
    assert tipos["CAD"]["fecha"] == hoy.isoformat() and tipos["CAD"]["dias"] == 0
    assert len(series["CAD"]) == 401


# --- 12. Una banda por divisa ----------------------------------------------------------------

# Niveles de finales de 2025, en unidades por dólar: lo que hay que dejar pasar.
REFERENCIA = {"CAD": 1.38, "EUR": 0.86, "GBP": 0.75, "AUD": 1.53, "CHF": 0.80, "JPY": 152.0, "MXN": 18.4,
              "SEK": 9.5, "NOK": 10.1, "DKK": 6.4, "HKD": 7.78, "SGD": 1.30, "CNY": 7.12, "INR": 88.5,
              "BRL": 5.35, "KRW": 1450.0}
# Donde la inversa del nivel de hoy también cae en la banda (decisión de Victor,
# 30 nov: se dice, no se arregla con una banda que rechazaría tipos reales).
CIEGAS_HOY = {"EUR", "CHF"}


def test_la_banda_es_el_rango_de_30_anos_con_su_margen():
    for moneda, (bajo, alto) in fx.RANGOS_30_ANOS.items():
        b = fx.banda(moneda)
        assert b == pytest.approx((bajo / (1 + fx.MARGEN_BANDA), alto * (1 + fx.MARGEN_BANDA)))
        assert b[0] < bajo < alto < b[1]
    assert set(REFERENCIA) == set(fx.SERIES)


def test_la_libra_del_reves_ya_no_pasa():
    """El caso del revisor B6: 0,75 libras por dólar, del revés, 1,33, dentro de la
    vieja banda (0,4–1,5). Y también en su mínimo de 2022 (0,94 → 1,06)."""
    for nivel in (0.75, 0.94):
        fx.comprobar_banda("GBP", nivel)
        with pytest.raises(fx.SinTipo, match="del revés"):
            fx.comprobar_banda("GBP", 1 / nivel)


def test_cada_divisa_deja_pasar_su_nivel_y_caza_su_inversion_salvo_en_la_zona_ciega():
    for moneda, nivel in REFERENCIA.items():
        fx.comprobar_banda(moneda, nivel)  # un tipo real no se rechaza
        ciega = fx.zona_ciega(moneda)
        if moneda in CIEGAS_HOY:
            # La limitación, fijada: del revés también cabe, y la zona lo dice.
            assert ciega[0] <= nivel <= ciega[1] and ciega[0] <= 1 / nivel <= ciega[1]
            fx.comprobar_banda(moneda, 1 / nivel)
        else:
            assert ciega is None or not ciega[0] <= nivel <= ciega[1]
            with pytest.raises(fx.SinTipo):
                fx.comprobar_banda(moneda, 1 / nivel)


def test_una_divisa_sin_banda_propia_se_convierte_como_antes_y_se_dice(monkeypatch):
    monkeypatch.delitem(fx.RANGOS_30_ANOS, "CHF")
    assert fx.banda("CHF") is None and fx.zona_ciega("CHF") is None
    fx.comprobar_banda("CHF", 1 / 0.80)  # sin detector, como antes las que no tenían banda
    tipos = {"CHF": {"por_usd": 0.80, "fecha": "2026-09-11", "fresco": True, "serie": "DEXSZUS"}}
    r = fx.convertir_cartera([{"id": 1, "symbol": "NESN", "currency": "CHF", "market_value": 80.0,
                               "invested": 80.0}], tipos)
    assert r["posiciones"][0]["market_value_base"] == pytest.approx(100.0)
    assert "Sin banda de cordura para CHF" in r["nota"]


def test_validar_comprueba_la_tabla_contra_la_serie_real():
    """Las cifras de la tabla no se descargaron al escribirla: `./start.sh validar`
    las compara con la serie de FRED desde 1996."""
    dentro = [{"ts": "2002-01-21", "value": 1.61}, {"ts": "2007-11-07", "value": 0.92}]
    assert co.rango_historico("CAD", dentro)[0]["estado"] == co.PASS
    fuera = dentro + [{"ts": "2030-01-02", "value": 1.70}]
    fila = co.rango_historico("CAD", fuera)[0]
    assert fila["estado"] == co.FAIL and "RANGOS_30_ANOS" in fila["detalle"] and "2 ene 2030" in fila["detalle"]
    # DEXUSEU va en dólares por euro: se compara ya convertido (1,60 USD/EUR → 0,625).
    assert co.rango_historico("EUR", [{"ts": "2008-07-15", "value": 1.60}])[0]["estado"] == co.PASS
    assert co.rango_historico("CAD", None, "FRED caído")[0]["estado"] == co.UNKNOWN


def test_validar_dice_cuando_el_tipo_esta_en_la_zona_ciega():
    eur = {"por_usd": 0.86, "fecha": "2026-09-10", "fresco": True, "serie": "DEXUSEU"}
    fila = co.tipo_de_cambio("EUR", eur)[0]
    assert fila["estado"] == co.PASS and "zona ciega" in fila["detalle"]
    cad = {"por_usd": 1.38, "fecha": "2026-09-10", "fresco": True, "serie": "DEXCAUS"}
    assert "zona ciega" not in co.tipo_de_cambio("CAD", cad)[0]["detalle"]
