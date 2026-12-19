"""Prueba rapida del cliente LLM (Sprint 4)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai.llm.client import extract_json, generate, is_available

print("Ollama disponible:", is_available())

start = time.time()
raw = generate(
    prompt=(
        'Devuelve SOLO un JSON con esta forma: {"motivo": "...", "diagnostico": "..."} '
        "para un paciente que refiere dolor de cabeza y fiebre desde hace 3 dias."
    ),
    system="Eres un medico general. Responde siempre en espanol.",
)
print(f"tiempo: {time.time() - start:.1f}s")
print("crudo:", raw[:400])
print("JSON:", extract_json(raw))
