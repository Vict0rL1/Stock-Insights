"""Proveedor LLM sobre el API de Claude (SDK oficial de Anthropic).

- Modelo configurable vía CLAUDE_MODEL (por defecto claude-sonnet-5-5, en
  `app/config.py`; aquí no se escribe ninguno). Un id que el API no conoce da
  «Modelo de Claude no válido: <id>», no un «Error del API: 404».
- max_tokens acotado (`MAX_SALIDA`), y una respuesta que llega a él es un error
  que dice lo gastado, nunca media respuesta servida como entera.
- Fallback del lado del servidor activado por defecto: si los clasificadores
  de seguridad del modelo declinan una petición benigna (p. ej. noticias de
  ciberseguridad de una empresa cotizada), el API la re-sirve con el modelo
  de respaldo recomendado en la misma llamada.
"""

from __future__ import annotations

from app.registro import log

import anthropic
import pydantic

from app.formato import fmt_num
from app.llm.base import LLMProvider, LLMUnavailableError, ModeloDeclino, RespuestaInservible

# El tope de salida de una interpretación. Las respuestas son cortas a propósito
# (150-600 palabras, lo pide cada prompt), pero lo que el modelo piensa antes de
# escribir también gasta de aquí, y Sonnet 5.5 piensa aunque no se le pida: con los
# 2.048 de antes quedaba menos sitio del que parece y la respuesta se cortaba a media
# frase. Solo se paga lo que se usa; el tope acota lo peor que puede costar.
MAX_SALIDA = 8000
MAX_SALIDA_EXTRACCION = 16000


def _uso(response, **extra) -> dict:
    """Lo que gastó una respuesta, con la forma que lee `coste.coste_real`.

    Con el respaldo del servidor (`fallbacks`), el `usage` de arriba es SOLO el
    del intento que produjo la respuesta: si el modelo pedido declina a mitad y
    contesta el de respaldo, lo del primero no aparecía y el coste enseñado era
    el del último intento (con Opus 5.5 → Opus 5, 0,025 USD enseñados frente a
    0,042 cobrados; revisión 14). Lo de cada intento va en `usage.iterations`:
    los que declinaron como `message` y el que contestó como `fallback_message`,
    cada uno con su modelo. Cuando hay uno de respaldo, se devuelven los intentos
    (`intentos`) para que el coste sume cada uno a la tarifa de su modelo.

    También cuando hay más de un intento y ninguno contestó: la cadena entera
    declinó, el `usage` de arriba es solo el del último y los demás también se
    pudieron cobrar (`coste.coste_declinado`, revisión 15, H6)."""
    usage = getattr(response, "usage", None)
    uso = {
        "entrada": getattr(usage, "input_tokens", None),
        "salida": getattr(usage, "output_tokens", None),
        **extra,
    }
    iteraciones = [
        it for it in getattr(usage, "iterations", None) or []
        if getattr(it, "type", None) in ("message", "fallback_message")
    ]
    if len(iteraciones) > 1 or any(it.type == "fallback_message" for it in iteraciones):
        uso["intentos"] = [
            {
                "tipo": it.type,
                "modelo": getattr(it, "model", None),
                "entrada": getattr(it, "input_tokens", None),
                "salida": getattr(it, "output_tokens", None),
            }
            for it in iteraciones
        ]
    return uso


def _exigir_completa(response, *, declino: str, corte: str) -> None:
    """Que la respuesta llegó a su final. Comprobar SIEMPRE antes de leer `content`.

    Solo `end_turn` lo es. Los clasificadores pueden declinar (HTTP 200 y
    `refusal`; con `fallbacks`, es que declinó la cadena entera), y `max_tokens` o
    cualquier otra parada dejan el texto a medias, que no se distingue del entero
    al leerlo. Lo gastado viaja en el error."""
    parada, uso, modelo = response.stop_reason, _uso(response), getattr(response, "model", None)
    if parada == "refusal":
        raise ModeloDeclino(declino, uso, modelo)
    if parada == "max_tokens":
        raise RespuestaInservible(corte, uso, modelo)
    if parada is None:
        # El flujo se acabó sin mensaje final: lo escrito hasta ahí se cobra, pero el
        # recuento que hay es el del principio (1 token de salida), no el gasto.
        uso = {**uso, "salida": None}
    if parada != "end_turn":
        log("llm").warning("respuesta sin terminar: stop_reason=%s", parada)
        raise RespuestaInservible("El modelo paró antes de terminar la respuesta", uso, modelo)


def _textos_del_json(content) -> list[str]:
    """Dónde puede estar el JSON de una extracción, en orden de preferencia.

    El último bloque de texto. Si un modelo declinó a mitad y siguió el de respaldo,
    el flujo trae las dos partes con un bloque `fallback` en medio: vale lo que va
    detrás del último; y si eso solo no es un JSON entero, lo de los dos seguido,
    porque la referencia del API dice que el de respaldo recibe el texto anterior
    como contexto y no se ha podido ver cuál de las dos cosas hace con un esquema.
    Elegir mal no cuela nada: lo que no valida contra el esquema no se sirve."""
    textos, tras_el_respaldo = [], []
    for b in content:
        if b.type == "fallback":
            tras_el_respaldo = []
        elif b.type == "text":
            textos.append(b.text)
            tras_el_respaldo.append(b.text)
    return list(dict.fromkeys([*tras_el_respaldo[-1:], "".join(textos)]))


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key: str, model: str):
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model

    def _modelo_no_valido(self) -> LLMUnavailableError:
        # El API responde 404 tanto si el modelo no existe como si la cuenta no
        # puede usarlo; en los dos casos el arreglo es el mismo.
        return LLMUnavailableError(f"Modelo de Claude no válido: {self.model}. Revisa CLAUDE_MODEL en .env.")

    def interpret(self, system: str, prompt: str) -> dict:
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_SALIDA,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=system,
                messages=[{"role": "user", "content": prompt}],
            )
        except anthropic.AuthenticationError as exc:
            raise LLMUnavailableError("ANTHROPIC_API_KEY inválida") from exc
        except anthropic.RateLimitError as exc:
            raise LLMUnavailableError(
                "Límite de uso del API de Claude alcanzado; reintenta en unos minutos"
            ) from exc
        except anthropic.NotFoundError as exc:
            raise self._modelo_no_valido() from exc
        except anthropic.APIStatusError as exc:
            raise LLMUnavailableError(f"Error del API de Claude: {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailableError("Sin conexión con el API de Claude") from exc

        _exigir_completa(
            response,
            declino="El modelo declinó interpretar este contenido",
            corte=(f"La respuesta se cortó por longitud: no cupo en {fmt_num(MAX_SALIDA, 0)} tokens, contando lo que "
                   "el modelo piensa antes de escribir"),
        )
        text = next((b.text for b in response.content if b.type == "text"), "")
        if not text:
            raise RespuestaInservible("Respuesta vacía del modelo", _uso(response), response.model)
        # Lo que gastó, con la misma forma que `extract`: «Pregúntale a la IA»
        # enseña el coste de cada respuesta, no solo el estimado antes de enviar.
        return {"content": text, "model": response.model, "usage": _uso(response)}

    def extract(self, system: str, prompt: str, schema: type) -> dict:
        """Extracción validada contra un esquema Pydantic.

        El esquema va en `output_config.format`: obliga al modelo a producir una
        estructura que valida contra él — no es «pedir JSON y cruzar los dedos»:
        la restricción se aplica en la generación, así que no hay JSON mal formado
        que parchear ni campos que aparezcan un trimestre y falten al siguiente.
        Para un análisis que existe para compararse consigo mismo en el tiempo,
        esa garantía es el requisito, no un detalle.

        La validación la hace esto, no el SDK (que la hace si se le pasa la clase en
        `output_format`): el SDK valida al cerrarse el bloque de texto, antes de que
        llegue `stop_reason`, así que un 10-K que agotaba los tokens con el JSON a
        medias salía como un `ValidationError` de Pydantic y un 500 sin motivo ni
        gasto, después de pagarlo; los mensajes de más abajo no se alcanzaban nunca.

        Se usa streaming porque un 10-Q entero puede tardar minutos: sin él la
        petición choca contra el timeout HTTP del SDK y se pierde el trabajo
        (y el gasto) a mitad.
        """
        formato = {"type": "json_schema", "schema": anthropic.transform_schema(schema)}
        try:
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=MAX_SALIDA_EXTRACCION,
                # Mismo respaldo que `interpret`, y aquí hace más falta: los
                # factores de riesgo de un 10-K describen incidentes de
                # ciberseguridad, litigios y sanciones, que es contenido benigno
                # con forma de contenido delicado. Sin el respaldo, un trimestre
                # entero se queda sin analizar por el tema del que hablaba.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=system,
                messages=[{"role": "user", "content": prompt}],
                # Pensar antes de extraer: separar previsión de resultado, o
                # localizar la frase exacta que respalda un dato en cuarenta
                # páginas de MD&A, es justo el trabajo que mejora con ello.
                thinking={"type": "adaptive"},
                output_config={"format": formato},
            ) as stream:
                response = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise LLMUnavailableError("ANTHROPIC_API_KEY inválida") from exc
        except anthropic.RateLimitError as exc:
            raise LLMUnavailableError(
                "Límite de uso del API de Claude alcanzado; reintenta en unos minutos"
            ) from exc
        except anthropic.NotFoundError as exc:
            raise self._modelo_no_valido() from exc
        except anthropic.APIStatusError as exc:
            raise LLMUnavailableError(f"Error del API de Claude: {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailableError("Sin conexión con el API de Claude") from exc

        # Con salida estructurada, quedarse sin tokens deja el objeto a medias.
        # Decirlo es mejor que servir un trimestre al que le faltan riesgos sin que
        # nadie sepa que le faltan.
        _exigir_completa(
            response,
            declino="El modelo declinó analizar este documento",
            corte=("La extracción se cortó por longitud: el documento produjo más campos de los que caben en una "
                   "respuesta"),
        )
        parsed = None
        for texto in _textos_del_json(response.content):
            try:
                parsed = schema.model_validate_json(texto)
                break
            except pydantic.ValidationError as exc:
                log("llm").warning("extracción: el JSON no valida (%d fallos)", exc.error_count())
        if parsed is None:
            raise RespuestaInservible("El modelo no devolvió una estructura válida", _uso(response), response.model)

        return {
            "data": parsed.model_dump(),
            "model": response.model,
            "usage": _uso(response, cache_lectura=getattr(response.usage, "cache_read_input_tokens", None)),
        }

    def contar_tokens(self, system: str, prompt: str) -> int | None:
        try:
            return self.client.messages.count_tokens(
                model=self.model,
                system=system,
                messages=[{"role": "user", "content": prompt}],
            ).input_tokens
        except anthropic.NotFoundError as exc:
            # Un modelo que el API no conoce se dice ya al estimar, con su nombre:
            # tragárselo dejaba «no se pudieron contar los tokens» y la causa
            # salía después, al gastar (revisión de la Fase 1).
            raise self._modelo_no_valido() from exc
        except anthropic.AnthropicError as exc:
            # Contar es para poder enseñar el coste antes de gastarlo; si falla,
            # no debe impedir el análisis. None significa «no se pudo estimar»,
            # que no es lo mismo que cero.
            log("llm").info("no se pudo estimar el coste en tokens: %s", exc)
            return None
