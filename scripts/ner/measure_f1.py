"""Metrica F1 del NER (Tabla 10 de la tesis): F1 = 2*(P*R)/(P+R).

Compara las predicciones ACTUALES de extract_entities contra el gold
humano (scripts/ner/gold.json) con coincidencia estricta de span + etiqueta.

Solo entidades clinicas (SYMPTOM, CONDITION, MEDICATION, ALLERGY).

Uso (desde BackEnd/):  python scripts/ner/measure_f1.py
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai.ner.extractor import extract_entities  # noqa: E402

ROOT = Path(__file__).resolve().parent
CLINICAL_LABELS = ("SYMPTOM", "CONDITION", "MEDICATION", "ALLERGY")


def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f = 2 * p * r / (p + r) if (p + r) else 0.0
    return p, r, f


def main() -> None:
    gold_data = json.loads((ROOT / "gold.json").read_text(encoding="utf-8"))

    tp = fp = fn = 0
    por_label: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    detalles_fp, detalles_fn = [], []

    for entry in gold_data:
        text = entry["text"]
        gold = {(g["start"], g["end"], g["label"]) for g in entry["gold"]}
        pred = {
            (e["start"], e["end"], e["label"])
            for e in extract_entities(text)
            if e["label"] in CLINICAL_LABELS
        }
        for key in pred & gold:
            tp += 1
            por_label[key[2]][0] += 1
        for key in pred - gold:
            fp += 1
            por_label[key[2]][1] += 1
            detalles_fp.append((entry["id"], key[2], text[key[0]:key[1]]))
        for key in gold - pred:
            fn += 1
            por_label[key[2]][2] += 1
            detalles_fn.append((entry["id"], key[2], text[key[0]:key[1]]))

    p, r, f = prf(tp, fp, fn)
    print("=== F1 NER (span estricto: inicio + fin + etiqueta) ===")
    print(f"TP={tp}  FP={fp}  FN={fn}")
    print(f"Precision = {tp}/{tp + fp} = {p:.1%}")
    print(f"Recall    = {tp}/{tp + fn} = {r:.1%}")
    print(f"F1-score  = {f:.3f}  ({f:.1%})")

    print("\nPor etiqueta:")
    print(f"{'ETIQUETA':<12} {'P':>7} {'R':>7} {'F1':>7}   TP/FP/FN")
    for label in CLINICAL_LABELS:
        ltp, lfp, lfn = por_label[label]
        lp, lr, lf = prf(ltp, lfp, lfn)
        print(f"{label:<12} {lp:>7.1%} {lr:>7.1%} {lf:>7.3f}   {ltp}/{lfp}/{lfn}")

    if detalles_fp:
        print("\nFalsos positivos (predicho, no en gold):")
        for id_, label, span in detalles_fp:
            print(f"  [{id_}] {label}: {span!r}")
    if detalles_fn:
        print("\nFalsos negativos (en gold, no predicho):")
        for id_, label, span in detalles_fn:
            print(f"  [{id_}] {label}: {span!r}")

    print(f"\nCorpus: {len(gold_data)} textos, "
          f"{sum(len(e['gold']) for e in gold_data)} entidades anotadas")


if __name__ == "__main__":
    main()
