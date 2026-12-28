"""Pipeline de generacion de historia clinica: RAG -> Qwen2.5 -> FHIR."""

import logging
from datetime import date

from ai.fhir.mapper import HistoriaClinica, build_bundle, summarize
from ai.llm.client import LLMError, extract_json, generate
from ai.rag import store as rag
from core.config import settings

logger = logging.getLogger(__name__)


class FormatoNoReconocido(RuntimeError):
    """HU10 esc.2: el LLM respondio en parrafo unico, sin el JSON de secciones.

    El router guarda ``texto`` como contenido (clave ``resumen``) y la vista
    lo renderiza bajo la seccion unica "Resumen Clinico" con el aviso
    "Formato de secciones no reconocido".
    """

    def __init__(self, texto: str):
        super().__init__("El modelo no devolvio el formato de secciones esperado")
        self.texto = texto

SYSTEM_PROMPT = """Eres ScribeMed, un asistente clinico que redacta historias clinicas ambulatorias en espanol para medicos generales del Peru.

Reglas estrictas:
1. Usa SOLO la informacion de la transcripcion. NO inventes datos, cifras, examenes ni antecedentes que no esten mencionados. ScribeMed es una herramienta de documentacion clinica: NO emitas diagnosticos automaticos ni sugieras tratamientos; redacta unicamente lo que el medico dice o lo que se deriva directamente de lo transcrito.
2. Si un campo no esta mencionado, dejalo vacio ("") o como lista vacia []. EXCEPCION (HU20): motivo_consulta, diagnostico y tratamiento NUNCA deben quedar vacios: motivo_consulta resume lo que motiva la consulta a partir de lo transrito; diagnostico documenta la impresion diagnostica expresada por el medico o descrita en la transcripcion (si el medico no la formula, escribe "Impresion diagnostica a evaluar por el medico"); tratamiento documenta el plan terapeutico indicado por el medico (si el medico no indico tratamiento, escribe "Plan sintomatico a evaluar por el medico").
3. Responde EXCLUSIVAMENTE con un objeto JSON valido, sin markdown, sin comentarios ni texto adicional.
4. Escribe en espanol natural, con terminologia medica apropiada.
5. Preserva los valores numericos exactos (tension arterial, temperatura, dosis).
6. Ademas, llena el campo "dudas": lista los puntos de la transcripcion que quedaron ambiguos, poco claros o incompletos (p. ej. nombres de medicamentos difusos, cifras que no se entienden, datos faltantes que afectan el diagnostico). Si todo es claro, dejalo como [].

7. Filtra el ruido conversacional: saludos, despedidas, agradecimientos, temas triviales y charla social que no aporten al cuadro clinico NO se reflejan en la nota; la historia queda enfocada en motivo, sintomas, examen fisico, diagnostico y tratamiento.

Formato de respuesta exacto:
{
  "motivo_consulta": "",
  "sintomas": [],
  "antecedentes": [],
  "examen_fisico": "",
  "diagnostico": "",
  "tratamiento": "",
  "seguimiento": "",
  "alergias": [],
  "dudas": []
}

Donde:
- motivo_consulta: motivo principal con tiempo de evolucion
- sintomas: lista de sintomas referidos por el paciente
- antecedentes: antecedentes personales, familiares y tratamientos en curso
- examen_fisico: hallazgos objetivos mencionados (signos vitales si los hay)
- diagnostico: impresion diagnostica; separa varios diagnosticos con ";"
- tratamiento: plan terapeutico; separa medicamentos con ";"
- seguimiento: indicaciones de control y proxima cita
- alergias: solo alergias explicitamente reportadas (medicamentos, alimentos, otros)
- dudas: puntos dudosos para revision manual por el medico (HU22); [] si no hay"""


def _build_query(transcripcion: str, entities: list[dict] | None) -> str:
    # Trunca transcripciones muy largas (consultas de 45 min) para que
    # system + RAG + salida quepan en num_ctx sin salirse del contexto
    max_chars = settings.llm_max_input_chars
    texto = transcripcion
    if len(texto) > max_chars:
        texto = texto[:max_chars] + " [...transcripcion truncada...]"
        logger.info(
            "Transcripcion truncada de %d a %d caracteres", len(transcripcion), max_chars
        )

    parts = [f"Transcripcion de la consulta: {texto}"]
    if entities:
        ent_text = ", ".join(
            sorted({f"{e['text']} ({e['label']})" for e in entities})
        )
        parts.append(f"Entidades clinicas detectadas: {ent_text}")
    return "\n".join(parts)


def _build_prompt(
    transcripcion: str,
    entities: list[dict] | None,
    paciente: dict,
    contexto_rag: list[dict],
) -> str:
    lines = [
        "Paciente: "
        f"{paciente['first_name']} {paciente['last_name']}, "
        f"edad: {_age(paciente['birth_date'])}, sexo: {_sex_label(paciente['sex'])}.",
        "",
        _build_query(transcripcion, entities),
    ]

    if contexto_rag:
        lines.append("")
        lines.append("Contexto de referencia (guias y ejemplos clinicos):")
        for item in contexto_rag:
            lines.append(f"- [{item['type']}] {item['title']}: {item['text'][:600]}")

    lines.append("")
    lines.append(
        "Genera la historia clinica estructurada en JSON segun el formato indicado."
    )
    return "\n".join(lines)


def _age(birth_date: date) -> str:
    from datetime import date as _date

    today = _date.today()
    years = today.year - birth_date.year - (
        (today.month, today.day) < (birth_date.month, birth_date.day)
    )
    return f"{years} anios"


def _sex_label(sex: str) -> str:
    return {"M": "masculino", "F": "femenino"}.get(sex, sex)


def generate_historia(
    transcripcion: str,
    paciente: dict,
    entities: list[dict] | None = None,
) -> tuple[HistoriaClinica, list[dict]]:
    """Ejecuta RAG + LLM y devuelve la historia estructurada.

    Returns:
        (HistoriaClinica, fragmentos RAG usados)

    Raises:
        LLMError: si Ollama falla o la respuesta es vacia.
        FormatoNoReconocido: si el modelo respondio pero sin el JSON de
            secciones esperado (HU10 esc.2).
    """
    query = _build_query(transcripcion, entities)
    try:
        fragmentos = rag.retrieve(query)
    except Exception as exc:  # RAG es opcional: no debe tumbar el pipeline
        logger.warning("RAG no disponible (%s); se genera sin contexto", exc)
        fragmentos = []

    prompt = _build_prompt(transcripcion, entities, paciente, fragmentos)
    raw = generate(prompt=prompt, system=SYSTEM_PROMPT)

    try:
        data = extract_json(raw)
        historia = HistoriaClinica.model_validate(data)
    except Exception as exc:
        # HU10 esc.2: parrafo unico en vez de variables JSON esperadas ->
        # el router persiste el texto crudo y la vista avisa al medico.
        raise FormatoNoReconocido(raw) from exc

    # Fallback: si no detecto alergias, usa las entidades del NER
    if not historia.alergias and entities:
        historia.alergias = [
            e["text"]
            for e in entities
            if e["label"] == "ALLERGY"
        ]

    logger.info(
        "Historia generada: %d sintomas, %d antecedentes, dx='%s'",
        len(historia.sintomas),
        len(historia.antecedentes),
        historia.diagnostico[:60],
    )
    return historia, fragmentos


def generate_fhir_bundle(
    historia: HistoriaClinica,
    paciente: dict,
    medico_id: int,
    consulta_id: int,
    fecha: str,
) -> dict:
    """Construye el Bundle FHIR y devuelve (bundle, conteo)."""
    bundle = build_bundle(
        historia=historia,
        patient=paciente,
        medico_id=medico_id,
        consulta_id=consulta_id,
        fecha=fecha,
    )
    return bundle, summarize(bundle)


__all__ = [
    "HistoriaClinica",
    "LLMError",
    "FormatoNoReconocido",
    "generate_historia",
    "generate_fhir_bundle",
]
