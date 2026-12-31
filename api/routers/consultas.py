import logging
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from ai.ner.extractor import extract_entities
from ai.fhir.mapper import summarize
from ai.pipeline.generate import FormatoNoReconocido
from ai.whisper.transcriber import transcribe
from api.dependencies import get_current_user, require_role
from core.database import get_db
from core.security import Role
from models.consulta import Consulta
from models.historia import Historia
from models.patient import Patient
from models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/consultas", tags=["consultas"])


def _datos_paciente(paciente: Patient, consulta_id: int | None = None) -> dict:
    """Diccionario comun del paciente (pipeline, PDF y backup).

    Prioridad 6: antes se construia 3 veces con dos nombres distintos
    (paciente_data / patient_data).
    """
    datos = {
        "id": paciente.id,
        "first_name": paciente.first_name,
        "last_name": paciente.last_name,
        "dni": paciente.dni,
        "birth_date": paciente.birth_date,
        "sex": paciente.sex,
    }
    if consulta_id is not None:
        datos["consulta_id"] = consulta_id
    return datos


def _nombre_pdf(consulta_id: int, paciente: Patient) -> str:
    """Nombre descargable del PDF (misma formula en PDF y backup)."""
    return (
        f"historia_consulta_{consulta_id}_"
        f"{paciente.last_name}_{paciente.first_name}.pdf"
    ).replace(" ", "_")


class EntityResponse(BaseModel):
    text: str
    label: str
    label_name: str
    start: int
    end: int
    # HU22: origen de la entidad (regla = alta, NER estadistico = baja)
    confianza: str = "alta"


class EntitiesResponse(BaseModel):
    consulta_id: int
    transcription: str
    entities: list[EntityResponse]
    count: int


class HistoriaGeneradaResponse(BaseModel):
    historia_id: int
    consulta_id: int
    status: str
    contenido: dict
    fhir: dict
    fhir_summary: dict[str, int]
    rag_context: list[dict]
    # HU21: secciones clinicas marcadas como revisadas por el medico
    secciones_revisadas: dict = {}


class ConsultaCreate(BaseModel):
    patient_id: int
    # HU17: consentimiento informado atestiguado por el medico
    consentimiento: bool = False


class ConsultaResponse(BaseModel):
    id: int
    patient_id: int
    medico_id: int
    # B2: nombre del medico para la cabecera de la consulta (sin ID crudo)
    medico_nombre: str = ""
    status: str
    transcription: str | None
    consentimiento: bool
    # HU22: confianza de la transcripcion ASR (None si no hay audio)
    confianza_asr: float | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


@router.post("", response_model=ConsultaResponse, status_code=status.HTTP_201_CREATED)
def create_consulta(
    body: ConsultaCreate,
    db: Session = Depends(get_db),
    # HU23: alta solo de medico/admin; enfermeria es solo lectura.
    current_user: User = Depends(require_role(Role.medico, Role.admin)),
) -> Consulta:
    if db.get(Patient, body.patient_id) is None:
        raise HTTPException(status_code=404, detail="Paciente no encontrado")

    consulta = Consulta(
        patient_id=body.patient_id,
        medico_id=current_user.id,
        status="pendiente",
        consentimiento=body.consentimiento,
    )
    db.add(consulta)
    db.commit()
    db.refresh(consulta)
    return consulta


@router.get("", response_model=list[ConsultaResponse])
def list_consultas(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[Consulta]:
    # joinedload: evita N+1 al resolver medico_nombre en las 100 filas
    return (
        db.query(Consulta)
        .options(joinedload(Consulta.medico))
        .order_by(Consulta.id.desc())
        .limit(100)
        .all()
    )


@router.get("/{consulta_id}", response_model=ConsultaResponse)
def get_consulta(
    consulta_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Consulta:
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")
    return consulta


class ConsentimientoUpdate(BaseModel):
    """HU17: el medico da fe de la aceptacion del paciente."""

    consentimiento: bool


@router.patch("/{consulta_id}", response_model=ConsultaResponse)
def update_consentimiento(
    consulta_id: int,
    body: ConsentimientoUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.medico, Role.admin)),
) -> Consulta:
    """HU17 esc.1: registra la aceptacion del consentimiento informado.

    El frontend lo envia al pulsar "Iniciar grabacion" (paso 2); el 409 del
    endpoint de audio sigue exigiendo que este marcado.
    """
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")
    consulta.consentimiento = body.consentimiento
    db.commit()
    db.refresh(consulta)
    return consulta


class TranscripcionUpdate(BaseModel):
    """R01 (tesis): correccion manual de la transcripcion por el medico."""

    transcription: str


@router.patch("/{consulta_id}/transcripcion", response_model=ConsultaResponse)
def corregir_transcripcion(
    consulta_id: int,
    body: TranscripcionUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.medico, Role.admin)),
) -> Consulta:
    """Mitigacion R01: el medico revisa y corrige la transcripcion.

    Se habilita desde la pestana Transcripcion del detalle. Si la consulta
    quedo "pendiente" (HU03: sin voz humana), la correccion manual la
    habilita para generar la historia.
    """
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")
    texto = body.transcription.strip()
    if not texto:
        raise HTTPException(
            status_code=400, detail="La transcripción no puede quedar vacía"
        )
    consulta.transcription = texto
    if consulta.status == "pendiente":
        consulta.status = "transcrita"
    db.commit()
    db.refresh(consulta)
    return consulta


ALLOWED_AUDIO_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/wav",
    "audio/mpeg",
    "audio/mp4",
    "audio/x-m4a",
}


@router.get("/{consulta_id}/entidades", response_model=EntitiesResponse)
def get_entities(
    consulta_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> EntitiesResponse:
    """Ejecuta el pipeline NER (medspacy + spaCy) sobre la transcripcion."""
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")
    if not consulta.transcription:
        raise HTTPException(status_code=409, detail="La consulta aun no tiene transcripcion")

    entities = extract_entities(consulta.transcription)
    return EntitiesResponse(
        consulta_id=consulta.id,
        transcription=consulta.transcription,
        entities=[EntityResponse(**e) for e in entities],
        count=len(entities),
    )


@router.post("/{consulta_id}/audio", response_model=ConsultaResponse)
async def upload_and_transcribe(
    consulta_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.medico, Role.admin)),
) -> Consulta:
    """Recibe el audio grabado, lo transcribe con Whisper y guarda el texto.

    El archivo temporal se elimina siempre tras el proceso (privacidad).
    Requiere consentimiento informado registrado (HU17) y rol medico/admin
    (HU23: enfermeria es solo lectura).
    """
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")

    # HU17: sin consentimiento no se captura audio
    if not consulta.consentimiento:
        raise HTTPException(
            status_code=409,
            detail="Se requiere consentimiento del paciente para iniciar la captura de audio",
        )

    content_type = (file.content_type or "").split(";")[0].strip()
    if content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(status_code=415, detail=f"Tipo de audio no soportado: {content_type}")

    suffix = Path(file.filename or "audio.webm").suffix or ".webm"
    tmp_path = Path(tempfile.gettempdir()) / f"consulta_{consulta_id}_{uuid.uuid4().hex}{suffix}"

    try:
        tmp_path.write_bytes(await file.read())

        consulta.status = "procesando"
        db.commit()

        # La transcripcion es bloqueante: se ejecuta en el threadpool
        t0 = time.perf_counter()
        text, confianza_asr = await run_in_threadpool(transcribe, str(tmp_path))
        duracion = time.perf_counter() - t0
    except Exception:
        logger.exception("Fallo la transcripcion de la consulta %s", consulta_id)
        consulta.status = "pendiente"
        db.commit()
        raise HTTPException(status_code=500, detail="Error al transcribir el audio") from None
    finally:
        # Siempre se borra el audio temporal (dato sensible).
        # HU05: si el borrado falla, el archivo se marca como "huerfano"
        # y el cron de mantenimiento (tick <= 5 min) lo elimina dentro de
        # la primera hora, como exige la tesis.
        try:
            tmp_path.unlink(missing_ok=True)
            # HU05 esc.1: verificacion interna de que el archivo ya no existe
            if tmp_path.exists():
                raise OSError("el archivo persiste tras unlink")
        except OSError:
            logger.warning(
                "No se pudo borrar %s; se marca como huerfano", tmp_path
            )
            try:
                tmp_path.rename(tmp_path.with_name(tmp_path.name + ".huerfano"))
            except OSError:
                logger.exception("No se pudo marcar como huerfano %s", tmp_path)
        else:
            logger.info(
                "HU05: archivo temporal %s borrado y verificado (ya no existe)",
                tmp_path,
            )

    if not (text or "").strip():
        # HU03: audio sin voz -> literal del criterio y se interrumpe el
        # flujo (el frontend queda sin transcripcion y no puede generar).
        consulta.status = "pendiente"
        db.commit()
        raise HTTPException(
            status_code=422,
            detail=(
                "No se detectó voz humana en la grabación, "
                "por favor intente nuevamente"
            ),
        )

    consulta.transcription = text
    consulta.status = "transcrita"
    # HU29: registra el tiempo de transcripcion para el panel de metricas
    consulta.duracion_transcripcion_s = round(duracion, 3)
    # HU22: confianza ASR para la senal de baja confianza
    consulta.confianza_asr = confianza_asr
    db.commit()
    db.refresh(consulta)
    return consulta


@router.get("/{consulta_id}/historia", response_model=HistoriaGeneradaResponse)
def get_historia_by_consulta(
    consulta_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> HistoriaGeneradaResponse:
    """Devuelve la historia clinica ya generada para una consulta."""
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")

    historia = db.query(Historia).filter(Historia.consulta_id == consulta_id).first()
    if historia is None:
        raise HTTPException(
            status_code=404, detail="La consulta aun no tiene historia clinica"
        )

    return HistoriaGeneradaResponse(
        historia_id=historia.id,
        consulta_id=consulta_id,
        status=historia.status,
        contenido=historia.contenido or {},
        fhir=historia.fhir_json or {},
        fhir_summary=summarize(historia.fhir_json or {}),
        rag_context=historia.rag_context or [],
        secciones_revisadas=historia.secciones_revisadas or {},
    )


@router.post("/{consulta_id}/historia", response_model=HistoriaGeneradaResponse)
async def generate_historia_endpoint(
    consulta_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_role(Role.medico, Role.admin)),
) -> HistoriaGeneradaResponse:
    """Pipeline completo: transcripcion + NER -> RAG -> Qwen2.5 -> FHIR R4.

    Genera (o regenera) la historia clinica de la consulta y la persiste.
    """
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")
    if not consulta.transcription:
        raise HTTPException(
            status_code=409, detail="La consulta aun no tiene transcripcion"
        )

    paciente = consulta.patient
    paciente_data = _datos_paciente(paciente)

    consulta.status = "estructurando"
    db.commit()

    t0 = time.perf_counter()
    try:
        # NER: enriquece el prompt con entidades detectadas
        entities = extract_entities(consulta.transcription)

        # RAG + LLM + mapeo FHIR (bloqueante: fuera del event loop)
        def _run() -> tuple:
            from ai.pipeline.generate import generate_fhir_bundle, generate_historia

            historia, fragmentos = generate_historia(
                transcripcion=consulta.transcription,
                paciente=paciente_data,
                entities=entities,
            )
            bundle, summary = generate_fhir_bundle(
                historia=historia,
                paciente=paciente_data,
                medico_id=consulta.medico_id,
                consulta_id=consulta.id,
                fecha=consulta.created_at.date().isoformat(),
            )
            return historia, fragmentos, bundle, summary

        historia, fragmentos, bundle, summary = await run_in_threadpool(_run)
    except FormatoNoReconocido as exc:
        # HU10 esc.2: el LLM respondio en parrafo unico en vez del JSON de
        # secciones -> se persiste el texto crudo y la vista lo muestra bajo
        # "Resumen Clinico" con el aviso "Formato de secciones no reconocido".
        logger.warning(
            "Formato de secciones no reconocido en la consulta %s", consulta_id
        )
        consulta.status = "transcrita"
        historia_row = (
            db.query(Historia).filter(Historia.consulta_id == consulta.id).first()
        )
        if historia_row is None:
            historia_row = Historia(consulta_id=consulta.id)
            db.add(historia_row)
        contenido = {"resumen": exc.texto}
        historia_row.contenido = contenido
        historia_row.fhir_json = {}
        historia_row.status = "borrador"
        # HU21: sin secciones estructuradas no hay nada revisado
        historia_row.secciones_revisadas = {}
        # Sin generacion valida no hay fuentes RAG que conservar
        historia_row.rag_context = []
        historia_row.duracion_generacion_s = round(time.perf_counter() - t0, 3)
        db.commit()
        db.refresh(historia_row)
        return HistoriaGeneradaResponse(
            historia_id=historia_row.id,
            consulta_id=consulta.id,
            status=historia_row.status,
            contenido=contenido,
            fhir={},
            fhir_summary={},
            secciones_revisadas={},
            rag_context=[],
        )
    except Exception as exc:
        logger.exception("Fallo la generacion de historia de la consulta %s", consulta_id)
        # HU18 esc.2: el estado pasa a "Error en el procesamiento" y la vista
        # habilita el reintento (mismo requisito que /grabacion).
        consulta.status = "error_procesamiento"
        db.commit()
        from ai.llm.client import LLMError, LLMTimeoutError

        if isinstance(exc, LLMTimeoutError):
            # HU08: literal exacto del criterio de aceptacion de la tesis
            raise HTTPException(
                status_code=504,
                detail=(
                    "El servicio de inteligencia artificial tardó demasiado, "
                    "presione el botón para reintentar"
                ),
            ) from None
        if isinstance(exc, LLMError):
            raise HTTPException(status_code=503, detail=str(exc)) from None
        raise HTTPException(
            status_code=500, detail="Error al generar la historia clinica"
        ) from None

    contenido = historia.model_dump()

    # Reutiliza la historia existente de la consulta si ya hay una
    historia_row = (
        db.query(Historia).filter(Historia.consulta_id == consulta.id).first()
    )
    if historia_row is None:
        historia_row = Historia(consulta_id=consulta.id)
        db.add(historia_row)

    historia_row.contenido = contenido
    historia_row.fhir_json = bundle
    historia_row.status = "borrador"
    # HU21: al regenerar el contenido cambia -> toca revisar de nuevo
    historia_row.secciones_revisadas = {}
    # Fuentes RAG: se persisten para que el GET las devuelva tras recargar
    historia_row.rag_context = [
        {"id": f["id"], "title": f["title"], "type": f["type"], "score": f["score"]}
        for f in fragmentos
    ]
    # HU29: tiempo de generacion (NER + RAG + LLM + mapeo FHIR)
    historia_row.duracion_generacion_s = round(time.perf_counter() - t0, 3)

    consulta.status = "estructurada"
    db.commit()
    db.refresh(historia_row)

    return HistoriaGeneradaResponse(
        historia_id=historia_row.id,
        consulta_id=consulta.id,
        status=historia_row.status,
        contenido=contenido,
        fhir=bundle,
        fhir_summary=summary,
        secciones_revisadas=historia_row.secciones_revisadas or {},
        rag_context=[
            {"id": f["id"], "title": f["title"], "type": f["type"], "score": f["score"]}
            for f in fragmentos
        ],
    )


@router.get("/{consulta_id}/pdf")
def download_historia_pdf(
    consulta_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Response:
    """Descarga el PDF de la historia clinica de la consulta (Sprint 6)."""
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")

    historia = db.query(Historia).filter(Historia.consulta_id == consulta_id).first()
    if historia is None or not historia.contenido:
        raise HTTPException(
            status_code=404, detail="La consulta aun no tiene historia clinica"
        )

    paciente = consulta.patient
    medico = db.get(User, consulta.medico_id)

    patient_data = _datos_paciente(paciente, consulta_id)

    from ai.pdf.generator import generate_pdf

    try:
        pdf_bytes = generate_pdf(
            contenido=historia.contenido,
            fhir_bundle=historia.fhir_json or {},
            patient=patient_data,
            medico_nombre=medico.full_name if medico else "",
            fecha_consulta=consulta.created_at,
        )
    except Exception:
        logger.exception("Fallo la generacion del PDF de la consulta %s", consulta_id)
        raise HTTPException(
            status_code=500, detail="Error al generar el PDF"
        ) from None

    filename = _nombre_pdf(consulta_id, paciente)

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(pdf_bytes)),
        },
    )


class BackupResponse(BaseModel):
    ok: bool
    configured: bool
    detail: str
    file: dict | None = None


@router.post("/{consulta_id}/backup", response_model=BackupResponse)
async def backup_to_drive(
    consulta_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> BackupResponse:
    """Genera el PDF y lo sube a Google Drive (backup en la nube, Sprint 6).

    Responde 503 si Drive no esta configurado (la app funciona igual sin backup).
    """
    consulta = db.get(Consulta, consulta_id)
    if consulta is None:
        raise HTTPException(status_code=404, detail="Consulta no encontrada")

    historia = db.query(Historia).filter(Historia.consulta_id == consulta_id).first()
    if historia is None or not historia.contenido:
        raise HTTPException(
            status_code=404, detail="La consulta aun no tiene historia clinica"
        )

    from ai.backup import drive
    from ai.pdf.generator import generate_pdf

    if not drive.is_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "Backup a Google Drive no configurado. Define "
                "GOOGLE_CREDENTIALS_FILE y GOOGLE_DRIVE_FOLDER_ID en .env"
            ),
        )

    paciente = consulta.patient
    patient_data = _datos_paciente(paciente, consulta_id)

    pdf_bytes = generate_pdf(
        contenido=historia.contenido,
        fhir_bundle=historia.fhir_json or {},
        patient=patient_data,
        fecha_consulta=consulta.created_at,
    )

    filename = _nombre_pdf(consulta_id, paciente)

    try:
        file_info = await run_in_threadpool(drive.upload_pdf, pdf_bytes, filename)
    except drive.BackupError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None

    return BackupResponse(
        ok=True, configured=True, detail="PDF subido a Google Drive", file=file_info
    )
