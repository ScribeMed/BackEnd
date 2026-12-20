from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class AccessLog(Base):
    """Auditoria de accesos: usuario / fecha / accion (HU24, EP-05).

    Registra inicios de sesion (exitosos y fallidos) y registros de
    usuarios. El username se guarda tambien en texto para poder
    registrar accesos fallidos de usuarios que no existen en la BD.
    """

    __tablename__ = "access_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    username: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    # login | login_fallido | registro
    accion: Mapped[str] = mapped_column(String(30), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
