"""Transcripcion de audio con faster-whisper (CTranslate2).

En Windows agrega los DLLs de CUDA instalados por pip (nvidia-*) al
buscador de bibliotecas y hace fallback a CPU si la GPU no esta disponible.
"""

import ctypes
import logging
import os
import sys
from functools import lru_cache
from pathlib import Path

from faster_whisper import WhisperModel

from core.config import settings

logger = logging.getLogger(__name__)


def _setup_cuda_dll_dirs() -> None:
    """En Windows, registra los directorios de DLLs de los paquetes nvidia-*."""
    if sys.platform != "win32":
        return
    try:
        import site
    except ImportError:
        return
    for base in site.getsitepackages():
        nvidia_dir = Path(base) / "nvidia"
        if not nvidia_dir.is_dir():
            continue
        for pkg_dir in nvidia_dir.iterdir():
            for sub in ("bin", "lib"):
                lib_dir = pkg_dir / sub
                if lib_dir.is_dir():
                    try:
                        os.add_dll_directory(str(lib_dir))
                    except OSError:
                        pass


def _cuda_usable() -> bool:
    """Verifica que las librerias CUDA necesarias (cuBLAS) carguen."""
    if sys.platform == "win32":
        _setup_cuda_dll_dirs()
    try:
        ctypes.CDLL("cublas64_12.dll")
        return True
    except OSError:
        return False


@lru_cache
def get_model() -> WhisperModel:
    """Carga el modelo una sola vez (lazy, se reutiliza entre requests)."""
    logger.info("Cargando modelo Whisper desde %s", settings.whisper_model_path)

    if _cuda_usable():
        try:
            model = WhisperModel(
                settings.whisper_model_path,
                device="cuda",
                compute_type="float16",
            )
            logger.info("Modelo Whisper listo (GPU/CUDA)")
            return model
        except Exception as exc:  # pragma: no cover - fallback raro
            logger.warning("No se pudo usar GPU (%s), usando CPU", exc)

    model = WhisperModel(
        settings.whisper_model_path,
        device="cpu",
        compute_type="int8",
    )
    logger.info("Modelo Whisper listo (CPU/int8)")
    return model


def transcribe(audio_path: str) -> str:
    """Transcribe un archivo de audio a texto en espanol.

    Returns:
        Texto transcrito completo.
    """
    model = get_model()
    segments, info = model.transcribe(
        audio_path,
        language="es",
        vad_filter=True,  # filtra silencios
        beam_size=5,
    )
    text = " ".join(segment.text.strip() for segment in segments)
    logger.info(
        "Transcripcion finalizada: %.1fs de audio, %.1f%% de probabilidad media",
        info.duration,
        info.language_probability * 100,
    )
    return text.strip()
