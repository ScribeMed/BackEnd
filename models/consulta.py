from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base


class Consulta(Base):
    __tablename__ = "consultas"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    medico_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pendiente")
    # pendiente -> grabando -> procesando -> transcrita -> estructurada -> confirmada
    transcription: Mapped[str | None] = mapped_column(Text, nullable=True)

    # HU22: confianza de la transcripcion ASR (promedio avg_logprob de
    # faster-whisper; negativo, cuanto mas cerca de 0, mejor)
    confianza_asr: Mapped[float | None] = mapped_column(Float, nullable=True)
    # HU17: consentimiento informado del paciente (atestado por el medico)
    consentimiento: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # HU29: tiempo de transcripcion en segundos (metrica de procesamiento)
    duracion_transcripcion_s: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    patient = relationship("Patient", back_populates="consultas")
    medico = relationship("User", foreign_keys=[medico_id])
    historias = relationship("Historia", back_populates="consulta", cascade="all, delete-orphan")

    @property
    def medico_nombre(self) -> str:
        """Nombre visible del medico (B2): la UI no debe mostrar el ID crudo."""
        m = self.medico
        return (m.full_name or m.username) if m else ""
