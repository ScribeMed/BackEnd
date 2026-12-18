"""Tests unitarios del pipeline NER (Sprint 3)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai.ner.extractor import extract_entities


def test_extract_basic_entities():
    text = "Refiere dolor de cabeza y fiebre. Alergico a la penicilina."
    entities = extract_entities(text)
    labels = {e["label"] for e in entities}
    texts = {e["text"].lower() for e in entities}
    assert "dolor de cabeza" in texts
    assert "fiebre" in texts
    assert "SYMPTOM" in labels


def test_extract_medication_and_condition():
    text = "Diagnostico: gastritis. Tratamiento con omeprazol."
    entities = extract_entities(text)
    texts = {e["text"].lower() for e in entities}
    labels = {e["label"] for e in entities}
    assert "gastritis" in texts
    assert "omeprazol" in texts
    assert "CONDITION" in labels
    assert "MEDICATION" in labels


def test_accented_terms_matched():
    """Whisper produce texto con tildes: deben coincidir igual."""
    text = "Tiene hipertensión arterial y está alérgico a la penicilina."
    entities = extract_entities(text)
    texts = {e["text"].lower() for e in entities}
    assert "hipertensión arterial" in texts
    assert "alérgico a" in texts


def test_empty_text():
    assert extract_entities("") == []
    assert extract_entities("   ") == []


def test_positions_are_valid():
    text = "El paciente refiere náuseas y vómitos desde ayer."
    entities = extract_entities(text)
    assert entities
    for e in entities:
        assert 0 <= e["start"] < e["end"] <= len(text)
        assert text[e["start"] : e["end"]] == e["text"]
