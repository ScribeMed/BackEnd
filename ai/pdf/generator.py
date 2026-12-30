"""Generacion de PDF de la historia clinica con ReportLab.

Fuentes base (Helvetica) usan WinAnsiEncoding, que cubre Latin-1
(acentos, eñe) sin necesidad de fuentes externas.
"""

import io
import logging
from datetime import date, datetime
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

logger = logging.getLogger(__name__)

PRIMARY = colors.HexColor("#1a5fb4")
LIGHT = colors.HexColor("#f4f6fb")
BORDER = colors.HexColor("#ccd")
DANGER = colors.HexColor("#b71c1c")

SECTIONS = [
    # HU10 esc.2: si el LLM responde en parrafo, el contenido queda como
    # {"resumen": texto}; sin esta entrada el PDF salia sin contenido clinico.
    ("resumen", "Resumen Clínico"),
    ("motivo_consulta", "Motivo de consulta"),
    ("sintomas", "Síntomas"),
    ("antecedentes", "Antecedentes"),
    ("examen_fisico", "Examen físico"),
    ("diagnostico", "Diagnóstico"),
    ("tratamiento", "Tratamiento"),
    ("seguimiento", "Seguimiento"),
    ("alergias", "Alergias"),
]


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "TitleSM",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=17,
            textColor=PRIMARY,
            spaceAfter=2 * mm,
            alignment=TA_CENTER,
        ),
        "subtitle": ParagraphStyle(
            "SubtitleSM",
            parent=base["Normal"],
            fontSize=9,
            textColor=colors.HexColor("#667"),
            alignment=TA_CENTER,
            spaceAfter=5 * mm,
        ),
        "section": ParagraphStyle(
            "SectionSM",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11,
            textColor=PRIMARY,
            spaceBefore=4 * mm,
            spaceAfter=1.5 * mm,
            borderPadding=(0, 0, 1, 0),
        ),
        "body": ParagraphStyle(
            "BodySM",
            parent=base["Normal"],
            fontSize=9.5,
            leading=13,
            alignment=TA_JUSTIFY,
        ),
        "cell": ParagraphStyle(
            "CellSM",
            parent=base["Normal"],
            fontSize=9,
            leading=12,
        ),
        "cellbold": ParagraphStyle(
            "CellBoldSM",
            parent=base["Normal"],
            fontSize=9,
            leading=12,
            fontName="Helvetica-Bold",
        ),
        "footer": ParagraphStyle(
            "FooterSM",
            parent=base["Normal"],
            fontSize=7.5,
            textColor=colors.HexColor("#889"),
            alignment=TA_CENTER,
        ),
    }


def _escapar(texto: str) -> str:
    """Escapa XML para Paragraph de ReportLab."""
    return (
        str(texto)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _fmt_fecha(valor: Any) -> str:
    if isinstance(valor, datetime):
        return valor.strftime("%d/%m/%Y %H:%M")
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    return str(valor) if valor else "—"


def _edad(birth_date: date) -> str:
    hoy = date.today()
    anios = hoy.year - birth_date.year - (
        (hoy.month, hoy.day) < (birth_date.month, birth_date.day)
    )
    return f"{anios} años"


def _tabla_paciente(patient: dict, styles: dict) -> Table:
    filas = [
        [
            Paragraph("Paciente", styles["cellbold"]),
            Paragraph(
                _escapar(f"{patient.get('last_name', '')}, {patient.get('first_name', '')}"),
                styles["cell"],
            ),
            Paragraph("DNI", styles["cellbold"]),
            Paragraph(_escapar(patient.get("dni", "—")), styles["cell"]),
        ],
        [
            Paragraph("Fecha nacimiento", styles["cellbold"]),
            Paragraph(_fmt_fecha(patient.get("birth_date")), styles["cell"]),
            Paragraph("Edad", styles["cellbold"]),
            Paragraph(
                _edad(patient["birth_date"])
                if isinstance(patient.get("birth_date"), date)
                else "—",
                styles["cell"],
            ),
        ],
        [
            Paragraph("Sexo", styles["cellbold"]),
            Paragraph(
                "Femenino" if patient.get("sex") == "F" else "Masculino",
                styles["cell"],
            ),
            Paragraph("Consulta", styles["cellbold"]),
            Paragraph(str(patient.get("consulta_id", "—")), styles["cell"]),
        ],
    ]
    tabla = Table(filas, colWidths=[32 * mm, 55 * mm, 26 * mm, 55 * mm])
    tabla.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return tabla


def _tabla_fhir(bundle: dict, styles: dict) -> Table:
    labels = {
        "Patient": "Paciente",
        "Condition": "Diagnóstico(s)",
        "MedicationRequest": "Medicamento(s)",
        "Observation": "Observación(es)",
        "AllergyIntolerance": "Alergia(s)",
    }
    conteos: dict[str, int] = {}
    for entry in bundle.get("entry", []):
        rtype = entry.get("resource", {}).get("resourceType", "?")
        conteos[rtype] = conteos.get(rtype, 0) + 1

    filas = [
        [
            Paragraph("Recurso FHIR", styles["cellbold"]),
            Paragraph("Tipo", styles["cellbold"]),
            Paragraph("Cantidad", styles["cellbold"]),
        ]
    ]
    for rtype in (
        "Patient",
        "Condition",
        "MedicationRequest",
        "Observation",
        "AllergyIntolerance",
    ):
        if rtype in conteos:
            filas.append(
                [
                    Paragraph(rtype, styles["cell"]),
                    Paragraph(labels.get(rtype, rtype), styles["cell"]),
                    Paragraph(str(conteos[rtype]), styles["cell"]),
                ]
            )

    tabla = Table(filas, colWidths=[60 * mm, 75 * mm, 33 * mm])
    tabla.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), PRIMARY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
            ]
        )
    )
    return tabla


def generate_pdf(
    contenido: dict,
    fhir_bundle: dict,
    patient: dict,
    medico_nombre: str = "",
    fecha_consulta: Any = None,
) -> bytes:
    """Genera el PDF de la historia clinica.

    Args:
        contenido: Historia clinica estructurada (salida del LLM).
        fhir_bundle: Bundle FHIR R4 (para el resumen de recursos).
        patient: Datos del paciente (+ consulta_id opcional).
        medico_nombre: Nombre del medico que firma.
        fecha_consulta: Fecha de la consulta.

    Returns:
        Bytes del PDF generado.
    """
    styles = _styles()
    buffer = io.BytesIO()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title="Historia Clínica - ScribeMed",
        author="ScribeMed",
    )

    story: list = []

    # --- Encabezado ---
    story.append(Paragraph("Historia Clínica Ambulatoria", styles["title"]))
    story.append(
        Paragraph(
            "Generado por ScribeMed &mdash; Asistente clínico inteligente basado en NLP",
            styles["subtitle"],
        )
    )
    story.append(_tabla_paciente({**patient, **{"consulta_id": patient.get("consulta_id")}}, styles))

    # --- Contenido de la historia ---
    for campo, etiqueta in SECTIONS:
        valor = contenido.get(campo)
        if not valor:
            continue
        if isinstance(valor, list):
            if not valor:
                continue
            cuerpo = "<br/>".join(f"&bull; {_escapar(v)}" for v in valor)
        else:
            cuerpo = _escapar(str(valor))

        es_alergia = campo == "alergias"
        story.append(
            Paragraph(
                f'<font color="{"#b71c1c" if es_alergia else "#1a5fb4"}">'
                f"{etiqueta}</font>",
                styles["section"],
            )
        )
        story.append(Paragraph(cuerpo, styles["body"]))

    # --- Resumen FHIR ---
    if fhir_bundle.get("entry"):
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph("Recursos FHIR R4 generados", styles["section"]))
        story.append(_tabla_fhir(fhir_bundle, styles))

    # --- Pie ---
    story.append(Spacer(1, 8 * mm))
    story.append(
        Paragraph(
            f"Fecha de emisión: {datetime.now().strftime('%d/%m/%Y %H:%M')} &nbsp;|&nbsp; "
            f"Consulta N. {patient.get('consulta_id', '—')} &nbsp;|&nbsp; "
            f"Médico: {_escapar(medico_nombre) or '—'}",
            styles["footer"],
        )
    )
    story.append(
        Paragraph(
            "Documento generado automáticamente. Requiere validación del profesional "
            "de salud antes de su uso clínico.",
            styles["footer"],
        )
    )

    doc.build(story)
    pdf = buffer.getvalue()
    buffer.close()
    logger.info("PDF generado: %d bytes", len(pdf))
    return pdf
