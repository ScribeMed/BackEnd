"""Tests de edicion por campo de la vista de historia: HU11 (EP-03).

Usan TestClient contra la app real, igual que test_confirmar_historia.py.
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


def _historia(
    headers: dict[str, str],
    contenido: dict,
    secciones: dict | None = None,
) -> int:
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
        if secciones:
            historia.secciones_revisadas = secciones
        db.commit()
    finally:
        db.close()
    return historia_id


def _editar(historia_id: int, headers: dict[str, str], campos: dict):
    return client.put(
        f"/api/v1/historias/{historia_id}/contenido",
        headers=headers,
        json={"campos": campos},
    )


SECCIONES_OK = {"anamnesis": True, "diagnostico": True, "tratamiento": True}


# ── Escenario feliz HU11: editar y aplicar ─────────────────────────


def test_hu11_editar_campo_con_aplicar():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _editar(historia_id, headers, {"motivo_consulta": "Dolor lumbar irradiado"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["contenido"]["motivo_consulta"] == "Dolor lumbar irradiado"
    assert body["status"] == "revision"
    # el Bundle FHIR se reconstruyo junto con el contenido
    assert body["fhir"]["resourceType"] == "Bundle"
    assert body["fhir"]["entry"]


def test_hu11_editar_lista_de_campos():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _editar(historia_id, headers, {"sintomas": ["cefalea", "nauseas"]})
    assert r.status_code == 200, r.text
    assert r.json()["contenido"]["sintomas"] == ["cefalea", "nauseas"]


def test_hu11_registra_delta_en_auditoria():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _editar(historia_id, headers, {"diagnostico": "Cefalea tensional"})
    assert r.status_code == 200, r.text

    r = client.get(f"/api/v1/historias/{historia_id}/audit", headers=headers)
    assert r.status_code == 200
    entradas = r.json()
    assert len(entradas) == 1
    delta = entradas[0]["diff"]
    assert "diagnostico" in delta
    assert delta["diagnostico"]["antes"] == "Hipertension no controlada"
    assert delta["diagnostico"]["despues"] == "Cefalea tensional"


# ── HU11 escenario 2: campos obligatorios en blanco ────────────────


def test_hu11_bloquea_diagnostico_en_blanco():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _editar(historia_id, headers, {"diagnostico": "   "})
    assert r.status_code == 400
    assert r.json()["detail"] == "El campo Diagnóstico no puede estar en blanco"


def test_hu11_bloquea_tratamiento_vacio():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _editar(historia_id, headers, {"tratamiento": ""})
    assert r.status_code == 400
    assert r.json()["detail"] == "El campo Tratamiento no puede estar en blanco"


# ── HU21: la seccion editada se desmarca ───────────────────────────


def test_hu11_desmarca_seccion_editada():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK, secciones=SECCIONES_OK)

    r = _editar(historia_id, headers, {"diagnostico": "Nueva impresion diagnostica"})
    assert r.status_code == 200, r.text
    secciones = r.json()["secciones_revisadas"]
    assert secciones["diagnostico"] is False
    assert secciones["anamnesis"] is True
    assert secciones["tratamiento"] is True


# ── Permisos y validaciones ────────────────────────────────────────


def test_hu11_enfermeria_no_puede_editar():
    headers = _register("enfermeria")
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _editar(historia_id, headers, {"motivo_consulta": "Otro motivo"})
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


def test_hu11_rechaza_campos_fuera_de_la_whitelist():
    headers = _register()
    historia_id = _historia(headers, CONTENIDO_OK)

    r = _editar(historia_id, headers, {"status": "confirmada"})
    assert r.status_code == 400
    assert r.json()["detail"] == "No hay campos validos para actualizar"


def test_hu11_historia_inexistente():
    headers = _register()
    r = _editar(999999, headers, {"motivo_consulta": "x"})
    assert r.status_code == 404
