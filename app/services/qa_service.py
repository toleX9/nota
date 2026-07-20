from __future__ import annotations

"""
app/services/qa_service.py

QA service with 5-layer retrieval improvement:
  1. Query rewriting  — inject context nouns when follow-up detected
  2. Hybrid retrieval — BM25 + vector (if available), score combined
  3. Query expansion  — 3 LLM-generated synonyms searched & merged
  4. Conv. context    — last 4 messages always in prompt
  5. Graceful fallback — low-score path with nearest-topic framing
"""

import asyncio
import json
import logging
import os
import re
from typing import AsyncIterator, List, Optional, Tuple

import httpx

from app.services.chunk_service import split_into_chunks, score_chunks

logger = logging.getLogger(__name__)

# ── Sentry helper (Item 5) ────────────────────────────────────────────────────

def _sentry_capture(
    exc: BaseException,
    stage: str,
    extra: dict | None = None,
    fingerprint: list[str] | None = None,
) -> None:
    """Capture an exception in Sentry with AI pipeline tags. Never raises."""
    try:
        import sentry_sdk
        with sentry_sdk.push_scope() as scope:
            scope.set_tag("stage", stage)
            if extra:
                for k, v in extra.items():
                    scope.set_tag(k, str(v))
            if fingerprint:
                scope.fingerprint = fingerprint
            sentry_sdk.capture_exception(exc)
    except Exception:
        pass   # Sentry not installed — silently ignore

# ── Model config ──────────────────────────────────────────────────────────────
_PRIMARY_MODEL  = os.getenv("GEMINI_QA_MODEL") or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
_FALLBACK_CHAIN = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"]

API_KEY            = os.getenv("GEMINI_API_KEY", "")
BASE_URL           = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT            = 90
STREAM_TIMEOUT     = 120
MAX_CONTEXT_CHARS  = 12_000
MAX_HISTORY_PAIRS  = 8
MIN_DOC_TEXT_LEN   = 100

# Retrieval thresholds
HYBRID_ALPHA       = 0.6   # semantic weight in hybrid score
TOP_K_CHUNKS       = 8     # how many chunks to retrieve
LOW_SCORE_THRESHOLD = 0.30  # below this → graceful fallback path

SYSTEM_PROMPT = (
    "You are an expert AI study tutor. "
    "Answer ONLY from the document context provided. "
    "If the answer is not in the context, say: "
    "'I could not find that in the document. Try rephrasing.' "
    "Be concise and educational. Use bullet points for lists. "
    "Never fabricate facts."
)

FALLBACK_SYSTEM_PROMPT = (
    "You are an expert AI study tutor. "
    "The exact topic wasn't found in the document, but use the nearest related content "
    "to give the most helpful possible answer. "
    "Clearly note when you're inferring beyond the document text. "
    "Always end with 2–3 related follow-up suggestions."
)


# ─────────────────────────────────────────────────────────────────────────────
# Document text extraction
# ─────────────────────────────────────────────────────────────────────────────

def extract_document_text(doc) -> str:
    for attr in ("extracted_text", "text_content", "raw_text", "content"):
        val = getattr(doc, attr, None)
        if val and isinstance(val, str) and len(val.strip()) >= MIN_DOC_TEXT_LEN:
            return val.strip()
    return ""


# ─────────────────────────────────────────────────────────────────────────────
# LAYER 1 — Query Rewriting
# ─────────────────────────────────────────────────────────────────────────────

_FOLLOW_UP_PRONOUNS = re.compile(
    r"\b(this|that|it|these|those|them|its|their|the same|such)\b",
    re.IGNORECASE,
)
_STOPWORDS = {
    "a","an","the","is","in","it","of","to","and","or","for","with","on",
    "at","by","as","was","are","be","this","that","from","into","have","has",
    "had","but","not","do","does","how","what","why","when","where","which",
    "might","could","would","should","appear","exam","explain","give","tell",
    "me","us","you","i","they","we","will","can","let","please","know",
}

def _is_follow_up(question: str) -> bool:
    """Return True if the question looks like a follow-up (short + pronouns)."""
    words = question.split()
    has_pronoun = bool(_FOLLOW_UP_PRONOUNS.search(question))
    is_short    = len(words) <= 12
    # No specific content nouns = mostly stopwords/pronouns
    content_words = [w for w in words if w.lower().strip("?.,!") not in _STOPWORDS]
    sparse_content = len(content_words) <= 2
    return has_pronoun and (is_short or sparse_content)


def _extract_nouns(text: str, max_nouns: int = 8) -> list[str]:
    """
    Lightweight noun extraction — capitalised words and multi-word phrases,
    ignoring stopwords. No NLTK required.
    """
    # Grab capitalised phrases (2+ consecutive Title Case words)
    phrases = re.findall(r"(?:[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)", text)
    # Also grab any words > 5 chars that aren't stopwords
    long_words = [
        w for w in re.findall(r"[a-zA-Z]{6,}", text)
        if w.lower() not in _STOPWORDS
    ]
    combined = list(dict.fromkeys(phrases + long_words))  # deduplicate, preserve order
    return combined[:max_nouns]


def rewrite_query(question: str, history: List[dict]) -> str:
    """
    Layer 1: if question is a follow-up, inject key nouns from the last AI
    response to make the retrieval query self-contained.
    """
    if not _is_follow_up(question):
        return question
    if not history:
        return question

    # Find last assistant message
    last_ai = next(
        (m["content"] for m in reversed(history) if m.get("role") in ("assistant", "model")),
        None,
    )
    if not last_ai:
        return question

    nouns = _extract_nouns(last_ai)
    if not nouns:
        return question

    noun_str = ", ".join(nouns[:6])
    rewritten = f"{question} [context: {noun_str}]"
    logger.info("[QA][L1] follow-up rewrite: %r → %r", question[:60], rewritten[:80])
    return rewritten

# ─────────────────────────────────────────────────────────────────────────────
# LAYER 2 — Hybrid Retrieval (BM25 + vector)
# ─────────────────────────────────────────────────────────────────────────────

def _bm25_retrieve(
    document_text: str,
    query: str,
    document_id: str,
    document_title: str,
    top_k: int = TOP_K_CHUNKS,
) -> list[dict]:
    """BM25 retrieval via chunk_service (always available, no deps)."""
    try:
        chunks  = split_into_chunks(document_text)
        if not chunks:
            return [{"text": document_text[:MAX_CONTEXT_CHARS], "score": 0.5,
                     "document_id": document_id, "document_title": document_title,
                     "chunk_index": 0}]
        scored  = score_chunks(chunks, query)
        top     = scored[:top_k]
        max_sc  = top[0].score if top and top[0].score > 0 else 1.0
        return [
            {
                "text":           c.text,
                "score":          round(c.score / max(max_sc, 0.001), 4),
                "document_id":    document_id,
                "document_title": document_title,
                "chunk_index":    c.index,
            }
            for c in top
        ]
    except Exception as e:
        logger.warning("[QA][L2] BM25 error: %s", e)
        return [{"text": document_text[:MAX_CONTEXT_CHARS], "score": 0.5,
                 "document_id": document_id, "document_title": document_title,
                 "chunk_index": 0}]


def _vector_retrieve(query: str, document_id: str, top_k: int = TOP_K_CHUNKS) -> list[dict]:
    """Vector retrieval via ChromaDB — returns [] if unavailable."""
    try:
        from app.services.vector_service import retrieve_chunks, is_document_indexed
        if not is_document_indexed(document_id):
            return []
        return retrieve_chunks(query=query, document_ids=[document_id], top_k=top_k)
    except Exception as e:
        logger.debug("[QA][L2] vector retrieval unavailable: %s", e)
        return []


def _hybrid_retrieve(
    document_text: str,
    query: str,
    document_id: str,
    document_title: str,
    top_k: int = TOP_K_CHUNKS,
) -> Tuple[list[dict], float]:
    """
    Combine BM25 and vector scores.
    Returns (chunks_sorted_by_hybrid_score, max_score).
    """
    bm25_chunks   = _bm25_retrieve(document_text, query, document_id, document_title, top_k)
    vector_chunks = _vector_retrieve(query, document_id, top_k)

    # Build lookup: chunk_index → scores
    bm25_by_idx   = {c["chunk_index"]: c for c in bm25_chunks}
    vector_by_idx = {c["chunk_index"]: c for c in vector_chunks}

    # Merge all unique chunk indices
    all_indices = set(bm25_by_idx) | set(vector_by_idx)
    merged: list[dict] = []

    for idx in all_indices:
        b_score = bm25_by_idx[idx]["score"]   if idx in bm25_by_idx   else 0.0
        v_score = vector_by_idx[idx]["score"] if idx in vector_by_idx else 0.0
        hybrid  = HYBRID_ALPHA * v_score + (1 - HYBRID_ALPHA) * b_score

        # Use whichever source has the text
        base = bm25_by_idx.get(idx) or vector_by_idx.get(idx)
        merged.append({**base, "score": round(hybrid, 4)})  # type: ignore[arg-type]

    merged.sort(key=lambda c: c["score"], reverse=True)
    top       = merged[:top_k]
    max_score = top[0]["score"] if top else 0.0
    logger.info("[QA][L2] hybrid top=%d max_score=%.3f vector_chunks=%d",
                len(top), max_score, len(vector_chunks))
    return top, max_score

# ─────────────────────────────────────────────────────────────────────────────
# LAYER 3 — Query Expansion (async LLM synonym queries)
# ─────────────────────────────────────────────────────────────────────────────

async def _expand_query(question: str) -> list[str]:
    """
    Ask Gemini to generate 3 alternative phrasings of the question.
    Returns [] on failure (non-blocking — expansion is best-effort).
    """
    if not API_KEY:
        return []
    prompt = (
        "Generate exactly 3 short alternative search queries for the following question. "
        "Output ONLY a JSON array of 3 strings, nothing else.\n\n"
        f"Question: {question}"
    )
    contents = [{"role": "user", "parts": [{"text": prompt}]}]
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            url  = f"{BASE_URL}/{_PRIMARY_MODEL}:generateContent?key={API_KEY}"
            resp = await client.post(url, json={"contents": contents})
            if resp.status_code != 200:
                return []
            data  = resp.json()
            raw   = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            raw   = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()
            match = re.search(r"\[.*\]", raw, re.DOTALL)
            if not match:
                return []
            variants = json.loads(match.group(0))
            result   = [str(v) for v in variants if isinstance(v, str)][:3]
            logger.info("[QA][L3] expanded queries: %s", result)
            return result
    except Exception as e:
        logger.debug("[QA][L3] expansion failed (non-fatal): %s", e)
        return []


def _merge_chunk_lists(lists: list[list[dict]]) -> list[dict]:
    """
    Deduplicate chunks from multiple queries by chunk_index.
    Keeps the highest score for each unique chunk.
    """
    best: dict[int, dict] = {}
    for lst in lists:
        for c in lst:
            idx = c.get("chunk_index", id(c))
            if idx not in best or c["score"] > best[idx]["score"]:
                best[idx] = c
    merged = sorted(best.values(), key=lambda c: c["score"], reverse=True)
    return merged[:TOP_K_CHUNKS]


async def _expanded_retrieve(
    document_text: str,
    question: str,
    document_id: str,
    document_title: str,
) -> Tuple[list[dict], float]:
    """
    Layer 3: search with original + expanded queries, merge results.
    Falls back to single-query hybrid if expansion fails/times out.
    """
    # Run expansion concurrently with the primary hybrid search
    primary_task  = asyncio.to_thread(
        _hybrid_retrieve, document_text, question, document_id, document_title
    )
    expansion_task = _expand_query(question)

    (primary_chunks, primary_max), variants = await asyncio.gather(
        primary_task, expansion_task, return_exceptions=False
    )

    if not variants:
        return primary_chunks, primary_max

    # Search each expanded query (synchronous BM25, fast)
    extra_lists: list[list[dict]] = [primary_chunks]
    for variant in variants:
        try:
            variant_chunks, _ = _hybrid_retrieve(
                document_text, variant, document_id, document_title, top_k=4
            )
            extra_lists.append(variant_chunks)
        except Exception:
            pass

    merged    = _merge_chunk_lists(extra_lists)
    max_score = merged[0]["score"] if merged else 0.0
    logger.info("[QA][L3] after expansion: %d unique chunks, max_score=%.3f",
                len(merged), max_score)
    return merged, max_score

# ─────────────────────────────────────────────────────────────────────────────
# LAYER 4 — Prompt construction with 4-message context window
# ─────────────────────────────────────────────────────────────────────────────

def _build_messages(
    question: str,
    context: str,
    history: List[dict],
    document_title: str,
    low_score: bool = False,
) -> list:
    """
    Build Gemini `contents` array.
    Always includes last 4 messages (2 user+assistant pairs) for follow-up coherence.
    """
    sys = FALLBACK_SYSTEM_PROMPT if low_score else SYSTEM_PROMPT
    sep = "=" * 50
    context_block = (
        sys + "\n\n"
        + sep + "\nDOCUMENT: " + document_title + "\n" + sep + "\n"
        + context + "\n" + sep + "\nEND OF CONTEXT\n" + sep
    )

    # Layer 4: always keep at most last 4 messages (2 full turns)
    # This ensures follow-up questions always have the prior AI answer in view
    CONTEXT_WINDOW = 4
    recent   = history[-(CONTEXT_WINDOW):]
    contents: list = []
    injected = False

    for m in recent:
        role = "user" if m["role"] == "user" else "model"
        text = m["content"]
        if role == "user" and not injected:
            text    = context_block + "\n\nQuestion: " + text
            injected = True
        contents.append({"role": role, "parts": [{"text": text}]})

    if not injected:
        contents.insert(0, {"role": "user",
                             "parts": [{"text": context_block + "\n\n(context provided)"}]})
        contents.insert(1, {"role": "model",
                             "parts": [{"text": "Understood. I will answer only from the provided document."}]})

    contents.append({"role": "user", "parts": [{"text": question}]})
    return contents


# ─────────────────────────────────────────────────────────────────────────────
# LAYER 5 — Graceful fallback prompt
# ─────────────────────────────────────────────────────────────────────────────

def _build_fallback_messages(
    question: str,
    top_chunks: list[dict],
    document_title: str,
    history: List[dict],
) -> list:
    """
    When no chunk scores above LOW_SCORE_THRESHOLD, build a prompt that:
    - Tells the model the topic wasn't directly found
    - Provides the nearest chunks as "related content"
    - Asks for a best-effort answer + 2-3 follow-up suggestions
    """
    nearest_text = "\n\n---\n\n".join(c["text"] for c in top_chunks[:3])
    fallback_instruction = (
        f"The user asked: '{question}'\n\n"
        f"This exact topic was not found in '{document_title}'. "
        f"However, here is the nearest related content from the document:\n\n"
        f"{nearest_text}\n\n"
        "Based on this content:\n"
        "1. Explain what IS covered that relates to the question.\n"
        "2. If you can reasonably infer an answer, do so — clearly noting it's an inference.\n"
        "3. End your response with 2-3 short follow-up question suggestions "
        "   prefixed with '**Related questions:**'"
    )
    # Keep last 2 messages for context
    recent = history[-2:] if len(history) >= 2 else history
    contents: list = []
    for m in recent:
        role = "user" if m["role"] == "user" else "model"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    contents.append({"role": "user", "parts": [{"text": fallback_instruction}]})
    return contents

# ─────────────────────────────────────────────────────────────────────────────
# Gemini HTTP helpers
# ─────────────────────────────────────────────────────────────────────────────

def _model_chain() -> list:
    return [_PRIMARY_MODEL] + [m for m in _FALLBACK_CHAIN if m != _PRIMARY_MODEL]


def _parse_response(data: dict) -> str:
    if "error" in data:
        raise RuntimeError(f"Gemini error: {data['error'].get('message', str(data['error']))}")
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text  = "".join(p.get("text", "") for p in parts).strip()
        if text:
            return text
    except (KeyError, IndexError):
        pass
    try:
        finish = data["candidates"][0].get("finishReason", "")
        if finish and finish != "STOP":
            raise RuntimeError(f"Gemini stopped: {finish}")
    except (KeyError, IndexError):
        pass
    raise RuntimeError("Cannot parse Gemini response: " + json.dumps(data)[:300])


async def _call_gemini_async(contents: list) -> str:
    if not API_KEY:
        raise ValueError("GEMINI_API_KEY not set in .env")
    last_err: Exception = RuntimeError("No models tried")
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        for model in _model_chain():
            url = f"{BASE_URL}/{model}:generateContent?key={API_KEY}"
            logger.info("[GEMINI] POST %s", model)
            try:
                resp = await client.post(url, json={"contents": contents})
            except httpx.TimeoutException as e:
                last_err = RuntimeError(f"{model} timed out")
                continue
            if resp.status_code in (429, 503):
                last_err = RuntimeError(f"{model} returned {resp.status_code}")
                continue
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini {resp.status_code} on {model}: {resp.text[:300]}")
            return _parse_response(resp.json())
    raise RuntimeError(f"All Gemini models failed. Last: {last_err}")


# ─────────────────────────────────────────────────────────────────────────────
# Retrieval pipeline (Layers 1-3)
# ─────────────────────────────────────────────────────────────────────────────

async def _retrieve(
    document_text: str,
    question: str,
    document_id: str,
    document_title: str,
    history: List[dict],
) -> Tuple[str, list[dict], float]:
    """
    Full retrieval pipeline: rewrite → hybrid → expand → return context + sources + max_score.
    """
    # Layer 1: rewrite follow-up queries
    search_query = rewrite_query(question, history)

    # Layers 2 + 3: hybrid + expanded retrieval
    top_chunks, max_score = await _expanded_retrieve(
        document_text, search_query, document_id, document_title
    )

    # Build context string from top chunks (sorted by original order for readability)
    ordered = sorted(top_chunks, key=lambda c: c.get("chunk_index", 0))
    context = "\n\n---\n\n".join(c["text"] for c in ordered)
    context = context[:MAX_CONTEXT_CHARS]

    # Normalise sources for return
    max_sc = max((c["score"] for c in top_chunks), default=1.0) or 1.0
    sources = [
        {
            "chunk_index":    c.get("chunk_index", 0),
            "text":           c["text"],
            "score":          round(c["score"] / max_sc, 4),
            "document_id":    document_id,
            "document_title": document_title,
        }
        for c in top_chunks
    ]

    return context, sources, max_score

# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

async def ask_question(
    *,
    question: str,
    document_text: str,
    document_id: str = "",
    history: Optional[List[dict]] = None,
    document_title: str = "the document",
    user_id: Optional[str] = None,
) -> Tuple[str, list]:
    logger.info("[QA] doc=%s question=%r", document_id, question[:60])
    hist = history or []

    # Item 5 — retrieval stage
    try:
        context, sources, max_score = await _retrieve(
            document_text, question, document_id, document_title, hist
        )
    except Exception as exc:
        _sentry_capture(exc, stage="retrieval", extra={"doc_id": document_id},
                        fingerprint=["ai-retrieval", document_id])
        raise
    logger.info("[QA] context=%d chars sources=%d max_score=%.3f",
                len(context), len(sources), max_score)

    # Item 5 — generation stage
    if max_score < LOW_SCORE_THRESHOLD and sources:
        logger.info("[QA][L5] low-score fallback path (max_score=%.3f)", max_score)
        contents = _build_fallback_messages(question, sources, document_title, hist)
    else:
        contents = _build_messages(question, context, hist, document_title)

    try:
        answer = await _call_gemini_async(contents)
    except Exception as exc:
        _sentry_capture(exc, stage="generation", extra={"model": _PRIMARY_MODEL},
                        fingerprint=["ai-generation", _PRIMARY_MODEL])
        raise
    logger.info("[QA] answer=%d chars", len(answer))
    return answer, sources


async def stream_question(
    *,
    question: str,
    document_text: str,
    document_id: str = "",
    history: Optional[List[dict]] = None,
    document_title: str = "the document",
    user_id: Optional[str] = None,
) -> AsyncIterator[str]:
    """
    Streaming version with all 5 retrieval layers applied before streaming.
    Retrieval (Layers 1-3) runs first, then Gemini streams the answer.
    """
    if not API_KEY:
        raise ValueError("GEMINI_API_KEY not set in .env")

    logger.info("[STREAM] doc=%s question=%r", document_id, question[:60])
    hist = history or []

    # Run full retrieval pipeline (async — includes expansion)
    try:
        context, sources, max_score = await asyncio.wait_for(
            _retrieve(document_text, question, document_id, document_title, hist),
            timeout=30.0,
        )
    except asyncio.TimeoutError:
        err = RuntimeError("AI_TIMEOUT")
        _sentry_capture(err, stage="retrieval", extra={"doc_id": document_id, "timeout": "true"},
                        fingerprint=["ai-retrieval", document_id])
        raise err
    except Exception as exc:
        _sentry_capture(exc, stage="retrieval", extra={"doc_id": document_id},
                        fingerprint=["ai-retrieval", document_id])
        raise
    logger.info("[STREAM] context=%d chars sources=%d max_score=%.3f",
                len(context), len(sources), max_score)

    # Yield sources immediately so client sees something before Gemini responds
    yield "__SOURCES__" + json.dumps(sources)

    # Layer 5: choose prompt path based on retrieval confidence
    if max_score < LOW_SCORE_THRESHOLD and sources:
        logger.info("[STREAM][L5] low-score fallback (max_score=%.3f)", max_score)
        contents = _build_fallback_messages(question, sources, document_title, hist)
    else:
        contents = _build_messages(question, context, hist, document_title)

    for model in _model_chain():
        url = f"{BASE_URL}/{model}:streamGenerateContent?alt=sse&key={API_KEY}"
        logger.info("[STREAM] trying model=%s", model)

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(STREAM_TIMEOUT, connect=10)
            ) as client:
                async with client.stream("POST", url, json={"contents": contents}) as resp:

                    if resp.status_code in (429, 503):
                        await resp.aread()
                        logger.warning("[STREAM] %s returned %d, trying next", model, resp.status_code)
                        continue

                    if resp.status_code != 200:
                        body = await resp.aread()
                        raise RuntimeError(
                            f"Gemini {resp.status_code} on {model}: {body.decode()[:300]}"
                        )

                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if not raw or raw == "[DONE]":
                            continue
                        try:
                            chunk     = json.loads(raw)
                            candidate = chunk["candidates"][0]
                            finish    = candidate.get("finishReason", "")
                            parts     = candidate.get("content", {}).get("parts", [])
                            token     = "".join(p.get("text", "") for p in parts)
                            if token:
                                yield token
                            if finish and finish != "STOP":
                                logger.warning("[STREAM] %s finishReason=%s", model, finish)
                        except (KeyError, IndexError, json.JSONDecodeError) as e:
                            logger.debug("[STREAM] skipping malformed chunk: %s", e)

                    logger.info("[STREAM] %s completed", model)
                    return  # success

        except (httpx.TimeoutException, httpx.RemoteProtocolError) as e:
            logger.warning("[STREAM] %s network error: %s — trying next", model, e)
            continue
        except RuntimeError:
            raise

    # All SSE models failed — fall back to blocking call
    logger.warning("[STREAM] all SSE models failed, falling back to non-streaming")
    try:
        answer = await _call_gemini_async(contents)
    except Exception as exc:
        _sentry_capture(exc, stage="generation", extra={"model": _PRIMARY_MODEL, "fallback": "true"},
                        fingerprint=["ai-generation", _PRIMARY_MODEL])
        raise
    yield answer


# ─────────────────────────────────────────────────────────────────────────────
# Exam topic prediction (unchanged)
# ─────────────────────────────────────────────────────────────────────────────

async def predict_exam_topics(
    *,
    document_text: str,
    document_title: str = "the document",
    user_id: Optional[str] = None,
) -> dict:
    import re as _re
    context  = document_text[:MAX_CONTEXT_CHARS * 2]
    prompt   = (
        "You are an exam coach. Analyse this document:\n"
        "1. KEY TOPICS (5-10)\n"
        "2. PREDICTED QUESTIONS (8-12, format Q: <question>)\n"
        "3. HIGH-PRIORITY AREAS\n4. STUDY TIPS\n\n"
        "DOCUMENT: " + document_title + "\n" + ("=" * 50) + "\n" + context
    )
    contents = [{"role": "user", "parts": [{"text": prompt}]}]
    raw = await _call_gemini_async(contents)

    def _ext(h: str) -> list:
        m = _re.search(r"(?i)" + _re.escape(h) + r".*?\n(.*?)(?=\n[A-Z]{3,}|$)", raw, _re.DOTALL)
        if not m:
            return []
        return [i.strip() for i in _re.findall(r"(?:^|\n)[\-\*\d+\.\s]*(.+)", m.group(1)) if i.strip()]

    return {
        "topics":              _ext("KEY TOPICS"),
        "predicted_questions": _re.findall(r"Q:\s*(.+)", raw) or _ext("PREDICTED QUESTIONS"),
        "high_priority_areas": _ext("HIGH-PRIORITY"),
        "study_tips":          _ext("STUDY TIPS"),
        "raw":                 raw,
    }
