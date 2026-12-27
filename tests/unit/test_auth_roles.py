"""Tests de roles (HU23) y consentimiento informado (HU17).

Usan TestClient contra la app real (sin lifespan: no dispara warmup del LLM).
Los usuarios se crean con nombre unico para no interferir entre ejecuciones.
"""

import uuid

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)

PWD = "clave12345"


def _register(role: str = "medico") -> dict[str, str]:
    """Registra un usuario unico y devuelve las cabeceras Authorization.

    HU23/B1: el registro es exclusivo del admin; se usa el token sembrado.
    """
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
    patient_id = _patient(headers)
    r = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": patient_id, "consentimiento": consentimiento},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── HU23: roles y registro ─────────────────────────────────────────


def test_register_admin_sin_sesion_es_rechazado():
    r = client.post(
        "/api/v1/auth/register",
        json={
            "username": f"a_{uuid.uuid4().hex[:8]}",
            "full_name": "Intento Admin",
            "password": PWD,
            "role": "admin",
        },
    )
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


def test_register_admin_con_token_medico_es_rechazado():
    medico = _register("medico")
    r = client.post(
        "/api/v1/auth/register",
        headers=medico,
        json={
            "username": f"a_{uuid.uuid4().hex[:8]}",
            "full_name": "Intento Admin",
            "password": PWD,
            "role": "admin",
        },
    )
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


def test_register_admin_con_token_admin_es_aceptado():
    from core.database import SessionLocal
    from core.security import hash_password
    from models.user import User

    username = f"adm_{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        db.add(
            User(
                username=username,
                full_name="Admin Test",
                hashed_password=hash_password(PWD),
                role="admin",
            )
        )
        db.commit()
    finally:
        db.close()

    admin = {"Authorization": ""}
    r_login = client.post(
        "/api/v1/auth/login", data={"username": username, "password": PWD}
    )
    assert r_login.status_code == 200, r_login.text
    admin["Authorization"] = f"Bearer {r_login.json()['access_token']}"

    r = client.post(
        "/api/v1/auth/register",
        headers=admin,
        json={
            "username": f"a_{uuid.uuid4().hex[:8]}",
            "full_name": "Admin Nuevo",
            "password": PWD,
            "role": "admin",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "admin"


def test_registro_restringido_a_admin():
    """HU23/B1: sin admin no se crea ningun usuario (sin registro publico)."""
    payload = {
        "username": f"t_{uuid.uuid4().hex[:10]}",
        "full_name": "Usuario Test",
        "password": PWD,
        "role": "medico",
    }
    # Anonimo -> 403 con el literal de permisos
    r_anon = client.post("/api/v1/auth/register", json=payload)
    assert r_anon.status_code == 403
    assert "No cuenta con permisos" in r_anon.json()["detail"]

    # Un medico tampoco puede crear usuarios
    medico = _register("medico")
    payload["username"] = f"t_{uuid.uuid4().hex[:10]}"
    r_medico = client.post(
        "/api/v1/auth/register", headers=medico, json=payload
    )
    assert r_medico.status_code == 403
    assert "No cuenta con permisos" in r_medico.json()["detail"]

    # Solo el admin si puede (lo cubre test_registro_crea_admin_con_admin)
    assert _register("enfermeria")["Authorization"].startswith("Bearer ")


def test_enfermeria_no_puede_generar_historia():
    medico = _register("medico")
    enfermeria = _register("enfermeria")
    consulta_id = _consulta(medico)

    r = client.post(f"/api/v1/consultas/{consulta_id}/historia", headers=enfermeria)
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


def test_enfermeria_no_puede_editar_fhir():
    medico = _register("medico")
    enfermeria = _register("enfermeria")
    consulta_id = _consulta(medico)

    r = client.post(
        "/api/v1/historias", headers=medico, json={"consulta_id": consulta_id}
    )
    assert r.status_code == 201, r.text
    historia_id = r.json()["id"]

    r_put = client.put(
        f"/api/v1/historias/{historia_id}/fhir",
        headers=enfermeria,
        json={"resourceType": "Bundle"},
    )
    assert r_put.status_code == 403

    # El medico si puede editar
    r_ok = client.put(
        f"/api/v1/historias/{historia_id}/fhir",
        headers=medico,
        json={"resourceType": "Bundle"},
    )
    assert r_ok.status_code == 200


# ── HU17: consentimiento informado ─────────────────────────────────


def test_consulta_guarda_consentimiento():
    medico = _register("medico")
    r = client.post(
        "/api/v1/consultas",
        headers=medico,
        json={"patient_id": _patient(medico), "consentimiento": True},
    )
    assert r.status_code == 201
    assert r.json()["consentimiento"] is True

    r2 = client.post(
        "/api/v1/consultas",
        headers=medico,
        json={"patient_id": _patient(medico)},
    )
    assert r2.status_code == 201
    assert r2.json()["consentimiento"] is False


def test_audio_rechazado_sin_consentimiento():
    """HU17: sin consentimiento no se captura audio (409 antes de transcribir)."""
    medico = _register("medico")
    consulta_id = _consulta(medico, consentimiento=False)

    r = client.post(
        f"/api/v1/consultas/{consulta_id}/audio",
        headers=medico,
        files={"file": ("t.wav", b"RIFF0000WAVE", "audio/wav")},
    )
    assert r.status_code == 409
    assert "Se requiere consentimiento" in r.json()["detail"]


def test_audio_rechazado_para_enfermeria():
    """HU23: enfermeria no sube audio aunque haya consentimiento."""
    medico = _register("medico")
    enfermeria = _register("enfermeria")
    consulta_id = _consulta(medico, consentimiento=True)

    r = client.post(
        f"/api/v1/consultas/{consulta_id}/audio",
        headers=enfermeria,
        files={"file": ("t.wav", b"RIFF0000WAVE", "audio/wav")},
    )
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]
