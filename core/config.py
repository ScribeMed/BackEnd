from functools import lru_cache
import logging
import secrets

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# Valores por defecto/documentados que no deben usarse como secreto real:
# cualquiera que conozca el repositorio puede firmar tokens con ellos.
_WEAK_JWT_SECRETS = frozenset(
    {"", "cambiate-en-produccion", "tu-secreto-super-seguro-aqui"}
)


class Settings(BaseSettings):
    """Configuracion central del backend (lee del .env)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # === Base de datos ===
    database_url: str = "postgresql://postgres:postgres@localhost:5432/scribemed"

    # === Autenticacion ===
    # Si queda vacio o con uno de los valores de ejemplo (.env.example), se
    # genera un secreto aleatorio por proceso: nunca se firma con un valor
    # conocido. Definir JWT_SECRET en .env para mantener las sesiones entre
    # reinicios (con el aleatorio, reiniciar el backend invalida los tokens).
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_expiration_minutes: int = 480

    # === Modelos de IA ===
    whisper_model_path: str = "./ai_models/whisper-small"
    qwen_model_path: str = "qwen2.5:14b-instruct-q4_K_M"
    ollama_host: str = "http://localhost:11434"
    # 8192 es el punto optimal: 4096 es mas rapido pero se queda corto para
    # consultas largas; 32768 casi duplica el tiempo (KV cache en CPU)
    llm_num_ctx: int = 8192
    # Trunca transcripciones demasiado largas (deja sitio a sistema + RAG + salida)
    llm_max_input_chars: int = 28000
    # HU08: limites de tiempo de generacion (dos niveles).
    # - Primer token: el "ej. 20 segundos" de la tesis, aplicado donde tiene
    #   sentido (Ollama caido/saturado sin devolver el primer token).
    # - Total: calibrado con mediciones reales (promedio 92.74 s, p95 < 180 s;
    #   ver METRICAS.md). La tesis marca 20 s como ejemplo, no como valor fijo.
    llm_first_token_timeout: int = 20
    llm_timeout_seconds: int = 180

    # === RAG / ChromaDB ===
    chromadb_path: str = "./data/chromadb"
    rag_top_k: int = 3

    # === Google Drive (backup) ===
    google_credentials_file: str = "./credentials/service-account.json"
    google_drive_folder_id: str = ""

    # === Mantenimiento (HU25/HU30) ===
    # HU25: horas maximas de permanencia de los archivos temporales de audio
    # (el admin puede cambiarlo desde el panel; este es el valor por defecto).
    purga_max_age_hours: int = 24
    # HU30: frecuencia de la copia de seguridad programada (dias)
    backup_frecuencia_dias: int = 1

    # === Semilla de admin (HU23: bootstrap del primer administrador) ===
    # Solo se crea si no existe NINGUN usuario con rol admin en la BD.
    # Cambia estas credenciales en produccion.
    seed_admin_username: str = "admin"
    seed_admin_password: str = "admin12345"

    # === General ===
    environment: str = "development"
    debug: bool = True
    api_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:4200"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @field_validator("jwt_secret", mode="after")
    @classmethod
    def _ensure_strong_jwt_secret(cls, value: str) -> str:
        """Nunca firma JWT con un secreto por defecto/de ejemplo."""
        if value.strip() in _WEAK_JWT_SECRETS:
            generated = secrets.token_urlsafe(32)
            logger.warning(
                "JWT_SECRET no definido o con valor de ejemplo: se genera un "
                "secreto aleatorio para esta sesion. Define JWT_SECRET en .env "
                "para mantener las sesiones activas entre reinicios."
            )
            return generated
        return value

    @field_validator("ollama_host", mode="after")
    @classmethod
    def _normalize_ollama_host(cls, value: str) -> str:
        """Ollama exporta OLLAMA_HOST sin protocolo (p. ej. "0.0.0.0:11434")."""
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            value = f"http://{value}"
        # 0.0.0.0 no es conectable como cliente; se usa localhost
        value = value.replace("http://0.0.0.0", "http://127.0.0.1")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
