"""Genera y edita gold.json para la metrica F1 del NER (OE4 - tesis).

El gold standard se construye PRECARGANDO las predicciones del sistema y
dejando que el revisor corrija (borra falsos positivos, anade faltantes,
cambia etiquetas).

Uso (desde BackEnd/):
  python scripts/ner/annotate.py                       # (re)genera gold.json con predicciones
  python scripts/ner/annotate.py --check               # valida offsets y coherencia
  python scripts/ner/annotate.py --add <id> "<literal>" <LABEL>
  python scripts/ner/annotate.py --remove <id> "<literal>"

Etiquetas clinicas validas: SYMPTOM | CONDITION | MEDICATION | ALLERGY
(SECTION y las entidades estadisticas de spaCy quedan fuera de la metrica).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai.ner.extractor import extract_entities  # noqa: E402

ROOT = Path(__file__).resolve().parent
CORPUS = ROOT / "corpus.json"
GOLD = ROOT / "gold.json"
CLINICAL_LABELS = {"SYMPTOM", "CONDITION", "MEDICATION", "ALLERGY"}


def load_corpus() -> list[dict]:
    return json.loads(CORPUS.read_text(encoding="utf-8"))


def load_gold() -> dict[str, list[dict]]:
    return {e["id"]: e["gold"] for e in json.loads(GOLD.read_text(encoding="utf-8"))}


def save_gold(data: list[dict]) -> None:
    GOLD.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def generate() -> None:
    """Precarga las predicciones del sistema como gold inicial."""
    data = []
    for item in load_corpus():
        preds = [
            e for e in extract_entities(item["text"]) if e["label"] in CLINICAL_LABELS
        ]
        gold = [
            {"start": e["start"], "end": e["end"], "label": e["label"],
             "text": item["text"][e["start"]:e["end"]]}
            for e in preds
        ]
        data.append({"id": item["id"], "fuente": item["fuente"],
                     "text": item["text"], "gold": gold})
        print(f"{item['id']}: {len(gold)} entidades precargadas (revisar)")
    save_gold(data)
    print(f"\nGold generado en {GOLD}")
    print("Revisa cada entrada: borra falsos positivos, anade faltantes con --add,")
    print("corrige etiquetas editando el campo label. Luego: --check y measure_f1.py")


def check() -> None:
    """Valida que cada entrada sea coherente con el texto."""
    corpus = {c["id"]: c["text"] for c in load_corpus()}
    errors = 0
    for entry in json.loads(GOLD.read_text(encoding="utf-8")):
        text = corpus.get(entry["id"])
        if text is None:
            print(f"[ERROR] {entry['id']}: no existe en corpus.json")
            errors += 1
            continue
        spans = []
        for g in entry["gold"]:
            ok = True
            if text[g["start"]:g["end"]] != g["text"]:
                print(f"[ERROR] {entry['id']} @{g['start']}: offsets no coinciden "
                      f"(esperado {g['text']!r}, real {text[g['start']:g['end']]!r})")
                errors += 1
                ok = False
            if g["label"] not in CLINICAL_LABELS:
                print(f"[ERROR] {entry['id']} {g['text']!r}: etiqueta {g['label']} "
                      f"no valida (validas: {sorted(CLINICAL_LABELS)})")
                errors += 1
                ok = False
            if ok:
                spans.append((g["start"], g["end"]))
        spans.sort()
        for (a1, a2), (b1, b2) in zip(spans, spans[1:]):
            if b1 < a2:
                print(f"[ERROR] {entry['id']}: entidades solapadas "
                      f"[{a1},{a2}) y [{b1},{b2})")
                errors += 1
    if errors:
        raise SystemExit(f"\n{errors} problema(s) encontrados")
    print("gold.json OK: offsets coherentes, etiquetas validas, sin solapamientos")


def _find_entry(text: str, literal: str) -> tuple[int, int]:
    pos = text.lower().find(literal.lower())
    if pos < 0:
        raise SystemExit(f"No se encontro {literal!r} en el texto")
    if text.lower().find(literal.lower(), pos + 1) >= 0:
        raise SystemExit(f"{literal!r} aparece mas de una vez; usa --add con mas contexto")
    return pos, pos + len(literal)


def add(id_: str, literal: str, label: str) -> None:
    if label not in CLINICAL_LABELS:
        raise SystemExit(f"Etiqueta {label} no valida: {sorted(CLINICAL_LABELS)}")
    corpus = {c["id"]: c["text"] for c in load_corpus()}
    if id_ not in corpus:
        raise SystemExit(f"Id {id_!r} no existe en corpus.json")
    data = json.loads(GOLD.read_text(encoding="utf-8"))
    entry = next((e for e in data if e["id"] == id_), None)
    if entry is None:
        raise SystemExit(f"Id {id_!r} no esta en gold.json")
    start, end = _find_entry(corpus[id_], literal)
    if any(g["start"] == start and g["end"] == end for g in entry["gold"]):
        raise SystemExit("La entidad ya existe en esa posicion")
    entry["gold"].append({"start": start, "end": end, "label": label,
                          "text": corpus[id_][start:end]})
    entry["gold"].sort(key=lambda g: g["start"])
    save_gold(data)
    print(f"Anadida {label} {literal!r} @{start} en {id_}")


def remove(id_: str, literal: str) -> None:
    data = json.loads(GOLD.read_text(encoding="utf-8"))
    entry = next((e for e in data if e["id"] == id_), None)
    if entry is None:
        raise SystemExit(f"Id {id_!r} no esta en gold.json")
    antes = len(entry["gold"])
    entry["gold"] = [
        g for g in entry["gold"] if g["text"].lower() != literal.lower()
    ]
    if len(entry["gold"]) == antes:
        raise SystemExit(f"No habia entidad {literal!r} en {id_}")
    save_gold(data)
    print(f"Eliminada {literal!r} de {id_} (quedan {len(entry['gold'])})")


def main() -> None:
    args = sys.argv[1:]
    if not args:
        generate()
    elif args[0] == "--check":
        check()
    elif args[0] == "--add" and len(args) == 4:
        add(args[1], args[2], args[3])
    elif args[0] == "--remove" and len(args) == 3:
        remove(args[1], args[2])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
