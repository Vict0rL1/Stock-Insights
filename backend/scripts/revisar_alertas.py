"""Vigila la cartera con la app cerrada y avisa por correo. Para launchd o cron.

    python scripts/revisar_alertas.py             # lo que toque a esta hora de Nueva York
    python scripts/revisar_alertas.py --siempre   # revisión completa ahora, sea la hora que sea
    python scripts/revisar_alertas.py --estado    # ¿ha corrido?, ¿está el correo configurado?
    python scripts/revisar_alertas.py --probar    # un correo y una notificación de prueba

Lo programa `./start.sh vigilancia instalar`: en macOS, un LaunchAgent cada 900 s;
en Linux te da la línea de cron. Se programa cada quince minutos SIN pensar en
zonas horarias: el comando decide solo qué toca (`app/avisos.py`, `horario`).

Por qué un comando y no un hilo dentro del servidor: esta es una app local que
arrancas cuando la usas. Un planificador dentro de un proceso que puede estar
apagado no vigila nada, y además mentiría — la pestaña diría «vigilando» con el
servidor parado. Lo honesto es dejarle el calendario al sistema operativo, que
para eso está siempre encendido.

## Qué hace cada pasada

- **En sesión** (lunes a viernes, 9:30–16:20 ET: la sesión y un margen para captar
  el cierre), o con `--siempre`: revisa las alertas de precio (`app/vigilancia.py`)
  y el stop de cada posición abierta con el repaso de Inicio y Mi cartera
  (`contexto_cartera.repaso_con_la_lista_guardada`: no hay otra regla de stop).
  Avisa, por el escritorio y por correo (`notify.avisar`), de lo NUEVO: una alerta
  que salta, un stop que entra en perforado, y lo que lleva varias revisiones sin
  poder comprobarse (con enfriamiento de 24 h).
- **A cualquier hora**: avisa de las alertas que saltaron con la app abierta desde la
  pasada anterior. Lo dejó apuntado la app, así que no descarga nada.
- **Tras el cierre** (la primera pasada desde las 16:10 ET de un día laborable):
  un correo con el resumen del día, uno al día. Si toca fuera de sesión (el Mac
  despertó a las 19:00), repasa los stops para él: es lo único que descarga.
- **Fuera de sesión**: no descarga nada. Deja la marca igualmente.

Lo avisado se guarda en la base (`avisos_enviados`) ANTES de avisar: peor que un
aviso perdido es uno repetido cada quince minutos. Y cada pasada deja su marca
junto a la base (`ultima_revision_alertas.json`), que la pestaña de Mi cartera lee.

## Lo que cuesta

Sin `--solo-cache`, una cotización por símbolo con alerta activa y otra por
posición abierta en cada pasada en sesión (la caché de 60 s las comparte): ocho
símbolos cada quince minutos son ~220 llamadas al día, que caben de sobra en el
tier gratuito de Finnhub. Además, de lo anotado antes de hoy, sus desdoblamientos
(una vez al día por símbolo) y, de las posiciones sin stop fijado, el histórico de
un año con que se mide (cada 6 h como mucho). Con `--solo-cache` no descarga nada (usa lo guardado,
que puede estar viejo y lo dice).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app import avisos as av  # noqa: E402
from app import correo, notify, vigilancia  # noqa: E402
from app.analysis import alertas as al  # noqa: E402
from app.cache.cache import con_estado  # noqa: E402
from app.config import settings  # noqa: E402
from app.analysis.decision import clase_del_simbolo, stop_guardado  # noqa: E402
from app.contexto_cartera import (  # noqa: E402
    desdoblamientos_desde,
    lotes_abiertos,
    posiciones_para_decidir,
    repaso_con_la_lista_guardada,
)
from app.datos import Estado  # noqa: E402
from app.db.engine import SessionLocal, init_db  # noqa: E402
from app.db.models import Alert, Instrument  # noqa: E402
from app.deps import get_service  # noqa: E402
from app.mantenimiento import mantener  # noqa: E402
from app.providers.base import DataNotFoundError  # noqa: E402
from app.providers.router import AllProvidersFailedError  # noqa: E402
from app.registro import configurar as configurar_registro  # noqa: E402
from app.registro import log  # noqa: E402
from app.routers.portfolio import SESIONES_HISTORICO  # noqa: E402


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _directorio() -> Path:
    return Path(settings.database_path).parent


def _buscador_de_precio(service, solo_cache: bool, cotizaciones: dict):
    """Cómo conseguir el precio: de la red, o solo de lo ya guardado."""
    if solo_cache:
        # Con su estado: el precio pelado de algo que ya no cotiza dejaba la alerta en
        # «no cumplida», que es decir que alguien la ha mirado.
        cache = getattr(service, "cache", None)
        return lambda symbol: con_estado("quote", dict((cache.get("quote", {"symbol": symbol}) if cache else None) or {}))

    # La respuesta entera, no solo el precio: trae su `estado`, y un precio
    # rescatado de caché no basta para afirmar que una alerta no salta. Se
    # recuerda para escribir en el correo de dónde y de cuándo es.
    def buscar(symbol):
        q = service.get("quote", symbol=symbol)
        cotizaciones[symbol] = q if isinstance(q, dict) else None
        return q

    return buscar


class _SoloCache:
    """El servicio de datos sin red, para el repaso de stops con `--solo-cache`:
    lo guardado vigente; si no, lo caducado, marcado VIEJO (con él el repaso solo
    puede dar perforado o sin comprobar, nunca «por encima»); si no, sin datos."""

    def __init__(self, service):
        self.cache = service.cache

    def get(self, data_type: str, **kw):
        params = {k: v for k, v in kw.items() if not k.startswith("_")}
        vigente = self.cache.get(data_type, params)
        if vigente is not None:
            return con_estado(data_type, dict(vigente))
        vencido = getattr(self.cache, "get_vencido", None)
        copia = vencido(data_type, params) if vencido is not None else None
        if copia is not None:
            return con_estado(data_type, dict(copia), Estado.VIEJO)
        if data_type == "splits":
            # Sin copia no es «no hubo ninguno», que es lo que diría «no encontrado».
            raise AllProvidersFailedError(data_type, {})
        raise DataNotFoundError(f"{data_type}: nada guardado (con --solo-cache no se descarga)")


class _Envios:
    """Cada aviso de la pasada, por los dos canales, y lo que pasó con él: el
    último correo intentado (para la marca) y los que no salieron (para el
    resumen del día). Sin correo configurado no hay intento que contar: eso lo
    dice la marca por su lado."""

    def __init__(self, conf: dict, ahora: datetime):
        self.conf, self.ahora = conf, ahora
        self.ultimo: dict | None = None
        self.fallidos: list[dict] = []

    def enviar(self, aviso: dict, que: str, *, escritorio: bool = True) -> dict:
        r = notify.avisar(aviso["titulo"], aviso["cuerpo"], asunto=aviso["asunto"], texto=aviso["texto"],
                          escritorio=escritorio)
        if self.conf["configurado"]:
            c = r["correo"]
            self.ultimo = {"cuando": self.ahora.isoformat(), "que": que, "enviado": c["enviado"],
                           "motivo": c["motivo"]}
            if not c["enviado"]:
                self.fallidos.append({"cuando": self.ahora.isoformat(), "que": aviso["asunto"][:80],
                                      "motivo": c["motivo"]})
                log("alertas").warning("%s: el correo no salió: %s", que, c["motivo"])
        return r


def _revisar_alertas(service, solo_cache: bool, ahora: datetime) -> tuple[list, list, dict]:
    cotizaciones: dict[str, dict | None] = {}
    buscar = _buscador_de_precio(service, solo_cache, cotizaciones)
    con_splits = _SoloCache(service) if solo_cache else service
    with SessionLocal() as session:
        filas = session.execute(
            select(Alert, Instrument).join(Instrument, Alert.instrument_id == Instrument.id)
        ).all()

        resultados, atascadas = [], []
        for alerta, instrumento in filas:
            # Cada alerta, en su propio perímetro. Antes, una excepción
            # inesperada con UNA abortaba la pasada entera —y con ella la marca
            # de vigilancia, así que la pestaña decía que el cron no corría—.
            # `obtener_precio` no lanza; lo que pudiera reventar al juzgar se
            # captura aquí y la alerta queda en estado de error.
            if alerta.active:
                precio, fallo, detalle = vigilancia.obtener_precio(buscar, instrumento.symbol)
            else:
                precio, fallo, detalle = None, None, None
            try:
                r = vigilancia.evaluar_y_registrar(
                    alerta, instrumento.symbol, precio, fallo, detalle, ahora,
                    consulta=(desdoblamientos_desde(con_splits, instrumento.symbol, alerta.created_at)
                              if alerta.active else None),
                )
            except Exception as exc:  # noqa: BLE001 — se aísla por alerta, no se traga
                log("alertas").exception("alerta #%s de %s: fallo al evaluar", alerta.id, instrumento.symbol)
                r = vigilancia.evaluar_y_registrar(
                    alerta, instrumento.symbol, None, vigilancia.ERROR,
                    vigilancia.motivo_de(exc), ahora,
                )
            # Se marca ANTES de notificar (lo hace `evaluar_y_registrar`). Si el
            # aviso falla, la alerta queda igualmente registrada como saltada:
            # peor que un aviso perdido es uno repetido cada quince minutos.
            resultados.append(r)
            if alerta.active and vigilancia.necesita_aviso_de_error(alerta, ahora):
                alerta.error_notified_at = ahora  # también antes de avisar
                atascadas.append((instrumento.symbol, alerta.consecutive_errors, alerta.last_error))
        session.commit()
    return resultados, atascadas, cotizaciones


def _bajar_historico_de_los_sin_fijar(service, abiertos: dict) -> None:
    """El histórico de un año de cada símbolo con algún lote sin stop fijado, con los
    parámetros exactos con que lo busca el repaso (`portfolio._copias_cacheadas`).

    Ese stop se recalcula con lo guardado, y solo lo bajan la ficha y el análisis: sin
    abrir la ficha de KO en 24 h, su stop pasaba de 92 (medido) a 83,50 (el punto medio
    de su clase) y un «perforado» se convertía en «por encima» con el mismo precio
    (24 dic). La caché de 6 h lo deja en una o dos descargas al día por símbolo; si no
    se consigue, lo resuelve `avisos.registrar_stops`."""
    for symbol, lotes in abiertos.items():
        clase = clase_del_simbolo(symbol)
        if all(stop_guardado(x.stop, x.cost_basis, clase, x.stop_provisional)["stop"] is not None for x in lotes):
            continue
        try:
            service.get("price_history", symbol=symbol, interval="1day", outputsize=SESIONES_HISTORICO)
        except Exception as exc:  # noqa: BLE001 — se aísla por símbolo: el repaso sigue sin él
            log("riesgo").warning("%s: sin histórico para medir su stop: %s", symbol, exc)


def _revisar_stops(service, ahora: datetime) -> dict:
    """El repaso de siempre y lo que tiene de nuevo, guardado ANTES de avisar."""
    with SessionLocal() as session:
        abiertos = lotes_abiertos(session, service=service)
        abiertas = set(abiertos)
        if not isinstance(service, _SoloCache):
            _bajar_historico_de_los_sin_fijar(service, abiertos)
        # Sin posiciones no se pide ni la lista guardada: no hay nada que repasar.
        repaso = (repaso_con_la_lista_guardada(session, service) if abiertas else
                  {"abiertas": 0, "en_lista": 0, "posiciones": [], "senales": [], "lista": None})
        cambios = av.registrar_stops(session, repaso, abiertas, ahora)
        cantidades = {s: p["quantity"] for s, p in posiciones_para_decidir(session, service=service).items()}
        session.commit()
    filas = repaso.get("posiciones") or []
    return {
        "repaso": repaso,
        "cantidades": cantidades,
        # Desde cuándo hay un stop que mirar: al anotar su primer lote, no al comprarlo.
        "desde": {s: min(al.como_utc(x.registrado_en or x.opened_at) for x in lotes) for s, lotes in abiertos.items()},
        **cambios,
        "cuenta": {
            "posiciones": len(abiertas),
            "perforadas": sum(1 for f in filas if f.get("estado") == "perforado"),
            # Con el repaso caído, ninguna se ha comprobado.
            "sin_comprobar": len(abiertas) if repaso.get("error") else
            sum(1 for f in filas if f.get("estado") == "sin_comprobar"),
            "error": repaso.get("error"),
        },
    }


def _mandar_resumen(ahora: datetime, stops: dict | None, envios: _Envios, service) -> dict:
    dia = av.dia_et(ahora)
    with SessionLocal() as session:
        av.anotar_intento_de_resumen(session, dia, ahora)
        session.commit()
        filas = session.execute(
            select(Alert, Instrument.symbol).join(Instrument, Alert.instrument_id == Instrument.id)
        ).all()
        del_dia = av.del_dia(session, dia)
        # De las que saltaron se pregunta; de las demás basta lo guardado (la pasada ya
        # preguntó): a las 19:00 no se descarga nada de una alerta que no se va a mirar.
        guardado = _SoloCache(service)
        splits = {a.id: desdoblamientos_desde(service if a.triggered_at else guardado, s, a.created_at).splits
                  for a, s in filas if a.active or a.triggered_at}
        alertas = av.alertas_del_dia(filas, dia, del_dia, splits)
        # Con el repaso caído, al menos qué posiciones hay: el resumen las nombra
        # como sin comprobar en vez de no decir nada de ellas.
        cantidades = stops["cantidades"] if stops else {
            s: p["quantity"] for s, p in posiciones_para_decidir(session, service=service).items()}
    a_ratos = av.stops_a_ratos(stops["repaso"].get("posiciones") or [], stops["desde"], dia, del_dia) if stops else []
    asunto, texto = av.resumen_del_dia(ahora, stops["repaso"] if stops else None, cantidades, alertas, del_dia, a_ratos)
    r = envios.enviar({"titulo": asunto, "cuerpo": asunto, "asunto": asunto, "texto": texto}, "resumen",
                      escritorio=False)
    with SessionLocal() as session:
        resultado = av.anotar_resultado_de_resumen(session, dia, r["correo"], ahora)
        session.commit()
    return {**resultado, "asunto": asunto}


def revisar(solo_cache: bool = False, avisar: bool = True, siempre: bool = False) -> dict:
    configurar_registro()
    init_db()
    # La limpieza vive aquí además de al arrancar el servidor: el cron corre
    # cada quince minutos esté o no abierta la app, y es lo que la hace
    # automática de verdad. `mantener` no lanza.
    mantener(SessionLocal)
    ahora = _ahora()
    h = av.horario(ahora)
    completa = siempre or h["en_sesion"]
    conf = correo.configuracion()
    envios = _Envios(conf, ahora)
    service = get_service()
    fallos: list[str] = []

    # 1. Las alertas de precio, solo en una revisión completa.
    resultados, atascadas, cotizaciones, error_alertas = [], [], {}, None
    if completa:
        try:
            resultados, atascadas, cotizaciones = _revisar_alertas(service, solo_cache, ahora)
        except Exception as exc:  # noqa: BLE001 — los stops y la marca siguen, y se dice
            log("alertas").exception("vigilancia: no se pudieron revisar las alertas")
            error_alertas = vigilancia.motivo_de(exc)
            fallos.append(f"no se pudieron revisar las alertas ({error_alertas})")
    salida = al.resumir(resultados)
    salida["completa"] = completa
    salida["error_alertas"] = error_alertas
    salida["horario"] = h["texto"]
    if not completa:
        salida["resumen"] = av.frase_fuera_de_sesion(ahora)
    elif error_alertas:
        # Sin el recuento: «0 alertas revisadas. Ninguna nueva.» no es lo que pasó.
        salida["resumen"] = f"No se pudieron revisar las alertas ({error_alertas})."

    # 2. ¿Toca el resumen del día? Solo si se puede mandar: sin correo, fuera de
    #    sesión no se descarga nada para un resumen que no va a salir.
    resumen_toca = False
    if avisar and h["resumen_toca"] and conf["configurado"]:
        try:
            with SessionLocal() as session:
                resumen_toca = av.resumen_pendiente(session, h["dia"])
        except Exception as exc:  # noqa: BLE001
            log("alertas").exception("vigilancia: no se pudo saber si falta el resumen del día")
            fallos.append(f"no se pudo saber si falta el resumen del día ({vigilancia.motivo_de(exc)})")

    # 3. Los stops: en sesión, o fuera de ella solo para el resumen pendiente.
    stops = None
    if completa or resumen_toca:
        try:
            stops = _revisar_stops(_SoloCache(service) if solo_cache else service, ahora)
            salida["stops"] = stops["cuenta"]
            if stops["repaso"].get("error"):
                fallos.append(stops["repaso"]["error"])
        except Exception as exc:  # noqa: BLE001 — se dice en la marca, el log y el resumen
            log("riesgo").exception("vigilancia: no se pudo repasar el stop de las posiciones")
            motivo = f"no se pudo repasar el stop de tus posiciones ({vigilancia.motivo_de(exc)})"
            fallos.append(motivo)
            # Sin recuento: no se sabe cuántas hay ni cómo están, y la pestaña lo dice.
            salida["stops"] = {"posiciones": None, "perforadas": None, "sin_comprobar": None, "error": motivo}

    # 4. Los avisos de lo nuevo. También, sea la hora que sea, el de las alertas que
    #    saltaron con la app abierta: no hay nada que descargar para mandarlo.
    salida["atascadas"] = [s for s, _, _ in atascadas]
    pendientes = []
    if avisar:
        try:
            with SessionLocal() as session:
                pendientes = vigilancia.recoger_avisos_pendientes(session, {r["id"] for r in salida["nuevas"]})
                session.commit()
        except Exception as exc:  # noqa: BLE001 — quedan pendientes para la próxima, y se dice
            log("alertas").exception("vigilancia: no se pudo mirar qué alertas saltaron con la app abierta")
            pendientes = []
            fallos.append(f"no se pudo mirar qué alertas saltaron con la app abierta ({vigilancia.motivo_de(exc)})")
        if salida["nuevas"] or pendientes:
            salida["notificacion"] = envios.enviar(
                av.aviso_de_alertas([*salida["nuevas"], *pendientes], cotizaciones, ahora), "alertas")
        if atascadas:
            salida["notificacion_de_errores"] = envios.enviar(av.aviso_de_alertas_atascadas(atascadas, ahora),
                                                              "atascos")
        if stops and stops["perforados"]:
            salida["aviso_de_stops"] = envios.enviar(av.aviso_de_stops_perforados(stops["perforados"], ahora),
                                                     "stops")
        if stops and stops["sin_comprobar"]:
            salida["aviso_de_stops_sin_comprobar"] = envios.enviar(
                av.aviso_de_stops_sin_comprobar(stops["sin_comprobar"], ahora), "atascos")
    salida["avisadas_de_la_app"] = [p["symbol"] for p in pendientes]
    if stops:
        salida["stops_perforados"] = [f["symbol"] for f in stops["perforados"]]

    # 5. El registro del día, con lo que falló, antes del resumen que lo cuenta.
    sin_comprobar = [f"{r['symbol']} (alerta)" for r in salida["no_evaluables"]]
    # De cada stop, por qué no se pudo mirar en esta pasada; None si se pudo, o si no había
    # ninguno: con coste 0 lo pones tú, y lo de antes de ponerlo no es un rato sin mirar.
    mirados: dict[str, str | None] = {}
    if stops:
        rotos = stops["repaso"].get("error")
        mirados = {s: rotos for s in stops["cantidades"]} if rotos else {
            f["symbol"]: (f.get("motivo") or "no se pudo comprobar")
            if f.get("estado") == "sin_comprobar" and f.get("stop") is not None else None
            for f in stops["repaso"].get("posiciones") or []}
        sin_comprobar += [f"{s} (stop)" for s in (stops["cantidades"] if rotos else
                          [f["symbol"] for f in stops["repaso"].get("posiciones") or []
                           if f.get("estado") == "sin_comprobar"])]
    try:
        with SessionLocal() as session:
            # Sin alertas revisadas no fue completa: el resumen no puede decir que se miraron.
            av.anotar_en_el_dia(session, ahora, completa=completa and not error_alertas, fallos=fallos,
                                avisos_fallidos=envios.fallidos, sin_comprobar=sin_comprobar, alertas=resultados,
                                stops=mirados)
            session.commit()
    except Exception:  # noqa: BLE001 — sin registro del día, el resumen lo dirá con menos detalle
        log("alertas").exception("vigilancia: no se pudo apuntar la pasada en el registro del día")

    # 6. El resumen del día.
    if resumen_toca:
        try:
            salida["resumen_diario"] = _mandar_resumen(ahora, stops, envios, _SoloCache(service) if solo_cache else service)
        except Exception as exc:  # noqa: BLE001
            log("alertas").exception("vigilancia: no se pudo preparar el resumen del día")
            salida["resumen_diario"] = {"dia": h["dia"].isoformat(), "cuando": ahora.isoformat(), "enviado": False,
                                        "motivo": f"no se pudo preparar ({vigilancia.motivo_de(exc)})"}

    # 7. La marca, SIEMPRE, también cuando no salta nada o fuera de sesión: sirve
    #    para que la pestaña pueda decir «alguien está mirando» en vez de suponerlo.
    #    Sin secretos: del correo, solo si está configurado y qué variables faltan.
    salida["fallos"] = fallos
    salida["correo"] = {"configurado": conf["configurado"], "falta": conf["falta"], "motivo": conf["motivo"]}
    if envios.ultimo:
        salida["ultimo_correo"] = envios.ultimo
    al.anotar_pasada(_directorio(), salida, ahora)
    return salida


def estado() -> int:
    """Lo que dice `./start.sh vigilancia estado`, además de si está programada."""
    ahora = _ahora()
    conf = correo.configuracion()
    if conf["configurado"]:
        print(f"Correo: configurado, a {conf['para']} por {conf['servidor']}:{conf['puerto']} "
              f"(usuario {conf['usuario']}).")
    else:
        print(f"Correo: {conf['motivo']} (en .env; ejemplos en .env.example).")
    pasada = al.ultima_pasada(_directorio(), ahora)
    print(f"Última pasada: {pasada['nota']}")
    if pasada.get("cuando"):
        print(f"  ({av.cuando_et(pasada['cuando'])})")
    if pasada.get("correo"):
        print(f"Correo, según la última pasada: {pasada['correo']['nota']}")
    resumen = pasada.get("resumen_diario")
    if resumen:
        print(f"Último resumen del día ({av.cuando_et(resumen.get('cuando'))}): "
              + ("enviado." if resumen.get("enviado") else f"NO enviado: {resumen.get('motivo')}."))
    print(f"Ahora: {av.horario(ahora)['texto']} · "
          + ("en sesión: revisión completa." if av.horario(ahora)["en_sesion"] else av.frase_fuera_de_sesion(ahora)))
    return 0


def probar() -> int:
    """Un correo y una notificación de prueba; dice si salieron. 0 si el correo salió."""
    configurar_registro()
    ahora = _ahora()
    conf = correo.configuracion()
    r = notify.avisar(**av.aviso_de_prueba(ahora, conf))
    esc, cor = r["escritorio"], r["correo"]
    print("Escritorio: " + ("notificación enviada." if esc["enviado"] else f"no se pudo ({esc['motivo']})."))
    if cor["enviado"]:
        print(f"Correo: enviado a {conf['para']} por {cor['via']}. Míralo en tu bandeja (y en spam, la primera vez).")
    else:
        print(f"Correo: NO enviado: {cor['motivo']}.")
    if conf["configurado"]:
        al.anotar_correo(_directorio(), {"cuando": ahora.isoformat(), "que": "prueba", "enviado": cor["enviado"],
                                         "motivo": cor["motivo"]})
    return 0 if cor["enviado"] else 1


def _imprimir(salida: dict) -> None:
    # SIEMPRE por salida estándar, además de los avisos: con launchd o cron esto
    # acaba en el log, donde el aviso sigue existiendo aunque ni el escritorio
    # ni el correo se hayan enterado.
    print(f"[{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC · {salida['horario']}] {salida['resumen']}")
    for clave, que in (("notificacion", "las alertas"), ("notificacion_de_errores", "las alertas atascadas"),
                       ("aviso_de_stops", "los stops perforados"),
                       ("aviso_de_stops_sin_comprobar", "los stops sin comprobar")):
        aviso = salida.get(clave)
        if aviso and aviso.get("motivo"):
            print(f"  (aviso de {que}: {aviso['motivo']})")
    if salida.get("avisadas_de_la_app"):
        print(f"  Avisadas ahora, de las que saltaron con la app abierta: {', '.join(salida['avisadas_de_la_app'])}.")
    cuenta = salida.get("stops")
    if cuenta and cuenta.get("posiciones") is not None:
        print(f"  Stops: {cuenta['posiciones']} posiciones, {cuenta['perforadas']} perforadas, "
              f"{cuenta['sin_comprobar']} sin comprobar."
              + (f" Avisados ahora: {', '.join(salida['stops_perforados'])}." if salida.get("stops_perforados") else ""))
    for rota in salida["no_evaluables"]:
        print(f"  ! {rota['veredicto']['motivo']}")
    for fallo in salida.get("fallos") or []:
        print(f"  ! {fallo}")
    resumen = salida.get("resumen_diario")
    if resumen:
        print("  Resumen del día: " + ("enviado." if resumen.get("enviado") else f"NO enviado: {resumen.get('motivo')}."))
    if not salida["correo"]["configurado"]:
        print(f"  ({salida['correo']['motivo']}: los avisos solo van al escritorio)")


def main() -> int:
    p = argparse.ArgumentParser(description="Vigila alertas y stops con la app cerrada y avisa de lo nuevo.")
    p.add_argument("--siempre", action="store_true",
                   help="revisión completa ahora, aunque el mercado de EE. UU. esté cerrado")
    p.add_argument("--solo-cache", action="store_true",
                   help="no descarga cotizaciones; usa solo lo ya guardado (gratis, pero puede estar viejo)")
    p.add_argument("--sin-aviso", action="store_true", help="no avisa (ni escritorio ni correo) ni manda el resumen")
    p.add_argument("--estado", action="store_true", help="dice si ha corrido y si el correo está configurado")
    p.add_argument("--probar", action="store_true", help="manda un correo y una notificación de prueba")
    p.add_argument("--json", action="store_true", help="salida en JSON")
    args = p.parse_args()

    if args.estado:
        return estado()
    if args.probar:
        return probar()
    try:
        salida = revisar(solo_cache=args.solo_cache, avisar=not args.sin_aviso, siempre=args.siempre)
    except Exception:  # noqa: BLE001 — al log, con su traza: la base o la configuración no responden
        log("alertas").exception("vigilancia: la pasada no pudo hacerse")
        print(f"[{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC] La pasada falló antes de revisar nada; "
              "la traza está arriba.", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(salida, indent=2, ensure_ascii=False, default=str))
    else:
        _imprimir(salida)

    # Código 0 siempre que la revisión se haya hecho: que una alerta salte no
    # es un fallo del comando, y devolver != 0 haría que cron lo tratara como
    # error y llenara el correo de falsos problemas.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
