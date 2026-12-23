"""Tests HU08: timeout de generacion del LLM en dos niveles.

Nivel 1 (primer token): el "ej. 20 segundos" de la tesis, aplicado a la
espera del primer token (settings.llm_first_token_timeout = 20).
Nivel 2 (total): settings.llm_timeout_seconds = 180, calibrado con
mediciones reales (promedio 92.74 s; ver METRICAS.md).

El router mapea LLMTimeoutError a HTTP 504 con el literal exacto del
criterio de aceptacion de la tesis.
"""

import json
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from ai.llm import client as llm_client
from ai.llm.client import LLMTimeoutError, generate
from api.main import app

client = TestClient(app)

PWD = "clave12345"
LITERAL_HU08 = (
    "El servicio de inteligencia artificial tardó demasiado, "
    "presione el botón para reintentar"
)


# ── Dobles de httpx para simular el streaming ──────────────────────


class _FakeStream:
    """Contexto devuelto por client.stream(...): simula NDJSON de Ollama."""

    def __init__(self, lines=(), delay=0.0, exc=None):
        self._lines = list(lines)
        self._delay = delay
        self._exc = exc

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        return None

    def iter_lines(self):
        if self._exc is not None:
            if self._delay:
                time.sleep(self._delay)
            raise self._exc
        for line in self._lines:
            if self._delay:
                time.sleep(self._delay)
            yield line


class _FakeClient:
    def __init__(self, stream, captured=None):
        self._stream = stream
        self._captured = captured

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def stream(self, method, url, json=None):
        return self._stream


def _patch(monkeypatch, stream, captured=None):
    """Sustituye httpx.Client por el doble durante el test."""
    def factory(*args, **kwargs):
        if captured is not None:
            captured.update(kwargs)
        return _FakeClient(stream, captured)

    monkeypatch.setattr(llm_client.httpx, "Client", factory)


def _chunk(content: str, done: bool = False) -> str:
    return json.dumps(
        {
            "message": {"role": "assistant", "content": content},
            "done": done,
            "eval_count": 12 if done else 0,
            "total_duration": 1_000_000_000 if done else 0,
        }
    )


# ── Niveles de timeout del cliente ─────────────────────────────────


def test_genera_ok_concatenando_stream(monkeypatch):
    lines = [_chunk('{"diagnostico": '), _chunk('"gripe"}'), _chunk("", done=True)]
    _patch(monkeypatch, _FakeStream(lines))

    out = generate(prompt="hola")

    assert out == '{"diagnostico": "gripe"}'


def test_hu08_primer_token_usa_settings(monkeypatch):
    """El nivel 1 se envia a httpx como timeout de lectura (20 s por defecto)."""
    captured = {}
    lines = [_chunk('{"ok": true}'), _chunk("", done=True)]
    _patch(monkeypatch, _FakeStream(lines), captured=captured)

    generate(prompt="hola")

    assert captured["timeout"].read == llm_client.settings.llm_first_token_timeout
    assert llm_client.settings.llm_first_token_timeout == 20


def test_hu08_tope_total_configurable():
    """El tope total se configura via env (default 180 s)."""
    assert llm_client.settings.llm_timeout_seconds == 180


def test_hu08_sin_primer_token_lanza_timeout(monkeypatch):
    """ReadTimeout antes del primer token -> LLMTimeoutError (no LLMError generico)."""
    _patch(
        monkeypatch,
        _FakeStream(exc=httpx.ReadTimeout("simulated"), delay=0.05),
    )

    with pytest.raises(LLMTimeoutError):
        generate(prompt="hola", first_token_timeout=0.01)


def test_hu08_tope_total_cancela_generacion(monkeypatch):
    """Si la generacion supera el tope total, se cancela con LLMTimeoutError."""
    lines = [_chunk("x") for _ in range(100)]
    _patch(monkeypatch, _FakeStream(lines, delay=0.05))

    with pytest.raises(LLMTimeoutError):
        generate(prompt="hola", timeout=0.1, first_token_timeout=10)


def test_hu08_llm_timeout_es_subclase_de_llm_error():
    """El resto del pipeline (except LLMError) sigue capturando los timeouts."""
    from ai.llm.client import LLMError

    assert issubclass(LLMTimeoutError, LLMError)


# ── Router: 504 con el literal de la tesis ─────────────────────────


def _register() -> dict[str, str]:
    username = f"t_{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "full_name": "Usuario Test",
            "password": PWD,
            "role": "medico",
        },
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _consulta_con_transcripcion(headers: dict[str, str]) -> int:
    r = client.post(
        "/api/v1/pacientes",
        headers=headers,
        json={
            "first_name": "Test",
            "last_name": "Paciente",
            "dni": uuid.uuid4().hex[:8],
            "birth_date": "1990-01-01",
            "sex": "F",
        },
    )
    assert r.status_code == 201, r.text
    patient_id = r.json()["id"]

    r = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": patient_id, "consentimiento": True},
    )
    assert r.status_code == 201, r.text
    consulta_id = r.json()["id"]

    # La transcripcion la fija el pipeline de audio; el antiguo endpoint
    # PATCH /transcripcion (codigo muerto, sin consumidores) fue eliminado.
    from core.database import SessionLocal
    from models.consulta import Consulta

    db = SessionLocal()
    try:
        consulta = db.get(Consulta, consulta_id)
        consulta.transcription = "Buenos dias doctor, tengo dolor de cabeza."
        consulta.status = "transcrita"
        db.commit()
    finally:
        db.close()
    return consulta_id


def test_hu08_router_responde_504_con_literal(monkeypatch):
    headers = _register()
    consulta_id = _consulta_con_transcripcion(headers)

    def _timeout(*args, **kwargs):
        raise LLMTimeoutError("timeout de prueba")

    monkeypatch.setattr("ai.pipeline.generate.generate_historia", _timeout)

    r = client.post(f"/api/v1/consultas/{consulta_id}/historia", headers=headers)

    assert r.status_code == 504, r.text
    assert r.json()["detail"] == LITERAL_HU08


def test_hu08_tras_timeout_la_consulta_no_queda_estancada(monkeypatch):
    """Tras el timeout la consulta vuelve a 'transcrita' para poder reintentar."""
    headers = _register()
    consulta_id = _consulta_con_transcripcion(headers)

    def _timeout(*args, **kwargs):
        raise LLMTimeoutError("timeout de prueba")

    monkeypatch.setattr("ai.pipeline.generate.generate_historia", _timeout)

    client.post(f"/api/v1/consultas/{consulta_id}/historia", headers=headers)

    r = client.get(f"/api/v1/consultas/{consulta_id}", headers=headers)
    assert r.status_code == 200
    assert r.json()["status"] == "transcrita"
