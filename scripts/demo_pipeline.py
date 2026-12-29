"""Prueba E2E del pipeline: transcripcion -> NER -> RAG -> LLM -> FHIR."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai.ner.extractor import extract_entities
from ai.pipeline.generate import generate_fhir_bundle, generate_historia
from ai.rag import store as rag

TRANSCRIPCION = (
    "Buenos dias doctor, vengo porque hace una semana me mide la presion alta, "
    "me salio 160 sobre 100. Me duele un poco la cabeza por las mananas y tengo mareos. "
    "Tomo losartan de 50 mg pero a veces se me olvida. Mi padre era hipertenso. "
    "Ademas soy alergico a la penicilina, me salen ronchas. "
    "No tomo alcohol ni fumo. Esta semana he dormido mal."
)

PACIENTE = {
    "id": 1,
    "first_name": "Maria",
    "last_name": "Garcia",
    "dni": "12345678",
    "birth_date": __import__("datetime").date(1985, 4, 12),
    "sex": "F",
}

print("== NER ==")
entities = extract_entities(TRANSCRIPCION)
for e in entities:
    print(f"   {e['label']:11} {e['text']}")

print("\n== RAG ==")
for h in rag.retrieve(f"transcripcion: {TRANSCRIPCION}"):
    print(f"   {h['score']:.3f} [{h['type']}] {h['title']}")

print("\n== LLM (puede tardar 1-3 min) ==")
start = time.time()
historia, fragmentos = generate_historia(
    transcripcion=TRANSCRIPCION, paciente=PACIENTE, entities=entities
)
elapsed = time.time() - start
print(f"   tiempo LLM: {elapsed:.1f}s")
print("\n--- HISTORIA CLINICA ---")
for campo, valor in historia.model_dump().items():
    print(f"   {campo}: {valor}")

print("\n== FHIR ==")
bundle, summary = generate_fhir_bundle(
    historia=historia,
    paciente=PACIENTE,
    medico_id=1,
    consulta_id=1,
    fecha="2026-12-18",
)
print("   summary:", summary)
for e in bundle["entry"]:
    print("   ", e["resource"]["resourceType"], e["resource"]["id"])

# Validaciones basicas
assert historia.motivo_consulta, "motivo_consulta vacio"
assert historia.diagnostico, "diagnostico vacio"
assert summary.get("Patient") == 1
assert summary.get("Condition", 0) >= 1
assert "AllergyIntolerance" in summary, "falta AllergyIntolerance"
print("\nOK: pipeline completo funcionando")
