"""Configuracion del sistema (HU25/HU30) y log interno de eventos.

- SystemConfig: pares clave/valor con la politica de purga de archivos
  temporales (HU25) y la frecuencia/proxima ejecucion del respaldo (HU30).
- SystemLog: registro interno de purgas y copias de seguridad (HU25 esc. 2,
  HU30 esc. 1 y 2).
"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class SystemConfig(Base):
    __tablename__ = "system_config"

    clave: Mapped[str] = mapped_column(String(64), primary_key=True)
    valor: Mapped[str] = mapped_column(Text, nullable=False)
    actualizado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SystemLog(Base):
    __tablename__ = "system_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 'purga' (HU25), 'backup' (HU30) o 'config' (politicas guardadas)
    tipo: Mapped[str] = mapped_column(String(16), index=True)
    detalle: Mapped[str] = mapped_column(Text, nullable=False)
    exito: Mapped[bool] = mapped_column(Boolean, default=True)
    archivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    creado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
