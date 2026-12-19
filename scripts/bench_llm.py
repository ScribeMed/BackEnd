"""Mide la velocidad real del LLM (caliente)."""
import time

import httpx

for i in range(2):
    t = time.time()
    r = httpx.post(
        "http://127.0.0.1:11434/api/generate",
        json={
            "model": "qwen2.5:14b-instruct-q4_K_M",
            "prompt": "Escribe 60 palabras sobre el manejo de la hipertension arterial.",
            "stream": False,
        },
        timeout=600,
    )
    d = r.json()
    total = time.time() - t
    pc = d.get("prompt_eval_count", 0)
    pd = d.get("prompt_eval_duration", 0) / 1e9
    ec = d.get("eval_count", 0)
    ed = d.get("eval_duration", 0) / 1e9
    speed = ec / ed if ed else 0
    print(
        f"call {i}: total {total:.1f}s | "
        f"prompt {pc} toks en {pd:.1f}s | "
        f"gen {ec} toks en {ed:.1f}s = {speed:.2f} tok/s"
    )
print("RESPUESTA:", d.get("response", "")[:300])
