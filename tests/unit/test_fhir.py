"""Tests unitarios del mapeo FHIR R4 (Sprint 4)."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai.fhir.mapper import HistoriaClinica, build_bundle, summarize
from ai.llm.client import extract_json

PACIENTE = {
    "id": 7,
    "first_name": "Maria",
    "last_name": "Garcia",
    "dni": "12345678",
    "birth_date": date(1985, 4, 12),
    "sex": "F",
}


def _historia(**overrides) -> HistoriaClinica:
    base = dict(
        motivo_consulta="Cefalea y fiebre de 3 dias",
        sintomas=["cefalea", "fiebre"],
        antecedentes=["hipertension"],
        examen_fisico="PA 140/90 mmHg",
        diagnostico="Infeccion viral aguda",
        tratamiento="Paracetamol 500 mg cada 6 h",
        seguimiento="Control en 48 horas",
        alergias=["Penicilina"],
    )
    base.update(overrides)
    return HistoriaClinica(**base)


def test_bundle_has_five_resource_types():
    bundle = build_bundle(
        historia=_historia(),
        patient=PACIENTE,
        medico_id=3,
        consulta_id=12,
        fecha="2026-12-19",
    )
    counts = summarize(bundle)
    assert bundle["resourceType"] == "Bundle"
    assert counts["Patient"] == 1
    assert counts["Condition"] >= 1
    assert counts["MedicationRequest"] >= 1
    assert counts["Observation"] >= 1
    assert counts["AllergyIntolerance"] == 1


def test_patient_mapping():
    bundle = build_bundle(
        historia=_historia(),
        patient=PACIENTE,
        medico_id=3,
        consulta_id=12,
        fecha="2026-12-19",
    )
    patient = bundle["entry"][0]["resource"]
    assert patient["resourceType"] == "Patient"
    assert patient["id"] == "patient-7"
    assert patient["gender"] == "female"
    assert patient["birthDate"] == "1985-04-12"
    assert patient["name"][0]["family"] == "Garcia"
    assert patient["name"][0]["given"] == ["Maria"]


def test_multiple_diagnoses_split():
    historia = _historia(diagnostico="Hipertension; Cefalea tensional")
    bundle = build_bundle(
        historia=historia,
        patient=PACIENTE,
        medico_id=1,
        consulta_id=1,
        fecha="2026-12-19",
    )
    conditions = [
        e["resource"]
        for e in bundle["entry"]
        if e["resource"]["resourceType"] == "Condition"
    ]
    assert len(conditions) == 2
    texts = {c["code"]["text"] for c in conditions}
    assert texts == {"Hipertension", "Cefalea tensional"}


def test_allergy_criticality():
    bundle = build_bundle(
        historia=_historia(alergias=["Anafilaxia a penicilina", "Mani"]),
        patient=PACIENTE,
        medico_id=1,
        consulta_id=1,
        fecha="2026-12-19",
    )
    allergies = [
        e["resource"]
        for e in bundle["entry"]
        if e["resource"]["resourceType"] == "AllergyIntolerance"
    ]
    assert len(allergies) == 2
    crits = {a["code"]["text"]: a["criticality"] for a in allergies}
    assert crits["Anafilaxia a penicilina"] == "high"
    assert crits["Mani"] == "low"


def test_empty_historia_produces_minimal_bundle():
    historia = HistoriaClinica(motivo_consulta="Consulta general")
    bundle = build_bundle(
        historia=historia,
        patient=PACIENTE,
        medico_id=1,
        consulta_id=1,
        fecha="2026-12-19",
    )
    counts = summarize(bundle)
    assert counts["Patient"] == 1
    assert "Condition" not in counts
    assert "MedicationRequest" not in counts
    assert "AllergyIntolerance" not in counts


def test_references_point_to_existing_resources():
    """subject/patient deben resolver dentro del bundle.

    requester (Practitioner) y encounter (Encounter) son referencias
    externas validas en FHIR: el Bundle no necesita contenerlas.
    """
    bundle = build_bundle(
        historia=_historia(),
        patient=PACIENTE,
        medico_id=3,
        consulta_id=12,
        fecha="2026-12-19",
    )
    ids = {e["resource"]["id"] for e in bundle["entry"]}
    for entry in bundle["entry"]:
        res = entry["resource"]
        # Referencias internas obligatorias
        for key in ("subject", "patient"):
            ref = res.get(key, {}).get("reference")
            if ref:
                assert ref.split("/")[1] in ids, f"referencia rota: {ref}"
        # Referencias externas: formato correcto aunque no esten en el bundle
        for key in ("requester", "encounter"):
            ref = res.get(key, {}).get("reference")
            if ref:
                rtype, rid = ref.split("/")
                assert rtype in ("Practitioner", "Encounter")
                assert rid.startswith(("practitioner-", "encounter-"))


def test_extract_json_robust():
    """El LLM puede envolver el JSON en bloques markdown."""
    raw = '```json\n{"motivo": "dolor", "sintomas": ["fiebre"]}\n```'
    data = extract_json(raw)
    assert data["motivo"] == "dolor"

    raw2 = 'Claro, aqui esta: {"a": 1} espero que sirva'
    assert extract_json(raw2) == {"a": 1}
