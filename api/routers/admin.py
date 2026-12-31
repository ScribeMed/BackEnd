"""Panel de administracion: metricas de IA (HU29) y acceso a datos.

Solo el rol admin puede consumir estos endpoints (HU23).
"""

from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai.ner.extractor import extract_entities
from api.dependencies import require_role
from core import backup as backup_core
from core import purge as purge_core
from core.config import settings
from core.database import get_db
from core.security import Role
from models.access import AccessLog
from models.audit import AuditLog
from models.consulta import Consulta
from models.historia import Historia
from models.patient import Patient
from models.system import SystemLog
from models.user import User

router = APIRouter(prefix="/admin", tags=["admin"])

# Campos clinicos que la IA rellena en la historia (Tabla 10: M1/M2).
CAMPOS_CLINICOS = (
    "motivo_consulta",
    "sintomas",
    "antecedentes",
    "examen_fisico",
    "diagnostico",
    "tratamiento",
    "seguimiento",
    "alergias",
)


def _con_valor(valor) -> bool:
    """True si el campo tiene contenido (texto no vacio o lista con items)."""
    if isinstance(valor, list):
        return len(valor) > 0
    return bool(str(valor or "").strip())


class ConfigUpdate(BaseModel):
    """HU25/HU30: politica de purga y frecuencia de respaldo."""

    purga_max_age_hours: int | None = Field(None, ge=1, le=8760)
    backup_frecuencia_dias: int | None = Field(None, ge=1, le=365)


@router.get("/config")
def get_config(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.admin)),
) -> dict:
    """HU25/HU30: politica vigente + ultima ejecucion del respaldo."""
    return {
        "purga_max_age_hours": purge_core.leer_edad_maxima(
            db, settings.purga_max_age_hours
        ),
        "backup_frecuencia_dias": backup_core.leer_frecuencia_dias(
            db, settings.backup_frecuencia_dias
        ),
        "backup_ultimo": backup_core.ultimo_backup(db),
    }


@router.put("/config")
def update_config(
    body: ConfigUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.admin)),
) -> dict:
    """HU25 esc. 1: registra la politica configurada y la aplica.

    HU30: al cambiar la frecuencia, reprograma la proxima ejecucion.
    """
    from models.system import SystemConfig

    registrada: list[str] = []
    if body.purga_max_age_hours is not None:
        purge_core.guardar_edad_maxima(db, body.purga_max_age_hours)
        db.add(
            SystemLog(
                tipo="config",
                detalle=(
                    "Politica de purga configurada: permanencia maxima "
                    f"{body.purga_max_age_hours} h"
                ),
                exito=True,
            )
        )
        db.commit()
        # "el sistema aplica dicha politica a los archivos temporales"
        purge_core.purgar_archivos_temporales(db, body.purga_max_age_hours)
        registrada.append("purga")

    if body.backup_frecuencia_dias is not None:
        backup_core.guardar_frecuencia_dias(db, body.backup_frecuencia_dias)
        proxima = datetime.now(timezone.utc) + timedelta(
            days=body.backup_frecuencia_dias
        )
        fila = db.get(SystemConfig, backup_core.CLAVE_PROXIMA)
        if fila is None:
            db.add(
                SystemConfig(clave=backup_core.CLAVE_PROXIMA, valor=proxima.isoformat())
            )
        else:
            fila.valor = proxima.isoformat()
        db.add(
            SystemLog(
                tipo="config",
                detalle=(
                    "Frecuencia de respaldo configurada: cada "
                    f"{body.backup_frecuencia_dias} dia(s)"
                ),
                exito=True,
            )
        )
        db.commit()
        registrada.append("backup")

    if not registrada:
        raise HTTPException(status_code=400, detail="Sin cambios que guardar")

    return {
        "purga_max_age_hours": purge_core.leer_edad_maxima(
            db, settings.purga_max_age_hours
        ),
        "backup_frecuencia_dias": backup_core.leer_frecuencia_dias(
            db, settings.backup_frecuencia_dias
        ),
        "backup_ultimo": backup_core.ultimo_backup(db),
        "registrada": registrada,
    }


@router.get("/usuarios")
def list_usuarios(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.admin)),
) -> list[dict]:
    """HU23: listado de usuarios para el modulo de gestion (solo admin)."""
    usuarios = db.scalars(select(User).order_by(User.id)).all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "full_name": u.full_name,
            "role": u.role,
            "creado_en": u.created_at.isoformat() if u.created_at else None,
        }
        for u in usuarios
    ]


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
    - Calidad (Tabla 10): completitud del registro clinico (M1) y tasa
      de correccion medica (M2) sobre las historias del periodo.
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
    # M2: solo cuentan las hojas cuya raiz es un campo clinico del contenido
    # (p. ej. "diagnostico", "sintomas[0]"). Se excluyen los diffs anidados
    # del Bundle FHIR (rutas "entry[i].resource..."): un solo cambio del
    # editor FHIR generaria decenas de hojas y distorsionaria la tasa.
    diffs = db.query(AuditLog.diff)
    if c_audit:
        diffs = diffs.filter(*c_audit)
    campos_editados = sum(
        1
        for (d,) in diffs.all()
        for ruta in (d or {})
        if ruta.split(".", 1)[0].split("[", 1)[0] in CAMPOS_CLINICOS
    )
    n_confirmadas = (
        db.scalar(
            select(func.count(func.distinct(Historia.id))).filter(
                Historia.status == "confirmada"
            ).where(*c_historia)
        )
        or 0
    )

    # ── Calidad del registro (Tabla 10 de la tesis) ────────────────
    # M1: completitud del registro clinico =
    #     (campos obligatorios completos / total de campos obligatorios)
    #     x 100, sobre las historias del periodo (HU20).
    # M2: tasa de correccion medica =
    #     (campos editados por el medico / campos generados por IA)
    #     x 100; el numerador son las hojas del diff de auditoria (HU13)
    #     y el denominador los campos clinicos con valor de las historias.
    q_contenidos = db.query(Historia.contenido)
    if c_historia:
        q_contenidos = q_contenidos.filter(*c_historia)
    contenidos = [c for (c,) in q_contenidos.all() if isinstance(c, dict)]

    obligatorios = ("motivo_consulta", "diagnostico", "tratamiento")
    campos_ia = sum(
        1 for c in contenidos for k in CAMPOS_CLINICOS if _con_valor(c.get(k))
    )
    oblig_completos = sum(
        1
        for c in contenidos
        for k in obligatorios
        if _con_valor(c.get(k))
    )
    total_oblig = len(obligatorios) * len(contenidos)
    completitud = (
        round(100.0 * oblig_completos / total_oblig, 1) if total_oblig else None
    )
    tasa_correccion = (
        round(100.0 * campos_editados / campos_ia, 1) if campos_ia else None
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
        "calidad": {
            # Tabla 10: completitud del registro clinico (M1)
            "completitud_registro_pct": completitud,
            "campos_obligatorios_evaluados": total_oblig,
            # Tabla 10: tasa de correccion medica (M2)
            "tasa_correccion_pct": tasa_correccion,
            "campos_generados_ia": campos_ia,
        },
        "tiempos": {
            "transcripcion_promedio_s": round(float(avg_trans), 2) if avg_trans else None,
            "transcripcion_muestras": n_trans,
            "generacion_promedio_s": round(float(avg_gen), 2) if avg_gen else None,
            "generacion_muestras": n_gen,
        },
    }
