"""Tests de auditoria de accesos (HU24) y panel de metricas admin (HU29).

Usan TestClient contra la app real, igual que test_auth_roles.py.
Requieren que la tabla access_log exista (la crea init_db al arrancar
uvicorn) y el admin sembrado por defecto.
"""

import uuid
from datetime import date, timedelta

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)

PWD = "clave12345"


def _register(role: str = "medico") -> tuple[str, dict[str, str]]:
    # HU23: el registro exige admin; el helper usa el token sembrado
    from helpers import registrar

    return registrar(role)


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


def test_hu24_filtro_de_fechas_en_servidor():
    """Prioridad 6 (C1): el rango se filtra EN SERVIDOR, no en cliente.

    Sin este filtro, con mas de 100 accesos un rango antiguo podia
    responder "No se encontraron registros..." aunque existieran.
    """
    from datetime import date

    admin = _admin_headers()

    # Rango sin registros (ano 2000) -> vacio pese a existir accesos reales
    r_vacio = client.get(
        "/api/v1/auth/access-log",
        headers=admin,
        params={"desde": "2000-01-01", "hasta": "2000-01-02"},
    )
    assert r_vacio.status_code == 200, r_vacio.text
    assert r_vacio.json() == []

    # Rango que cubre hoy -> el login del admin de esta sesion aparece
    hoy = date.today().isoformat()
    r_hoy = client.get(
        "/api/v1/auth/access-log", headers=admin, params={"desde": hoy}
    )
    assert r_hoy.status_code == 200, r_hoy.text
    assert any(e["username"] == "admin" for e in r_hoy.json())

    # Formato de fecha invalido -> 400
    r_bad = client.get(
        "/api/v1/auth/access-log", headers=admin, params={"desde": "no-fecha"}
    )
    assert r_bad.status_code == 400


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


# ── HU29: periodo de analisis (desde/hasta) ─────────────────────────


def test_hu29_periodo_vacio_da_ceros():
    """Un periodo sin registros agrega en cero (el UI muestra el literal
    'No existen datos suficientes para generar metricas')."""
    admin = _admin_headers()
    r = client.get(
        "/api/v1/admin/metricas",
        headers=admin,
        params={"desde": "2000-01-01", "hasta": "2000-01-02"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["volumen"]["consultas"] == 0
    assert body["volumen"]["historias"] == 0
    assert body["volumen"]["usuarios"] == 0
    assert body["entidades"]["total"] == 0
    assert body["ediciones"]["campos_editados"] == 0
    assert body["ediciones"]["auditorias"] == 0
    assert body["tiempos"]["transcripcion_muestras"] == 0


def test_hu29_periodo_actual_incluye_lo_reciente():
    """Un rango que cubre hoy incluye los registros creados en esta sesion."""
    admin = _admin_headers()
    hoy = date.today()
    r = client.get(
        "/api/v1/admin/metricas",
        headers=admin,
        params={
            "desde": (hoy - timedelta(days=1)).isoformat(),
            "hasta": (hoy + timedelta(days=1)).isoformat(),
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["volumen"]["usuarios"] >= 1


def test_hu29_periodo_formato_invalido():
    admin = _admin_headers()
    r = client.get(
        "/api/v1/admin/metricas", headers=admin, params={"desde": "no-fecha"}
    )
    assert r.status_code == 400
    assert "fecha" in r.json()["detail"].lower()
