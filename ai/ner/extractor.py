"""Reconocimiento de entidades clinicas en espanol.

Combina:
- spaCy (modelo es_core_news_sm) para entidades generales (personas, lugares)
- medspacy TargetMatcher con vocabulario medico en espanol para:
  sintomas, condiciones/diagnosticos, medicamentos y alergias
- medspacy Sectionizer para detectar secciones de la historia clinica
"""

import logging
from functools import lru_cache
from typing import Any

import es_core_news_sm
import spacy
from medspacy.section_detection import SectionRule, Sectionizer
from medspacy.target_matcher import TargetMatcher, TargetRule

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Vocabulario medico en espanol (consulta ambulatoria de medicina general)
# ---------------------------------------------------------------------------

SYMPTOM_TERMS = [
    "dolor de cabeza", "cefalea", "fiebre", "náuseas", "náusea", "vómito",
    "vómitos", "tos", "dolor abdominal", "dolor torácico", "diarrea",
    "estreñimiento", "mareo", "vértigo", "fatiga", "cansancio", "insomnio",
    "palpitaciones", "dificultad para respirar", "falta de aire", "ardor",
    "picazón", "hinchazón", "dolor de garganta", "secreción nasal",
    "congestión nasal", "escalofríos", "sudoración", "dolor lumbar",
    "dolor articular", "visión borrosa", "zumbido", "hormigueo",
    "adormecimiento", "dolor", "fiebre alta", "pérdida de apetito",
    "pérdida de peso", "aumento de peso", "sangrado", "tos seca",
    "tos con flemas", "dolor en el pecho", "dolor de espalda",
    "dolor de estómago", "ardor estomacal", "reflujo", "chazos",
    "ronchas", "comezón", "debilidad", "desmayo", "sensación de frío",
    # ampliación por F1 (19/12/2026): gaps detectados en la revisión del gold
    "mareos", "arde el estomago", "duele la garganta", "silba el pecho",
]

CONDITION_TERMS = [
    "hipertensión arterial", "hipertensión", "diabetes", "diabetes tipo 2",
    "diabetes tipo 1", "gastritis", "úlcera", "úlcera péptica", "asma",
    "bronquitis", "gripe", "infección", "infección respiratoria",
    "anemia", "migraña", "artritis", "neumonía", "covid-19",
    "colesterol alto", "hipercolesterolemia", "obesidad", "sobrepeso",
    "depresión", "ansiedad", "hipotiroidismo", "hipertiroidismo",
    "hipertensión esencial", "enfermedad renal", "enfermedad cardiaca",
    "infarto", "accidente cerebrovascular", "epilepsia", "alergia",
    "alergia alimentaria", "rinitis", "sinusitis", "otitis",
    "dermatitis", "eczema", "prostatitis", "cistitis", "infección urinaria",
    "cáncer", "tumor", "quiste", "covid", "gastroenteritis",
    "síndrome de colon irritable", "colon irritable", "hepatitis",
    # ampliación por F1 (19/12/2026): gaps detectados en la revisión del gold
    "presión alta", "hipertenso", "artrosis",
]

MEDICATION_TERMS = [
    "losartán", "metformina", "omeprazol", "amoxicilina", "paracetamol",
    "ibuprofeno", "aspirina", "penicilina", "insulina", "atorvastatina",
    "enalapril", "amlodipino", "cetirizina", "loratadina", "dexametasona",
    "azitromicina", "diclofenaco", "ranitidina", "naproxeno",
    "hidroclorotiazida", "metoprolol", "warfarina", "clopidogrel",
    "salbutamol", "fluticasona", "prednisona", "diazepam", "fluoxetina",
    "sertralina", "levotiroxina", "ácido fólico", "vitamina d",
    "vitamina b12", "calcio", "hierro", "tramadol", "codeina",
    "lansoprazol", "pantoprazol", "ciprofloxacino", "cefalexina",
]

ALLERGY_TERMS = [
    "alérgico a", "alérgica a", "alergia a", "hipersensibilidad a",
    "no tolera", "reacción alérgica",
]

SECTION_TERMS = [
    "anamnesis", "motivo de consulta", "historia de la enfermedad actual",
    "antecedentes", "antecedentes personales", "antecedentes familiares",
    "examen físico", "exploración física", "signos vitales",
    "diagnóstico", "impresión diagnóstica", "diagnóstico presuntivo",
    "tratamiento", "plan de tratamiento", "prescripción", "seguimiento",
]


def _variants(term: str) -> list[str]:
    """Devuelve el termino y su version sin acentos.

    Whisper produce texto con tildes ("hipertensión"), pero tambien puede
    generar texto sin ellas; se indexan ambas variantes.
    """
    import unicodedata

    stripped = (
        unicodedata.normalize("NFKD", term)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    return [term] if stripped == term.lower() else [term, stripped]

# Etiquetas por categoria
LABELS = {
    "SYMPTOM": "Sintoma",
    "CONDITION": "Condicion",
    "MEDICATION": "Medicamento",
    "ALLERGY": "Alergia",
    "SECTION": "Seccion",
}

SECTION_RULES = [
    SectionRule(literal="anamnesis", category="ANAMNESIS"),
    SectionRule(literal="historia de la enfermedad actual", category="ANAMNESIS"),
    SectionRule(literal="motivo de consulta", category="ANAMNESIS"),
    SectionRule(literal="antecedentes", category="ANTECEDENTES"),
    SectionRule(literal="antecedentes personales", category="ANTECEDENTES"),
    SectionRule(literal="antecedentes familiares", category="ANTECEDENTES"),
    SectionRule(literal="examen fisico", category="EXAMEN_FISICO"),
    SectionRule(literal="examen físico", category="EXAMEN_FISICO"),
    SectionRule(literal="exploracion fisica", category="EXAMEN_FISICO"),
    SectionRule(literal="exploración física", category="EXAMEN_FISICO"),
    SectionRule(literal="signos vitales", category="EXAMEN_FISICO"),
    SectionRule(literal="diagnostico", category="DIAGNOSTICO"),
    SectionRule(literal="diagnóstico", category="DIAGNOSTICO"),
    SectionRule(literal="impresion diagnostica", category="DIAGNOSTICO"),
    SectionRule(literal="impresión diagnóstica", category="DIAGNOSTICO"),
    SectionRule(literal="diagnostico presuntivo", category="DIAGNOSTICO"),
    SectionRule(literal="diagnóstico presuntivo", category="DIAGNOSTICO"),
    SectionRule(literal="tratamiento", category="TRATAMIENTO"),
    SectionRule(literal="plan de tratamiento", category="TRATAMIENTO"),
    SectionRule(literal="prescripcion", category="TRATAMIENTO"),
    SectionRule(literal="prescripción", category="TRATAMIENTO"),
]


def _rules_by_label() -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for label, terms in {
        "SYMPTOM": SYMPTOM_TERMS,
        "CONDITION": CONDITION_TERMS,
        "MEDICATION": MEDICATION_TERMS,
        "ALLERGY": ALLERGY_TERMS,
        "SECTION": SECTION_TERMS,
    }.items():
        # Indexa cada termino con y sin acentos
        expanded: list[str] = []
        for term in terms:
            for variant in _variants(term):
                if variant not in expanded:
                    expanded.append(variant)
        result[label] = expanded
    return result


@lru_cache
def get_nlp():
    """Carga el pipeline NER una sola vez (lazy)."""
    logger.info("Cargando pipeline NER (spaCy es_core_news_sm + medspacy)")
    nlp = es_core_news_sm.load()

    # TargetMatcher: terminos medicos en espanol (phrase_matcher_attr="LOWER")
    nlp.add_pipe("medspacy_target_matcher", first=True)
    matcher = nlp.get_pipe("medspacy_target_matcher")
    for label, terms in _rules_by_label().items():
        for term in terms:
            matcher.add(TargetRule(term, label))

    # Sectionizer: secciones de la historia clinica (sin reglas en ingles).
    # newline_pattern permite que el encabezado termine en ":" ademas de salto
    # de linea (util en transcripciones orales de una sola linea).
    nlp.add_pipe(
        "medspacy_sectionizer",
        config={
            "rules": None,
            "language_code": "es",
            "newline_pattern": "[:\\n\\r]+[\\s]*$",
        },
    )
    sectionizer = nlp.get_pipe("medspacy_sectionizer")
    sectionizer.add(SECTION_RULES)

    logger.info("Pipeline NER listo")
    return nlp


def extract_entities(text: str) -> list[dict[str, Any]]:
    """Extrae entidades clinicas del texto.

    Returns:
        Lista de dicts: {text, label, label_name, start, end}
    """
    if not text or not text.strip():
        return []

    nlp = get_nlp()
    doc = nlp(text)

    entities: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()

    def _has_letter(value: str) -> bool:
        return any(ch.isalpha() for ch in value)

    # Secciones del Sectionizer: medspacy las registra en doc._.sections
    # (doc._sections NO existe; el antiguo bucle nunca se ejecutaba).
    # title_start/title_end son indices de TOKEN: se convierten a caracteres.
    # Mapa span titulo -> (categoria, texto) para enriquecer y anadir.
    secciones: dict[tuple[int, int], tuple[str, str]] = {}
    for section in getattr(doc._, "sections", []) or []:
        ts = getattr(section, "title_start", -1)
        te = getattr(section, "title_end", -1)
        if ts < 0 or te <= ts:
            continue
        categoria = (
            getattr(section, "label", None)
            or getattr(section, "category", None)
            or "SECTION"
        )
        start = doc[ts].idx
        end = doc[te - 1].idx + len(doc[te - 1].text)
        secciones[(start, end)] = (categoria, doc[ts:te].text)

    def _categoria_de_span(start: int, end: int) -> str | None:
        """Categoria de la seccion cuyo titulo coincida (o este contenido en) el span."""
        if (start, end) in secciones:
            return secciones[(start, end)][0]
        for (s, e), (cat, _texto) in secciones.items():
            if start <= s and e <= end:
                return cat
        return None

    # Entidades de reglas (medspacy) + NER estadistico de spaCy
    for ent in doc.ents:
        key = (ent.start_char, ent.end_char)
        if key in seen:
            continue
        # Descarta ruido: solo digitos/puntuacion (p. ej. "1", "3,")
        if not _has_letter(ent.text):
            continue
        seen.add(key)
        label = ent.label_
        # HU22: confianza por origen - las reglas de vocabulario (target_rule)
        # son deterministicas (alta); el NER estadistico es sensible al contexto
        # (baja) y el medico debe revisarlo manualmente.
        if label == "SECTION":
            confianza = "alta"
        else:
            confianza = (
                "alta" if getattr(ent._, "target_rule", None) is not None else "baja"
            )
        entities.append(
            {
                "text": ent.text,
                "label": label,
                "label_name": LABELS.get(label, label),
                "start": ent.start_char,
                "end": ent.end_char,
                "confianza": confianza,
            }
        )

    # Enriquece los encabezados detectados por el vocabulario (TargetMatcher)
    # con la categoria que les asigno el Sectionizer.
    for ent in entities:
        if ent["label"] == "SECTION" and "section" not in ent:
            categoria = _categoria_de_span(ent["start"], ent["end"])
            if categoria:
                ent["section"] = categoria

    # Secciones detectadas por el Sectionizer, sin duplicados ni solapes con
    # entidades ya registradas (p. ej. "antecedentes personales" cubre al
    # titulo corto "antecedentes").
    for (start, end), (categoria, texto_titulo) in secciones.items():
        if any(s <= start and end <= e for (s, e) in seen):
            continue
        seen.add((start, end))
        entities.append(
            {
                "text": texto_titulo,
                "label": "SECTION",
                "label_name": LABELS["SECTION"],
                "section": categoria,
                "start": start,
                "end": end,
                # HU22: los encabezados de seccion son deterministicos
                "confianza": "alta",
            }
        )

    entities.sort(key=lambda e: e["start"])
    logger.info("NER: %d entidades extraidas de %d caracteres", len(entities), len(text))
    return entities
