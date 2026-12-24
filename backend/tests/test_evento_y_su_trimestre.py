"""El evento de resultados y lo que se le asigna: su trimestre, su fecha y los puntos
de tesis que siguen en pie (TESIS-1, 9 y 10; revisión del 24 dic)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import expectativas as svc
from app.db.engine import get_session
from app.db.models import CatalystEvent, EarningsAnalysis, Instrument, Thesis, ThesisTrigger
from app.deps import get_service
from app.main import app
from app.providers.router import AllProvidersFailedError
from tests.fakes_empresa import ServicioFalso, trimestre

UTC = timezone.utc


def _q(ano, q, presentado, ingresos, margen=0.2, bpa=None):
    return trimestre(ano, q, presentado, revenue=ingresos, gross_profit=ingresos * 0.4, operating_income=ingresos * margen,
                     net_income=ingresos * 0.15, eps_diluted=ingresos / 1e10 if bpa is None else bpa)


HISTORIA = [_q(2025, 1, "2025-05-01", 41e9), _q(2025, 2, "2025-08-01", 42e9), _q(2025, 3, "2025-11-01", 43e9),
            _q(2025, 4, "2026-02-14", 44e9), _q(2026, 1, "2026-05-01", 45e9)]
Q2 = _q(2026, 2, "2026-08-04", 50e9)


class Caso:
    """Un evento capturado el 1 de julio, y el servicio en el momento que haga falta."""

    def __init__(self, s, fecha="2026-07-14", periodo="2026-Q2", tesis=False):
        self.s, self.sv = s, ServicioFalso(datetime(2026, 7, 1, 12, tzinfo=UTC))
        self.sv.financials["JPM"] = {"periods": [], "quarters": list(HISTORIA), "as_of": self.sv.ahora.isoformat()}
        self.calendario(fecha)
        if tesis:
            self.tesis = self._tesis()
        self.e = svc.crear_evento(s, "JPM", "earnings", periodo=periodo, fecha_prevista=fecha, ahora=self.sv.ahora)
        self.capturadas = svc.capturar(s, self.sv, self.e, self.sv.ahora)["registradas"]

    def _tesis(self):
        if self.s.query(Instrument).count() == 0:
            self.s.add(Instrument(symbol="JPM"))
            self.s.commit()
        antes = self.sv.ahora - timedelta(days=30)
        t = Thesis(instrument_id=self.s.query(Instrument).one().id, title="t", body_md="b", created_at=antes, updated_at=antes)
        self.s.add(t)
        self.s.commit()
        self.punto = ThesisTrigger(thesis_id=t.id, kind="metrica", descripcion="margen operativo < 18 %", created_at=antes,
                                   config={"metrica": "operating_margin", "op": "lt", "umbral": 0.18, "unidad": "pct"})
        self.s.add(self.punto)
        self.s.commit()
        return t

    def calendario(self, fecha, **campos):
        self.sv.calendario = [{"symbol": "JPM", "date": fecha, "eps_estimate": 4.9, "revenue_estimate": 46e9,
                               "eps_actual": None, "revenue_actual": None, **campos}]

    def en(self, dia: str, *trimestres) -> datetime:
        self.sv.ahora = datetime.fromisoformat(f"{dia}T21:00:00+00:00")
        fin = self.sv.financials["JPM"]
        fin["quarters"], fin["as_of"] = [*fin["quarters"], *trimestres], self.sv.ahora.isoformat()
        return self.sv.ahora

    def registrar(self, dia: str, *trimestres) -> dict:
        return svc.registrar_reales(self.s, self.sv, self.e, self.en(dia, *trimestres))

    def leer(self, ahora=None) -> dict:
        return svc.evaluar(self.s, self.e, ahora)

    def ingresos(self):
        return next((r["valor"] for r in self.leer()["reales"] if r["metrica"] == "revenue"), None)


# --- TESIS-1: de qué trimestre son los resultados -----------------------------------


@pytest.mark.parametrize("fecha, dia", [("2026-07-14", "2026-07-14"), ("2026-07-14", "2026-07-02"),
                                        ("2026-07-29", "2026-07-29")])
@pytest.mark.parametrize("periodo", ["2026-Q2", None])
def test_antes_del_10q_no_se_registra_el_trimestre_anterior(session_factory, fecha, dia, periodo):
    with session_factory() as s:
        c = Caso(s, fecha, periodo)
        r = c.registrar(dia)
        assert r["registrados"] == [] and "aún no está publicado" in r["motivo"]
        assert c.leer()["excluidas_por_fecha"] == []
        # Y cuando llega el 10-Q, el suyo.
        assert c.registrar("2026-08-06", Q2)["trimestre"] == "2026-Q2"
        assert c.ingresos() == 50e9 and svc.calibracion(s)["pares"] > 0


def test_un_evento_al_que_ya_se_le_guardo_el_trimestre_anterior_se_recupera(session_factory, monkeypatch):
    """Las filas son inmutables: se arregla al leerlas, sin tocarlas."""
    with session_factory() as s:
        c = Caso(s)
        with monkeypatch.context() as m:
            m.setattr(svc, "_trimestre_del_evento", lambda e, qs: qs[-1])  # la regla vieja
            assert c.registrar("2026-07-14")["trimestre"] == "2026-Q1"
        lectura = c.leer()
        assert lectura["reales"] == [] and lectura["excluidas_por_fecha"] == [] and lectura["corte"] == "2026-07-14"
        ajenos = lectura["reales_de_otro_trimestre"]
        assert {(r["periodo"], r["publicado"]) for r in ajenos} == {("2026-Q1", "2026-05-01")}
        assert svc.resumen_para_analisis(s, "JPM", c.sv.ahora)["ultimo"] is None
        c.registrar("2026-08-06", Q2)
        assert c.ingresos() == 50e9 and c.leer()["excluidas_por_fecha"] == []
        assert svc.calibracion(s)["pares"] > 0


def test_una_etiqueta_distinta_en_edgar_no_impide_registrar(session_factory):
    """HD: el calendario dice 2025-Q4 y EDGAR etiqueta 2027-Q4 el que cierra el 1 feb."""
    q4 = {**_q(2025, 4, "2026-03-20", 40e9), "periodo": "2027-Q4", "end_date": "2026-02-01"}
    e = CatalystEvent(symbol="HD", tipo="earnings", periodo="2025-Q4", fecha_prevista="2026-02-24")
    assert svc._trimestre_del_evento(e, [*HISTORIA[:3], q4])["end_date"] == "2026-02-01"
    assert svc._trimestre_del_evento(e, HISTORIA[:3]) is None


def test_si_la_empresa_publica_antes_de_lo_previsto_tambien_se_registra(session_factory):
    """Con el margen de cinco días para todos, un evento adelantado diez no se podría
    registrar nunca. Que lleve su periodo lo distingue del trimestre anterior."""
    with session_factory() as s:
        c = Caso(s, "2026-07-30")
        assert c.registrar("2026-07-21", _q(2026, 2, "2026-07-20", 50e9))["trimestre"] == "2026-Q2"
        assert c.ingresos() == 50e9 and c.leer()["corte"] == "2026-07-20"


def test_sin_fecha_prevista_manda_el_periodo():
    e = CatalystEvent(symbol="JPM", tipo="earnings", periodo="2025-Q3")
    assert svc._trimestre_del_evento(e, HISTORIA)["periodo"] == "2025-Q3"
    assert svc._trimestre_del_evento(CatalystEvent(symbol="JPM", tipo="earnings"), HISTORIA) is None


def test_el_guidance_sale_de_la_primera_comparacion_que_diga_algo(session_factory):
    """La del 8-K puede llegar sin variaciones; antes no se miraba la del 10-Q."""
    def comp(accn, tipo, dia, variaciones):
        return EarningsAnalysis(symbol="JPM", kind="comparacion", form_type=tipo, accession_no=accn, source_url="u",
                                filed_at=dia, doc_hash="h", datos={"variaciones_calculadas": variaciones}, model="m")

    with session_factory() as s:
        c = Caso(s)
        s.add_all([comp("A", "8-K", "2026-07-14", []), comp("B", "10-Q", "2026-08-04", [{"direccion": "baja"}]),
                   comp("C", "8-K", "2026-10-13", [{"direccion": "sube"}])])
        s.commit()
        assert "guidance" in c.registrar("2026-10-20", Q2)["registrados"]
        assert c.leer()["guidance"] == "baja"


# --- Un desdoblamiento entre la previsión y el resultado ------------------------------


class ConSplit(ServicioFalso):
    """`splits`: la lista; `estado`: «viejo» si es una copia rescatada; None, Yahoo no contesta."""

    splits: list | None = []
    estado = "valido"

    def get(self, tipo, **kw):
        if tipo != "splits":
            return super().get(tipo, **kw)
        if self.splits is None:
            raise AllProvidersFailedError("splits", {"yfinance": "HTTP 429"})
        return {"splits": self.splits, "estado": self.estado}


DIEZ_POR_UNO = [{"fecha": "2026-07-20", "factor": 10.0}]


def _con_split(c: Caso, splits) -> Caso:
    nuevo = ConSplit(c.sv.ahora)
    nuevo.financials, nuevo.calendario, nuevo.splits = c.sv.financials, c.sv.calendario, splits
    c.sv = nuevo
    return c


def test_un_desdoblamiento_no_es_una_sorpresa_de_bpa(session_factory):
    """Hermano de TESIS-4: consenso de 4,90 antes del 10×1 y un BPA publicado de 0,50."""
    with session_factory() as s:
        c = _con_split(Caso(s), DIEZ_POR_UNO)
        c.registrar("2026-08-06", _q(2026, 2, "2026-08-04", 50e9, bpa=0.5))
        bpa = {f: next(x for x in filas if x["metrica"] == "eps_diluted") for f, filas in c.leer()["por_fuente"].items()}
        assert bpa["consenso"]["sorpresa"] == pytest.approx(0.5 / 0.49 - 1, abs=1e-6)
        assert "10×1" in bpa["consenso"]["desdoblamiento"]
        assert abs(bpa["modelo_interno"]["sorpresa"]) < 0.2
        cal = svc.calibracion(s)["por_fuente"]["consenso"]["por_metrica"]["eps_diluted"]
        assert cal["error_medio_abs"] == pytest.approx(0.5 / 0.49 - 1, abs=1e-6)


@pytest.mark.parametrize("sin_saber", [{"splits": None}, {"splits": [], "estado": "viejo"}])
def test_sin_saber_los_desdoblamientos_el_bpa_no_se_registra_todavia(session_factory, sin_saber):
    """La fila no se corrige: con Yahoo caído justo al pulsar, el 0,50 se comparaba para
    siempre con el 4,90 de antes del 10×1 («−90 %, por debajo»). Una copia vieja tampoco
    sirve: es de antes del desdoblamiento."""
    with session_factory() as s:
        c = _con_split(Caso(s), DIEZ_POR_UNO)
        for k, v in sin_saber.items():
            setattr(c.sv, k, v)
        r = c.registrar("2026-08-06", _q(2026, 2, "2026-08-04", 50e9, bpa=0.5))
        assert "revenue" in r["registrados"] and "eps_diluted" not in r["registrados"]
        assert "BPA" in r["pendiente"] and "desdoblado" in r["pendiente"]
        # Cuando se puede comprobar, se guarda bien.
        c.sv.splits, c.sv.estado = DIEZ_POR_UNO, "valido"
        r = svc.registrar_reales(s, c.sv, c.e, c.sv.ahora)
        assert (r["registrados"], r["pendiente"]) == (["eps_diluted"], None)
        bpa = next(x for x in c.leer()["por_fuente"]["consenso"] if x["metrica"] == "eps_diluted")
        assert bpa["sorpresa"] == pytest.approx(0.5 / 0.49 - 1, abs=1e-6)
        # Y con él ya guardado, un fallo posterior no dice que falte.
        c.sv.splits = None
        assert svc.registrar_reales(s, c.sv, c.e, c.sv.ahora)["pendiente"] is None


def test_sin_saber_los_desdoblamientos_el_modelo_interno_no_estima_el_bpa(session_factory):
    """El mismo hueco al capturar: la base es el BPA de hace un año como se presentó, y
    tras un 10×1 la estimación saldría diez veces mayor, en otra fila que no se corrige."""
    with session_factory() as s:
        sv = ConSplit(datetime(2026, 7, 1, 12, tzinfo=UTC))
        sv.splits = None
        sv.financials["JPM"] = {"periods": [], "quarters": list(HISTORIA), "as_of": sv.ahora.isoformat()}
        e = svc.crear_evento(s, "JPM", "earnings", periodo="2026-Q2", fecha_prevista="2026-07-14", ahora=sv.ahora)
        cap = svc.capturar(s, sv, e, sv.ahora)
        internas = {x["metrica"] for x in cap["registradas"] if x["fuente_tipo"] == "modelo_interno"}
        assert "revenue" in internas and "eps_diluted" not in internas
        assert any("BPA" in m and "desdoblado" in m for m in cap["sin_fuente"])
        sv.splits = []
        assert ["eps_diluted"] == [x["metrica"] for x in svc.capturar(s, sv, e, sv.ahora)["registradas"]]


# --- TESIS-9: la fecha del calendario se mueve ----------------------------------------


@pytest.fixture
def api(session_factory, monkeypatch):
    """La API con el reloj y el calendario en la mano."""
    sv = ServicioFalso(datetime(2026, 10, 1, 15, tzinfo=UTC))
    sv.financials["AAPL"] = {"periods": [], "quarters": [*HISTORIA, Q2], "as_of": sv.ahora.isoformat()}

    class Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return sv.ahora.astimezone(tz) if tz else sv.ahora.replace(tzinfo=None)

    import app.routers.expectativas as rutas

    monkeypatch.setattr(rutas, "datetime", Reloj)
    monkeypatch.setattr(svc, "datetime", Reloj)

    def sesion():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    def pon(cuando, fecha, **campos):
        sv.ahora = datetime.fromisoformat(cuando).replace(tzinfo=UTC)
        sv.financials["AAPL"]["as_of"] = sv.ahora.isoformat()
        sv.calendario = [{"symbol": "AAPL", "date": fecha, "eps_estimate": 4.9, "revenue_estimate": 46e9, "eps_actual": None,
                          "revenue_actual": None, "year": 2026, "quarter": 3, **campos}]

    app.dependency_overrides.update({get_service: lambda: sv, get_session: sesion})
    c = TestClient(app)
    c.pon = pon
    c.preparar = lambda: c.post("/api/expectativas/AAPL/proximos-resultados")
    yield c
    app.dependency_overrides.clear()


def test_si_la_empresa_retrasa_la_fecha_el_evento_la_sigue(api):
    api.pon("2026-10-01T15:00", "2026-10-22")
    r = api.preparar().json()
    assert r["creado"] is True and r["captura"]["fecha_anterior"] is None
    api.pon("2026-10-23T15:00", "2026-10-29")  # el día 22 pasó sin resultados
    r = api.preparar()
    assert r.status_code == 200, r.text  # antes: 409, «ya se conoce el resultado»
    assert r.json()["creado"] is False and r.json()["captura"]["fecha_anterior"] == "2026-10-22"
    evento = r.json()["evento"]
    assert evento["fecha_prevista"] == "2026-10-29" and "22 oct 2026" in evento["descripcion"]
    assert not any("no aparece en el calendario" in m for m in r.json()["captura"]["sin_fuente"])
    # Y sigue siendo el mismo evento: la segunda vez no se mueve nada.
    assert api.preparar().json()["captura"]["fecha_anterior"] is None
    assert len(api.get("/api/expectativas/eventos?symbol=AAPL").json()["eventos"]) == 1


def test_capturar_tambien_sigue_la_fecha(api):
    api.pon("2026-10-01T15:00", "2026-10-22")
    id_ = api.preparar().json()["evento"]["id"]
    api.pon("2026-10-23T15:00", "2026-10-29")
    r = api.post(f"/api/expectativas/eventos/{id_}/capturar")
    assert r.status_code == 200 and r.json()["fecha_anterior"] == "2026-10-22"


@pytest.mark.parametrize("dia", ["2026-10-15", "2026-10-23"])
def test_un_retraso_de_mas_de_diez_dias_tambien_se_sigue(api, dia):
    """Del 22 oct al 5 nov: «Capturar» solo miraba a diez días y, pasado el 22, decía
    que el resultado «ya se sabe» con trece días por delante."""
    api.pon("2026-10-01T15:00", "2026-10-22")
    id_ = api.preparar().json()["evento"]["id"]
    api.pon(f"{dia}T15:00", "2026-11-05")
    r = api.post(f"/api/expectativas/eventos/{id_}/capturar")
    assert r.status_code == 200, r.text
    assert (r.json()["fecha_anterior"], r.json()["fecha_prevista"]) == ("2026-10-22", "2026-11-05")
    assert not any("no aparece en el calendario" in m for m in r.json()["sin_fuente"])


def test_los_resultados_del_trimestre_siguiente_no_son_un_retraso(api):
    """Lo que se encuentra más lejos solo vale si es del mismo trimestre."""
    api.pon("2026-10-01T15:00", "2026-10-22")
    id_ = api.preparar().json()["evento"]["id"]
    api.pon("2026-11-20T15:00", "2027-01-28", quarter=4)
    r = api.post(f"/api/expectativas/eventos/{id_}/capturar")
    assert r.status_code == 409
    assert api.get("/api/expectativas/eventos?symbol=AAPL").json()["eventos"][0]["fecha_prevista"] == "2026-10-22"


def test_una_fecha_que_paso_no_es_un_resultado_conocido(api):
    """Si el calendario no dice nada nuevo, se niega igual, pero sin afirmar que ya se sabe."""
    api.pon("2026-10-01T15:00", "2026-10-22")
    id_ = api.preparar().json()["evento"]["id"]
    api.pon("2026-10-23T15:00", "2027-03-30", quarter=4)
    a_mano = {"metrica": "revenue", "fuente": "mi estimación", "valor": 47e9}
    for r in (api.post(f"/api/expectativas/eventos/{id_}/capturar"),
              api.post(f"/api/expectativas/eventos/{id_}/expectativas", json=a_mano)):
        dicho = r.json()["detail"]
        assert r.status_code == 409 and "la fecha prevista (22 oct 2026) ya pasó" in dicho
        assert "después de conocerse" not in dicho and "sería anotar" not in dicho
        assert "«Preparar próximos resultados»" in dicho


@pytest.mark.parametrize("boton", ["capturar", "preparar"])
def test_un_409_que_ha_movido_la_fecha_lo_dice(api, boton):
    api.pon("2026-12-01T15:00", "2027-01-29", quarter=4)
    id_ = api.preparar().json()["evento"]["id"]
    # El 21, a media sesión: el calendario lo da hoy y todavía sin cifras.
    api.pon("2027-01-21T15:00", "2027-01-21", quarter=4)
    r = api.preparar() if boton == "preparar" else api.post(f"/api/expectativas/eventos/{id_}/capturar")
    assert r.status_code == 409
    assert "ha pasado del 29 ene 2027 al 21 ene 2027" in r.json()["detail"]


# La API deja crear un evento con la fecha que dio la empresa. La del calendario es una estimación.
A_MANO = {"symbol": "AAPL", "periodo": "2026-Q3", "fecha_prevista": "2026-10-22", "descripcion": "fecha confirmada por la empresa"}


@pytest.mark.parametrize("boton", ["capturar", "preparar"])
def test_la_fecha_escrita_a_mano_no_la_pisa_la_del_calendario(api, boton):
    """Con el calendario en el 29, «Capturar» movía el evento y registraba el día 23
    seis expectativas «anteriores» a unos resultados que ya habían salido."""
    id_ = api.post("/api/expectativas/eventos", json=A_MANO).json()["id"]

    def pulsar():
        return api.preparar() if boton == "preparar" else api.post(f"/api/expectativas/eventos/{id_}/capturar")

    api.pon("2026-10-15T15:00", "2026-10-29")
    r = pulsar()
    captura = r.json()["captura"] if boton == "preparar" else r.json()
    assert r.status_code == 200 and len(captura["registradas"]) == 6
    assert (captura["fecha_prevista"], captura["fecha_anterior"]) == ("2026-10-22", None)
    assert "22 oct 2026" in captura["aviso_fecha"] and "29 oct 2026" in captura["aviso_fecha"]
    api.pon("2026-10-23T15:00", "2026-10-29")
    r = pulsar()
    assert r.status_code == 409 and "29 oct 2026" in r.json()["detail"]
    evento = api.get("/api/expectativas/eventos?symbol=AAPL").json()["eventos"][0]
    assert (evento["fecha_prevista"], evento["descripcion"]) == ("2026-10-22", A_MANO["descripcion"])


def test_si_el_calendario_dice_que_ya_publico_no_se_captura_aunque_la_fecha_a_mano_sea_posterior(api):
    """Ante la duda no se registra: la fila no se puede corregir. Y no se mueve la fecha,
    así que si el calendario se equivocaba, otro día se puede."""
    id_ = api.post("/api/expectativas/eventos", json=A_MANO).json()["id"]
    api.pon("2026-10-20T15:00", "2026-10-19")
    r = api.post(f"/api/expectativas/eventos/{id_}/capturar")
    assert r.status_code == 409 and "19 oct 2026" in r.json()["detail"] and "22 oct 2026" in r.json()["detail"]
    api.pon("2026-10-20T16:00", "2026-10-22")
    assert api.post(f"/api/expectativas/eventos/{id_}/capturar").status_code == 200


def test_un_evento_a_mano_sin_fecha_toma_la_del_calendario_y_la_sigue(api):
    id_ = api.post("/api/expectativas/eventos", json={"symbol": "AAPL", "periodo": "2026-Q3"}).json()["id"]
    for dia in ("2026-10-22", "2026-10-29"):
        api.pon("2026-10-01T15:00", dia)
        r = api.preparar().json()
        assert (r["evento"]["id"], r["evento"]["fecha_prevista"]) == (id_, dia)


def test_la_misma_empresa_escrita_de_otra_forma_en_el_calendario(api):
    """Finnhub escribe «BRK.B» y la ficha se puede abrir como «BRK-B»."""
    api.pon("2026-10-01T15:00", "2026-10-29", symbol="BRK.B")
    r = api.post("/api/expectativas/BRK-B/proximos-resultados")
    assert r.status_code == 200, r.text
    assert "consenso" in {x["fuente_tipo"] for x in r.json()["captura"]["registradas"]}
    r = api.post(f"/api/expectativas/eventos/{r.json()['evento']['id']}/capturar")
    assert r.status_code == 200 and not any("no aparece" in m for m in r.json()["sin_fuente"])


def test_si_la_empresa_se_adelanta_no_se_captura_y_el_corte_es_el_de_verdad(api):
    api.pon("2026-12-01T15:00", "2027-01-29", quarter=4)
    id_ = api.preparar().json()["evento"]["id"]
    api.pon("2027-01-23T15:00", "2027-01-21", quarter=4, eps_actual=5.1, revenue_actual=47e9)
    r = api.post(f"/api/expectativas/eventos/{id_}/capturar")
    assert r.status_code == 409 and "ya trae el resultado real" in r.json()["detail"]
    assert "ha pasado del 29 ene 2027 al 21 ene 2027" in r.json()["detail"]
    # Tampoco a mano, ahora que se sabe cuándo publicó.
    a_mano = {"metrica": "revenue", "fuente": "mi estimación", "valor": 47e9}
    assert api.post(f"/api/expectativas/eventos/{id_}/expectativas", json=a_mano).status_code == 409


def test_con_resultados_registrados_la_fecha_no_se_mueve(session_factory):
    with session_factory() as s:
        c = Caso(s)
        c.e.descripcion = svc.DESCRIPCION_DEL_CALENDARIO
        ahora = c.en("2026-08-06", Q2)
        svc.registrar_reales(s, c.sv, c.e, ahora)
        assert svc.actualizar_fecha(s, c.e, "2026-07-21", ahora) is None and c.e.fecha_prevista == "2026-07-14"


def test_sin_periodo_no_se_reutiliza_el_evento_de_otro_trimestre(session_factory):
    with session_factory() as s:
        viejo = svc.crear_evento(s, "AAPL", "earnings", fecha_prevista="2026-07-30")
        assert svc.evento_de_resultados(s, "AAPL", None, "2026-10-29") is None
        assert svc.evento_de_resultados(s, "AAPL", None, "2026-08-04").id == viejo.id


# --- TESIS-10: los puntos quitados ------------------------------------------------------


Q2_FLOJO = _q(2026, 2, "2026-08-04", 50e9, margen=0.15)


def _invalidados(lectura):
    return [(i["punto"], i["tesis_id"]) for i in lectura["impacto_en_tesis"] if i["estado"] == "invalidado"]


def test_un_punto_quitado_no_sale_invalidado_hoy_pero_si_en_su_dia(session_factory):
    with session_factory() as s:
        c = Caso(s, tesis=True)
        entonces = c.en("2026-08-06", Q2_FLOJO)
        svc.registrar_reales(s, c.sv, c.e, entonces)
        assert _invalidados(c.leer()) == [("margen operativo < 18 %", c.tesis.id)]
        c.punto.borrado_en = entonces + timedelta(days=1)
        s.commit()
        assert _invalidados(c.leer()) == []
        hoy = entonces + timedelta(days=2)
        assert svc.resumen_para_analisis(s, "JPM", hoy)["ultimo"]["impacto_en_tesis"] == []
        assert _invalidados(c.leer(entonces + timedelta(hours=1))) == [("margen operativo < 18 %", c.tesis.id)]


def test_una_tesis_nueva_no_hereda_los_puntos_de_la_borrada(session_factory):
    """SQLite reutiliza el id de la última fila borrada."""
    with session_factory() as s:
        c = Caso(s, tesis=True)
        entonces = c.en("2026-08-06", Q2_FLOJO)
        svc.registrar_reales(s, c.sv, c.e, entonces)
        borrada, c.punto.borrado_en = c.tesis.id, entonces + timedelta(days=1)
        s.delete(c.tesis)
        s.commit()
        nueva = Thesis(instrument_id=s.query(Instrument).one().id, title="otra", body_md="b", created_at=entonces + timedelta(days=2))
        s.add(nueva)
        s.commit()
        assert nueva.id == borrada and c.leer()["impacto_en_tesis"] == []
        # La reconstrucción de cuando la tesis existía lo sigue viendo.
        assert _invalidados(c.leer(entonces + timedelta(hours=1))) == [("margen operativo < 18 %", borrada)]


def _en_la_ficha(s, ahora) -> list:
    return _invalidados(svc.resumen_para_analisis(s, "JPM", ahora)["ultimo"])


@pytest.mark.parametrize("como", ["punto", "tesis"])
def test_lo_borrado_antes_de_guardar_la_baja_tampoco_sale_en_la_ficha_de_hoy(session_factory, como):
    """Hasta la migración 0013 quitar un punto borraba la fila, y borrar la tesis lo dejaba
    huérfano y sin fecha de baja. La ficha pregunta con la hora de ahora, no sin ella, y
    los daba por vigentes: Expectativas y la ficha se contradecían con los mismos datos."""
    with session_factory() as s:
        c = Caso(s, tesis=True)
        entonces = c.en("2026-08-06", Q2_FLOJO)
        svc.registrar_reales(s, c.sv, c.e, entonces)
        antes = _en_la_ficha(s, entonces + timedelta(hours=1))
        assert antes == [("margen operativo < 18 %", c.tesis.id)]
        s.execute(text("DELETE FROM thesis_triggers" if como == "punto" else "DELETE FROM theses"))
        s.commit()
        s.expire_all()
        assert _en_la_ficha(s, datetime.now(UTC)) == [] == _invalidados(c.leer())
        # De un día pasado no se sabe cuándo se quitó: se enseña, como hasta ahora.
        assert _en_la_ficha(s, entonces + timedelta(hours=1)) == antes


def test_un_punto_quitado_esta_tarde_sigue_en_la_reconstruccion_de_esta_manana(session_factory):
    with session_factory() as s:
        c = Caso(s, tesis=True)
        svc.registrar_reales(s, c.sv, c.e, c.en("2026-08-06", Q2_FLOJO))
        ahora = datetime.now(UTC)
        c.punto.borrado_en = ahora
        s.delete(c.tesis)
        s.commit()
        assert _en_la_ficha(s, ahora - timedelta(minutes=1)) != [] and _en_la_ficha(s, ahora + timedelta(minutes=1)) == []
