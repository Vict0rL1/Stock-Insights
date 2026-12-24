"""Un 8-K se analiza por su comunicado y se compara con otro 8-K (TESIS-6, revisión
del 24 dic). El modelo y EDGAR, simulados; la red no se toca."""

from __future__ import annotations

import sys

import pytest

from app.providers.edgar import EdgarProvider
from tests import test_earnings_api as api

client = api.client  # el mismo montaje: servicio y modelo falsos
CUERPO = "https://www.sec.gov/Archives/edgar/data/320193"


def _url(accn: str, fichero: str) -> str:
    return f"{CUERPO}/{accn.replace('-', '')}/{fichero}"


def _filing(accn, dia, tipo, items=None):
    return {"type": tipo, "filed_at": dia, "accession_no": accn, "url": _url(accn, "portada.htm"),
            **({"items": items} if items is not None else {})}


NOTA_Q1, DIEZ_Q1 = "0000320193-26-000010", "0000320193-26-000020"
NOTA_Q2, DIEZ_Q2, CESE = "0000320193-26-000030", "0000320193-26-000040", "0000320193-26-000050"
FILINGS = [
    _filing(CESE, "2026-08-20", "8-K", "5.02,9.01"), _filing(DIEZ_Q2, "2026-07-31", "10-Q"),
    _filing(NOTA_Q2, "2026-07-30", "8-K", "2.02,9.01"), _filing(DIEZ_Q1, "2026-05-01", "10-Q"),
    _filing(NOTA_Q1, "2026-04-30", "8-K", "2.02,9.01"),
]


@pytest.fixture
def pedidos(client, monkeypatch):
    """El servicio falso con 8-K: cada URL da lo suyo. Devuelve las URL que se piden."""
    _, service, _ = client
    urls, original = [], service.get
    service.con_anexo = True

    def get(tipo, **kw):
        if tipo == "filings":
            return {"filings": [dict(f) for f in FILINGS]}
        r = original(tipo, **kw)
        if tipo == "filing_document":
            urls.append(kw["url"])
            if kw["url"].endswith("-index.htm"):
                carpeta = kw["url"].rsplit("/", 1)[0].removeprefix("https://www.sec.gov")
                fila = f'<tr><td>2</td><td><a href="{carpeta}/ex991.htm">ex991.htm</a></td><td>EX-99.1</td></tr>'
                r = {**r, "html": f"<table>{fila if service.con_anexo else ''}</table>"}
            elif kw["url"].endswith("ex991.htm"):
                r = {**r, "html": f"<html><p>{api.MDNA}</p><p>{api.RIESGOS}</p></html>"}
        return r

    monkeypatch.setattr(service, "get", get)
    return urls


def _analizar(client, accn):
    r = client[0].post("/api/earnings/AAPL/analizar", json={"accession_no": accn})
    assert r.status_code == 200, r.text
    return r.json()


def test_se_lee_el_anexo_y_no_la_portada(client, pedidos):
    r = _analizar(client, NOTA_Q2)
    assert pedidos == [_url(NOTA_Q2, f"{NOTA_Q2}-index.htm"), _url(NOTA_Q2, "ex991.htm")]
    assert r["extraccion"]["source_url"] == _url(NOTA_Q2, "ex991.htm")
    assert r["extraccion"]["datos"]["guidance"][0]["cita_verificada"] is True
    coste = client[0].get("/api/earnings/AAPL/coste", params={"accession_no": NOTA_Q2}).json()
    assert coste["filing"]["url"] == _url(NOTA_Q2, "ex991.htm")


def test_sin_anexo_se_dice_y_no_se_gasta_una_llamada(client, pedidos):
    c, service, llm = client
    service.con_anexo = False
    r = c.post("/api/earnings/AAPL/analizar", json={"accession_no": NOTA_Q2})
    assert r.status_code == 422 and "EX-99.1" in r.json()["detail"] and "-index.htm" in r.json()["detail"]
    assert llm.extracciones == 0 and _url(NOTA_Q2, "portada.htm") not in pedidos


def test_un_8k_de_otra_cosa_no_es_un_reporte(client, pedidos):
    lista = client[0].get("/api/earnings/AAPL/disponibles").json()["filings"]
    assert CESE not in [f["accession_no"] for f in lista] and len(lista) == 4
    # Era el que se analizaba por defecto, por ser el más reciente.
    assert client[0].get("/api/earnings/AAPL/coste").json()["filing"]["accession_no"] == DIEZ_Q2


def test_cada_reporte_se_compara_con_el_anterior_de_su_tipo(client, pedidos):
    for accn in (NOTA_Q1, DIEZ_Q1, NOTA_Q2):
        ultimo = _analizar(client, accn)
    assert ultimo["comparacion"]["contra"]["accession_no"] == NOTA_Q1
    contra = _analizar(client, DIEZ_Q2)["comparacion"]["contra"]
    # Antes, con el 8-K de la víspera, del mismo trimestre.
    assert (contra["accession_no"], contra["source_url"]) == (DIEZ_Q1, _url(DIEZ_Q1, "portada.htm"))


def test_un_8k_analizado_por_su_portada_se_puede_volver_a_analizar(client, pedidos, session_factory):
    _analizado_por_su_portada(session_factory, NOTA_Q1, "2026-04-30")

    def analizados():
        lista = client[0].get("/api/earnings/AAPL/disponibles").json()["filings"]
        return [f["accession_no"] for f in lista if f["analizado"]]

    assert analizados() == []
    # Ni sirve de «trimestre anterior»: todo parecería nuevo.
    assert _analizar(client, NOTA_Q2)["comparacion"]["disponible"] is False
    _analizar(client, NOTA_Q1)
    assert set(analizados()) == {NOTA_Q1, NOTA_Q2}


CESE_JUN = "0000320193-26-000025"


def _analizado_por_su_portada(session_factory, accn, dia):
    """Como se guardaba hasta ahora: la URL es la del documento principal."""
    from app.db.models import EarningsAnalysis

    with session_factory() as s:
        s.add(EarningsAnalysis(symbol="AAPL", kind="extraccion", form_type="8-K", accession_no=accn, filed_at=dia,
                               source_url=_url(accn, "portada.htm"), doc_hash="h", datos={"guidance": []}, model="m"))
        s.commit()


@pytest.mark.parametrize("en_la_lista", [True, False])
def test_una_portada_no_sirve_de_trimestre_anterior(client, pedidos, session_factory, monkeypatch, en_la_lista):
    """El 8-K que se analizaba por defecto era el más reciente, a menudo de otra cosa: un
    cese de junio, sin guidance ni riesgos, tapaba la nota del trimestre anterior. No está
    en la lista de reportes (no es de resultados) o ya salió de los últimos 40."""
    if en_la_lista:
        monkeypatch.setattr(sys.modules[__name__], "FILINGS", [*FILINGS, _filing(CESE_JUN, "2026-06-10", "8-K", "5.02,9.01")])
    _analizar(client, NOTA_Q1)
    _analizado_por_su_portada(session_factory, CESE_JUN, "2026-06-10")
    assert _analizar(client, NOTA_Q2)["comparacion"]["contra"]["accession_no"] == NOTA_Q1


def test_la_lista_de_edgar_trae_de_que_va_cada_8k(monkeypatch):
    p = EdgarProvider("x")
    monkeypatch.setattr(p, "_cik_for", lambda s: 19617)
    monkeypatch.setattr(p, "_get", lambda u: {"filings": {"recent": {
        "form": ["8-K", "10-Q"], "filingDate": ["2026-07-14", "2026-05-01"], "accessionNumber": ["1-26-5", "1-26-3"],
        "primaryDocument": ["a.htm", "b.htm"], "items": ["2.02,9.01", ""]}}})
    f = p.get_filings("JPM")["filings"]
    assert f[0]["items"] == "2.02,9.01" and "items" not in f[1]
