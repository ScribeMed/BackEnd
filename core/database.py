from collections.abc import Generator

import logging

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from core.config import settings

logger = logging.getLogger(__name__)

engine = create_engine(settings.database_url, pool_pre_ping=True)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Base para todos los modelos SQLAlchemy."""


def get_db() -> Generator[Session, None, None]:
    """Dependencia de FastAPI que provee una sesion de BD."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Crea las tablas (solo si no existen) y aplica migraciones ligeras."""
    import models  # noqa: F401  (registra los modelos en Base.metadata)

    Base.metadata.create_all(bind=engine)
    # Migracion ligera (sin alembic): columnas anadidas despues de la creacion.
    # create_all() no altera tablas existentes, por eso se ejecuta explicitamente.
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE historias ADD COLUMN IF NOT EXISTS contenido "
                "JSONB NOT NULL DEFAULT '{}'::jsonb"
            )
        )
        # HU17: consentimiento informado del paciente (atestado por el medico)
        conn.execute(
            text(
                "ALTER TABLE consultas ADD COLUMN IF NOT EXISTS consentimiento "
                "BOOLEAN NOT NULL DEFAULT FALSE"
            )
        )
        # HU21: secciones clinicas (Anamnesis/Diagnostico/Tratamiento) revisadas
        conn.execute(
            text(
                "ALTER TABLE historias ADD COLUMN IF NOT EXISTS secciones_revisadas "
                "JSONB NOT NULL DEFAULT '{}'::jsonb"
            )
        )
        # HU29: tiempos de procesamiento (transcripcion y generacion)
        conn.execute(
            text(
                "ALTER TABLE consultas ADD COLUMN IF NOT EXISTS "
                "duracion_transcripcion_s DOUBLE PRECISION"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE historias ADD COLUMN IF NOT EXISTS "
                "duracion_generacion_s DOUBLE PRECISION"
            )
        )
        # HU22: confianza de la transcripcion ASR (promedio avg_logprob)
        conn.execute(
            text(
                "ALTER TABLE consultas ADD COLUMN IF NOT EXISTS "
                "confianza_asr DOUBLE PRECISION"
            )
        )
        # Fuentes RAG utilizadas en la generacion (persistidas, ver 3.3)
        conn.execute(
            text(
                "ALTER TABLE historias ADD COLUMN IF NOT EXISTS rag_context "
                "JSONB NOT NULL DEFAULT '[]'::jsonb"
            )
        )

    _seed_admin()


def _seed_admin() -> None:
    """Crea el primer administrador si no existe ninguno (HU23).

    Sin admin no seria posible registrar usuarios con rol admin despues
    de restringir /register. Credenciales configurables en .env.
    """
    from core.security import hash_password
    from models.user import User

    db = SessionLocal()
    try:
        if db.query(User).filter(User.role == "admin").first() is not None:
            return
        admin = User(
            username=settings.seed_admin_username,
            full_name="Administrador ScribeMed",
            hashed_password=hash_password(settings.seed_admin_password),
            role="admin",
        )
        db.add(admin)
        db.commit()
        logger.info(
            "Admin sembrado: %s (cambia la contrasena en produccion)",
            settings.seed_admin_username,
        )
    finally:
        db.close()
