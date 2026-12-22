"""Panel de administracion: metricas de IA (HU29) y acceso a datos.

Solo el rol admin puede consumir estos endpoints (HU23).
"""

from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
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
    desde: str | None = Query(None),
    hasta: str | None = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.admin)),
) -> dict:
    """HU29: metricas de IA para el admin (entidades, ediciones, tiempos).

    - Entidades: ejecuta el NER sobre las transcripciones existentes
      (misma funcion productiva que usa el pipeline).
    - Ediciones: derivadas del audit_log (HU13) e historias confirmadas.
    - Tiempos: promedios de transcripcion y de generacion de historia.
    - Periodo opcional (desde/hasta, YYYY-MM-DD): filtra todas las
      agregaciones; sin historias/consultas en el periodo el frontend
      muestra el literal HU29 "No existen datos suficientes...".
    """
    # ── Periodo opcional (HU29) ─────────────────────────────────────
    try:
        d_desde = date.fromisoformat(desde) if desde else None
        d_hasta = date.fromisoformat(hasta) if hasta else None
    except ValueError:
        raise HTTPException(
            status_code=400, detail="Formato de fecha invalido (YYYY-MM-DD)"
        )
    inicio = (
        datetime.combine(d_desde, time.min, tzinfo=timezone.utc)
        if d_desde
        else None
    )
    fin = (
        datetime.combine(d_hasta + timedelta(days=1), time.min, tzinfo=timezone.utc)
        if d_hasta
        else None
    )

    def conds(col) -> list:
        c = []
        if inicio is not None:
            c.append(col >= inicio)
        if fin is not None:
            c.append(col < fin)
        return c

    c_consulta = conds(Consulta.created_at)
    c_historia = conds(Historia.created_at)
    c_audit = conds(AuditLog.created_at)
    c_acceso = conds(AccessLog.created_at)
    c_usuario = conds(User.created_at)
    c_paciente = conds(Patient.created_at)

    # ── Volumen ────────────────────────────────────────────────────
    n_consultas = (
        db.scalar(
            select(func.count(func.distinct(Consulta.id))).where(*c_consulta)
        )
        or 0
    )
    n_historias = (
        db.scalar(
            select(func.count(func.distinct(Historia.id))).where(*c_historia)
        )
        or 0
    )
    n_usuarios = (
        db.scalar(select(func.count(func.distinct(User.id))).where(*c_usuario)) or 0
    )
    n_pacientes = (
        db.scalar(
            select(func.count(func.distinct(Patient.id))).where(*c_paciente)
        )
        or 0
    )

    # ── Entidades IA (NER sobre transcripciones) ───────────────────
    q_trans = db.query(Consulta.transcription).filter(
        Consulta.transcription.isnot(None), Consulta.transcription != ""
    )
    if c_consulta:
        q_trans = q_trans.filter(*c_consulta)
    transcripciones = (
        q_trans.order_by(Consulta.id.desc()).limit(100).all()
    )
    por_etiqueta: dict[str, int] = {}
    total_entidades = 0
    for (texto,) in transcripciones:
        for ent in extract_entities(texto):
            etiqueta = ent.get("label", "OTRO")
            por_etiqueta[etiqueta] = por_etiqueta.get(etiqueta, 0) + 1
            total_entidades += 1

    # ── Ediciones del medico (audit_log HU13) ──────────────────────
    q_audit = db.query(AuditLog)
    if c_audit:
        q_audit = q_audit.filter(*c_audit)
    n_auditorias = q_audit.count()
    # El diff es un objeto {ruta: {antes, despues}}; se suman sus hojas.
    diffs = db.query(AuditLog.diff)
    if c_audit:
        diffs = diffs.filter(*c_audit)
    campos_editados = sum(len(d or {}) for (d,) in diffs.all())
    n_confirmadas = (
        db.scalar(
            select(func.count(func.distinct(Historia.id))).filter(
                Historia.status == "confirmada"
            ).where(*c_historia)
        )
        or 0
    )

    # ── Tiempos de procesamiento ───────────────────────────────────
    q_avg_trans = select(func.avg(Consulta.duracion_transcripcion_s))
    if c_consulta:
        q_avg_trans = q_avg_trans.where(*c_consulta)
    avg_trans = db.scalar(q_avg_trans)

    q_avg_gen = select(func.avg(Historia.duracion_generacion_s))
    if c_historia:
        q_avg_gen = q_avg_gen.where(*c_historia)
    avg_gen = db.scalar(q_avg_gen)

    q_n_trans = select(
        func.count(func.distinct(Consulta.id)).filter(
            Consulta.duracion_transcripcion_s.isnot(None)
        )
    )
    if c_consulta:
        q_n_trans = q_n_trans.where(*c_consulta)
    n_trans = db.scalar(q_n_trans) or 0

    q_n_gen = select(
        func.count(func.distinct(Historia.id)).filter(
            Historia.duracion_generacion_s.isnot(None)
        )
    )
    if c_historia:
        q_n_gen = q_n_gen.where(*c_historia)
    n_gen = db.scalar(q_n_gen) or 0

    q_accesos = select(func.count(func.distinct(AccessLog.id)))
    if c_acceso:
        q_accesos = q_accesos.where(*c_acceso)
    n_accesos = db.scalar(q_accesos) or 0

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
