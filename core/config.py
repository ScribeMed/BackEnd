from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuracion central del backend (lee del .env)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # === Base de datos ===
    database_url: str = "postgresql://postgres:postgres@localhost:5432/scribemed"

    # === Autenticacion ===
    jwt_secret: str = "cambiate-en-produccion"
    jwt_algorithm: str = "HS256"
    jwt_expiration_minutes: int = 480

    # === Modelos de IA ===
    whisper_model_path: str = "./ai_models/whisper-small"
    qwen_model_path: str = "qwen2.5:14b-instruct-q4_K_M"
    ollama_host: str = "http://localhost:11434"

    # === RAG / ChromaDB ===
    chromadb_path: str = "./data/chromadb"
    rag_top_k: int = 3

    # === Google Drive (backup) ===
    google_credentials_file: str = "./credentials/service-account.json"
    google_drive_folder_id: str = ""

    # === General ===
    environment: str = "development"
    debug: bool = True
    api_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:4200"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
