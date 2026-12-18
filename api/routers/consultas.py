import logging
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ai.ner.extractor import extract_entities
from ai.whisper.transcriber import transcribe
from api.dependencies import get_current_user
from core.database import get_db
from models.consulta import Consulta
from models.patient import Patient
from models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/consultas", tags=["consultas"])


class EntityResponse(BaseModel):
    text: str
    label: str
    label_name: str
    start: int
    end: int


class EntitiesResponse(BaseModel):
    consulta_id: int
    transcription: str
    entities: list[EntityResponse]
    count: int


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


ALLOWED_AUDIO_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/wav",
    "audio/mpeg",
    "audio/mp4",
    "audio/x-m4a",
}


@router.get("/{consulta_id}/entidades", response_model=EntitiesResponse)
def get_entities(
    consulta_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> EntitiesResponse:
    """Ejecuta el pipeline NER (medspacy + spaCy) sobre la transcripcion."""
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")
    if not consulta.transcription:
        raise HTTPException(status_code=409, detail="La consulta aun no tiene transcripcion")

    entities = extract_entities(consulta.transcription)
    return EntitiesResponse(
        consulta_id=consulta.id,
        transcription=consulta.transcription,
        entities=[EntityResponse(**e) for e in entities],
        count=len(entities),
    )


@router.post("/{consulta_id}/audio", response_model=ConsultaResponse)
async def upload_and_transcribe(
    consulta_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Consulta:
    """Recibe el audio grabado, lo transcribe con Whisper y guarda el texto.

    El archivo temporal se elimina siempre tras el proceso (privacidad).
    """
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")

    content_type = (file.content_type or "").split(";")[0].strip()
    if content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(status_code=415, detail=f"Tipo de audio no soportado: {content_type}")

    suffix = Path(file.filename or "audio.webm").suffix or ".webm"
    tmp_path = Path(tempfile.gettempdir()) / f"consulta_{consulta_id}_{uuid.uuid4().hex}{suffix}"

    try:
        tmp_path.write_bytes(await file.read())

        consulta.status = "procesando"
        db.commit()

        # La transcripcion es bloqueante: se ejecuta en el threadpool
        text = await run_in_threadpool(transcribe, str(tmp_path))
    except Exception:
        logger.exception("Fallo la transcripcion de la consulta %s", consulta_id)
        consulta.status = "pendiente"
        db.commit()
        raise HTTPException(status_code=500, detail="Error al transcribir el audio") from None
    finally:
        # Siempre se borra el audio temporal (dato sensible)
        tmp_path.unlink(missing_ok=True)

    consulta.transcription = text
    consulta.status = "transcrita"
    db.commit()
    db.refresh(consulta)
    return consulta
