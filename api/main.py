from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routers import auth, consultas, historias, pacientes
from core.config import settings
from core.database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Crea las tablas de la BD al arrancar la aplicacion."""
    init_db()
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


@app.get(f"{settings.api_prefix}/health", tags=["health"])
def health_check() -> dict:
    return {"status": "ok", "environment": settings.environment}
