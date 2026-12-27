"""Purga de archivos temporales de audio (HU25).

La politica (horas maximas de permanencia) la define el administrador en
el panel y se guarda en system_config con la clave ``purga_max_age_hours``.
Solo se tocan los archivos ``consulta_*`` creados por el endpoint de audio
(en ``tempfile.gettempdir()``); nunca otros archivos del sistema.
"""

import logging
import tempfile
import time
from pathlib import Path

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

CLAVE_PURGA = "purga_max_age_hours"
PREFIJO_TEMP = "consulta_"
# HU05: marca que deja el endpoint de audio cuando no puede borrar el
# temporal (el cron lo elimina en el siguiente tick, dentro de 1 hora).
SUFIJO_HUERFANO = ".huerfano"


def leer_edad_maxima(db: Session, defecto: int) -> int:
    """HU25: politica configurada por el admin (o el valor por defecto)."""
    from models.system import SystemConfig

    fila = db.get(SystemConfig, CLAVE_PURGA)
    if fila is None:
        return defecto
    try:
        return int(fila.valor)
    except ValueError:
        return defecto


def guardar_edad_maxima(db: Session, horas: int) -> None:
    """HU25: registra la politica configurada."""
    from models.system import SystemConfig

    fila = db.get(SystemConfig, CLAVE_PURGA)
    if fila is None:
        db.add(SystemConfig(clave=CLAVE_PURGA, valor=str(horas)))
    else:
        fila.valor = str(horas)
    db.commit()


def purgar_archivos_temporales(db: Session, horas_max: int) -> int:
    """HU25 esc. 2: elimina temporales que superan la politica y lo registra.

    Devuelve el numero de archivos eliminados.
    """
    from models.system import SystemLog

    limite = time.time() - horas_max * 3600
    eliminados = 0
    directorio = Path(tempfile.gettempdir())
    for archivo in directorio.glob(f"{PREFIJO_TEMP}*"):
        try:
            if archivo.is_file() and archivo.stat().st_mtime < limite:
                archivo.unlink()
                eliminados += 1
        except OSError:
            logger.warning("No se pudo purgar %s", archivo)
    if eliminados:
        db.add(
            SystemLog(
                tipo="purga",
                detalle=(
                    f"{eliminados} archivo(s) temporal(es) eliminado(s) "
                    f"por superar {horas_max} h"
                ),
                exito=True,
            )
        )
        db.commit()
    return eliminados


def purgar_huerfanos(db: Session) -> int:
    """HU05: elimina los archivos de audio cuyo borrado fallo.

    Cuando el ``unlink`` del endpoint de audio no puede borrar el
    temporal, el archivo queda marcado con el sufijo ``.huerfano`` y este
    metodo (invocado por el cron de mantenimiento cada 300 s) lo borra en
    el siguiente tick: muy por debajo de la hora que exige la tesis.
    Devuelve el numero de archivos eliminados.
    """
    from models.system import SystemLog

    eliminados = 0
    directorio = Path(tempfile.gettempdir())
    for archivo in directorio.glob(f"{PREFIJO_TEMP}*{SUFIJO_HUERFANO}"):
        try:
            if archivo.is_file():
                archivo.unlink()
                eliminados += 1
        except OSError:
            logger.warning("No se pudo purgar el huerfano %s", archivo)
    if eliminados:
        db.add(
            SystemLog(
                tipo="purga",
                detalle=(
                    f"{eliminados} archivo(s) huerfano(s) eliminado(s) "
                    "por el cron de mantenimiento (HU05)"
                ),
                exito=True,
            )
        )
        db.commit()
    return eliminados
