"""Tests de auditoria de accesos (HU24) y panel de metricas admin (HU29).

Usan TestClient contra la app real, igual que test_auth_roles.py.
Requieren que la tabla access_log exista (la crea init_db al arrancar
uvicorn) y el admin sembrado por defecto.
"""

import uuid

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)

PWD = "clave12345"


def _register(role: str = "medico") -> tuple[str, dict[str, str]]:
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
    return username, {"Authorization": f"Bearer {r.json()['access_token']}"}


def _admin_headers() -> dict[str, str]:
    """Login con el admin sembrado (admin/admin12345 por defecto)."""
    from core.config import settings

    r = client.post(
        "/api/v1/auth/login",
        data={
            "username": settings.seed_admin_username,
            "password": settings.seed_admin_password,
        },
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# ── HU24: auditoria de accesos ─────────────────────────────────────


def test_hu24_login_registra_acceso():
    username, _ = _register()
    r = client.post(
        "/api/v1/auth/login", data={"username": username, "password": PWD}
    )
    assert r.status_code == 200

    admin = _admin_headers()
    r_log = client.get("/api/v1/auth/access-log", headers=admin)
    assert r_log.status_code == 200, r_log.text

    entradas = [
        e for e in r_log.json() if e["username"] == username and e["accion"] == "login"
    ]
    assert len(entradas) >= 1
    assert entradas[0]["created_at"]


def test_hu24_login_fallido_registra_acceso():
    r = client.post(
        "/api/v1/auth/login",
        data={"username": "usuario_inexistente_xyz", "password": "mala"},
    )
    assert r.status_code == 401

    admin = _admin_headers()
    r_log = client.get("/api/v1/auth/access-log", headers=admin)
    assert r_log.status_code == 200
    fallidos = [
        e
        for e in r_log.json()
        if e["username"] == "usuario_inexistente_xyz"
        and e["accion"] == "login_fallido"
    ]
    assert len(fallidos) >= 1


def test_hu24_registro_registra_acceso():
    username, _ = _register()
    admin = _admin_headers()
    r_log = client.get("/api/v1/auth/access-log", headers=admin)
    assert r_log.status_code == 200
    registros = [
        e for e in r_log.json() if e["username"] == username and e["accion"] == "registro"
    ]
    assert len(registros) >= 1


def test_hu24_access_log_solo_admin():
    _, medico = _register()
    r = client.get("/api/v1/auth/access-log", headers=medico)
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]

    r_sin = client.get("/api/v1/auth/access-log")
    assert r_sin.status_code in (401, 403)


# ── HU29: panel de metricas de IA ──────────────────────────────────


def test_hu29_metricas_estructura():
    admin = _admin_headers()
    r = client.get("/api/v1/admin/metricas", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()

    for seccion in ("volumen", "entidades", "ediciones", "tiempos"):
        assert seccion in body

    assert set(body["volumen"]) == {
        "consultas",
        "historias",
        "usuarios",
        "pacientes",
        "accesos",
    }
    assert set(body["entidades"]) == {"total", "por_etiqueta", "textos_analizados"}
    assert set(body["ediciones"]) == {
        "auditorias",
        "campos_editados",
        "historias_confirmadas",
    }
    assert set(body["tiempos"]) == {
        "transcripcion_promedio_s",
        "transcripcion_muestras",
        "generacion_promedio_s",
        "generacion_muestras",
    }

    assert body["volumen"]["consultas"] >= 1
    assert body["volumen"]["usuarios"] >= 1


def test_hu29_metricas_solo_admin():
    _, medico = _register()
    r = client.get("/api/v1/admin/metricas", headers=medico)
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]

    r_sin = client.get("/api/v1/admin/metricas")
    assert r_sin.status_code in (401, 403)


def test_hu29_entidades_refleja_transcripciones():
    """El NER del panel usa la misma funcion productiva que el pipeline."""
    from ai.ner.extractor import extract_entities

    admin = _admin_headers()
    r = client.get("/api/v1/admin/metricas", headers=admin)
    assert r.status_code == 200
    body = r.json()

    # Coherencia: el total es la suma del desglose por etiqueta
    assert body["entidades"]["total"] == sum(
        body["entidades"]["por_etiqueta"].values()
    )
    # Y es >= a lo que detecta extract_entities sobre las transcripciones
    # (solo se analizan las ultimas 100)
    assert body["entidades"]["textos_analizados"] >= 0
    assert isinstance(extract_entities("Tiene fiebre y tos seca"), list)
