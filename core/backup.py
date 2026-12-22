"""Copia de seguridad de la base de datos (HU30).

- ``ejecutar_backup``: volcado logico (JSON) de todas las tablas a
  ``./backups/scribemed_backup_<fecha>.json`` y registro en el log
  interno (system_log). Si falla, registra el error (exito=False) para
  que el panel muestre la alerta al administrador.
- ``verificar_backup_programado``: se invoca en cada "tick" del programador
  (hilo daemon en el lifespan); cuando ``backup_proxima`` ya toco, ejecuta
  el respaldo y reprograma segun ``backup_frecuencia_dias``.
"""

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

CLAVE_FRECUENCIA = "backup_frecuencia_dias"
CLAVE_PROXIMA = "backup_proxima"
DIRECTORIO_BACKUPS = Path("./backups")
# Cada cuantos segundos revisa el hilo programador si toca respaldar
INTERVALO_VERIFICACION_S = 300


def _valor_config(db: Session, clave: str, defecto: str) -> str:
    from models.system import SystemConfig

    fila = db.get(SystemConfig, clave)
    return fila.valor if fila is not None else defecto


def _guardar_config(db: Session, clave: str, valor: str) -> None:
    from models.system import SystemConfig

    fila = db.get(SystemConfig, clave)
    if fila is None:
        db.add(SystemConfig(clave=clave, valor=valor))
    else:
        fila.valor = valor
    db.commit()


def leer_frecuencia_dias(db: Session, defecto: int = 1) -> int:
    """HU30: frecuencia de respaldo configurada por el administrador."""
    try:
        return int(_valor_config(db, CLAVE_FRECUENCIA, str(defecto)))
    except ValueError:
        return defecto


def guardar_frecuencia_dias(db: Session, dias: int) -> None:
    _guardar_config(db, CLAVE_FRECUENCIA, str(dias))


def ejecutar_backup(db: Session) -> tuple[bool, str]:
    """HU30 esc. 1/2: genera la copia y la registra en el log interno."""
    from core.database import Base
    from models.system import SystemLog

    try:
        from core.database import engine

        datos: dict[str, list] = {}
        with engine.connect() as conn:
            for tabla in Base.metadata.sorted_tables:
                filas = conn.execute(select(tabla)).mappings().all()
                datos[tabla.name] = [dict(f) for f in filas]

        DIRECTORIO_BACKUPS.mkdir(parents=True, exist_ok=True)
        marca = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        archivo = DIRECTORIO_BACKUPS / f"scribemed_backup_{marca}.json"
        archivo.write_text(
            json.dumps(datos, ensure_ascii=False, default=str, indent=1),
            encoding="utf-8",
        )
        total = sum(len(v) for v in datos.values())
        detalle = f"Respaldo OK: {len(datos)} tablas, {total} registros"
        db.add(
            SystemLog(tipo="backup", detalle=detalle, exito=True, archivo=str(archivo))
        )
        db.commit()
        logger.info("HU30: %s", detalle)
        return True, detalle
    except Exception as exc:  # noqa: BLE001 - cualquier fallo queda en el log
        detalle = f"Error al generar la copia de seguridad: {exc}"
        db.add(SystemLog(tipo="backup", detalle=detalle, exito=False))
        db.commit()
        logger.exception("HU30: fallo el respaldo")
        return False, detalle


def ultimo_backup(db: Session) -> dict | None:
    """HU30: ultima ejecucion registrada (para la alerta del panel)."""
    from models.system import SystemLog

    fila = db.scalars(
        select(SystemLog)
        .where(SystemLog.tipo == "backup")
        .order_by(SystemLog.id.desc())
        .limit(1)
    ).first()
    if fila is None:
        return None
    return {
        "exito": fila.exito,
        "detalle": fila.detalle,
        "archivo": fila.archivo,
        "creado_en": fila.creado_en.isoformat() if fila.creado_en else None,
    }


def verificar_backup_programado(db: Session) -> bool:
    """HU30: si ``backup_proxima`` toco, ejecuta el respaldo y reprograma.

    Devuelve True si en esta revision toco ejecutar (aunque falle).
    """
    ahora = datetime.now(timezone.utc)
    proxima_raw = _valor_config(db, CLAVE_PROXIMA, "")
    try:
        proxima = datetime.fromisoformat(proxima_raw) if proxima_raw else None
    except ValueError:
        proxima = None

    frecuencia = leer_frecuencia_dias(db)
    if proxima is None:
        # Primera vez: se programa a partir de ahora
        _guardar_config(
            db,
            CLAVE_PROXIMA,
            (ahora + timedelta(days=frecuencia)).isoformat(),
        )
        return False

    # fromisoformat puede devolver naive si se guardo sin tz
    if proxima.tzinfo is None:
        proxima = proxima.replace(tzinfo=timezone.utc)

    if ahora < proxima:
        return False

    ejecutar_backup(db)
    _guardar_config(
        db,
        CLAVE_PROXIMA,
        (ahora + timedelta(days=frecuencia)).isoformat(),
    )
    return True
