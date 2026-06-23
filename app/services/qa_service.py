from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import AsyncIterator, List, Optional, Tuple

import httpx

# Import chunk_service at module level — never inside a function.
# Lazy imports inside async functions can deadlock if another thread holds
# the Python import lock (e.g. the vector-indexing background thread importing chromadb).
from app.services.chunk_service import split_into_chunks, score_chunks

logger = logging.getLogger(__name__)

# ── Model configuration ───────────────────────────────────────────────────────
# Reads GEMINI_QA_MODEL first, then GEMINI_MODEL (matches .env key), then hardcoded default.
# NOTE: these are read at import time — the .env must be loaded before this module imports.
_PRIMARY_MODEL  = os.getenv("GEMINI_QA_MODEL") or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
_FALLBACK_CHAIN = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"]

API_KEY            = os.getenv("GEMINI_API_KEY", "")
BASE_URL           = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT            = 90          # seconds — thinking models can take 20-30s before first token
STREAM_TIMEOUT     = 120
MAX_CONTEXT_CHARS  = 12_000
MAX_HISTORY_PAIRS  = 8
MIN_DOC_TEXT_LEN   = 100         # below this, treat as "no usable text"

SYSTEM_PROMPT = (
    "You are an expert AI study tutor. "
    "Answer ONLY from the document context provided. "
    "If the answer is not in the context say: "
    "'I could not find that in the document. Try rephrasing.' "
    "Be concise and educational. Use bullet points for lists. "
    "Never fabricate facts."
)


# ─────────────────────────────────────────────────────────────────────────────
# Document text extraction
# ─────────────────────────────────────────────────────────────────────────────

def extract_document_text(doc) -> str:
    """
    Pull usable text from a Document ORM object.
    Returns '' if no meaningful text exists — callers must check and 422.
    """
    for attr in ("extracted_text", "text_content", "raw_text", "content"):
        val = getattr(doc, attr, None)
        if val and isinstance(val, str) and len(val.strip()) >= MIN_DOC_TEXT_LEN:
            return val.strip()
    return ""


# ─────────────────────────────────────────────────────────────────────────────
# Chunking / source retrieval  (pure Python — safe to call synchronously)
# ─────────────────────────────────────────────────────────────────────────────

def _get_sources(
    document_text: str,
    question: str,
    document_id: str,
    document_title: str,
) -> Tuple[str, list]:
    """
    Split document into chunks, BM25-score them against the question,
    return (context_string, sources_list).
    Pure Python — no I/O — safe to call directly in an async function.
    """
    try:
        chunks = split_into_chunks(document_text)
        if not chunks:
            return document_text[:MAX_CONTEXT_CHARS], []
        scored  = score_chunks(chunks, question)
        top     = scored[:6]
        max_sc  = top[0].score if top else 1.0
        sources = [
            {
                "chunk_index":    c.index,
                "text":           c.text,
                "score":          round(c.score / max(max_sc, 0.001), 4),
                "document_id":    document_id,
                "document_title": document_title,
            }
            for c in top
        ]
        context = "\n\n---\n\n".join(c.text for c in top)
        return context[:MAX_CONTEXT_CHARS], sources
    except Exception as e:
        logger.warning("Chunk service error (using raw text): %s", e)
        return document_text[:MAX_CONTEXT_CHARS], []


# ─────────────────────────────────────────────────────────────────────────────
# Prompt construction
# ─────────────────────────────────────────────────────────────────────────────

def _build_messages(
    question: str,
    context: str,
    history: List[dict],
    document_title: str,
) -> list:
    """
    Build the Gemini `contents` array.
    Document context is always injected into the first user turn.
    """
    sep = "=" * 50
    context_block = (
        SYSTEM_PROMPT + "\n\n"
        + sep + "\nDOCUMENT: " + document_title + "\n" + sep + "\n"
        + context + "\n" + sep + "\nEND OF CONTEXT\n" + sep
    )

    if not history:
        return [{"role": "user", "parts": [{"text": context_block + "\n\nQuestion: " + question}]}]

    recent   = history[-(MAX_HISTORY_PAIRS * 2):]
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
        # History had no user turn — prepend a synthetic exchange
        contents.insert(0, {"role": "user",  "parts": [{"text": context_block + "\n\n(context provided)"}]})
        contents.insert(1, {"role": "model", "parts": [{"text": "Understood. I will answer only from the provided document."}]})

    contents.append({"role": "user", "parts": [{"text": question}]})
    return contents


# ─────────────────────────────────────────────────────────────────────────────
# Gemini response parsing
# ─────────────────────────────────────────────────────────────────────────────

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


# ─────────────────────────────────────────────────────────────────────────────
# Gemini HTTP — async, with model fallback
# ─────────────────────────────────────────────────────────────────────────────

def _model_chain() -> list:
    return [_PRIMARY_MODEL] + [m for m in _FALLBACK_CHAIN if m != _PRIMARY_MODEL]


async def _call_gemini_async(contents: list) -> str:
    """
    Non-streaming generateContent call using async httpx.
    Tries each model in the fallback chain.
    """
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
                logger.warning("[GEMINI] %s timed out: %s", model, e)
                last_err = RuntimeError(f"{model} timed out")
                continue

            if resp.status_code in (429, 503):
                logger.warning("[GEMINI] %s returned %d, trying next", model, resp.status_code)
                last_err = RuntimeError(f"{model} returned {resp.status_code}")
                continue
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini {resp.status_code} on {model}: {resp.text[:300]}")

            return _parse_response(resp.json())

    raise RuntimeError(f"All Gemini models failed. Last: {last_err}")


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

    context, sources = _get_sources(document_text, question, document_id, document_title)
    logger.info("[QA] context=%d chars sources=%d", len(context), len(sources))

    contents = _build_messages(question, context, history or [], document_title)

    answer = await _call_gemini_async(contents)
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
    Streams tokens from Gemini's SSE endpoint.

    Key design decisions:
    - _get_sources() is pure Python (no I/O) — called directly, no to_thread.
    - httpx.AsyncClient is used natively — no to_thread wrapper.
    - Falls back to non-streaming _call_gemini_async() if SSE returns 429/503.
    - The async generator yields immediately after sources so the router can
      flush the first SSE frame to the client before Gemini responds.
    """
    if not API_KEY:
        raise ValueError("GEMINI_API_KEY not set in .env")

    logger.info("[STREAM] doc=%s question=%r", document_id, question[:60])

    # Pure Python — no I/O — fine to call directly in async context
    context, sources = _get_sources(document_text, question, document_id, document_title)
    logger.info("[STREAM] context=%d chars sources=%d", len(context), len(sources))

    contents = _build_messages(question, context, history or [], document_title)

    # Yield sources first — client sees something immediately
    yield "__SOURCES__" + json.dumps(sources)

    for model in _model_chain():
        url = f"{BASE_URL}/{model}:streamGenerateContent?alt=sse&key={API_KEY}"
        logger.info("[STREAM] trying model=%s", model)

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(STREAM_TIMEOUT, connect=10)) as client:
                async with client.stream("POST", url, json={"contents": contents}) as resp:

                    if resp.status_code in (429, 503):
                        await resp.aread()  # drain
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
                    return  # success — stop trying other models

        except (httpx.TimeoutException, httpx.RemoteProtocolError) as e:
            logger.warning("[STREAM] %s network error: %s — trying next", model, e)
            continue
        except RuntimeError:
            raise

    # All SSE models failed — fall back to blocking call, emit as single token
    logger.warning("[STREAM] all SSE models failed, falling back to non-streaming")
    answer = await _call_gemini_async(contents)
    yield answer


# ─────────────────────────────────────────────────────────────────────────────
# Exam topic prediction
# ─────────────────────────────────────────────────────────────────────────────

async def predict_exam_topics(
    *,
    document_text: str,
    document_title: str = "the document",
    user_id: Optional[str] = None,
) -> dict:
    import re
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
        m = re.search(r"(?i)" + re.escape(h) + r".*?\n(.*?)(?=\n[A-Z]{3,}|$)", raw, re.DOTALL)
        if not m:
            return []
        return [i.strip() for i in re.findall(r"(?:^|\n)[\-\*\d+\.\s]*(.+)", m.group(1)) if i.strip()]

    return {
        "topics":              _ext("KEY TOPICS"),
        "predicted_questions": re.findall(r"Q:\s*(.+)", raw) or _ext("PREDICTED QUESTIONS"),
        "high_priority_areas": _ext("HIGH-PRIORITY"),
        "study_tips":          _ext("STUDY TIPS"),
        "raw":                 raw,
    }
