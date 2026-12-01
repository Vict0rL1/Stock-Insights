"""Test de integración del endpoint de informe de analista."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db.engine import get_session
from app.deps import get_llm, get_service
from app.main import app
from app.providers.base import DataNotFoundError, iso_utc
from app.providers.router import AllProvidersFailedError


def _periods(n=8):
    out = []
    for i in range(n):
        revenue = 1000.0 * (1.09**i)
        out.append(
            {
                "fiscal_year": str(2016 + i),
                "end_date": f"{2016 + i}-12-31",
                "revenue": revenue,
                "gross_profit": revenue * 0.55,
                "operating_income": revenue * 0.22,
                "net_income": revenue * 0.16,
                "eps_diluted": 2.0 * (1.09**i),
                "equity": revenue * 0.9,
                "total_assets": revenue * 2.1,
                "total_liabilities": revenue * 1.2,
                "current_assets": revenue * 0.7,
                "current_liabilities": revenue * 0.35,
                "long_term_debt": revenue * 0.3,
                "short_term_debt": revenue * 0.05,
                "cash": revenue * 0.25,
                "retained_earnings": revenue * 0.6,
                "interest_expense": revenue * 0.015,
                "cfo": revenue * 0.20,
                "capex": revenue * 0.05,
                "shares_outstanding": 100.0,
            }
        )
    return out


class DeepDiveService:
    def get(self, data_type, **kwargs):
        common = {"source": "fake", "as_of": iso_utc(), "cached": False}
        symbol = kwargs.get("symbol", "")
        if data_type == "financials":
            if symbol == "NOSEC":
                raise DataNotFoundError("edgar: no registrada en la SEC")
            if symbol == "CAIDO":
                raise AllProvidersFailedError("financials", {"edgar": "HTTP 503"})
            if symbol == "TRIM":
                # Un trimestre publicado después del último ejercicio (2023), con
                # ingresos por debajo del mismo trimestre de 2023.
                return {**common, "symbol": symbol, "periods": _periods(), "quarters": [
                    {"end_date": "2023-06-30", "periodo": "2023-Q2", "revenue": 500.0, "operating_income": 110.0,
                     "filed_at": "2023-08-01"},
                    {"end_date": "2024-06-30", "periodo": "2024-Q2", "revenue": 450.0, "operating_income": 99.0,
                     "filed_at": "2024-08-01"},
                ]}
            return {**common, "symbol": symbol, "periods": _periods()}
        if data_type == "profile":
            return {
                **common, "symbol": symbol, "name": f"{symbol} Corp",
                "sector": "Financial Services" if symbol == "BANCO" else "Technology",
                "industry": "Banks - Diversified" if symbol == "BANCO" else None,
                "market_cap": 8000.0, "country": "US",
            }
        if data_type == "quote":
            return {**common, "symbol": symbol, "price": 45.0, "freshness": "live"}
        if data_type == "price_history":
            return {
                **common, "symbol": symbol,
                "bars": [
                    {
                        "ts": (date(2019, 1, 1) + timedelta(days=i)).isoformat(),
                        "close": 30.0 + i * 0.01,
                    }
                    for i in range(1500)
                ],
            }
        if data_type == "filings":
            return {
                **common, "symbol": symbol,
                "filings": [
                    {"type": "10-K", "filed_at": f"{2017 + i}-02-15",
                     "accession_no": f"a{i}", "url": "https://sec.gov/x"}
                    for i in range(8)
                ],
                "insider_filings": [],
            }
        if data_type == "fundamentals":
            return {
                **common, "symbol": symbol, "period": "ttm",
                "metrics": {"pe_ttm": 15.0, "pb": 2.0, "roe": 0.18,
                            "operating_margin": 0.22, "debt_to_equity": 0.4,
                            "market_cap": 8000.0},
            }
        if data_type == "peers":
            return {**common, "symbol": symbol, "peers": ["P1", "P2", "P3"]}
        if data_type == "earnings_calendar":
            return {
                **common,
                "events": [{"symbol": "AAPL", "date": "2026-09-30",
                            "eps_estimate": 2.1, "hour": "amc"}],
            }
        raise DataNotFoundError(f"tipo no simulado: {data_type}")


@pytest.fixture
def client(session_factory):
    def override_session():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_service] = DeepDiveService
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_llm] = lambda: None
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_informe_trae_todas_las_secciones(client):
    data = client.get("/api/deep-dive/AAPL").json()
    for section in (
        "business", "growth", "margins", "debt", "cash_flow",
        "valuation", "risks", "catalysts", "verdict", "quant_signal",
    ):
        assert section in data, section
    assert data["computed_by"] == "app"  # todo calculado, nada de IA
    assert data["generated_at"]


def test_valoracion_contra_su_historia_se_calcula(client):
    data = client.get("/api/deep-dive/AAPL").json()
    pe = data["valuation"]["multiples"]["pe"]
    assert pe["available"] is True
    assert pe["n"] >= 12
    assert pe["current"] is not None
    assert pe["median"] is not None
    assert data["valuation"]["cheapness_score"] is not None
    # Y siempre viaja con la advertencia del value trap.
    assert any("declive estructural" in c for c in data["valuation"]["caveats"])


def test_veredicto_lleva_invalidadores_y_disclaimer(client):
    verdict = client.get("/api/deep-dive/AAPL").json()["verdict"]
    assert verdict["stance"] in {"constructiva", "cautelosa", "mixta"}
    assert len(verdict["what_would_change_it"]) >= 4
    assert "no una recomendación de compra o venta" in verdict["disclaimer"]


def test_dcf_precargado_con_escenarios(client):
    dcf = client.get("/api/deep-dive/AAPL").json()["dcf"]
    assert dcf is not None and dcf["disponible"] is True
    assert set(dcf["escenarios"]) == {"bajista", "base", "alcista"}
    rangos = [dcf["escenarios"][k]["rango"] for k in ("bajista", "base", "alcista")]
    assert all(r["disponible"] for r in rangos)
    # Un rango por escenario, nunca un valor suelto (tres valores son tres precios objetivo).
    assert all(r["bajo"] < r["centro"] < r["alto"] for r in rangos)
    assert rangos[0]["centro"] < rangos[1]["centro"] < rangos[2]["centro"]


def test_el_dcf_del_informe_es_el_del_modulo(client):
    """Ítem 3.3: el informe se hacía su propio DCF (WACC 12/10/9 %, crecimiento ±4
    puntos, un valor por escenario). Con las mismas cuentas tiene que dar los
    mismos rangos que el módulo Valoración, que es lo que enseña la ficha."""
    informe = client.get("/api/deep-dive/AAPL").json()["dcf"]
    modulo = client.post("/api/valuation/AAPL").json()
    assert informe["escenarios"] == modulo["escenarios"]
    assert informe["rango_global"] == modulo["rango_global"]
    for k in ("base_fcf", "net_debt", "shares_outstanding", "precio_actual", "fiscal_year", "years"):
        assert informe["entradas"][k] == modulo["entradas"][k], k


@pytest.mark.parametrize("quitar, parcial", [(("short_term_debt",), ["short_term_debt"]),
                                             (("long_term_debt", "short_term_debt"), None)])
def test_el_dcf_del_informe_lee_la_deuda_parcial_y_la_desconocida(session_factory, quitar, parcial):
    """M5: el informe sumaba la deuda con `total_debt` y no decía que fuera
    parcial. Sin deuda ninguna, ningún escenario sale con valor: no se valora como
    si la empresa no debiera nada."""

    class SinDeuda(DeepDiveService):
        def get(self, data_type, **kwargs):
            r = super().get(data_type, **kwargs)
            if data_type == "financials":
                r["periods"] = [{**p, **{k: None for k in quitar}} for p in r["periods"]]
            return r

    def sesion():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_service] = SinDeuda
    app.dependency_overrides[get_session] = sesion
    app.dependency_overrides[get_llm] = lambda: None
    try:
        dcf = TestClient(app).get("/api/deep-dive/AAPL").json()["dcf"]
    finally:
        app.dependency_overrides.clear()
    assert dcf["entradas"]["deuda_parcial"] == parcial
    if parcial:
        assert "sobreestimado" in dcf["entradas"]["nota_deuda"]
        assert all(e["rango"]["disponible"] for e in dcf["escenarios"].values())
    else:
        assert dcf["entradas"]["net_debt"] is None
        assert not any(e["rango"]["disponible"] for e in dcf["escenarios"].values())
        assert all(e["rango"]["faltan"] == ["deuda neta"] for e in dcf["escenarios"].values())
        assert dcf["rango_global"] is None


def _informe_con(session_factory, cambiar) -> dict:
    """El informe de AAPL con los ejercicios cambiados por `cambiar(periodo)`."""

    class Cambiado(DeepDiveService):
        def get(self, data_type, **kwargs):
            r = super().get(data_type, **kwargs)
            if data_type == "financials":
                r["periods"] = [{**p, **cambiar(p)} for p in r["periods"]]
            return r

    def sesion():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_service] = Cambiado
    app.dependency_overrides[get_session] = sesion
    app.dependency_overrides[get_llm] = lambda: None
    try:
        c = TestClient(app)
        return {"informe": c.get("/api/deep-dive/AAPL").json(), "modulo": c.post("/api/valuation/AAPL").json()}
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("cambiar, dice", [
    # Capex mayor que el flujo operativo: FCF negativo.
    (lambda p: {"capex": p["cfo"] * 2}, "no es positivo"),
    (lambda p: {"capex": None}, "flujo de caja libre"),
    (lambda p: {"shares_outstanding": None}, "acciones en circulación"),
])
def test_lo_que_el_informe_no_precarga_lo_dice_con_su_motivo(session_factory, cambiar, dice):
    """Revisión 15, H7: con el FCF de partida negativo la pestaña Valoración de la
    ficha enseña tres rangos y el informe omitía la sección entera, sin decir que
    faltaba ni por qué (`_dcf_defaults` devolvía None). Victor decidió que el
    informe no lo precargue; ahora lo dice."""
    r = _informe_con(session_factory, cambiar)
    dcf = r["informe"]["dcf"]
    assert dcf is not None and dcf["disponible"] is False, dcf
    assert dice in dcf["motivo"] and "análisis completo" in dcf["motivo"], dcf["motivo"]
    assert "escenarios" not in dcf


def test_con_fcf_negativo_el_modulo_si_valora_lo_que_el_informe_no_precarga(session_factory):
    """Guarda de H7: el motivo dice que el análisis completo «sí lo valora», y es
    verdad con el mismo filing."""
    r = _informe_con(session_factory, lambda p: {"capex": p["cfo"] * 2})
    assert all(e["rango"]["disponible"] for e in r["modulo"]["escenarios"].values())
    assert "sí lo valora" in r["informe"]["dcf"]["motivo"]


def test_crecimiento_y_margenes_coherentes_con_los_datos(client):
    data = client.get("/api/deep-dive/AAPL").json()
    # Serie construida con +9 % anual.
    assert data["growth"]["revenue_cagr"] == pytest.approx(0.09, abs=1e-6)
    assert data["margins"]["current"]["operating_margin"] == pytest.approx(0.22, abs=1e-6)
    assert data["margins"]["trends"]["operating_margin"] == "estable"


def test_empresa_fuera_de_la_sec_da_404_explicativo(client):
    resp = client.get("/api/deep-dive/NOSEC")
    assert resp.status_code == 404
    assert "EDGAR" in resp.json()["detail"]


def test_edgar_caido_es_un_fallo_no_una_empresa_fuera_de_la_sec(client):
    """Segunda revisión del 2.1: con EDGAR caído el informe decía «Sin estados
    financieros… EDGAR solo cubre empresas registradas en la SEC» con un 404, y
    la ficha no podía distinguirlo de una ausencia de verdad."""
    resp = client.get("/api/deep-dive/CAIDO")
    assert resp.status_code == 502
    assert "No se pudieron descargar" in resp.json()["detail"]


def test_narrativa_requiere_llm(client):
    resp = client.post("/api/deep-dive/AAPL/narrative", json={"business": {}})
    assert resp.status_code == 503
    assert "ANTHROPIC_API_KEY" in resp.json()["detail"]


# --- Decisiones de Victor (30 nov): Altman Z en financieras y el último trimestre ---


def test_el_altman_z_de_un_banco_no_aplica_ni_en_el_informe_ni_en_salud(client):
    """M16: el aviso solo estaba en Salud y la lectura conjunta lo contaba igual."""
    informe = client.get("/api/deep-dive/BANCO").json()
    assert informe["debt"]["altman_z"]["aplica"] is False
    assert informe["verdict"]["no_aplica"][0]["comprobacion"] == "Altman Z"
    assert "Altman Z" not in informe["verdict"]["sin_comprobar"]
    salud = client.get("/api/stocks/BANCO/health").json()
    assert salud["altman_z"]["aplica"] is False and salud["altman_z"]["zone"] is None
    assert salud["altman_z"]["motivo"].startswith("no aplica a financieras")
    # Una tecnológica, como siempre.
    assert client.get("/api/stocks/AAPL/health").json()["altman_z"]["aplica"] is True
    assert client.get("/api/deep-dive/AAPL").json()["verdict"]["no_aplica"] == []


def test_el_informe_lee_el_trimestre_publicado_despues_del_ejercicio(client):
    v = client.get("/api/deep-dive/TRIM").json()["verdict"]
    assert v["trimestre"]["estado"] == "posterior" and v["trimestre"]["periodo"] == "2024-Q2"
    assert any(n.startswith("ingresos del trimestre 2024-Q2 por debajo") for n in v["negatives"])
    assert "del trimestre 2024-Q2 (publicado después" in v["alcance"]
    sin = client.get("/api/deep-dive/AAPL").json()["verdict"]
    assert sin["trimestre"] == {"estado": "sin_trimestres"}
