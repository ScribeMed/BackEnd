"""Panel de administracion: metricas de IA (HU29) y acceso a datos.

Solo el rol admin puede consumir estos endpoints (HU23).
"""

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai.ner.extractor import extract_entities
from api.dependencies import require_role
from core.database import get_db
from core.security import Role
from models.access import AccessLog
from models.audit import AuditLog
from models.consulta import Consulta
from models.historia import Historia
from models.patient import Patient
from models.user import User

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/metricas")
def get_metricas(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.admin)),
) -> dict:
    """HU29: metricas de IA para el admin (entidades, ediciones, tiempos).

    - Entidades: ejecuta el NER sobre las transcripciones existentes
      (misma funcion productiva que usa el pipeline).
    - Ediciones: derivadas del audit_log (HU13) e historias confirmadas.
    - Tiempos: promedios de transcripcion y de generacion de historia.
    """
    # ── Volumen ────────────────────────────────────────────────────
    n_consultas = db.scalar(func.count(func.distinct(Consulta.id))) or 0
    n_historias = db.scalar(func.count(func.distinct(Historia.id))) or 0
    n_usuarios = db.scalar(func.count(func.distinct(User.id))) or 0
    n_pacientes = db.scalar(func.count(func.distinct(Patient.id))) or 0

    # ── Entidades IA (NER sobre transcripciones) ───────────────────
    transcripciones = (
        db.query(Consulta.transcription)
        .filter(Consulta.transcription.isnot(None), Consulta.transcription != "")
        .order_by(Consulta.id.desc())
        .limit(100)
        .all()
    )
    por_etiqueta: dict[str, int] = {}
    total_entidades = 0
    for (texto,) in transcripciones:
        for ent in extract_entities(texto):
            etiqueta = ent.get("label", "OTRO")
            por_etiqueta[etiqueta] = por_etiqueta.get(etiqueta, 0) + 1
            total_entidades += 1

    # ── Ediciones del medico (audit_log HU13) ──────────────────────
    n_auditorias = db.scalar(func.count(func.distinct(AuditLog.id))) or 0
    # El diff es un objeto {ruta: {antes, despues}}; se suman sus hojas.
    diffs = db.query(AuditLog.diff).all()
    campos_editados = sum(len(d or {}) for (d,) in diffs)
    n_confirmadas = (
        db.scalar(
            select(func.count(func.distinct(Historia.id))).filter(
                Historia.status == "confirmada"
            )
        )
        or 0
    )

    # ── Tiempos de procesamiento ───────────────────────────────────
    avg_trans = db.scalar(
        func.avg(Consulta.duracion_transcripcion_s)
    )
    avg_gen = db.scalar(func.avg(Historia.duracion_generacion_s))
    n_trans = (
        db.scalar(
            select(func.count(func.distinct(Consulta.id))).filter(
                Consulta.duracion_transcripcion_s.isnot(None)
            )
        )
        or 0
    )
    n_gen = (
        db.scalar(
            select(func.count(func.distinct(Historia.id))).filter(
                Historia.duracion_generacion_s.isnot(None)
            )
        )
        or 0
    )

    n_accesos = db.scalar(func.count(func.distinct(AccessLog.id))) or 0

    return {
        "volumen": {
            "consultas": n_consultas,
            "historias": n_historias,
            "usuarios": n_usuarios,
            "pacientes": n_pacientes,
            "accesos": n_accesos,
        },
        "entidades": {
            "total": total_entidades,
            "por_etiqueta": dict(sorted(por_etiqueta.items())),
            "textos_analizados": len(transcripciones),
        },
        "ediciones": {
            "auditorias": n_auditorias,
            "campos_editados": int(campos_editados),
            "historias_confirmadas": n_confirmadas,
        },
        "tiempos": {
            "transcripcion_promedio_s": round(float(avg_trans), 2) if avg_trans else None,
            "transcripcion_muestras": n_trans,
            "generacion_promedio_s": round(float(avg_gen), 2) if avg_gen else None,
            "generacion_muestras": n_gen,
        },
    }
