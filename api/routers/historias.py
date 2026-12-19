from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ai.fhir.mapper import summarize
from api.dependencies import get_current_user, require_role
from core.database import get_db
from core.security import Role
from models.consulta import Consulta
from models.historia import Historia
from models.user import User

router = APIRouter(prefix="/historias", tags=["historias"])


class HistoriaCreate(BaseModel):
    consulta_id: int


class HistoriaResponse(BaseModel):
    id: int
    consulta_id: int
    fhir_json: dict
    contenido: dict
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


@router.post("", response_model=HistoriaResponse, status_code=status.HTTP_201_CREATED)
def create_historia(
    body: HistoriaCreate,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Historia:
    if db.get(Consulta, body.consulta_id) is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")

    historia = Historia(consulta_id=body.consulta_id, fhir_json={}, status="borrador")
    db.add(historia)
    db.commit()
    db.refresh(historia)
    return historia


@router.get("/{historia_id}", response_model=HistoriaResponse)
def get_historia(
    historia_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Historia:
    historia = db.get(Historia, historia_id)
    if historia is None:
        raise HTTPException(status_code=404, detail="Historia no encontrada")
    return historia


@router.put("/{historia_id}/fhir", response_model=HistoriaResponse)
def update_fhir(
    historia_id: int,
    body: dict,
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.medico, Role.admin)),
) -> Historia:
    """Actualiza el JSON FHIR de la historia (edicion del medico, Sprint 4).

    HU23: solo medico/admin pueden editar; enfermeria es solo lectura.
    """
    historia = db.get(Historia, historia_id)
    if historia is None:
        raise HTTPException(status_code=404, detail="Historia no encontrada")

    historia.fhir_json = body
    historia.status = "revision"
    db.commit()
    db.refresh(historia)
    return historia
