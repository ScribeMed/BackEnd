from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.dependencies import get_current_user
from core.database import get_db
from models.consulta import Consulta
from models.patient import Patient
from models.user import User

router = APIRouter(prefix="/consultas", tags=["consultas"])


class ConsultaCreate(BaseModel):
    patient_id: int


class ConsultaResponse(BaseModel):
    id: int
    patient_id: int
    medico_id: int
    status: str
    transcription: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


@router.post("", response_model=ConsultaResponse, status_code=status.HTTP_201_CREATED)
def create_consulta(
    body: ConsultaCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Consulta:
    if db.get(Patient, body.patient_id) is None:
        raise HTTPException(status_code=404, detail="Paciente no encontrado")

    consulta = Consulta(
        patient_id=body.patient_id,
        medico_id=current_user.id,
        status="pendiente",
    )
    db.add(consulta)
    db.commit()
    db.refresh(consulta)
    return consulta


@router.get("", response_model=list[ConsultaResponse])
def list_consultas(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[Consulta]:
    return db.query(Consulta).order_by(Consulta.id.desc()).limit(100).all()


@router.get("/{consulta_id}", response_model=ConsultaResponse)
def get_consulta(
    consulta_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Consulta:
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")
    return consulta


@router.patch("/{consulta_id}/transcripcion", response_model=ConsultaResponse)
def save_transcription(
    consulta_id: int,
    body: dict,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Consulta:
    """Guarda la transcripcion devuelta por Whisper (Sprint 2)."""
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")

    consulta.transcription = body.get("transcription", "")
    consulta.status = "transcrita"
    db.commit()
    db.refresh(consulta)
    return consulta
