"""Dónde acaba una sección de un filing (TESIS-7) y qué anexo de un 8-K se lee (TESIS-6).

El cierre del MD&A se buscaba con el primer «Item 3. Quantitative…» del texto, que
muchas veces es una remisión a mitad de frase: la sección se cortaba ahí, sin la
liquidez ni el Outlook, y se daba por entera (revisión del 24 dic)."""

from __future__ import annotations

import pytest

from app.analysis.filing_text import (
    anexo_de_resultados,
    es_de_resultados,
    es_encabezado_real,
    extraer_secciones,
    html_a_texto,
)


def _p(texto: str, veces: int = 1) -> str:
    return f"<p>{texto}</p>\n" * veces


INDICE = ("<table><tr><td>Item 2.</td><td>Management’s Discussion and Analysis</td><td>18</td></tr>"
          "<tr><td>Item 3.</td><td>Quantitative and Qualitative Disclosures About Market Risk</td><td>33</td></tr></table>")
CIERRE = "Item 3. Quantitative and Qualitative Disclosures About Market Risk"


def _diez_q(remision: str = "Nothing to refer to.", cierre: str = _p(CIERRE)) -> str:
    return "".join([
        "<html>", INDICE,
        _p("Item 2. Management’s Discussion and Analysis of Financial Condition and Results of Operations"),
        _p("Net sales grew 6% on services and favorable mix across our segments this quarter.", 30),
        _p(remision),
        _p("Liquidity: cash and marketable securities were sufficient for the next twelve months.", 30),
        _p("Outlook. We expect total revenue of $95 to $97 billion next quarter."),
        cierre, _p("No material changes."), _p("Item 4. Controls and Procedures"),
        _p("Item 1A. Risk Factors"), _p("Our business may be harmed by many things described at length here.", 40),
        _p("Item 2. Unregistered Sales of Equity Securities"), "</html>",
    ])


@pytest.mark.parametrize("remision", [
    "Foreign exchange exposure is discussed under “Item 3. Quantitative and Qualitative Disclosures About Market Risk.”",
    "Refer to Item 3. Quantitative and Qualitative Disclosures, and to Part II, Item 1A. Risk Factors, for details.",
    # Con las líneas del HTML partidas a mano, la remisión empieza línea en el fuente.
    "Foreign exchange exposure is described in\nItem 3. Quantitative and Qualitative Disclosures About Market Risk.",
    # Y dentro de una etiqueta de las que no parten la línea, o con una en blanco de por medio.
    "Exposure is described in\n<b>Item 3. Quantitative and Qualitative Disclosures About Market Risk.</b>",
    "Exposure is described in <i>\nItem 3. Quantitative and Qualitative Disclosures About Market Risk.</i>",
    "Exposure is described in\n<a href='#x'>Item 3. Quantitative and Qualitative Disclosures About Market Risk</a>.",
    "Exposure is described in\n\n Item 3. Quantitative and Qualitative Disclosures About Market Risk.",
])
def test_una_remision_a_mitad_de_frase_no_corta_el_mda(remision):
    mda = extraer_secciones(_diez_q(remision), "10-Q")["secciones"]["mdna"]["texto"]
    assert "Liquidity" in mda and "Outlook" in mda
    assert mda.endswith("next quarter.")  # y acaba donde toca: ni el Item 3 ni el 4


@pytest.mark.parametrize("cierre", [
    _p(CIERRE) + _p("45"),  # con su número de página en la línea siguiente
    f"<p>PART I - {CIERRE}</p>\n",  # maquetado junto: ninguno empieza línea
])
def test_un_cierre_mal_maquetado_sigue_cerrando(cierre):
    remision = "Exposure is discussed under Item 3. Quantitative and Qualitative Disclosures About Market Risk."
    mda = extraer_secciones(_diez_q(remision, cierre), "10-Q")["secciones"]["mdna"]["texto"]
    assert "Outlook" in mda and "Controls and Procedures" not in mda


def test_los_factores_de_riesgo_se_cierran_con_la_misma_regla():
    doc = "".join(["<html>", _p("Item 1A. Risk Factors"), _p("Many things may harm us in ways described here.", 50),
                   _p("Staff comments are listed in Item 1B. Unresolved Staff Comments, below."),
                   _p("Climate change may harm us."), _p("Item 1B. Unresolved Staff Comments"), _p("None."), "</html>"])
    riesgos = extraer_secciones(doc, "10-K")["secciones"]["riesgos"]["texto"]
    assert riesgos.endswith("Climate change may harm us.")


@pytest.mark.parametrize("html", [
    "<div>Item 2. Management’s Discussion and Analysis</div><div>18</div>",
    "<p>Item 2. Management’s Discussion and Analysis</p>\n<p>18</p>",
    "<table><tr>\n<td>Item 2. Management’s Discussion and Analysis</td>\n<td>18</td>\n</tr></table>",
    "<table><tr><td><p>Item 2. Management’s Discussion and Analysis</p></td><td><p>18</p></td></tr></table>",
])
def test_un_rotulo_con_su_pagina_detras_es_el_indice(html):
    """El número en su propio bloque, aunque queden líneas en blanco entre los dos."""
    texto = html_a_texto(html)
    assert es_encabezado_real(texto, texto.index("Item 2.")) is False


def test_un_bloque_nuevo_empieza_linea_aunque_el_anterior_no_se_cierre():
    """Un encabezado tras un texto suelto, o en un HTML que no cierra sus párrafos."""
    assert html_a_texto("<div>PART I<div>Item 2. MD&amp;A</div></div>").split("\n") == ["PART I", "Item 2. MD&A"]
    assert "\nItem 2. MD&A" in html_a_texto("<p>PART I\n<p>Item 2. MD&amp;A\nof Operations")
    assert html_a_texto("<p>PART I\n<p>Item 2. MD&amp;A\nof Operations").endswith("Item 2. MD&A of Operations")


def test_un_documento_de_texto_conserva_sus_lineas():
    assert html_a_texto("PART I\nItem 2. MD&A") == "PART I\nItem 2. MD&A"
    assert html_a_texto("<pre>PART I\nItem 2</pre><br>") == "PART I\nItem 2"


# --- El anexo de un 8-K (TESIS-6) ---------------------------------------------------

CARPETA = "https://www.sec.gov/Archives/edgar/data/320193/000032019326000075/"
INDICE_8K = CARPETA + "0000320193-26-000075-index.htm"


def _fila(n, descripcion, fichero, tipo, visor=""):
    ruta = f"/Archives/edgar/data/320193/000032019326000075/{fichero}"
    return (f'<tr>\n<td scope="row">{n}</td>\n<td scope="row">{descripcion}</td>\n<td scope="row"><a href="{visor}{ruta}">{fichero}</a>'
            f'</td>\n<td scope="row">{tipo}</td>\n<td scope="row">12345</td>\n</tr>\n')


# Escrito a mano con la forma de memoria (EDGAR, bloqueado): el test fija la regla, no el formato real.
PORTADA = _fila(1, "8-K", "aapl-20260730.htm", "8-K", "/ix?doc=")


@pytest.mark.parametrize("filas, esperado", [
    ([PORTADA, _fila(2, "EX-99.1", "a8-kex991.htm", "EX-99.1"), _fila(3, "EX-99.2", "cfo.htm", "EX-99.2")], "a8-kex991.htm"),
    ([PORTADA, _fila(2, "PRESS RELEASE", "nota.htm", "EX-99")], "nota.htm"),
    ([PORTADA, _fila(2, "VER EX-99.1", "firma.htm", "EX-10.1")], None),  # lo menciona, no lo es
    ([PORTADA], None),
    ([PORTADA, "<tr><td>EX-99.1</td><td><a href='https://otra.example/x.htm'>x</a></td></tr>"], None),
])
def test_el_anexo_es_la_fila_cuyo_tipo_es_ex_99(filas, esperado):
    r = anexo_de_resultados("<html><table>" + "".join(filas) + "</table></html>", INDICE_8K)
    assert r == (CARPETA + esperado if esperado else None)


@pytest.mark.parametrize("filing, vale", [
    ({"type": "8-K", "items": "2.02,9.01"}, True), ({"type": "8-K", "items": "5.02,9.01"}, False),
    ({"type": "8-K"}, True),  # una lista guardada antes de pedir `items`: no se sabe
    ({"type": "10-Q"}, True), ({"type": "10-K"}, True), ({"type": "DEF 14A"}, False),
])
def test_solo_los_8k_de_resultados(filing, vale):
    assert es_de_resultados(filing) is vale
