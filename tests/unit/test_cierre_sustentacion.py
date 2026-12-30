"""Tests del bloque de cierre pre-sustentacion (30/12/2026).

Cubre:
- NER: getattr de seccion corregido (4 args -> TypeError latente), typo
  ANTENCEDENTES -> ANTECEDENTES y variantes con tilde en SECTION_RULES.
- PDF: fallback HU10 (contenido {"resumen": ...}) generaba el documento
  sin contenido clinico.
- HU23: alta de pacientes/consultas/historias requiere medico/admin.
- JWT: nunca se firma con el secreto por defecto/de ejemplo.
"""

import io
from datetime import date

from fastapi.testclient import TestClient

from ai.ner.extractor import extract_entities
from ai.pdf.generator import generate_pdf
from api.main import app
from core.config import _WEAK_JWT_SECRETS, settings

client = TestClient(app)


# ── NER: secciones ─────────────────────────────────────────────────


def test_ner_secciones_sin_tilde_y_con_tilde():
    """Las reglas de seccion matchean con y sin acentos (variante Whisper)."""
    texto = (
        "Motivo de consulta: cefalea.\n"
        "Antecedentes: hipertension en padre.\n"
        "Examen físico: PA 120/80.\n"
        "Diagnóstico: cefalea tensional.\n"
        "Prescripción: paracetamol 500 mg.\n"
    )
    entidades = extract_entities(texto)

    secciones = {
        e.get("section") for e in entidades if e["label"] == "SECTION" and "section" in e
    }
    # Sin la correccion del getattr de 4 args esta rama lanzaba TypeError.
    assert "ANTECEDENTES" in secciones, secciones
    assert "EXAMEN_FISICO" in secciones, secciones
    assert "DIAGNOSTICO" in secciones, secciones
    assert "TRATAMIENTO" in secciones, secciones
    # El typo ANTENCEDENTES ya no existe
    assert "ANTENCEDENTES" not in secciones


def test_ner_categoria_seccion_nunca_es_none():
    entidades = extract_entities("Antecedentes: nada relevante.\n")
    for e in entidades:
        if e["label"] == "SECTION" and "section" in e:
            assert e["section"], "la categoria de seccion no puede quedar vacia"


# ── PDF: fallback HU10 + tildes ────────────────────────────────────

_PACIENTE = {
    "first_name": "Ana",
    "last_name": "Perez",
    "dni": "12345678",
    "birth_date": date(1990, 5, 20),
    "sex": "F",
    "consulta_id": 7,
}


def _texto_pdf(pdf: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def test_pdf_hu10_fallback_resumen_incluye_contenido_clinico():
    """HU10 esc.2: contenido {'resumen': texto} debe verse en el PDF."""
    pdf = generate_pdf(
        {"resumen": "Paciente con cefalea tensional de una semana de evolucion."},
        {},
        _PACIENTE,
        medico_nombre="Dra. Prueba",
    )
    texto = _texto_pdf(pdf)
    assert "Resumen Clínico" in texto
    assert "cefalea tensional" in texto


def test_pdf_etiquetas_de_seccion_con_tilde():
    contenido = {
        "motivo_consulta": "Cefalea",
        "sintomas": ["cefalea"],
        "examen_fisico": "PA 120/80",
        "diagnostico": "Cefalea tensional",
    }
    texto = _texto_pdf(generate_pdf(contenido, {}, _PACIENTE))
    assert "Síntomas" in texto
    assert "Examen físico" in texto
    assert "Diagnóstico" in texto
    assert "años" in texto  # edad del paciente


# ── HU23: altas solo medico/admin ──────────────────────────────────


def _register(role: str = "medico") -> dict[str, str]:
    from helpers import registrar

    return registrar(role)[1]


def _consulta_medico() -> int:
    import uuid

    from helpers import registrar

    headers = registrar("medico")[1]
    r = client.post(
        "/api/v1/pacientes",
        headers=headers,
        json={
            "first_name": "Test",
            "last_name": "Rol",
            "dni": f"30{uuid.uuid4().hex[:8]}",
            "birth_date": "1990-01-01",
            "sex": "M",
        },
    )
    assert r.status_code == 201, r.text
    r_c = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": r.json()["id"], "consentimiento": True},
    )
    assert r_c.status_code == 201, r_c.text
    return r_c.json()["id"]


def test_enfermeria_no_crea_paciente():
    import uuid

    headers = _register("enfermeria")
    r = client.post(
        "/api/v1/pacientes",
        headers=headers,
        json={
            "first_name": "No",
            "last_name": "Debe",
            "dni": f"30{uuid.uuid4().hex[:8]}",
            "birth_date": "1990-01-01",
            "sex": "M",
        },
    )
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


def test_enfermeria_no_crea_consulta():
    import uuid

    from helpers import registrar

    medico = registrar("medico")[1]
    r_p = client.post(
        "/api/v1/pacientes",
        headers=medico,
        json={
            "first_name": "Test",
            "last_name": "Cons",
            "dni": f"30{uuid.uuid4().hex[:8]}",
            "birth_date": "1990-01-01",
            "sex": "F",
        },
    )
    assert r_p.status_code == 201, r_p.text

    headers = _register("enfermeria")
    r = client.post(
        "/api/v1/consultas",
        headers=headers,
        json={"patient_id": r_p.json()["id"], "consentimiento": True},
    )
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


def test_enfermeria_no_crea_historia():
    consulta_id = _consulta_medico()
    headers = _register("enfermeria")
    r = client.post(
        "/api/v1/historias", headers=headers, json={"consulta_id": consulta_id}
    )
    assert r.status_code == 403
    assert "No cuenta con permisos" in r.json()["detail"]


# ── JWT: sin secretos por defecto ──────────────────────────────────


def test_jwt_secret_nunca_es_valor_de_ejemplo():
    assert settings.jwt_secret not in _WEAK_JWT_SECRETS
    assert len(settings.jwt_secret) >= 32


def test_jwt_secret_configurado_se_respeta():
    from core.config import Settings

    s = Settings(jwt_secret="un-secreto-propio-suficientemente-largo-2026")
    assert s.jwt_secret == "un-secreto-propio-suficientemente-largo-2026"


def test_jwt_secret_ejemplo_se_reemplaza():
    from core.config import Settings

    s = Settings(jwt_secret="tu-secreto-super-seguro-aqui")
    assert s.jwt_secret not in _WEAK_JWT_SECRETS
    assert len(s.jwt_secret) >= 32
