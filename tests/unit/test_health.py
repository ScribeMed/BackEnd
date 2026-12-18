"""Tests basicos del Sprint 1 (no requieren BD)."""

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_health_check():
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "environment" in body


def test_openapi_available():
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    assert "ScribeMed API" in response.json()["info"]["title"]


def test_protected_route_requires_token():
    response = client.get("/api/v1/pacientes")
    assert response.status_code in (401, 403)
