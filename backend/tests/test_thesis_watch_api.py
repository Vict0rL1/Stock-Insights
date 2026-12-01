"""El flujo completo: tesis → puntos vigilables → aviso → decisión registrada.

Además de lo funcional, esto fija dos cosas de coste y una de rutas:

- las noticias solo se piden si alguna tesis tiene un disparador de ese tipo
  (Finnhub da 60 llamadas/minuto y pedirlas siempre las gastaría para nada);
- los estados financieros salen de EDGAR, que es gratis;
- y `/vigilancia` y `/decisiones` no chocan con `/{thesis_id}`.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db.engine import get_session
from app.deps import get_service
from app.main import app
from app.providers.base import DataNotFoundError, iso_utc
from app.providers.router import AllProvidersFailedError


def _periodos():
    """Márgenes que se deterioran ejercicio a ejercicio."""
    margenes = [0.25, 0.22, 0.19, 0.16]
    return [
        {
            "fiscal_year": 2022 + i,
            "revenue": 1000e6,
            "gross_profit": 400e6,
            "operating_income": 1000e6 * m,
            "net_income": 600e6 * m,
            "eps_diluted": 6.0,
            "equity": 2000e6,
            "total_assets": 5000e6,
            "current_assets": 1500e6,
            "current_liabilities": 800e6,
            "long_term_debt": 1000e6,
            "short_term_debt": 200e6,
            "cash": 500e6,
            "interest_expense": 50e6,
            "cfo": 800e6,
            "capex": 200e6,
            "shares_outstanding": 100e6,
        }
        for i, m in enumerate(margenes)
    ]


class FakeService:
    def __init__(self, titular="Resultados en línea con lo esperado", noticias_caidas=False,
                 noticias_viejas=False):
        self.titular = titular
        self.noticias_caidas = noticias_caidas
        self.noticias_viejas = noticias_viejas
        self.llamadas: dict[str, int] = {}

    def get(self, data_type, **kwargs):
        self.llamadas[data_type] = self.llamadas.get(data_type, 0) + 1
        common = {"source": "fake", "as_of": iso_utc(), "cached": False}
        if data_type == "news" and self.noticias_caidas:
            raise AllProvidersFailedError("news", {"finnhub": "timeout"})
        if data_type == "quote":
            return {**common, "symbol": kwargs["symbol"], "price": 120.0}
        if data_type == "profile":
            return {**common, "symbol": kwargs["symbol"], "name": "Fake", "sector": "Tech"}
        if data_type == "financials":
            return {**common, "symbol": kwargs["symbol"], "periods": _periodos()}
        if data_type == "news":
            if self.noticias_viejas:
                common = {**common, "estado": "viejo", "antiguedad_segundos": 3 * 3600}
            return {
                **common,
                "items": [
                    {
                        "headline": self.titular,
                        "summary": "",
                        "url": "https://news/1",
                        "source": "fake",
                        "published_at": iso_utc(),
                    }
                ],
            }
        raise DataNotFoundError(f"sin {data_type}")


@pytest.fixture
def client(session_factory):
    def _hacer(**kw):
        service = FakeService(**kw)

        def override_session():
            s = session_factory()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_service] = lambda: service
        app.dependency_overrides[get_session] = override_session
        return TestClient(app), service

    yield _hacer
    app.dependency_overrides.clear()


def _crear_tesis(c, symbol="AAPL"):
    r = c.post("/api/theses", json={
        "symbol": symbol,
        "title": "Los márgenes aguantan por el mix hacia servicios",
        "body_md": "El mix hacia servicios sostiene el margen operativo.",
        "invalidation_criteria": "Si el mix deja de mejorar y el margen se cae.",
    })
    assert r.status_code == 200, r.text
    return r.json()["id"]


# --- Rutas: las nuevas no chocan con /{thesis_id} ----------------------------


def test_las_rutas_nuevas_no_las_captura_el_patron_de_id(client):
    c, _ = client()
    assert c.get("/api/theses/vigilancia").status_code == 200
    assert c.get("/api/theses/vigilancia/metricas").status_code == 200
    assert c.get("/api/theses/decisiones").status_code == 200


def test_solo_se_vigilan_metricas_del_negocio_no_multiplos(client):
    """Vigilar el P/E sería vigilar la cotización; para eso están las alertas."""
    c, _ = client()
    m = c.get("/api/theses/vigilancia/metricas").json()
    claves = {x["clave"] for x in m["metricas"]}
    assert "operating_margin" in claves
    assert not {"pe_ttm", "pb", "price"} & claves
    assert "habla del NEGOCIO" in m["nota"]


# --- Crear disparadores -------------------------------------------------------


def test_se_añade_un_punto_de_invalidacion_vigilable(client):
    c, _ = client()
    tid = _crear_tesis(c)
    r = c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "metrica",
        "descripcion": "Si el margen operativo baja del 18 %, el mix no está funcionando",
        "config": {"metrica": "operating_margin", "op": "lt", "umbral": 0.18},
    })
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "metrica"
    assert r.json()["activo"] is True


def test_un_punto_nuevo_guarda_su_unidad_y_un_umbral_pequeno_se_comprueba(client):
    # Revisión 3: «Deuda/capital > 0,1» creado ahora quedaba sin comprobar para
    # siempre (un corte por valor no distinguía los puntos viejos de los nuevos).
    c, _ = client()
    tid = _crear_tesis(c)
    r = c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "metrica", "descripcion": "caja neta",
        "config": {"metrica": "debt_to_equity", "op": "gt", "umbral": 0.1},
    })
    assert r.status_code == 200, r.text
    assert r.json()["config"]["unidad"] == "veces"


def test_una_metrica_no_vigilable_se_rechaza_con_el_catalogo(client):
    c, _ = client()
    tid = _crear_tesis(c)
    r = c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "metrica", "descripcion": "x",
        "config": {"metrica": "pe_ttm", "op": "lt", "umbral": 15},
    })
    assert r.status_code == 422
    assert "vigilancia/metricas" in r.json()["detail"]


def test_un_disparador_de_noticias_sin_palabras_se_rechaza(client):
    c, _ = client()
    tid = _crear_tesis(c)
    r = c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "noticia", "descripcion": "x", "config": {"palabras": []},
    })
    assert r.status_code == 422


def test_un_disparador_sin_descripcion_se_rechaza(client):
    """La descripción es el porqué: sin ella, dentro de un año el umbral es un
    número sin historia."""
    c, _ = client()
    tid = _crear_tesis(c)
    r = c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "metrica", "descripcion": "",
        "config": {"metrica": "roe", "op": "lt", "umbral": 0.1},
    })
    assert r.status_code == 422


# --- La vigilancia ------------------------------------------------------------


def test_el_sistema_detecta_el_punto_cruzado_y_no_lo_llama_venta(client):
    c, _ = client()
    tid = _crear_tesis(c)
    c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "metrica",
        "descripcion": "Si el margen operativo baja del 18 %",
        "config": {"metrica": "operating_margin", "op": "lt", "umbral": 0.18},
    })
    d = c.get("/api/theses/vigilancia").json()
    assert d["total_saltan"] == 1
    disparador = d["tesis"][0]["vigilancia"]["disparadores"][0]
    assert disparador["salta"] is True
    assert disparador["valor"] == 0.16
    assert disparador["tendencia"] == "bajando"
    assert "no es una señal de venta" in d["nota"]
    assert "releer la tesis" in d["nota"]


def test_una_tesis_sin_disparadores_se_señala(client):
    """El texto libre sirve para pensar, pero no lo mira nadie."""
    c, _ = client()
    _crear_tesis(c)
    d = c.get("/api/theses/vigilancia").json()
    assert d["sin_disparadores"] == ["AAPL"]
    assert "no lo mira nadie" in d["aviso_sin_disparadores"]


def test_una_noticia_sobre_el_riesgo_vigilado_salta(client):
    c, _ = client(titular="Regulators open an investigación into the company")
    tid = _crear_tesis(c)
    c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "noticia",
        "descripcion": "Si hay una investigación regulatoria, la tesis cambia",
        "config": {"palabras": ["investigación", "recall"]},
    })
    d = c.get("/api/theses/vigilancia").json()
    disparador = d["tesis"][0]["vigilancia"]["disparadores"][0]
    assert disparador["salta"] is True
    assert disparador["coincidencias"][0]["url"] == "https://news/1"
    assert "BUSCA PALABRAS" in disparador["aviso"]


def test_con_las_noticias_caidas_el_punto_queda_sin_comprobar(client):
    """El router se tragaba el fallo y vigilaba sobre una lista vacía: «Ninguno
    de los 0 titulares…» y la tesis sin avisos, justo cuando no se había mirado."""
    c, _ = client(noticias_caidas=True)
    tid = _crear_tesis(c)
    c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "noticia", "descripcion": "Si hay un recall",
        "config": {"palabras": ["recall"]},
    })
    v = c.get("/api/theses/vigilancia").json()["tesis"][0]["vigilancia"]
    assert v["sin_medir"] == 1 and v["saltan"] == 0
    assert v["disparadores"][0]["medible"] is False

    r = c.post("/api/theses/decisiones", json={
        "symbol": "AAPL", "accion": "comprar", "thesis_id": tid,
        "razonamiento": "Entro aunque no haya podido mirar las noticias hoy.",
    })
    ctx = r.json()["contexto"]
    assert ctx["disparadores_saltando"] == []
    assert [d["descripcion"] for d in ctx["disparadores_sin_comprobar"]] == ["Si hay un recall"]


def test_con_noticias_viejas_de_la_cache_el_punto_no_se_da_por_comprobado(client):
    """Una copia de hace horas no cubre los últimos 14 días: «ningún titular» no
    se puede afirmar (revisión de M1)."""
    c, _ = client(noticias_viejas=True)
    tid = _crear_tesis(c)
    c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "noticia", "descripcion": "Si hay un recall", "config": {"palabras": ["recall"]},
    })
    d = c.get("/api/theses/vigilancia").json()["tesis"][0]["vigilancia"]["disparadores"][0]
    assert d["medible"] is False and "copia guardada hace 3 h" in d["motivo"]


def test_las_noticias_solo_se_piden_si_alguna_tesis_las_vigila(client):
    """Finnhub da 60 llamadas/minuto: pedirlas siempre las gastaría para nada."""
    c, service = client()
    tid = _crear_tesis(c)
    c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "metrica", "descripcion": "margen",
        "config": {"metrica": "operating_margin", "op": "lt", "umbral": 0.18},
    })
    c.get("/api/theses/vigilancia")
    assert service.llamadas.get("news", 0) == 0

    c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "noticia", "descripcion": "riesgo",
        "config": {"palabras": ["recall"]},
    })
    c.get("/api/theses/vigilancia")
    assert service.llamadas.get("news", 0) == 1


def test_los_estados_financieros_salen_de_edgar_que_es_gratis(client):
    c, service = client()
    tid = _crear_tesis(c)
    c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "crecimiento", "descripcion": "crecimiento",
        "config": {"metrica": "revenue_cagr", "op": "lt", "umbral": 0.05},
    })
    c.get("/api/theses/vigilancia")
    assert service.llamadas.get("financials", 0) >= 1
    assert service.llamadas.get("fundamentals", 0) == 0


# --- Registro de decisiones ---------------------------------------------------


def test_una_decision_guarda_el_razonamiento_y_el_contexto_de_entonces(client):
    c, _ = client()
    tid = _crear_tesis(c)
    c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "metrica", "descripcion": "Si el margen baja del 18 %",
        "config": {"metrica": "operating_margin", "op": "lt", "umbral": 0.18},
    })
    r = c.post("/api/theses/decisiones", json={
        "symbol": "AAPL", "accion": "reforzar", "thesis_id": tid,
        "razonamiento": "El margen cae pero por el mix de producto, no por precio.",
        "quantity": 10,
    })
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["price_at_decision"] == 120.0
    ctx = d["contexto"]
    assert ctx["precio"] == 120.0
    assert ctx["tesis"]["id"] == tid
    # Lo importante: queda grabado que se reforzó CON el punto ya cruzado.
    assert len(ctx["disparadores_saltando"]) == 1


def test_una_decision_sin_razonamiento_se_rechaza(client):
    """Sin porqué no es un registro, es una fila."""
    c, _ = client()
    r = c.post("/api/theses/decisiones", json={
        "symbol": "AAPL", "accion": "comprar", "razonamiento": "pq si",
    })
    assert r.status_code == 422


def test_el_diario_trae_el_precio_de_entonces_y_el_de_ahora(client):
    c, _ = client()
    tid = _crear_tesis(c)
    c.post("/api/theses/decisiones", json={
        "symbol": "AAPL", "accion": "comprar", "thesis_id": tid,
        "razonamiento": "Compro porque el mix hacia servicios sostiene el margen.",
    })
    d = c.get("/api/theses/decisiones").json()
    assert len(d["decisiones"]) == 1
    fila = d["decisiones"][0]
    assert fila["price_at_decision"] == 120.0
    assert fila["precio_actual"] == 120.0
    assert fila["cambio_pct"] == 0.0
    assert "NO se hace es puntuar el razonamiento por el resultado" in d["nota"]


def test_el_diario_se_puede_filtrar_por_simbolo(client):
    c, _ = client()
    for s in ("AAPL", "MSFT"):
        c.post("/api/theses/decisiones", json={
            "symbol": s, "accion": "comprar",
            "razonamiento": "Una razón suficientemente larga para pasar el filtro.",
        })
    d = c.get("/api/theses/decisiones?symbol=MSFT").json()
    assert [x["symbol"] for x in d["decisiones"]] == ["MSFT"]


def test_la_coherencia_señala_las_decisiones_sin_tesis(client):
    c, _ = client()
    c.post("/api/theses/decisiones", json={
        "symbol": "AAPL", "accion": "comprar",
        "razonamiento": "Me gusta la empresa y creo que va a subir bastante.",
    })
    d = c.get("/api/theses/decisiones").json()
    assert d["coherencia"]["sin_tesis"] == 1
    assert "no se puede revisar después" in d["coherencia"]["nota"]


def test_una_decision_con_tesis_inexistente_da_404(client):
    c, _ = client()
    r = c.post("/api/theses/decisiones", json={
        "symbol": "AAPL", "accion": "comprar", "thesis_id": 999,
        "razonamiento": "Una razón suficientemente larga para pasar el filtro.",
    })
    assert r.status_code == 404


# --- La tesis se escribe al añadir, y lo que falta se dice --------------------


def test_se_puede_escribir_la_tesis_al_añadir_la_posicion(client):
    """El único momento en que uno tiene clara la razón es cuando decide. Una
    semana después, «me pareció barata» es todo lo que queda."""
    c, _ = client()
    r = c.post("/api/portfolio/positions", json={
        "symbol": "AAPL", "quantity": 10, "cost_basis": 100.0,
        "tesis": {
            "title": "Mix hacia servicios",
            "body_md": "El margen se sostiene por el mix, no por precio.",
            "invalidation_criteria": "Si el margen operativo baja del 18 %.",
        },
    })
    assert r.status_code == 200, r.text
    assert r.json()["thesis_id"] is not None
    assert c.get("/api/theses").json()["theses"][0]["title"] == "Mix hacia servicios"


def test_tambien_al_añadir_a_la_watchlist(client):
    c, _ = client()
    r = c.post("/api/watchlist", json={
        "symbol": "MSFT",
        "tesis": {"title": "Nube", "body_md": "Azure sigue ganando cuota."},
    })
    assert r.json()["thesis_id"] is not None


def test_añadir_sin_tesis_sigue_funcionando(client):
    """Bloquearlo solo conseguiría que dejara de anotar posiciones."""
    c, _ = client()
    r = c.post("/api/portfolio/positions", json={
        "symbol": "AAPL", "quantity": 10, "cost_basis": 100.0,
    })
    assert r.status_code == 200
    assert r.json()["thesis_id"] is None


def test_lo_que_no_tiene_tesis_se_cuenta_y_se_dice(client):
    c, _ = client()
    c.post("/api/portfolio/positions", json={
        "symbol": "AAPL", "quantity": 10, "cost_basis": 100.0,
    })
    c.post("/api/watchlist", json={"symbol": "MSFT"})
    c.post("/api/portfolio/positions", json={
        "symbol": "NVDA", "quantity": 5, "cost_basis": 200.0,
        "tesis": {"title": "GPUs", "body_md": "La demanda de cómputo sigue."},
    })

    d = c.get("/api/theses/sin-tesis").json()
    assert d["posiciones_sin_tesis"] == ["AAPL"]
    assert d["watchlist_sin_tesis"] == ["MSFT"]
    assert "NVDA" not in d["posiciones_sin_tesis"]
    assert "recordarás el resultado, no el porqué" in d["nota"]


def test_con_todo_documentado_no_se_inventa_un_reproche(client):
    c, _ = client()
    c.post("/api/portfolio/positions", json={
        "symbol": "AAPL", "quantity": 10, "cost_basis": 100.0,
        "tesis": {"title": "T", "body_md": "Razón escrita."},
    })
    d = c.get("/api/theses/sin-tesis").json()
    assert d["posiciones_sin_tesis"] == []
    assert "Todas tus posiciones abiertas tienen una tesis escrita" in d["nota"]


def test_el_catalogo_dice_en_que_unidad_se_escribe_cada_metrica(client):
    # Revisión del 2.12: sin unidad, el formulario lo pedía todo en % y un ratio
    # corriente de 1 se guardaba como 0,01.
    c, _ = client()
    m = c.get("/api/theses/vigilancia/metricas").json()
    unidad = {x["clave"]: x["unidad"] for x in m["metricas"] + m["crecimientos"]}
    assert unidad["operating_margin"] == "pct" and unidad["roe"] == "pct" and unidad["revenue_cagr"] == "pct"
    assert unidad["current_ratio"] == "veces" and unidad["debt_to_equity"] == "veces"
    assert unidad["interest_coverage"] == "veces"
    # M16 (decisión de Victor, 30 nov): el ROIC dice su impuesto supuesto al elegirlo.
    avisos = {x["clave"]: x.get("aviso") for x in m["metricas"]}
    assert avisos["roic"].startswith("ROIC calculado con un impuesto supuesto")
    assert avisos["roe"] is None


# --- El estado de cada tesis, con la regla de la ficha (decisión de Victor, 30 nov) ---


def test_vigilancia_sirve_el_estado_de_cada_tesis_y_cual_es_la_vigente(client, session_factory):
    """Inicio, Mi cartera y Explorar ponen en «Revisar» la posición cuya tesis
    vigente tiene puntos cruzados. El estado sale de la MISMA regla que la ficha
    (`thesis_watch.estado_de_la_tesis`), no de una cuenta en la pantalla, y la
    vigente es la que elige la ficha (`analisis_empresa.tesis_vigente`)."""
    from datetime import datetime, timedelta, timezone

    from app import analisis_empresa
    from app.db.models import Instrument, Thesis

    c, _ = client()
    vieja = _crear_tesis(c)
    c.post(f"/api/theses/{vieja}/triggers", json={
        "kind": "metrica", "descripcion": "margen < 18 %",
        "config": {"metrica": "operating_margin", "op": "lt", "umbral": 0.18},
    })
    nueva = _crear_tesis(c)
    c.post(f"/api/theses/{nueva}/triggers", json={
        "kind": "metrica", "descripcion": "margen < 10 %",
        "config": {"metrica": "operating_margin", "op": "lt", "umbral": 0.10},
    })
    _crear_tesis(c, symbol="MSFT")
    with session_factory() as s:
        # La primera se escribió antes: la vigente de AAPL es la segunda.
        t = s.get(Thesis, vieja)
        t.updated_at = datetime.now(timezone.utc) - timedelta(days=30)
        s.commit()

    tesis = {t["thesis_id"]: t for t in c.get("/api/theses/vigilancia").json()["tesis"]}
    assert tesis[vieja]["estado"] == "puntos_cruzados" and tesis[vieja]["vigente"] is False
    assert tesis[nueva]["estado"] == "intacta" and tesis[nueva]["vigente"] is True
    msft = next(t for t in tesis.values() if t["symbol"] == "MSFT")
    assert msft["estado"] == "sin_puntos" and msft["vigente"] is True
    # La ficha elige la misma, con la misma regla.
    with session_factory() as s:
        inst = s.query(Instrument).filter_by(symbol="AAPL").one()
        assert analisis_empresa.tesis_vigente(s, inst.id, datetime.now(timezone.utc)).id == nueva
        sec = analisis_empresa.seccion_tesis(s, inst, {"_periodos": _periodos()}, [], datetime.now(timezone.utc))
        assert sec["id"] == nueva and sec["estado"] == tesis[nueva]["estado"]


# --- Puntos viejos en «veces»: confirmar la unidad sin borrarlos (decisión de Victor, 30 nov) ---


def _punto_viejo(session_factory, tid: int, umbral: float = 0.02, metrica: str = "current_ratio"):
    """Un punto creado con el formulario viejo: sin `unidad`, hace 90 días."""
    from datetime import datetime, timedelta, timezone

    from app.db.models import ThesisTrigger

    with session_factory() as s:
        t = ThesisTrigger(thesis_id=tid, kind="metrica", descripcion="liquidez justa",
                          config={"metrica": metrica, "op": "lt", "umbral": umbral},
                          created_at=datetime.now(timezone.utc) - timedelta(days=90))
        s.add(t)
        s.commit()
        return t.id, t.created_at


def test_un_punto_viejo_se_confirma_sin_borrarlo_y_conserva_su_fecha(client, session_factory):
    """Antes la única salida de la duda era quitarlo y crearlo de nuevo, y el nuevo
    nacía con la fecha de hoy: las reconstrucciones de antes ya no lo veían. El
    PATCH corrige EL MISMO punto (id, `created_at` y la tesis intactos)."""
    from datetime import datetime, timedelta, timezone

    from app import analisis_empresa
    from app.db.models import Instrument, Thesis, ThesisTrigger

    c, _ = client()
    tid = _crear_tesis(c)
    with session_factory() as s:
        # La tesis es de hace 100 días, para que una reconstrucción de hace 30 la vea.
        tesis = s.get(Thesis, tid)
        tesis.created_at = tesis.updated_at = datetime.now(timezone.utc) - timedelta(days=100)
        s.commit()
    with session_factory() as s:
        actualizada = s.get(Thesis, tid).updated_at
    pid, creado = _punto_viejo(session_factory, tid)

    # Ratio corriente 1,875: con 0,02 no saltaría y con 2 (lo escrito), sí.
    d = c.get("/api/theses/vigilancia").json()["tesis"][0]["vigilancia"]["disparadores"][0]
    assert d["medible"] is False
    assert d["lecturas"] == {"guardado": 0.02, "escrito": 2.0}
    assert "hasta que confirmes cuál escribiste" in d["motivo"]

    r = c.patch(f"/api/theses/triggers/{pid}/unidad", json={"lectura": "escrito"})
    assert r.status_code == 200, r.text
    assert r.json()["id"] == pid
    assert r.json()["config"]["umbral"] == 2.0 and r.json()["config"]["unidad"] == "veces"
    assert r.json()["config"]["umbral_sin_unidad"] == 0.02

    d = c.get("/api/theses/vigilancia").json()["tesis"][0]["vigilancia"]["disparadores"][0]
    assert d["medible"] is True and d["salta"] is True and "lecturas" not in d
    with session_factory() as s:
        punto = s.get(ThesisTrigger, pid)
        assert punto.created_at.replace(tzinfo=timezone.utc) == creado.replace(tzinfo=timezone.utc)
        assert s.get(Thesis, tid).updated_at == actualizada
        # Y una reconstrucción de hace 30 días sigue viéndolo, ya con su unidad.
        inst = s.query(Instrument).filter_by(symbol="AAPL").one()
        sec = analisis_empresa.seccion_tesis(s, inst, {"_periodos": _periodos()}, [{"headline": "x"}],
                                             datetime.now(timezone.utc) - timedelta(days=30))
        assert [x["id"] for x in sec["disparadores"]] == [pid]
        assert sec["disparadores"][0]["medible"] is True and sec["estado"] == "puntos_cruzados"


def test_confirmar_lo_guardado_deja_el_umbral_como_estaba(client, session_factory):
    c, _ = client()
    tid = _crear_tesis(c)
    pid, _ = _punto_viejo(session_factory, tid)
    r = c.patch(f"/api/theses/triggers/{pid}/unidad", json={"lectura": "guardado"})
    assert r.status_code == 200, r.text
    assert r.json()["config"]["umbral"] == 0.02 and r.json()["config"]["unidad"] == "veces"
    d = c.get("/api/theses/vigilancia").json()["tesis"][0]["vigilancia"]["disparadores"][0]
    assert d["medible"] is True and d["salta"] is False


def test_un_punto_sin_esa_duda_no_se_confirma(client, session_factory):
    """Uno nuevo (con `unidad`), uno en % o uno cuyo ×100 no cabe en la métrica
    se leen tal cual: no hay nada que confirmar (409), y uno que no existe, 404."""
    c, _ = client()
    tid = _crear_tesis(c)
    nuevo = c.post(f"/api/theses/{tid}/triggers", json={
        "kind": "metrica", "descripcion": "x", "config": {"metrica": "current_ratio", "op": "lt", "umbral": 0.02},
    }).json()["id"]
    assert c.patch(f"/api/theses/triggers/{nuevo}/unidad", json={"lectura": "escrito"}).status_code == 409
    fuera_del_tope, _ = _punto_viejo(session_factory, tid, umbral=0.5, metrica="debt_to_equity")  # 50 veces, no
    assert c.patch(f"/api/theses/triggers/{fuera_del_tope}/unidad", json={"lectura": "escrito"}).status_code == 409
    margen, _ = _punto_viejo(session_factory, tid, umbral=0.18, metrica="operating_margin")
    assert c.patch(f"/api/theses/triggers/{margen}/unidad", json={"lectura": "escrito"}).status_code == 409
    assert c.patch("/api/theses/triggers/9999/unidad", json={"lectura": "escrito"}).status_code == 404
    pid, _ = _punto_viejo(session_factory, tid)
    assert c.patch(f"/api/theses/triggers/{pid}/unidad", json={"lectura": "otra"}).status_code == 422
