"""Compara velocidad con distintos num_ctx (libera KV cache -> mas capas en GPU)."""
import time

import httpx

for ctx in (32768, 8192, 4096):
    t = time.time()
    r = httpx.post(
        "http://127.0.0.1:11434/api/generate",
        json={
            "model": "qwen2.5:14b-instruct-q4_K_M",
            "prompt": "Escribe 80 palabras sobre el manejo de la hipertension arterial.",
            "stream": False,
            "options": {"num_ctx": ctx},
            "keep_alive": "10m",
        },
        timeout=900,
    )
    d = r.json()
    total = time.time() - t
    ec = d.get("eval_count", 0)
    ed = d.get("eval_duration", 0) / 1e9
    print(
        f"num_ctx={ctx}: total {total:.1f}s | gen {ec} toks en {ed:.1f}s = "
        f"{ec / ed if ed else 0:.2f} tok/s"
    )
