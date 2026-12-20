"""Tests de guardado definitivo: HU20 (campos obligatorios) y HU21 (secciones).

Usan TestClient contra la app real, igual que test_auth_roles.py.
El contenido de la historia se siembra directamente en la BD porque la
generacion real depende del LLM.
"""

import uuid

from fastapi.testclient import TestClient

from api.main import app
from core.database import SessionLocal
from models.historia import Historia

client = TestClient(app)

PWD = "clave12345"

CONTENIDO_OK = {
    "motivo_consulta": "Cefalea y mareo desde hace una semana",
    "sintomas": ["cefalea", "mareo"],
    "antecedentes": ["hipertension en padre"],
    "examen_fisico": "PA 160/100 mmHg",
    "diagnostico": "Hipertension no controlada",
    "tratamiento": "Losartan 50 mg cada 24 horas",
    "seguimiento": "Control en 2 semanas",
    "alergias": ["penicilina"],
}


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


def _historia(headers: dict[str, str], contenido: dict) -> int:
    """Crea paciente + consulta + historia y siembra su contenido."""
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
    patient_id = r.json()["id"]

    r = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": patient_id, "consentimiento": True},
    )
    assert r.status_code == 201, r.text
    consulta_id = r.json()["id"]

    r = client.post(
        "/api/v1/historias",
        headers=headers,
        json={"consulta_id": consulta_id},
    )
    assert r.status_code == 201, r.text
    historia_id = r.json()["id"]

    db = SessionLocal()
    try:
        historia = db.get(Historia, historia_id)
        historia.contenido = contenido
        db.commit()
    finally:
        db.close()
    return historia_id


def _confirmar(historia_id: int, headers: dict[str, str], secciones: dict) -> dict:
    return client.post(
        f"/api/v1/historias/{historia_id}/confirmar",
        headers=headers,
        json={"secciones": secciones},
    )


SECCIONES_OK = {"anamnesis": True, "diagnostico": True, "tratamiento": True}


# ── HU21: secciones revisadas ─────────────────────────────────────


def test_hu21_bloquea_sin_secciones_revisadas():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _confirmar(historia_id, headers, {"anamnesis": True})
    assert r.status_code == 400
    assert r.json()["detail"] == "Debe revisar todas las secciones antes de guardar"


def test_hu21_enfermeria_no_puede_confirmar():
    headers = _register("enfermeria")
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _confirmar(historia_id, headers, SECCIONES_OK)
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


# ── HU20: campos obligatorios ─────────────────────────────────────


def test_hu20_bloquea_con_diagnostico_vacio():
    headers = _register()
    contenido = dict(CONTENIDO_OK, diagnostico="")
    historia_id = _historia(headers, contenido)

    r = _confirmar(historia_id, headers, SECCIONES_OK)
    assert r.status_code == 400
    assert r.json()["detail"] == "Campos pendientes: diagnostico"


def test_hu20_alerta_lista_varios_campos_pendientes():
    headers = _register()
    contenido = dict(CONTENIDO_OK, diagnostico="", tratamiento="   ")
    historia_id = _historia(headers, contenido)

    r = _confirmar(historia_id, headers, SECCIONES_OK)
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert detail.startswith("Campos pendientes:")
    assert "diagnostico" in detail
    assert "tratamiento" in detail


# ── Escenario feliz (HU20 + HU21) ─────────────────────────────────


def test_confirmar_exitoso_cambia_estado():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _confirmar(historia_id, headers, SECCIONES_OK)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "confirmada"
    assert body["secciones_revisadas"] == SECCIONES_OK
