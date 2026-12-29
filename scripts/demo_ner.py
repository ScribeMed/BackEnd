"""Prueba rapida del pipeline NER (Sprint 3)."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

logging.basicConfig(level=logging.WARNING)

from ai.ner.extractor import extract_entities, get_nlp

nlp = get_nlp()
print("pipes:", nlp.pipe_names)

text = (
    "Hola doctor, el paciente refiere dolor de cabeza desde hace tres dias, "
    "tiene nausea y fiebre alta. Alergico a la penicilina. "
    "Diagnostico: gastritis. Tratamiento con omeprazol 20mg. "
    "El señor Juan Perez tiene hipertension arterial."
)

entities = extract_entities(text)
print(f"entidades: {len(entities)}")
for e in entities:
    print(f"  {e['label']:12} {e['text']!r} [{e['start']}:{e['end']}]")
