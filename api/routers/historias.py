import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ai.fhir.mapper import summarize
from api.dependencies import get_current_user, require_role
from core.database import get_db
from core.security import Role
from models.audit import AuditLog
from models.consulta import Consulta
from models.historia import Historia
from models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/historias", tags=["historias"])


class HistoriaCreate(BaseModel):
    consulta_id: int


class HistoriaResponse(BaseModel):
    id: int
    consulta_id: int
    fhir_json: dict
    contenido: dict
    status: str
    secciones_revisadas: dict
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ConfirmarBody(BaseModel):
    """HU21: secciones clinicas marcadas como revisadas por el medico."""

    secciones: dict[str, bool]


class AuditEntryResponse(BaseModel):
    """HU13: entrada del log de auditoria con el delta de la edicion."""

    id: int
    historia_id: int
    user_id: int | None
    diff: dict
    created_at: datetime

    model_config = {"from_attributes": True}


def _flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    """Aplana un JSON a rutas hoja: {"entry[0].resource.display": valor}."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            ruta = f"{prefix}.{key}" if prefix else str(key)
            out.update(_flatten(value, ruta))
        return out
    if isinstance(obj, list):
        out = {}
        for i, value in enumerate(obj):
            out.update(_flatten(value, f"{prefix}[{i}]"))
        return out
    return {prefix: obj}


def _diff_bundle(antes: dict, despues: dict) -> dict:
    """HU13: delta campo a campo entre el Bundle original y el editado."""
    a = _flatten(antes)
    d = _flatten(despues)
    delta: dict[str, dict] = {}
    for ruta in sorted(set(a) | set(d)):
        valor_antes, valor_despues = a.get(ruta), d.get(ruta)
        if valor_antes != valor_despues:
            delta[ruta] = {"antes": valor_antes, "despues": valor_despues}
    return delta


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
    user: User = Depends(require_role(Role.medico, Role.admin)),
) -> Historia:
    """Actualiza el JSON FHIR de la historia (edicion del medico, Sprint 4).

    HU23: solo medico/admin pueden editar; enfermeria es solo lectura.
    HU13: registra el delta de la edicion en el log de auditoria; si la
    escritura del log falla se omite sin romper el guardado.
    """
    historia = db.get(Historia, historia_id)
    if historia is None:
        raise HTTPException(status_code=404, detail="Historia no encontrada")

    delta = _diff_bundle(historia.fhir_json or {}, body)

    historia.fhir_json = body
    historia.status = "revision"
    db.commit()
    db.refresh(historia)

    # HU13 - escenario 2: si falla el log, la historia ya quedo guardada
    # (prioriza la continuidad del trabajo medico sobre la metrica)
    if delta:
        try:
            db.add(AuditLog(historia_id=historia.id, user_id=user.id, diff=delta))
            db.commit()
        except Exception:
            logger.exception(
                "No se pudo escribir el audit_log de la historia %s", historia.id
            )
            db.rollback()
    return historia


@router.get("/{historia_id}/audit", response_model=list[AuditEntryResponse])
def get_audit(
    historia_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[AuditLog]:
    """HU13: historial de ediciones FHIR de la historia (mas reciente primero)."""
    historia = db.get(Historia, historia_id)
    if historia is None:
        raise HTTPException(status_code=404, detail="Historia no encontrada")
    return (
        db.query(AuditLog)
        .filter(AuditLog.historia_id == historia_id)
        .order_by(AuditLog.created_at.desc())
        .all()
    )


@router.post("/{historia_id}/confirmar", response_model=HistoriaResponse)
def confirmar_historia(
    historia_id: int,
    body: ConfirmarBody,
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.medico, Role.admin)),
) -> Historia:
    """Guardado definitivo de la historia clinica (HU20 + HU21, EP-03).

    HU21: exige que el medico haya marcado las secciones Anamnesis,
    Diagnostico y Tratamiento como revisadas.
    HU20: exige que los campos obligatorios contengan informacion.
    """
    historia = db.get(Historia, historia_id)
    if historia is None:
        raise HTTPException(status_code=404, detail="Historia no encontrada")

    # HU21 - escenario 2: secciones sin revisar bloquean la confirmacion
    requeridas = ("anamnesis", "diagnostico", "tratamiento")
    if not all(body.secciones.get(s) for s in requeridas):
        raise HTTPException(
            status_code=400,
            detail="Debe revisar todas las secciones antes de guardar",
        )

    # HU20 - escenario 1: campos obligatorios vacios -> alerta con pendientes
    contenido = historia.contenido or {}
    obligatorios = ("motivo_consulta", "diagnostico", "tratamiento")
    pendientes = [
        c for c in obligatorios if not str(contenido.get(c) or "").strip()
    ]
    if pendientes:
        raise HTTPException(
            status_code=400,
            detail=f"Campos pendientes: {', '.join(pendientes)}",
        )

    historia.secciones_revisadas = {s: True for s in requeridas}
    historia.status = "confirmada"
    db.commit()
    db.refresh(historia)
    return historia
