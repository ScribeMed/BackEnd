"""Backup de PDFs a Google Drive (Service Account).

La tesis define un despliegue hibrido: IA local + backup en la nube cifrado.
Solo se suben los PDFs finales, nunca datos crudos (audio ni transcripciones).

Requiere en `.env`:
  GOOGLE_CREDENTIALS_FILE=./credentials/service-account.json
  GOOGLE_DRIVE_FOLDER_ID=<id de la carpeta en Drive>

Si no esta configurado, `is_configured()` devuelve False y el endpoint
responde 503 con instrucciones (la app sigue funcionando sin backup).
"""

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.config import settings

logger = logging.getLogger(__name__)

MIME_TYPE_PDF = "application/pdf"


class BackupError(RuntimeError):
    """Error al subir el PDF a Google Drive."""


def is_configured() -> bool:
    """True si existen credenciales y folder id validos."""
    creds = Path(settings.google_credentials_file)
    return creds.is_file() and bool(settings.google_drive_folder_id)


@lru_cache
def _get_service():
    """Crea el cliente de Drive (Service Account)."""
    try:
        from google.oauth2 import service_account
        from googleapiclient.discovery import build
    except ImportError as exc:  # pragma: no cover
        raise BackupError(
            "Faltan dependencias: pip install google-api-python-client google-auth"
        ) from exc

    creds_path = Path(settings.google_credentials_file)
    if not creds_path.is_file():
        raise BackupError(
            f"No existe el archivo de credenciales: {creds_path}. "
            "Crea una Service Account en Google Cloud Console y descarga el JSON."
        )

    credentials = service_account.Credentials.from_service_account_file(
        str(creds_path), scopes=["https://www.googleapis.com/auth/drive.file"]
    )
    return build("drive", "v3", credentials=credentials, cache_discovery=False)


def upload_pdf(pdf_bytes: bytes, filename: str) -> dict[str, Any]:
    """Sube un PDF a la carpeta de Drive configurada.

    Args:
        pdf_bytes: Contenido del PDF.
        filename: Nombre del archivo en Drive.

    Returns:
        {id, name, webViewLink, size}

    Raises:
        BackupError: si no esta configurado o falla la subida.
    """
    if not is_configured():
        raise BackupError(
            "Backup no configurado. Define GOOGLE_CREDENTIALS_FILE y "
            "GOOGLE_DRIVE_FOLDER_ID en .env"
        )

    try:
        from googleapiclient.http import MediaInMemoryUpload

        service = _get_service()
        media = MediaInMemoryUpload(
            pdf_bytes, mimetype=MIME_TYPE_PDF, resumable=False
        )
        created = (
            service.files()
            .create(
                body={"name": filename, "parents": [settings.google_drive_folder_id]},
                media_body=media,
                fields="id, name, webViewLink, size",
            )
            .execute()
        )
    except BackupError:
        raise
    except Exception as exc:
        logger.exception("Fallo la subida a Google Drive")
        raise BackupError(f"Error al subir a Google Drive: {exc}") from exc

    logger.info(
        "PDF subido a Drive: %s (%s bytes)", created.get("name"), created.get("size")
    )
    return {
        "id": created.get("id"),
        "name": created.get("name"),
        "webViewLink": created.get("webViewLink"),
        "size": created.get("size"),
    }
