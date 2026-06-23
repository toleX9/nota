"""
app/services/chunk_service.py

Document chunking and relevance scoring.

Splits large documents into overlapping chunks and scores each chunk
against a query using TF-IDF-style keyword overlap (no external vector DB
needed — works entirely in-process and is fast enough for study documents).

For very large deployments swap score_chunks() for a proper embedding model
(e.g. Google text-embedding-004 via the Gemini API).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

# ── tuneable constants ────────────────────────────────────────────────────────
CHUNK_SIZE    = 1_200   # characters per chunk  (~300 tokens)
CHUNK_OVERLAP = 200     # overlap between adjacent chunks
TOP_K         = 6       # how many chunks to send to Gemini
MAX_CONTEXT   = 12_000  # hard cap on total chars sent (fits easily in flash)


@dataclass
class Chunk:
    index: int
    text: str
    score: float = 0.0


# ── splitting ─────────────────────────────────────────────────────────────────

def split_into_chunks(text: str) -> list[Chunk]:
    """
    Split document text into overlapping chunks, preserving sentence boundaries
    where possible so chunks don't cut mid-sentence.
    """
    # Normalise whitespace but keep paragraph breaks
    text = re.sub(r"\n{3,}", "\n\n", text.strip())

    if not text:
        return []

    # Text shorter than one chunk — return as a single chunk, no loop needed
    if len(text) <= CHUNK_SIZE:
        return [Chunk(index=0, text=text)]

    chunks: list[Chunk] = []
    start = 0
    idx   = 0

    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))

        # Try to end on a sentence boundary within the last 200 chars
        if end < len(text):
            boundary = text.rfind(". ", max(end - 200, start), end)
            if boundary == -1:
                boundary = text.rfind("\n", max(end - 200, start), end)
            if boundary != -1:
                end = boundary + 1

        chunk_text = text[start:end].strip()
        if chunk_text:
            chunks.append(Chunk(index=idx, text=chunk_text))
            idx += 1

        next_start = end - CHUNK_OVERLAP
        # Guard: next_start must always be strictly greater than current start
        # to prevent an infinite loop when text is shorter than CHUNK_OVERLAP.
        if next_start <= start:
            next_start = end
        start = next_start

    return chunks


# ── scoring ───────────────────────────────────────────────────────────────────

def _tokenise(text: str) -> list[str]:
    """Lower-case word tokens, stop-words removed."""
    STOP = {
        "a","an","the","is","in","it","of","to","and","or","for",
        "with","on","at","by","as","was","are","be","this","that",
        "from","into","have","has","had","but","not","do","does",
    }
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP]


def score_chunks(chunks: list[Chunk], query: str) -> list[Chunk]:
    """
    Score each chunk by BM25-inspired keyword overlap with the query.
    Returns chunks sorted by score descending (in-place mutation + sort).

    BM25 parameters: k1=1.5, b=0.75
    """
    if not chunks:
        return chunks

    query_tokens  = set(_tokenise(query))
    avg_len       = sum(len(c.text) for c in chunks) / len(chunks)
    k1, b         = 1.5, 0.75

    for chunk in chunks:
        doc_tokens = _tokenise(chunk.text)
        doc_len    = len(doc_tokens)
        tf_map: dict[str, int] = {}
        for t in doc_tokens:
            tf_map[t] = tf_map.get(t, 0) + 1

        score = 0.0
        for qt in query_tokens:
            tf = tf_map.get(qt, 0)
            if tf == 0:
                continue
            # BM25 term score
            idf   = math.log((len(chunks) + 1) / (1 + sum(1 for c in chunks if qt in c.text.lower())))
            norm  = (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * doc_len / max(avg_len, 1)))
            score += idf * norm

        # Bonus: exact query phrase found in chunk
        if query.lower() in chunk.text.lower():
            score += 5.0

        chunk.score = round(score, 4)

    chunks.sort(key=lambda c: c.score, reverse=True)
    return chunks


# ── public API ────────────────────────────────────────────────────────────────

def get_relevant_context(document_text: str, query: str) -> str:
    """
    Main entry point.  Given full document text and a query, returns a
    context string containing only the most relevant chunks.

    The returned string is ready to be injected into the Gemini prompt.
    """
    if not document_text:
        return ""

    # Short documents: no need to chunk, return as-is
    if len(document_text) <= CHUNK_SIZE * 2:
        return document_text[:MAX_CONTEXT]

    chunks   = split_into_chunks(document_text)
    scored   = score_chunks(chunks, query)
    top      = scored[:TOP_K]

    # Re-sort selected chunks by original order for coherent reading
    top.sort(key=lambda c: c.index)

    parts: list[str] = []
    total = 0
    for chunk in top:
        if total + len(chunk.text) > MAX_CONTEXT:
            break
        parts.append(chunk.text)
        total += len(chunk.text)

    context = "\n\n---\n\n".join(parts)

    # Append a note so Gemini knows this is partial
    if len(chunks) > TOP_K:
        context += (
            f"\n\n[Note: showing {len(parts)} of {len(chunks)} document sections "
            f"most relevant to your question]"
        )

    return context
