"""Metrica WER (Tabla 10 de la tesis): WER = (S + I + D) / palabras_ref.

Transcribe los 5 clips TTS de scripts/wer/clips con el MISMO modulo que usa
el sistema en produccion (ai/whisper/transcriber.py) y compara contra
scripts/wer/referencias.txt.

Normalizacion (identica en referencia e hipotesis): minusculas, sin tildes,
sin puntuacion, conservando digitos.

Uso (desde BackEnd/):  python scripts/wer/measure_wer.py
"""
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai.whisper.transcriber import transcribe  # noqa: E402  (mismo modulo productivo)

ROOT = Path(__file__).resolve().parent


def normalize(text: str) -> str:
    """Minusculas, sin tildes, sin puntuacion, espacios simples."""
    text = text.lower()
    text = "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )
    text = "".join(c if (c.isalnum() or c.isspace()) else " " for c in text)
    return " ".join(text.split())


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    """Distancia de Levenshtein palabra a palabra = S + I + D."""
    n, m = len(ref), len(hyp)
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cur[j] = min(
                prev[j] + 1,          # eliminacion
                cur[j - 1] + 1,       # insercion
                prev[j - 1] + (0 if ref[i - 1] == hyp[j - 1] else 1),  # sustitucion
            )
        prev = cur
    return prev[m]


def main() -> None:
    refs = [
        line for line in (ROOT / "referencias.txt").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    clips = sorted((ROOT / "clips").glob("clip*.wav"))
    if len(clips) != len(refs):
        raise SystemExit(
            f"Clips ({len(clips)}) != referencias ({len(refs)}). "
            "Ejecuta primero: powershell -File scripts/wer/make_clips.ps1"
        )

    print("Cargando modelo Whisper (GPU/CUDA)...")
    filas = []
    total_d = total_n = 0
    for idx, (clip, ref) in enumerate(zip(clips, refs), start=1):
        hip, _ = transcribe(str(clip))
        r, h = normalize(ref).split(), normalize(hip).split()
        dist = edit_distance(r, h)
        wer = dist / len(r)
        total_d += dist
        total_n += len(r)
        filas.append((clip.name, len(r), len(h), dist, wer, hip))
        print(f"{clip.name}: ref={len(r):3d} palabras  hyp={len(h):3d}  "
              f"dist={dist:2d}  WER={wer:6.1%}")

    print(f"\n=== WER agregado: {total_d}/{total_n} = {total_d / total_n:.1%} ===\n")
    for nombre, nref, nhyp, dist, wer, hip in filas:
        print(f"--- {nombre} (WER {wer:.1%}) ---")
        print(f"    {hip}")


if __name__ == "__main__":
    main()
