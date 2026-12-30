from contextlib import asynccontextmanager
from threading import Thread
from time import sleep

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routers import admin, auth, consultas, historias, pacientes
from core.config import settings
from core.database import init_db

logger = logging.getLogger(__name__)


def _warmup_llm() -> None:
    """Precarga Qwen2.5 en un hilo para no bloquear el arranque de la API."""
    try:
        from ai.llm.client import warmup

        warmup()
    except Exception:  # pragma: no cover - la API debe arrancar igual
        pass


def _mantenimiento() -> None:
    """HU25/HU30: purga de temporales y respaldo programado.

    Ejecuta una revision al arrancar y luego cada INTERVALO_VERIFICACION_S.
    """
    from core import backup as backup_core
    from core import purge as purge_core
    from core.database import SessionLocal

    def tick() -> None:
        db = SessionLocal()
        try:
            horas = purge_core.leer_edad_maxima(
                db, settings.purga_max_age_hours
            )
            purge_core.purgar_archivos_temporales(db, horas)
            # HU05: los temporales cuyo borrado fallo (marcados como
            # huerfanos) se eliminan en este mismo tick (cada 300 s)
            purge_core.purgar_huerfanos(db)
            backup_core.verificar_backup_programado(db)
        finally:
            db.close()

    try:
        tick()
    except Exception:  # pragma: no cover - el tick nunca rompe el arranque
        logger.exception("Fallo el tick inicial de mantenimiento (HU25/HU30)")

    while True:
        sleep(backup_core.INTERVALO_VERIFICACION_S)
        try:
            tick()
        except Exception:  # pragma: no cover
            logger.exception("Fallo un tick de mantenimiento (HU25/HU30)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Crea las tablas de la BD y precarga el LLM al arrancar."""
    init_db()
    Thread(target=_warmup_llm, daemon=True).start()
    Thread(target=_mantenimiento, daemon=True).start()
    yield


app = FastAPI(
    title="ScribeMed API",
    description="API del asistente clinico inteligente basado en NLP",
    version="0.1.0",
    docs_url=f"{settings.api_prefix}/docs",
    openapi_url=f"{settings.api_prefix}/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix=settings.api_prefix)
app.include_router(pacientes.router, prefix=settings.api_prefix)
app.include_router(consultas.router, prefix=settings.api_prefix)
app.include_router(historias.router, prefix=settings.api_prefix)
app.include_router(admin.router, prefix=settings.api_prefix)


@app.get(f"{settings.api_prefix}/health", tags=["health"])
def health_check() -> dict:
    return {"status": "ok", "environment": settings.environment}


@app.get("/health", tags=["health"], include_in_schema=False)
def health_check_raiz() -> dict:
    """Alias en la raiz (B3): los healthchecks externos golpean /health
    sin el prefijo /api/v1 y ensuciaban los logs con 404.
    """
    return health_check()


@app.get("/v1/models", include_in_schema=False)
def models_raiz() -> dict:
    """Lista vacia en el estilo OpenAI (B3): el mismo probe externo que
    verifica /health despues consulta /v1/models; ScribeMed no sirve
    modelos, pero responder 200 vacio evita el ruido 404 en los logs.
    """
    return {"object": "list", "data": []}
