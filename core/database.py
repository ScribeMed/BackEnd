from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from core.config import settings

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
