from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.dependencies import get_current_user, require_role
from core.database import get_db
from core.security import Role
from models.consulta import Consulta
from models.historia import Historia
from models.patient import Patient
from models.user import User

router = APIRouter(prefix="/pacientes", tags=["pacientes"])


class PatientCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    dni: str = Field(min_length=8, max_length=15)
    birth_date: date
    sex: str = Field(pattern="^[MF]$")


class PatientResponse(BaseModel):
    id: int
    first_name: str
    last_name: str
    dni: str
    birth_date: date
    sex: str

    model_config = {"from_attributes": True}


class PatientConsultaResponse(BaseModel):
    id: int
    patient_id: int
    medico_id: int
    status: str
    transcription: str | None
    created_at: datetime
    updated_at: datetime
    historia_id: int | None = None

    model_config = {"from_attributes": True}


@router.post("", response_model=PatientResponse, status_code=status.HTTP_201_CREATED)
def create_patient(
    body: PatientCreate,
    db: Session = Depends(get_db),
    # HU23: la escritura es de medico/admin; enfermeria es solo lectura.
    _: User = Depends(require_role(Role.medico, Role.admin)),
) -> Patient:
    if db.query(Patient).filter(Patient.dni == body.dni).first():
        raise HTTPException(status_code=409, detail="Ya existe un paciente con ese DNI")

    patient = Patient(**body.model_dump())
    db.add(patient)
    db.commit()
    db.refresh(patient)
    return patient


@router.get("", response_model=list[PatientResponse])
def list_patients(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[Patient]:
    # El frontend filtra en vivo sobre esta lista; 10000 cubre el volumen
    # del caso de estudio (20-24 pacientes/dia, ~6000/anio) sin perder el
    # buscador. El limite anterior (1000) dejo de alcanzar y descartaba
    # pacientes antiguos del listado.
    return db.query(Patient).order_by(Patient.id.desc()).limit(10000).all()


@router.get("/{patient_id}", response_model=PatientResponse)
def get_patient(
    patient_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(status_code=404, detail="Paciente no encontrado")
    return patient


@router.get("/{patient_id}/consultas", response_model=list[PatientConsultaResponse])
def list_patient_consultas(
    patient_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[dict]:
    """Historial de consultas del paciente (con id de historia si existe)."""
    if db.get(Patient, patient_id) is None:
        raise HTTPException(status_code=404, detail="Paciente no encontrado")

    consultas = (
        db.query(Consulta)
        .filter(Consulta.patient_id == patient_id)
        .order_by(Consulta.created_at.desc())
        .all()
    )

    historia_ids = {
        h.consulta_id: h.id
        for h in db.query(Historia).filter(
            Historia.consulta_id.in_([c.id for c in consultas])
        )
    } if consultas else {}

    return [
        {
            "id": c.id,
            "patient_id": c.patient_id,
            "medico_id": c.medico_id,
            "status": c.status,
            "transcription": c.transcription,
            "created_at": c.created_at,
            "updated_at": c.updated_at,
            "historia_id": historia_ids.get(c.id),
        }
        for c in consultas
    ]
