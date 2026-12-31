"""Esquema de historia clinica (salida del LLM) y mapeo a FHIR R4.

Recursos FHIR soportados (decididos en el grilling):
  Patient, Condition, MedicationRequest, Observation, AllergyIntolerance
"""

import uuid
from datetime import date
from typing import Any

from pydantic import BaseModel, Field, ValidationError


# ---------------------------------------------------------------------------
# Salida esperada del LLM
# ---------------------------------------------------------------------------


class HistoriaClinica(BaseModel):
    """Historia clinica ambulatoria estructurada (respuesta del LLM)."""

    motivo_consulta: str = Field(description="Motivo de consulta con tiempo de evolucion")
    sintomas: list[str] = Field(default_factory=list, description="Sintomas referidos")
    antecedentes: list[str] = Field(
        default_factory=list, description="Antecedentes personales y familiares"
    )
    examen_fisico: str = Field(default="", description="Hallazgos del examen fisico")
    diagnostico: str = Field(default="", description="Impresion diagnostica")
    tratamiento: str = Field(default="", description="Plan de tratamiento")
    seguimiento: str = Field(default="", description="Indicaciones de seguimiento")
    alergias: list[str] = Field(
        default_factory=list, description="Alergias medicamentosas o de otro tipo"
    )
    # HU22: puntos dudosos o ambiguos de la transcripcion que el medico
    # debe revisar manualmente. Se guarda solo en contenido (no va al FHIR).
    dudas: list[str] = Field(
        default_factory=list, description="Dudas detectadas para revision manual"
    )


# ---------------------------------------------------------------------------
# Mapeo FHIR R4
# ---------------------------------------------------------------------------

GENDER = {"M": "male", "F": "female", "Otro": "other", "Desconocido": "unknown"}

SYSTEMS = {
    "condition-clinical": "http://terminology.hl7.org/CodeSystem/condition-clinical",
    "condition-category": "http://terminology.hl7.org/CodeSystem/condition-category",
    "allergy-clinical": "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical",
    "allergy-category": "http://terminology.hl7.org/CodeSystem/allergyintolerance-category",
    "observation-category": "http://terminology.hl7.org/CodeSystem/observation-category",
    "v3-ActCode": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
}


def _ref(resource_type: str, resource_id: str) -> dict[str, str]:
    return {"reference": f"{resource_type}/{resource_id}"}


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def build_patient(
    patient_id: int,
    first_name: str,
    last_name: str,
    dni: str,
    birth_date: date,
    sex: str,
) -> dict[str, Any]:
    return {
        "resourceType": "Patient",
        "id": f"patient-{patient_id}",
        "identifier": [
            {"system": "http://id.gob.pe/dni", "value": dni},
            {"system": "https://scribemed.pe/patient-id", "value": str(patient_id)},
        ],
        "name": [{"family": last_name, "given": [first_name]}],
        "gender": GENDER.get(sex, "unknown"),
        "birthDate": birth_date.isoformat(),
        "active": True,
    }


def build_conditions(historia: HistoriaClinica, patient_ref: dict) -> list[dict]:
    """Condition por cada diagnostico (principal + diferenciales si existen)."""
    if not historia.diagnostico.strip():
        return []

    # El LLM puede separar diagnosticos con ";" o " / "
    parts = [
        p.strip()
        for p in historia.diagnostico.replace("/", ";").split(";")
        if p.strip()
    ]
    resources = []
    for i, dx in enumerate(parts):
        resources.append(
            {
                "resourceType": "Condition",
                "id": _new_id("condition"),
                "clinicalStatus": {
                    "coding": [
                        {"system": SYSTEMS["condition-clinical"], "code": "active"}
                    ]
                },
                "category": [
                    {
                        "coding": [
                            {
                                "system": SYSTEMS["condition-category"],
                                "code": "encounter-diagnosis",
                            }
                        ]
                    }
                ],
                "code": {"text": dx},
                "subject": patient_ref,
                "verificationStatus": {
                    "coding": [
                        {
                            "system": "http://terminology.hl7.org/CodeSystem/condition-ver-status",
                            "code": "provisional" if i else "confirmed",
                        }
                    ]
                },
            }
        )
    return resources


def build_medications(
    historia: HistoriaClinica, patient_ref: dict, practitioner_ref: dict, authored_on: str
) -> list[dict]:
    """MedicationRequest por cada linea de tratamiento."""
    if not historia.tratamiento.strip():
        return []

    # Separa medicamentos por punto y coma o "mas" entre fármacos
    parts = [
        p.strip()
        for p in historia.tratamiento.replace(" y ", "; ").split(";")
        if p.strip()
    ]
    return [
        {
            "resourceType": "MedicationRequest",
            "id": _new_id("medreq"),
            "status": "active",
            "intent": "order",
            "medicationCodeableConcept": {"text": part},
            "subject": patient_ref,
            "requester": practitioner_ref,
            "authoredOn": authored_on,
            "note": [{"text": historia.seguimiento}] if historia.seguimiento else [],
        }
        for part in parts
    ]


def build_observations(
    historia: HistoriaClinica, patient_ref: dict, encounter_ref: dict | None = None
) -> list[dict]:
    """Observation del examen fisico y del motivo de consulta."""
    observations = []

    if historia.examen_fisico.strip():
        obs: dict[str, Any] = {
            "resourceType": "Observation",
            "id": _new_id("observation"),
            "status": "final",
            "category": [
                {
                    "coding": [
                        {
                            "system": SYSTEMS["observation-category"],
                            "code": "exam",
                        }
                    ]
                }
            ],
            "code": {"text": "Examen fisico"},
            "subject": patient_ref,
            "valueString": historia.examen_fisico,
        }
        if encounter_ref:
            obs["encounter"] = encounter_ref
        observations.append(obs)

    if historia.motivo_consulta.strip():
        observations.append(
            {
                "resourceType": "Observation",
                "id": _new_id("observation"),
                "status": "final",
                "category": [
                    {
                        "coding": [
                            {
                                "system": SYSTEMS["v3-ActCode"],
                                "code": "APPT",
                            }
                        ]
                    }
                ],
                "code": {"text": "Motivo de consulta"},
                "subject": patient_ref,
                "valueString": historia.motivo_consulta,
            }
        )

    # Sintomas como observaciones agrupadas
    if historia.sintomas:
        observations.append(
            {
                "resourceType": "Observation",
                "id": _new_id("observation"),
                "status": "final",
                "category": [
                    {
                        "coding": [
                            {
                                "system": SYSTEMS["observation-category"],
                                "code": "social-history",
                            }
                        ]
                    }
                ],
                "code": {"text": "Sintomas referidos"},
                "subject": patient_ref,
                "valueString": ", ".join(historia.sintomas),
            }
        )

    return observations


def build_allergies(historia: HistoriaClinica, patient_ref: dict) -> list[dict]:
    """AllergyIntolerance por cada alergia reportada."""
    return [
        {
            "resourceType": "AllergyIntolerance",
            "id": _new_id("allergy"),
            "clinicalStatus": {
                "coding": [
                    {"system": SYSTEMS["allergy-clinical"], "code": "active"}
                ]
            },
            "verificationStatus": {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification",
                        "code": "confirmed",
                    }
                ]
            },
            "category": ["medication"],
            "criticality": "high" if "alerg" in a.lower() or "anafilax" in a.lower() else "low",
            "code": {"text": a},
            "patient": patient_ref,
        }
        for a in historia.alergias
        if a.strip()
    ]


def build_bundle(
    historia: HistoriaClinica,
    patient: dict[str, Any],
    medico_id: int,
    consulta_id: int,
    fecha: str,
) -> dict[str, Any]:
    """Construye un Bundle FHIR R4 con los 5 recursos del proyecto.

    Args:
        historia: Historia clinica estructurada (salida del LLM).
        patient: Datos del paciente (id, first_name, last_name, dni, birth_date, sex).
        medico_id: Id del medico que atendio.
        consulta_id: Id de la consulta (se usa como Encounter referencia).
        fecha: Fecha ISO de la consulta.
    """
    patient_ref = _ref("Patient", f"patient-{patient['id']}")
    practitioner_ref = _ref("Practitioner", f"practitioner-{medico_id}")
    encounter_ref = _ref("Encounter", f"encounter-{consulta_id}")

    patient_resource = build_patient(
        patient_id=patient["id"],
        first_name=patient["first_name"],
        last_name=patient["last_name"],
        dni=patient["dni"],
        birth_date=patient["birth_date"],
        sex=patient["sex"],
    )

    entries: list[dict[str, Any]] = []

    def add(resource: dict) -> None:
        entries.append(
            {
                "fullUrl": f"urn:uuid:{resource['id']}",
                "resource": resource,
            }
        )

    add(patient_resource)
    for r in build_conditions(historia, patient_ref):
        add(r)
    for r in build_medications(historia, patient_ref, practitioner_ref, fecha):
        add(r)
    for r in build_observations(historia, patient_ref, encounter_ref):
        add(r)
    for r in build_allergies(historia, patient_ref):
        add(r)

    return {
        "resourceType": "Bundle",
        "type": "collection",
        "timestamp": f"{fecha}T00:00:00Z",
        "meta": {
            "lastUpdated": f"{fecha}T00:00:00Z",
            "source": "ScribeMed",
        },
        "entry": entries,
    }


def summarize(bundle: dict[str, Any]) -> dict[str, int]:
    """Conteo de recursos por tipo (para la UI)."""
    counts: dict[str, int] = {}
    for entry in bundle.get("entry", []):
        rtype = entry.get("resource", {}).get("resourceType", "?")
        counts[rtype] = counts.get(rtype, 0) + 1
    return counts


def contenido_desde_bundle(
    bundle: dict[str, Any], previo: dict[str, Any]
) -> dict[str, Any]:
    """Reconstruye la vista de contenido desde un Bundle FHIR (HU11/HU13).

    Sincroniza la edicion hecha en el editor FHIR (PUT /historias/{id}/fhir)
    con la vista de secciones para que ambas no queden divergentes:

    - Campos representados en FHIR (motivo, sintomas, examen fisico,
      diagnostico, tratamiento, seguimiento, alergias) se leen de los
      recursos del Bundle.
    - Campos que no viajan al Bundle (antecedentes, dudas) conservan el
      valor previo: el FHIR no los representa y se perdarian.
    """
    base = dict(previo or {})
    entries = bundle.get("entry") if isinstance(bundle, dict) else None
    recursos = [
        e.get("resource", {})
        for e in (entries or [])
        if isinstance(e, dict) and isinstance(e.get("resource"), dict)
    ]

    def _observacion(texto: str) -> str | None:
        for r in recursos:
            if r.get("resourceType") != "Observation":
                continue
            if str((r.get("code") or {}).get("text") or "").strip() == texto:
                return str(r.get("valueString") or "")
        return None

    contenido = dict(base)
    contenido.setdefault("motivo_consulta", "")

    motivo = _observacion("Motivo de consulta")
    if motivo is not None:
        contenido["motivo_consulta"] = motivo

    examen = _observacion("Examen fisico")
    if examen is not None:
        contenido["examen_fisico"] = examen

    sintomas_txt = _observacion("Sintomas referidos")
    if sintomas_txt is not None:
        contenido["sintomas"] = [
            s.strip() for s in sintomas_txt.split(",") if s.strip()
        ]

    condiciones = [
        str((r.get("code") or {}).get("text") or "").strip()
        for r in recursos
        if r.get("resourceType") == "Condition"
    ]
    contenido["diagnostico"] = "; ".join(c for c in condiciones if c)

    medicamentos = [
        str((r.get("medicationCodeableConcept") or {}).get("text") or "").strip()
        for r in recursos
        if r.get("resourceType") == "MedicationRequest"
    ]
    contenido["tratamiento"] = "; ".join(m for m in medicamentos if m)

    notas = [
        str(n.get("text") or "").strip()
        for r in recursos
        if r.get("resourceType") == "MedicationRequest"
        for n in (r.get("note") or [])
        if isinstance(n, dict) and str(n.get("text") or "").strip()
    ]
    if notas:
        contenido["seguimiento"] = notas[0]

    alergias = [
        str((r.get("code") or {}).get("text") or "").strip()
        for r in recursos
        if r.get("resourceType") == "AllergyIntolerance"
    ]
    contenido["alergias"] = [a for a in alergias if a]

    try:
        return HistoriaClinica.model_validate(contenido).model_dump()
    except ValidationError:
        # Bundle fuera del esquima esperado: se conserva el contenido previo
        # (el guardado del FHIR no debe fallar por la sincronizacion)
        return base
