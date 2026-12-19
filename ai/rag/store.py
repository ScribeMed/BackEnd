"""Almacen RAG con ChromaDB (ejemplos few-shot + guias MINSA)."""

import json
import logging
from functools import lru_cache
from pathlib import Path

import chromadb

from core.config import settings

logger = logging.getLogger(__name__)

KNOWLEDGE_FILE = Path(__file__).parent / "knowledge.json"
COLLECTION = "scribemed_knowledge"


@lru_cache
def get_client() -> chromadb.ClientAPI:
    db_path = Path(settings.chromadb_path).resolve()
    db_path.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(db_path))


@lru_cache
def get_collection():
    """Devuelve la coleccion, ingiriendo el conocimiento la primera vez."""
    client = get_client()
    collection = client.get_or_create_collection(
        name=COLLECTION,
        metadata={"hnsw:space": "cosine"},
    )

    if collection.count() == 0:
        _ingest(collection)
    return collection


def _ingest(collection) -> None:
    """Carga knowledge.json en la coleccion."""
    if not KNOWLEDGE_FILE.exists():
        logger.warning("No existe %s; RAG sin conocimiento", KNOWLEDGE_FILE)
        return

    items = json.loads(KNOWLEDGE_FILE.read_text(encoding="utf-8"))

    ids, documents, metadatas = [], [], []
    for item in items:
        if item["type"] == "ejemplo":
            # Indexa la transcripcion completa y la historia generada
            doc_ejemplo = (
                f"EJEMPLO de consulta. Transcripcion: {item['transcripcion']} "
                f"Historia clinica resultante: {json.dumps(item['historia'], ensure_ascii=False)}"
            )
            ids.append(item["id"])
            documents.append(doc_ejemplo)
            metadatas.append({"type": "ejemplo", "title": item["title"]})
        else:
            ids.append(item["id"])
            documents.append(f"{item['title']}. {item['contenido']}")
            metadatas.append({"type": "guia", "title": item["title"]})

    collection.add(ids=ids, documents=documents, metadatas=metadatas)
    logger.info("RAG: %d documentos ingeridos en ChromaDB", len(ids))


def retrieve(query: str, top_k: int | None = None) -> list[dict]:
    """Busca los fragmentos mas relevantes para la consulta.

    Returns:
        Lista de {id, text, score, type, title}.
    """
    k = top_k or settings.rag_top_k
    collection = get_collection()

    if collection.count() == 0:
        return []

    result = collection.query(
        query_texts=[query],
        n_results=min(k, collection.count()),
        include=["documents", "metadatas", "distances"],
    )

    docs = result.get("documents", [[]])[0]
    metas = result.get("metadatas", [[]])[0]
    dists = result.get("distances", [[]])[0]
    ids = result.get("ids", [[]])[0]

    return [
        {
            "id": ids[i],
            "text": docs[i],
            "score": round(1 - dists[i], 4),  # cosine distance -> similitud
            "type": metas[i].get("type", ""),
            "title": metas[i].get("title", ""),
        }
        for i in range(len(docs))
    ]


def reset() -> None:
    """Elimina la coleccion (util para re-ingestar knowledge.json)."""
    client = get_client()
    try:
        client.delete_collection(COLLECTION)
    except Exception:
        pass
    get_collection.cache_clear()
    get_client.cache_clear()
