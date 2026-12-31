import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from ai.fhir.mapper import (
    HistoriaClinica,
    build_bundle,
    contenido_desde_bundle,
    summarize,
)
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
    username: str | None = None
    diff: dict
    created_at: datetime

    model_config = {"from_attributes": True}


# HU11: campos de la vista de historia que el medico puede editar
CAMPOS_EDITABLES = (
    "motivo_consulta",
    "sintomas",
    "antecedentes",
    "examen_fisico",
    "diagnostico",
    "tratamiento",
    "seguimiento",
    "alergias",
)

# HU11 escenario 2: estos campos nunca pueden quedar en blanco
ETIQUETAS_OBLIGATORIOS = {
    "motivo_consulta": "Motivo de consulta",
    "diagnostico": "Diagnóstico",
    "tratamiento": "Tratamiento",
}

# HU21: que seccion clinica desmarca cada campo editado
SECCIONES_DE_CAMPO = {
    "motivo_consulta": "anamnesis",
    "sintomas": "anamnesis",
    "antecedentes": "anamnesis",
    "examen_fisico": "anamnesis",
    "alergias": "anamnesis",
    "diagnostico": "diagnostico",
    "tratamiento": "tratamiento",
    "seguimiento": "tratamiento",
}


class ContenidoUpdate(BaseModel):
    """HU11: edicion por campo de la vista de historia clinica."""

    campos: dict[str, Any]


class ContenidoEditResponse(BaseModel):
    """Respuesta con la historia actualizada (mismo shape que el GET)."""

    historia_id: int
    consulta_id: int
    status: str
    contenido: dict
    fhir: dict
    fhir_summary: dict[str, int]
    secciones_revisadas: dict
    rag_context: list[dict] = []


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
    # HU23: alta solo de medico/admin; enfermeria es solo lectura.
    _: User = Depends(require_role(Role.medico, Role.admin)),
) -> Historia:
    """Alta de historia en borrador.

    La usa la suite de pruebas para seed (20 tests); el frontend genera las
    historias via POST /consultas/{id}/historia.
    """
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
    # Sincroniza la vista de secciones con el Bundle editado: sin esto el
    # FHIR y el contenido quedaban divergentes (HU11/HU13).
    historia.contenido = contenido_desde_bundle(body, historia.contenido or {})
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


@router.put("/{historia_id}/contenido", response_model=ContenidoEditResponse)
def update_contenido(
    historia_id: int,
    body: ContenidoUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(Role.medico, Role.admin)),
) -> ContenidoEditResponse:
    """HU11: el medico edita un campo de la vista de historia y presiona "Aplicar".

    - HU11 escenario 2: no permite vaciar los campos obligatorios
      (mensaje literal "El campo Diagnóstico no puede estar en blanco").
    - Reconstruye el Bundle FHIR para que ambas vistas queden sincronizadas.
    - HU13: registra el delta campo a campo en el log de auditoria.
    - HU21: la seccion clinica afectada vuelve a quedar sin revisar.
    """
    historia = db.get(Historia, historia_id)
    if historia is None:
        raise HTTPException(status_code=404, detail="Historia no encontrada")

    claves = [k for k in body.campos if k in CAMPOS_EDITABLES]
    if not claves:
        raise HTTPException(
            status_code=400, detail="No hay campos validos para actualizar"
        )

    # HU11 escenario 2: obligatorios no pueden quedar en blanco
    for key in claves:
        valor = body.campos[key]
        texto = (
            " ".join(str(v) for v in valor)
            if isinstance(valor, list)
            else str(valor or "")
        )
        if key in ETIQUETAS_OBLIGATORIOS and not texto.strip():
            raise HTTPException(
                status_code=400,
                detail=f"El campo {ETIQUETAS_OBLIGATORIOS[key]} no puede estar en blanco",
            )

    contenido_antes = dict(historia.contenido or {})
    try:
        hc = HistoriaClinica.model_validate(
            {**contenido_antes, **{k: body.campos[k] for k in claves}}
        )
    except ValidationError:
        raise HTTPException(
            status_code=400, detail="Valor invalido para el campo editado"
        ) from None
    contenido_despues = hc.model_dump()

    consulta = historia.consulta
    paciente = consulta.patient
    paciente_data = {
        "id": paciente.id,
        "first_name": paciente.first_name,
        "last_name": paciente.last_name,
        "dni": paciente.dni,
        "birth_date": paciente.birth_date,
        "sex": paciente.sex,
    }
    bundle = build_bundle(
        historia=hc,
        patient=paciente_data,
        medico_id=consulta.medico_id,
        consulta_id=consulta.id,
        fecha=consulta.created_at.date().isoformat(),
    )

    delta = _diff_bundle(contenido_antes, contenido_despues)
    historia.contenido = contenido_despues
    historia.fhir_json = bundle
    historia.status = "revision"
    # HU21: la seccion editada queda pendiente de revision otra vez
    if historia.secciones_revisadas:
        secciones = dict(historia.secciones_revisadas)
        for key in claves:
            seccion = SECCIONES_DE_CAMPO.get(key)
            if seccion:
                secciones[seccion] = False
        historia.secciones_revisadas = secciones
    db.commit()
    db.refresh(historia)

    # HU13 - escenario 2: si falla el log, la historia ya quedo guardada
    if delta:
        try:
            db.add(AuditLog(historia_id=historia.id, user_id=user.id, diff=delta))
            db.commit()
        except Exception:
            logger.exception(
                "No se pudo escribir el audit_log de la historia %s", historia.id
            )
            db.rollback()

    return ContenidoEditResponse(
        historia_id=historia.id,
        consulta_id=historia.consulta_id,
        status=historia.status,
        contenido=contenido_despues,
        fhir=bundle,
        fhir_summary=summarize(bundle),
        secciones_revisadas=historia.secciones_revisadas or {},
        rag_context=historia.rag_context or [],
    )


@router.get("/{historia_id}/audit", response_model=list[AuditEntryResponse])
def get_audit(
    historia_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[AuditEntryResponse]:
    """HU13: historial de ediciones FHIR de la historia (mas reciente primero)."""
    historia = db.get(Historia, historia_id)
    if historia is None:
        raise HTTPException(status_code=404, detail="Historia no encontrada")
    entradas = (
        db.query(AuditLog)
        .filter(AuditLog.historia_id == historia_id)
        .order_by(AuditLog.created_at.desc())
        .all()
    )
    # HU13: se resuelve el nombre de usuario para no mostrar solo "usuario #id"
    user_ids = {e.user_id for e in entradas if e.user_id is not None}
    nombres = (
        {u.id: u.username for u in db.query(User).filter(User.id.in_(user_ids)).all()}
        if user_ids
        else {}
    )
    return [
        AuditEntryResponse(
            id=e.id,
            historia_id=e.historia_id,
            user_id=e.user_id,
            username=nombres.get(e.user_id) if e.user_id is not None else None,
            diff=e.diff,
            created_at=e.created_at,
        )
        for e in entradas
    ]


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
