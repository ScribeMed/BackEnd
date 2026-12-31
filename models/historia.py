from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base


class Historia(Base):
    __tablename__ = "historias"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    consulta_id: Mapped[int] = mapped_column(ForeignKey("consultas.id"), nullable=False, index=True)
    # Recursos FHIR: Patient, Condition, MedicationRequest, Observation, AllergyIntolerance
    fhir_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Historia clinica legible por el medico (salida del LLM antes del mapeo FHIR)
    contenido: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="borrador")
    # borrador -> revision -> confirmada
    # HU21: secciones clinicas marcadas como revisadas por el medico
    secciones_revisadas: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # HU29: tiempo de generacion de la historia en segundos (metrica)
    duracion_generacion_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Fuentes RAG usadas al generar (persistidas: el GET debe devolverlas
    # aunque la pagina se recargue; antes solo existian en la respuesta)
    rag_context: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    consulta = relationship("Consulta", back_populates="historias")
