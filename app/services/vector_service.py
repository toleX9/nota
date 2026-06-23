"""
app/services/vector_service.py

ChromaDB-backed vector search using Google text-embedding-004.

Architecture:
  - One persistent ChromaDB collection per deployment (all users share it)
  - Each chunk is stored with metadata: document_id, user_id, chunk_index
  - At query time, filter by document_id(s) to scope the search
  - Embeddings are generated via the Gemini embedding API (free tier friendly)

Embedding model: text-embedding-004
  - 768-dimensional embeddings
  - Optimised for retrieval tasks
  - Free tier: 1500 requests/minute

ChromaDB storage: ./chroma_db/  (relative to where uvicorn is started)
  - Persistent on disk — survives restarts
  - No external server needed
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

import chromadb
from chromadb.config import Settings
from google import genai
from google.genai import types

from app.services.chunk_service import split_into_chunks

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────
_API_KEY       = os.getenv("GEMINI_API_KEY", "")
EMBED_MODEL    = "text-embedding-004"
COLLECTION     = "study_chunks"
CHROMA_PATH    = os.getenv("CHROMA_PATH", "./chroma_db")
TOP_K_VECTOR   = 6     # chunks returned per query
EMBED_BATCH    = 50    # embed this many chunks per API call (rate limit friendly)

# Lazy singleton — created on first use, not at import time.
# genai.Client() makes a network call; doing it at module level blocks the
# event loop and causes import-time hangs in the FastAPI async context.
_CLIENT: "genai.Client | None" = None


def _get_client() -> "genai.Client":
    global _CLIENT
    if _CLIENT is None:
        if not _API_KEY:
            raise ValueError("GEMINI_API_KEY not set — cannot generate embeddings.")
        _CLIENT = genai.Client(api_key=_API_KEY)
    return _CLIENT


# ── ChromaDB client (lazy singleton) ─────────────────────────────────────────
_chroma_client: chromadb.ClientAPI | None = None
_collection: chromadb.Collection | None   = None


def _get_collection() -> chromadb.Collection:
    global _chroma_client, _collection
    if _collection is not None:
        return _collection

    Path(CHROMA_PATH).mkdir(parents=True, exist_ok=True)
    _chroma_client = chromadb.PersistentClient(
        path=CHROMA_PATH,
        settings=Settings(anonymized_telemetry=False),
    )
    _collection = _chroma_client.get_or_create_collection(
        name=COLLECTION,
        metadata={"hnsw:space": "cosine"},   # cosine similarity
    )
    logger.info(f"ChromaDB collection '{COLLECTION}' ready at {CHROMA_PATH}")
    return _collection


# ── Embedding ─────────────────────────────────────────────────────────────────

def _embed_texts(texts: list[str]) -> list[list[float]]:
    """
    Generate embeddings for a list of texts using text-embedding-004.
    Batches requests to stay within rate limits.
    Returns list of embedding vectors (one per text).
    """
    client = _get_client()
    all_embeddings: list[list[float]] = []

    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i: i + EMBED_BATCH]
        response = client.models.embed_content(
            model=EMBED_MODEL,
            contents=batch,
            config=types.EmbedContentConfig(
                task_type="RETRIEVAL_DOCUMENT",
            ),
        )
        for emb in response.embeddings:
            all_embeddings.append(emb.values)

    return all_embeddings


def _embed_query(query: str) -> list[float]:
    """Embed a single query string for retrieval."""
    client = _get_client()
    response = client.models.embed_content(
        model=EMBED_MODEL,
        contents=[query],
        config=types.EmbedContentConfig(
            task_type="RETRIEVAL_QUERY",
        ),
    )
    return response.embeddings[0].values


# ── Indexing ──────────────────────────────────────────────────────────────────

def index_document(
    document_id: str,
    user_id: str,
    document_text: str,
    document_title: str = "",
    force: bool = False,
) -> int:
    """
    Chunk a document and store embeddings in ChromaDB.

    Args:
        document_id:    UUID of the document.
        user_id:        UUID of the owning user.
        document_text:  Full extracted text.
        document_title: Used in chunk metadata.
        force:          Re-embed even if already indexed.

    Returns:
        Number of chunks embedded.
    """
    collection = _get_collection()

    # Check if already indexed (unless force=True)
    if not force:
        existing = collection.get(
            where={"document_id": document_id},
            limit=1,
        )
        if existing["ids"]:
            logger.info(f"Document {document_id} already indexed — skipping")
            return len(existing["ids"])

    # Remove old chunks for this document first (re-index case)
    try:
        collection.delete(where={"document_id": document_id})
    except Exception:
        pass

    # Split into chunks
    chunks = split_into_chunks(document_text)
    if not chunks:
        logger.warning(f"No chunks produced for document {document_id}")
        return 0

    texts    = [c.text for c in chunks]
    ids      = [f"{document_id}__chunk__{c.index}" for c in chunks]
    metas    = [
        {
            "document_id":    document_id,
            "user_id":        user_id,
            "chunk_index":    c.index,
            "document_title": document_title,
        }
        for c in chunks
    ]

    # Embed in batches
    logger.info(f"Embedding {len(chunks)} chunks for document {document_id}...")
    embeddings = _embed_texts(texts)

    # Store in ChromaDB
    collection.add(
        ids=ids,
        documents=texts,
        embeddings=embeddings,
        metadatas=metas,
    )

    logger.info(f"Indexed {len(chunks)} chunks for document {document_id}")
    return len(chunks)


def delete_document_index(document_id: str) -> None:
    """Remove all ChromaDB chunks for a document (called on document delete)."""
    try:
        collection = _get_collection()
        collection.delete(where={"document_id": document_id})
        logger.info(f"Deleted vector index for document {document_id}")
    except Exception as e:
        logger.warning(f"Could not delete vector index for {document_id}: {e}")


# ── Retrieval ─────────────────────────────────────────────────────────────────

def retrieve_chunks(
    query: str,
    document_ids: list[str],
    top_k: int = TOP_K_VECTOR,
) -> list[dict]:
    """
    Retrieve the most semantically similar chunks for a query.

    Args:
        query:        The user's question.
        document_ids: Restrict search to these document IDs.
        top_k:        Number of chunks to return.

    Returns:
        List of dicts: {text, document_id, document_title, chunk_index, score}
        Sorted by relevance (highest first).
    """
    collection = _get_collection()

    if not document_ids:
        return []

    query_embedding = _embed_query(query)

    # Build ChromaDB filter
    if len(document_ids) == 1:
        where = {"document_id": document_ids[0]}
    else:
        where = {"document_id": {"$in": document_ids}}

    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=min(top_k, 100),   # ChromaDB max
        where=where,
        include=["documents", "metadatas", "distances"],
    )

    chunks = []
    docs_list  = results.get("documents",  [[]])[0]
    metas_list = results.get("metadatas",  [[]])[0]
    dists_list = results.get("distances",  [[]])[0]

    for text, meta, dist in zip(docs_list, metas_list, dists_list):
        chunks.append({
            "text":           text,
            "document_id":    meta.get("document_id", ""),
            "document_title": meta.get("document_title", ""),
            "chunk_index":    meta.get("chunk_index", 0),
            "score":          round(1 - dist, 4),   # cosine similarity (higher = better)
        })

    return chunks


def is_document_indexed(document_id: str) -> bool:
    """Check if a document has any chunks in ChromaDB."""
    try:
        collection = _get_collection()
        existing   = collection.get(where={"document_id": document_id}, limit=1)
        return len(existing["ids"]) > 0
    except Exception:
        return False
