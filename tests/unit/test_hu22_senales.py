"""Tests de las 3 senales de baja confianza: HU22 (EP-03).

Senal 1: confianza ASR (columna consultas.confianza_asr).
Senal 2: campo "dudas" del LLM para revision manual.
Senal 3: confianza por origen de cada entidad del NER.
"""

import uuid
from datetime import date

from fastapi.testclient import TestClient

from ai.fhir.mapper import HistoriaClinica, build_bundle
from ai.ner.extractor import extract_entities
from api.main import app
from core.database import SessionLocal
from models.historia import Historia

client = TestClient(app)

PWD = "clave12345"


def _register(role: str = "medico") -> dict[str, str]:
    username = f"t_{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "full_name": "Usuario Test",
            "password": PWD,
            "role": role,
        },
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# ── Senal 3: confianza por origen de la entidad ───────────────────


def test_hu22_toda_entidad_tiene_confianza():
    texto = "Paciente con dolor de cabeza, toma losartan 50 mg."
    ents = extract_entities(texto)
    assert ents, "deberia detectar al menos una entidad"
    for e in ents:
        assert e["confianza"] in ("alta", "baja"), e


def test_hu22_entidades_de_reglas_son_alta():
    # Los medicamentos y categorias de vocabulario vienen de reglas medspacy
    texto = "Alergia a la penicilina. Indicado amoxicilina 500 mg."
    ents = extract_entities(texto)
    reglas = [
        e for e in ents if e["label"] in ("MEDICATION", "ALLERGY")
    ]
    assert reglas, "deberia detectar medicamento/alergia por reglas"
    assert all(e["confianza"] == "alta" for e in reglas)


# ── Senal 2: campo dudas del LLM ──────────────────────────────────


def test_hu22_historia_valida_campo_dudas():
    hc = HistoriaClinica.model_validate(
        {
            "motivo_consulta": "Cefalea",
            "diagnostico": "Cefalea tensional",
            "tratamiento": "Analgesico oral",
            "dudas": ["nombre del medicamento poco claro"],
        }
    )
    assert hc.dudas == ["nombre del medicamento poco claro"]


def test_hu22_dudas_no_van_al_bundle_fhir():
    # HU22: las dudas se guardan solo en contenido, nunca en FHIR
    hc = HistoriaClinica.model_validate(
        {
            "motivo_consulta": "Cefalea",
            "diagnostico": "Cefalea tensional",
            "tratamiento": "Analgesico oral",
            "dudas": ["dosa difusa en la transcripcion"],
        }
    )
    bundle = build_bundle(
        historia=hc,
        patient={
            "id": 1,
            "first_name": "Test",
            "last_name": "Paciente",
            "dni": "12345678",
            "birth_date": date(1990, 1, 1),
            "sex": "F",
        },
        medico_id=1,
        consulta_id=1,
        fecha="2026-01-01",
    )
    assert "dudas" not in str(bundle)


def test_hu22_dudas_visibles_en_el_endpoint():
    headers = _register()
    r = client.post(
        "/api/v1/pacientes",
        headers=headers,
        json={
            "first_name": "Test",
            "last_name": "Paciente",
            "dni": uuid.uuid4().hex[:8],
            "birth_date": "1990-01-01",
            "sex": "F",
        },
    )
    patient_id = r.json()["id"]
    r = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": patient_id, "consentimiento": True},
    )
    consulta_id = r.json()["id"]
    r = client.post(
        "/api/v1/historias",
        headers=headers,
        json={"consulta_id": consulta_id},
    )
    historia_id = r.json()["id"]

    db = SessionLocal()
    try:
        historia = db.get(Historia, historia_id)
        historia.contenido = {
            "motivo_consulta": "Cefalea",
            "diagnostico": "Cefalea tensional",
            "tratamiento": "Analgesico oral",
            "dudas": ["frecuencia cardiaca ambigua"],
        }
        db.commit()
    finally:
        db.close()

    r = client.get(f"/api/v1/consultas/{consulta_id}/historia", headers=headers)
    assert r.status_code == 200
    assert r.json()["contenido"]["dudas"] == ["frecuencia cardiaca ambigua"]


# ── Senal 1: confianza ASR en la respuesta de la consulta ─────────


def test_hu22_consulta_expone_confianza_asr():
    headers = _register()
    r = client.post(
        "/api/v1/pacientes",
        headers=headers,
        json={
            "first_name": "Test",
            "last_name": "Paciente",
            "dni": uuid.uuid4().hex[:8],
            "birth_date": "1990-01-01",
            "sex": "M",
        },
    )
    patient_id = r.json()["id"]
    r = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": patient_id, "consentimiento": True},
    )
    assert r.status_code == 201
    consulta_id = r.json()["id"]
    # sin audio todavia: confianza_asr es null
    assert r.json()["confianza_asr"] is None

    r = client.get(f"/api/v1/consultas/{consulta_id}", headers=headers)
    assert r.status_code == 200
    assert "confianza_asr" in r.json()


# ── HU11 + HU22: editar un campo preserva las dudas ───────────────


def test_hu11_editar_preserva_dudas():
    headers = _register()
    r = client.post(
        "/api/v1/pacientes",
        headers=headers,
        json={
            "first_name": "Test",
            "last_name": "Paciente",
            "dni": uuid.uuid4().hex[:8],
            "birth_date": "1990-01-01",
            "sex": "F",
        },
    )
    patient_id = r.json()["id"]
    r = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": patient_id, "consentimiento": True},
    )
    consulta_id = r.json()["id"]
    r = client.post(
        "/api/v1/historias",
        headers=headers,
        json={"consulta_id": consulta_id},
    )
    historia_id = r.json()["id"]

    db = SessionLocal()
    try:
        historia = db.get(Historia, historia_id)
        historia.contenido = {
            "motivo_consulta": "Cefalea",
            "diagnostico": "Cefalea tensional",
            "tratamiento": "Analgesico oral",
            "dudas": ["medicamento ambiguo"],
        }
        db.commit()
    finally:
        db.close()

    r = client.put(
        f"/api/v1/historias/{historia_id}/contenido",
        headers=headers,
        json={"campos": {"motivo_consulta": "Cefalea frontal"}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["contenido"]["dudas"] == ["medicamento ambiguo"]
