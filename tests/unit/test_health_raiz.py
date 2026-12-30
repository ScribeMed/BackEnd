"""B3: alias GET /health en la raiz.

Los healthchecks externos (Docker/monitores) golpean /health sin el
prefijo /api/v1; antes respondian 404 y ensuciaban los logs de uvicorn.
"""

from helpers import client


def test_health_en_la_raiz_responde_200():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_health_con_prefijo_sigue_funcionando():
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_models_en_la_raiz_devuelve_lista_vacia():
    """El probe externo que pasa /health consulta /v1/models (B3)."""
    r = client.get("/v1/models")
    assert r.status_code == 200
    assert r.json() == {"object": "list", "data": []}
