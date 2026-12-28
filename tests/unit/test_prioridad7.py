"""Prioridad 7: re-auditoria Spec (M1/M2/M3, HU10, HU12, HU17).

- M1/M2: metricas de la Tabla 10 (completitud del registro y tasa de
  correccion medica) en GET /admin/metricas.
- M3/R01: el medico corrige la transcripcion antes de guardar
  (PATCH /consultas/{id}/transcripcion).
- HU17: el endpoint registra la aceptacion del consentimiento (esc.1).
- HU10 esc.2: respuesta del LLM en parrafo unico -> "Resumen Clinico".
"""

import json
import uuid

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def _register(role: str = "medico") -> dict[str, str]:
    from helpers import registrar

    return registrar(role)[1]


def _patient(headers: dict[str, str]) -> int:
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
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _consulta(headers: dict[str, str], consentimiento: bool = True) -> int:
    r = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": _patient(headers), "consentimiento": consentimiento},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── M3 / R01: correccion de la transcripcion por el medico ─────────


def test_r01_medico_corrige_la_transcripcion():
    medico = _register("medico")
    consulta_id = _consulta(medico)

    r = client.patch(
        f"/api/v1/consultas/{consulta_id}/transcripcion",
        headers=medico,
        json={"transcription": "Paciente refiere cefalea desde hace 3 dias."},
    )
    assert r.status_code == 200, r.text
    assert r.json()["transcription"].startswith("Paciente refiere cefalea")
    # Sin voz humana quedo pendiente (HU03); la correccion manual habilita
    # la generacion de la historia.
    assert r.json()["status"] == "transcrita"


def test_r01_transcripcion_vacia_rechazada():
    medico = _register("medico")
    consulta_id = _consulta(medico)

    r = client.patch(
        f"/api/v1/consultas/{consulta_id}/transcripcion",
        headers=medico,
        json={"transcription": "   "},
    )
    assert r.status_code == 400, r.text
    assert "no puede quedar vacía" in r.json()["detail"]


def test_r01_transcripcion_inexistente_y_anonimo():
    medico = _register("medico")

    r_404 = client.patch(
        "/api/v1/consultas/99999999/transcripcion",
        headers=medico,
        json={"transcription": "texto"},
    )
    assert r_404.status_code == 404

    consulta_id = _consulta(medico)
    r_anon = client.patch(
        f"/api/v1/consultas/{consulta_id}/transcripcion",
        json={"transcription": "texto"},
    )
    assert r_anon.status_code == 401


# ── HU17: registro de la aceptacion del consentimiento ─────────────


def test_hu17_endpoint_registra_el_consentimiento():
    medico = _register("medico")
    consulta_id = _consulta(medico, consentimiento=False)

    r = client.patch(
        f"/api/v1/consultas/{consulta_id}",
        headers=medico,
        json={"consentimiento": True},
    )
    assert r.status_code == 200, r.text
    assert r.json()["consentimiento"] is True

    r_get = client.get(f"/api/v1/consultas/{consulta_id}", headers=medico)
    assert r_get.json()["consentimiento"] is True

    r_404 = client.patch(
        "/api/v1/consultas/99999999",
        headers=medico,
        json={"consentimiento": True},
    )
    assert r_404.status_code == 404


def test_hu17_enfermeria_no_registra_consentimiento():
    medico = _register("medico")
    enfermeria = _register("enfermeria")
    consulta_id = _consulta(medico, consentimiento=False)

    r = client.patch(
        f"/api/v1/consultas/{consulta_id}",
        headers=enfermeria,
        json={"consentimiento": True},
    )
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


# ── M1/M2: metricas de la Tabla 10 ──────────────────────────────────


def test_m1_m2_metricas_de_calidad_en_el_panel():
    from helpers import admin_headers

    # Historia de referencia con todos los campos clinicos completos
    medico = _register("medico")
    consulta_id = _consulta(medico)
    from core.database import SessionLocal
    from models.historia import Historia

    db = SessionLocal()
    try:
        db.add(
            Historia(
                consulta_id=consulta_id,
                contenido={
                    "motivo_consulta": "Cefalea",
                    "sintomas": ["cefalea"],
                    "antecedentes": [],
                    "examen_fisico": "TA 120/80",
                    "diagnostico": "Cefalea tensional",
                    "tratamiento": "Paracetamol 500 mg",
                    "seguimiento": "Control en 7 dias",
                    "alergias": [],
                    "dudas": [],
                },
                status="borrador",
            )
        )
        db.commit()
    finally:
        db.close()

    r = client.get("/api/v1/admin/metricas", headers=admin_headers())
    assert r.status_code == 200, r.text
    calidad = r.json()["calidad"]

    # M1: completitud entre 0 y 100 sobre los campos obligatorios
    assert calidad["campos_obligatorios_evaluados"] >= 3
    assert calidad["completitud_registro_pct"] is not None
    assert 0.0 <= calidad["completitud_registro_pct"] <= 100.0

    # M2: denominador = campos clinicos con valor (la historia insertada
    # aporta 6) y tasa coherente con el numerador del periodo.
    assert calidad["campos_generados_ia"] >= 6
    tasa = calidad["tasa_correccion_pct"]
    assert tasa is None or tasa >= 0.0


# ── HU10 esc.2: parrafo unico en vez de JSON de secciones ───────────


def test_hu10_respuesta_en_parrafo_se_guarda_como_resumen(monkeypatch):
    """El LLM responde en parrafo -> contenido {'resumen': texto} (HU10)."""
    from helpers import registrar

    medico = registrar("medico")[1]
    consulta_id = _consulta(medico)

    # Habilita la generacion con una transcripcion manual (R01)
    r = client.patch(
        f"/api/v1/consultas/{consulta_id}/transcripcion",
        headers=medico,
        json={"transcription": "Buenos dias doctor, tengo dolor de cabeza."},
    )
    assert r.status_code == 200, r.text

    parrafo = (
        "El paciente refiere cefalea desde hace tres dias, sin otros "
        "sintomas asociados. Se indica analgesia y control."
    )
    monkeypatch.setattr(
        "ai.pipeline.generate.generate", lambda prompt, system: parrafo
    )

    r_gen = client.post(
        f"/api/v1/consultas/{consulta_id}/historia", headers=medico
    )
    assert r_gen.status_code == 200, r_gen.text
    body = r_gen.json()
    assert body["contenido"] == {"resumen": parrafo}
    assert body["fhir"] == {}
    assert body["status"] == "borrador"

    # La consulta no queda estructurada (no hay secciones) y la vista
    # mostrara "Resumen Clinico" con el aviso HU10.
    r_con = client.get(f"/api/v1/consultas/{consulta_id}", headers=medico)
    assert r_con.json()["status"] == "transcrita"


def test_hu10_respuesta_valida_genera_la_estructura(monkeypatch):
    """Control: con JSON valido el pipeline sigue igual que siempre."""
    from helpers import registrar

    medico = registrar("medico")[1]
    consulta_id = _consulta(medico)
    client.patch(
        f"/api/v1/consultas/{consulta_id}/transcripcion",
        headers=medico,
        json={"transcription": "Paciente con dolor de garganta."},
    )

    payload = {
        "motivo_consulta": "Dolor de garganta",
        "sintomas": ["odinofagia"],
        "antecedentes": [],
        "examen_fisico": "Eritema faringeo",
        "diagnostico": "Faringitis aguda",
        "tratamiento": "Paracetamol",
        "seguimiento": "Control en 5 dias",
        "alergias": [],
        "dudas": [],
    }
    monkeypatch.setattr(
        "ai.pipeline.generate.generate", lambda prompt, system: json.dumps(payload)
    )

    r = client.post(f"/api/v1/consultas/{consulta_id}/historia", headers=medico)
    assert r.status_code == 200, r.text
    assert r.json()["contenido"]["motivo_consulta"] == "Dolor de garganta"
    assert r.json()["fhir"].get("resourceType") == "Bundle"

    r_con = client.get(f"/api/v1/consultas/{consulta_id}", headers=medico)
    assert r_con.json()["status"] == "estructurada"
