"""Cliente HTTP para Ollama (Qwen2.5 14B)."""

import json
import logging
from typing import Any

import httpx

from core.config import settings

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Error al comunicarse con el LLM o al interpretar su respuesta."""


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


def generate(prompt: str, system: str | None = None, timeout: float = 600.0) -> str:
    """Ejecuta una inferencia no-streaming contra Ollama.

    Args:
        prompt: Mensaje del usuario.
        system: Instrucciones de sistema (opcional).
        timeout: Segundos maximos de espera (carga inicial del modelo 14B).

    Returns:
        Texto generado por el modelo.

    Raises:
        LLMError: si Ollama no responde o devuelve error.
    """
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": settings.qwen_model_path,
        "messages": messages,
        "stream": False,
        "format": "json",  # fuerza salida JSON valida
        # num_ctx=8192: libera KV cache y sube de 5.9 a 9 tok/s (mas capas en GPU)
        "options": {"temperature": 0.2, "num_ctx": settings.llm_num_ctx},
        # Evita recargar 8.4 GB entre consultas consecutivas
        "keep_alive": "30m",
    }

    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
            resp = client.post(f"{settings.ollama_host}/api/chat", json=payload)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise LLMError(f"Ollama no disponible: {exc}") from exc

    data = resp.json()
    if data.get("error"):
        raise LLMError(f"Ollama devolvio error: {data['error']}")

    content = data.get("message", {}).get("content", "")
    if not content.strip():
        raise LLMError("El modelo devolvio una respuesta vacia")

    logger.info(
        "LLM respondio (%d tokens eval, %.1f s)",
        data.get("eval_count", 0),
        data.get("total_duration", 0) / 1e9,
    )
    return content


def warmup() -> None:
    """Precarga el modelo en background para que la primera consulta no tarde.

    Se llama desde el lifespan de FastAPI. Si Ollama no esta disponible,
    solo registra una advertencia (la API sigue funcionando sin IA).
    """
    if not is_available():
        logger.warning("Ollama no disponible; el pipeline IA estara deshabilitado")
        return
    try:
        generate(prompt='Responde exactamente: "listo"', timeout=900)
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
