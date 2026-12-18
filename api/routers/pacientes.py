from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.dependencies import get_current_user
from core.database import get_db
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


@router.post("", response_model=PatientResponse, status_code=status.HTTP_201_CREATED)
def create_patient(
    body: PatientCreate,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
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
    return db.query(Patient).order_by(Patient.id.desc()).limit(100).all()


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
