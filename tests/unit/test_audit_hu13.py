"""Tests del log de auditoria de ediciones FHIR (HU13, EP-04).

Escenario 1: el PUT genera una entrada con el diff campo a campo.
Escenario 2: si la escritura del log falla, el guardado no se rompe.
"""

import uuid

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)

PWD = "clave12345"

BUNDLE_A = {
    "resourceType": "Bundle",
    "type": "collection",
    "entry": [
        {
            "resource": {
                "resourceType": "Condition",
                "code": {"text": "Hipertension"},
            }
        }
    ],
}

BUNDLE_B = {
    "resourceType": "Bundle",
    "type": "collection",
    "entry": [
        {
            "resource": {
                "resourceType": "Condition",
                "code": {"text": "Hipertension controlada"},
            }
        }
    ],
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


def _historia(headers: dict[str, str]) -> int:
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

    r = client.post(
        "/api/v1/historias",
        headers=headers,
        json={"consulta_id": r.json()["id"]},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _put_fhir(historia_id: int, headers: dict[str, str], bundle: dict) -> dict:
    r = client.put(
        f"/api/v1/historias/{historia_id}/fhir",
        headers=headers,
        json=bundle,
    )
    assert r.status_code == 200, r.text
    return r.json()


# ── Escenario 1: el PUT registra el diff ──────────────────────────


def test_put_genera_entrada_de_auditoria():
    headers = _register()
    historia_id = _historia(headers)

    _put_fhir(historia_id, headers, BUNDLE_A)

    r = client.get(f"/api/v1/historias/{historia_id}/audit", headers=headers)
    assert r.status_code == 200
    entradas = r.json()
    assert len(entradas) == 1
    assert entradas[0]["historia_id"] == historia_id
    # diff desde Bundle vacio: todas las rutas hoja quedan registradas
    assert "entry[0].resource.code.text" in entradas[0]["diff"]
    assert entradas[0]["diff"]["entry[0].resource.code.text"]["despues"] == "Hipertension"


def test_diff_detecta_solo_el_campo_editado():
    headers = _register()
    historia_id = _historia(headers)

    _put_fhir(historia_id, headers, BUNDLE_A)
    _put_fhir(historia_id, headers, BUNDLE_B)

    r = client.get(f"/api/v1/historias/{historia_id}/audit", headers=headers)
    entradas = r.json()
    assert len(entradas) == 2
    # la entrada mas reciente solo contiene el campo que cambio
    diff = entradas[0]["diff"]
    assert list(diff.keys()) == ["entry[0].resource.code.text"]
    assert diff["entry[0].resource.code.text"] == {
        "antes": "Hipertension",
        "despues": "Hipertension controlada",
    }


def test_put_sin_cambios_no_genera_entrada():
    headers = _register()
    historia_id = _historia(headers)

    _put_fhir(historia_id, headers, BUNDLE_A)
    _put_fhir(historia_id, headers, BUNDLE_A)  # identico: sin delta

    r = client.get(f"/api/v1/historias/{historia_id}/audit", headers=headers)
    assert len(r.json()) == 1


# ── Escenario 2: fallo en el log no rompe el guardado ─────────────


def test_fallo_de_log_no_rompe_el_guardado(monkeypatch):
    class _AuditLogRoto:
        def __init__(self, **_kwargs):
            raise RuntimeError("fallo simulado al escribir el log")

    monkeypatch.setattr("api.routers.historias.AuditLog", _AuditLogRoto)

    headers = _register()
    historia_id = _historia(headers)

    # el PUT debe responder 200 aunque el log falle
    body = _put_fhir(historia_id, headers, BUNDLE_A)
    assert body["status"] == "revision"

    # y la historia quedo guardada con el Bundle nuevo
    r = client.get(f"/api/v1/historias/{historia_id}", headers=headers)
    assert r.status_code == 200
    assert r.json()["fhir_json"]["entry"][0]["resource"]["code"]["text"] == "Hipertension"
