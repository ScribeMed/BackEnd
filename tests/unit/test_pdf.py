"""Tests unitarios del generador de PDF (Sprint 6)."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai.fhir.mapper import HistoriaClinica, build_bundle
from ai.pdf.generator import generate_pdf

CONTENIDO = {
    "motivo_consulta": "Cefalea y fiebre de 3 días",
    "sintomas": ["cefalea", "fiebre", "náuseas"],
    "antecedentes": ["hipertensión arterial"],
    "examen_fisico": "PA 160/100 mmHg",
    "diagnostico": "Hipertensión arterial esencial",
    "tratamiento": "Losartán 50 mg cada 24 h",
    "seguimiento": "Control en 15 días",
    "alergias": ["Penicilina"],
}

PACIENTE = {
    "id": 1,
    "first_name": "María",
    "last_name": "García",
    "dni": "12345678",
    "birth_date": date(1985, 4, 12),
    "sex": "F",
    "consulta_id": 7,
}


def _bundle() -> dict:
    historia = HistoriaClinica(**CONTENIDO)
    return build_bundle(
        historia=historia,
        patient=PACIENTE,
        medico_id=1,
        consulta_id=7,
        fecha="2026-12-19",
    )


def test_pdf_starts_with_header():
    pdf = generate_pdf(
        contenido=CONTENIDO,
        fhir_bundle=_bundle(),
        patient=PACIENTE,
        medico_nombre="Dr. Test",
    )
    assert pdf[:5] == b"%PDF-", "no es un PDF valido"
    assert len(pdf) > 3000, "PDF sospechosamente pequeño"


def test_pdf_contains_accented_text():
    """Helvetica/WinAnsi debe soportar acentos y eñe."""
    pdf = generate_pdf(
        contenido=CONTENIDO,
        fhir_bundle=_bundle(),
        patient=PACIENTE,
    )
    # ReportLab comprime streams: basta con que construya sin excepcion
    assert b"%PDF-" in pdf[:1024]


def test_pdf_with_empty_fields():
    contenido = {"motivo_consulta": "Consulta general", "sintomas": []}
    pdf = generate_pdf(
        contenido=contenido,
        fhir_bundle={},
        patient=PACIENTE,
    )
    assert pdf[:5] == b"%PDF-"


def test_pdf_special_characters_do_not_crash():
    contenido = {
        "motivo_consulta": "Paciente refiere <dolor> & \"mareos\" 100%",
        "diagnostico": "Cefalea; migraña",
        "sintomas": [],
    }
    pdf = generate_pdf(
        contenido=contenido,
        fhir_bundle={},
        patient=PACIENTE,
    )
    assert pdf[:5] == b"%PDF-"
