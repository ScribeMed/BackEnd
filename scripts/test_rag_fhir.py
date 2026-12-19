"""Prueba del almacen RAG + mapeo FHIR (Sprint 4)."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai.fhir.mapper import HistoriaClinica, build_bundle, summarize
from ai.rag import store as rag

# --- RAG ---
print("== RAG ==")
for q in (
    "hipertension presion alta dolor de cabeza",
    "alergia penicilina",
    "gastritis ardores estomago",
):
    hits = rag.retrieve(q)
    print(f"query: {q!r}")
    for h in hits:
        print(f"   {h['score']:.3f} [{h['type']}] {h['title']}")
    print()

# --- FHIR ---
print("== FHIR ==")
historia = HistoriaClinica(
    motivo_consulta="Control de presion arterial, 1 semana",
    sintomas=["cefalea matutina", "mareos"],
    antecedentes=["hipertension en tratamiento con losartan", "padre hipertenso"],
    examen_fisico="PA 160/100 mmHg, sin focalizacion neurologica",
    diagnostico="Hipertension arterial esencial no controlada",
    tratamiento="Losartan 50 mg cada 24 h; dieta baja en sodio",
    seguimiento="Control en 15 dias",
    alergias=["Penicilina"],
)

bundle = build_bundle(
    historia=historia,
    patient={
        "id": 1,
        "first_name": "Maria",
        "last_name": "Garcia",
        "dni": "12345678",
        "birth_date": date(1985, 4, 12),
        "sex": "F",
    },
    medico_id=1,
    consulta_id=1,
    fecha="2026-12-18",
)

print("summary:", summarize(bundle))
for e in bundle["entry"]:
    r = e["resource"]
    label = r.get("code", r.get("medicationCodeableConcept", {})).get("text") or r.get(
        "name", [{}]
    )[0].get("family", "")
    print(f"  {r['resourceType']:22} {r['id']:24} {label}")

# Validacion rapida: referencias internas
refs = {
    e["resource"]["id"] for e in bundle["entry"]
}
print("recursos:", len(refs))
assert summarize(bundle)["Patient"] == 1
assert summarize(bundle)["Condition"] == 1
assert summarize(bundle)["MedicationRequest"] == 2
assert summarize(bundle)["AllergyIntolerance"] == 1
print("OK")
