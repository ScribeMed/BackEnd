"""Utilidades compartidas de las pruebas unitarias (Prioridad 6).

HU23/B1: el registro de usuarios es exclusivo del administrador, asi que
los tests crean sus cuentas a traves de ``POST /auth/register`` con el
token del admin sembrado (admin/admin12345 por defecto).
"""

import uuid

from fastapi.testclient import TestClient

from api.main import app
from core.config import settings

client = TestClient(app)

PWD = "clave12345"

_admin_headers: dict[str, str] | None = None


def admin_headers() -> dict[str, str]:
    """Authorization del admin sembrado (login una sola vez por sesion)."""
    global _admin_headers
    if _admin_headers is None:
        r = client.post(
            "/api/v1/auth/login",
            data={
                "username": settings.seed_admin_username,
                "password": settings.seed_admin_password,
            },
        )
        assert r.status_code == 200, r.text
        _admin_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return _admin_headers


def registrar(role: str = "medico") -> tuple[str, dict[str, str]]:
    """Crea un usuario unico via el endpoint (como admin).

    Devuelve ``(username, headers)`` con el token del usuario creado.
    """
    username = f"t_{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/auth/register",
        headers=admin_headers(),
        json={
            "username": username,
            "full_name": "Usuario Test",
            "password": PWD,
            "role": role,
        },
    )
    assert r.status_code == 201, r.text
    return username, {"Authorization": f"Bearer {r.json()['access_token']}"}
