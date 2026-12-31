"""Cliente HTTP para Ollama (Qwen2.5 14B)."""

import json
import logging
import time
from typing import Any

import httpx

from core.config import settings

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Error al comunicarse con el LLM o al interpretar su respuesta."""


class LLMTimeoutError(LLMError):
    """La generacion excedio el limite de tiempo configurado (HU08).

    Se mapea a HTTP 504 con el literal de la tesis en el router de consultas.
    """


def is_available() -> bool:
    """True si Ollama responde y el modelo configurado existe."""
    try:
        resp = httpx.get(f"{settings.ollama_host}/api/tags", timeout=5.0)
        resp.raise_for_status()
        names = [m.get("name", "") for m in resp.json().get("models", [])]
        return any(
            settings.qwen_model_path in name or name in settings.qwen_model_path
            for name in names
        )
    except Exception:
        return False


def generate(
    prompt: str,
    system: str | None = None,
    timeout: float | None = None,
    first_token_timeout: float | None = None,
) -> str:
    """Ejecuta una inferencia streaming contra Ollama con doble timeout (HU08).

    Args:
        prompt: Mensaje del usuario.
        system: Instrucciones de sistema (opcional).
        timeout: Segundos maximos de generacion total
            (default: ``settings.llm_timeout_seconds``).
        first_token_timeout: Segundos maximos de espera del primer token
            (default: ``settings.llm_first_token_timeout``). Detecta Ollama
            caido o saturado antes de consumir el tope total.

    Returns:
        Texto generado por el modelo.

    Raises:
        LLMTimeoutError: si se supera el primer token o el tope total.
        LLMError: si Ollama no responde o devuelve error.
    """
    total = float(timeout) if timeout is not None else float(settings.llm_timeout_seconds)
    first_token = (
        float(first_token_timeout)
        if first_token_timeout is not None
        else float(settings.llm_first_token_timeout)
    )

    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": settings.qwen_model_path,
        "messages": messages,
        "stream": True,
        "format": "json",  # fuerza salida JSON valida
        # num_ctx=8192: libera KV cache y sube de 5.9 a 9 tok/s (mas capas en GPU)
        "options": {"temperature": 0.2, "num_ctx": settings.llm_num_ctx},
        # Evita recargar 8.4 GB entre consultas consecutivas
        "keep_alive": "30m",
    }

    started = time.monotonic()
    deadline = started + total
    parts: list[str] = []
    eval_count = 0
    total_duration = 0

    try:
        # HU08 - doble timeout:
        #   httpx.Timeout(first_token, connect=10.0) asigna `first_token` a
        #   TODOS los timeouts (connect/read/write/pool), con connect
        #   sobrescrito a 10 s para detectar Ollama caido enseguida.
        #   `first_token` es por lectura: el primer paquete del stream y
        #   cada pausa entre paquetes esperan como maximo ese valor; una
        #   espera mayor corta la peticion (httpx.ReadTimeout -> se
        #   captura mas abajo y se eleva como LLMTimeoutError, HU08).
        #   El tope TOTAL de generacion no vive aqui: se controla con
        #   `deadline` dentro del bucle de mas abajo.
        with httpx.Client(
            timeout=httpx.Timeout(first_token, connect=10.0)
        ) as client:
            with client.stream(
                "POST", f"{settings.ollama_host}/api/chat", json=payload
            ) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line.strip():
                        continue
                    # Tope total: cancela la generacion (HU08)
                    if time.monotonic() > deadline:
                        raise LLMTimeoutError(
                            f"El LLM excedio el tiempo maximo de {total:.0f} s"
                        )
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        raise LLMError(f"Ollama devolvio error: {chunk['error']}")
                    content = chunk.get("message", {}).get("content", "")
                    if content:
                        parts.append(content)
                    if chunk.get("done"):
                        eval_count = chunk.get("eval_count") or 0
                        total_duration = chunk.get("total_duration") or 0
    except (LLMTimeoutError, LLMError):
        raise
    except httpx.TimeoutException as exc:
        elapsed = time.monotonic() - started
        if not parts:
            raise LLMTimeoutError(
                f"El LLM no devolvio el primer token en {first_token:.0f} s"
            ) from exc
        raise LLMTimeoutError(
            f"La generacion se interrumpio tras {elapsed:.0f} s sin datos"
        ) from exc
    except httpx.HTTPError as exc:
        raise LLMError(f"Ollama no disponible: {exc}") from exc

    content_text = "".join(parts)
    if not content_text.strip():
        raise LLMError("El modelo devolvio una respuesta vacia")

    logger.info(
        "LLM respondio (%d tokens eval, %.1f s)",
        eval_count,
        total_duration / 1e9,
    )
    return content_text


# B9: limite explicito de la precarga del modelo (no es una consulta real)
TIMEOUT_PRECARGA_S = 900


def warmup() -> None:
    """Precarga el modelo en background para que la primera consulta no tarde.

    Se llama desde el lifespan de FastAPI. Si Ollama no esta disponible,
    solo registra una advertencia (la API sigue funcionando sin IA).
    """
    if not is_available():
        logger.warning("Ollama no disponible; el pipeline IA estara deshabilitado")
        return
    try:
        # La carga en frio del modelo 14B puede tardar 1-3 min: aqui se
        # relajan los dos limites de la HU08 (no es una consulta real).
        generate(
            prompt='Responde exactamente: "listo"',
            timeout=TIMEOUT_PRECARGA_S,
            first_token_timeout=TIMEOUT_PRECARGA_S,
        )
        logger.info("Modelo LLM precargado y listo")
    except LLMError as exc:
        logger.warning("No se pudo precargar el modelo: %s", exc)


def extract_json(text: str) -> Any:
    """Extrae el primer objeto/array JSON de una respuesta de LLM.

    Maneja bloques ```json ... ``` y texto circundante.
    """
    stripped = text.strip()

    # Bloque de codigo markdown
    if stripped.startswith("```"):
        start = stripped.find("{", stripped.find("`"))
        end = stripped.rfind("}")
        if start != -1 and end != -1 and end > start:
            stripped = stripped[start : end + 1]

    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    # Busca el primer objeto balanceado
    for opener, closer in (("{", "}"), ("[", "]")):
        start = stripped.find(opener)
        if start == -1:
            continue
        depth = 0
        in_string = False
        escape = False
        for i in range(start, len(stripped)):
            ch = stripped[i]
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(stripped[start : i + 1])
                    except json.JSONDecodeError:
                        break
    raise LLMError("No se pudo extraer JSON de la respuesta del modelo")
