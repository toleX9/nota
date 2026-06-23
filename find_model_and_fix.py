#!/usr/bin/env python3
"""
fix_25_flash.py
===============
Run from your backend directory:

    cd backend
    python fix_25_flash.py

gemini-2.5-flash returned 200 but a parse error because it uses
a slightly different response structure. This script finds the
correct path in the response and writes qa_service.py.
"""
import os, sys, json, threading, time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
try:
    from dotenv import load_dotenv; load_dotenv()
except ImportError:
    pass

import httpx

API_KEY = os.getenv("GEMINI_API_KEY", "")
if not API_KEY:
    print("GEMINI_API_KEY not set"); sys.exit(1)

MODEL = "gemini-2.5-flash"
URL   = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?key={API_KEY}"

print(f"Testing {MODEL}...")

resp = httpx.post(
    URL,
    json={"contents": [{"role": "user", "parts": [{"text": "Say the word WORKING"}]}]},
    timeout=30,
)

print(f"Status: {resp.status_code}")
data = resp.json()
print("Full response:")
print(json.dumps(data, indent=2)[:1000])

# ── Find the text in the response ─────────────────────────────────────────────
answer = None

# Try all known paths
paths = [
    lambda d: d["candidates"][0]["content"]["parts"][0]["text"],
    lambda d: d["candidates"][0]["content"]["parts"][0].get("text", ""),
    lambda d: d["candidates"][0]["output"],
    lambda d: d["candidates"][0]["text"],
    lambda d: d["text"],
    lambda d: "".join(p.get("text","") for p in d["candidates"][0]["content"]["parts"]),
]

for path_fn in paths:
    try:
        val = path_fn(data)
        if val and val.strip():
            answer = val.strip()
            print(f"\n✓ Found answer: {answer[:80]}")
            break
    except Exception:
        continue

if not answer:
    print("\n✗ Could not parse response — printing raw structure for analysis:")
    def _show(obj, prefix=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                _show(v, prefix + "." + k)
        elif isinstance(obj, list) and obj:
            _show(obj[0], prefix + "[0]")
        else:
            print(f"  {prefix} = {repr(str(obj)[:60])}")
    _show(data)
    sys.exit(1)

# ── Write qa_service.py ───────────────────────────────────────────────────────
print(f"\nWriting qa_service.py with model={MODEL}...")

# Determine the correct extraction code from what worked
extract_code = 'data["candidates"][0]["content"]["parts"][0]["text"].strip()'
# Verify which one worked
for i, path_fn in enumerate(paths):
    try:
        val = path_fn(data)
        if val and val.strip():
            if i == 0: extract_code = 'data["candidates"][0]["content"]["parts"][0]["text"].strip()'
            elif i == 5: extract_code = '"".join(p.get("text","") for p in data["candidates"][0]["content"]["parts"]).strip()'
            break
    except Exception:
        continue

QA_SERVICE = f'''from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import AsyncIterator, List, Optional

import httpx

logger = logging.getLogger(__name__)

API_KEY    = os.getenv("GEMINI_API_KEY", "")
MODEL_NAME = "{MODEL}"
BASE_URL   = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT    = 30
MAX_CONTEXT_CHARS = 12_000
MAX_HISTORY_PAIRS = 8

SYSTEM_PROMPT = (
    "You are an expert AI study tutor. "
    "Answer ONLY from the document context provided. "
    "If the answer is not in the context say: "
    "I could not find that in the document. Try rephrasing. "
    "Be concise and educational. Use bullet points for lists. "
    "Never fabricate facts."
)


def extract_document_text(doc) -> str:
    for attr in ("extracted_text", "text_content", "raw_text", "content"):
        val = getattr(doc, attr, None)
        if val and isinstance(val, str) and val.strip():
            return val.strip()
    parts = ["Document title: " + doc.title]
    if getattr(doc, "course", None):
        parts.append("Course: " + doc.course)
    return "\\n".join(parts)


def _parse_gemini_response(data: dict) -> str:
    """Extract text from Gemini response — handles all known formats."""
    # Format 1: standard candidates[0].content.parts[0].text
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text  = "".join(p.get("text", "") for p in parts).strip()
        if text:
            return text
    except (KeyError, IndexError):
        pass
    # Format 2: direct text field
    try:
        return data["candidates"][0]["text"].strip()
    except (KeyError, IndexError):
        pass
    # Format 3: output field
    try:
        return data["candidates"][0]["output"].strip()
    except (KeyError, IndexError):
        pass
    raise RuntimeError("Cannot parse Gemini response: " + json.dumps(data)[:300])


def _get_sources_sync(document_text, question, document_id, document_title):
    try:
        from app.services.chunk_service import split_into_chunks, score_chunks
        chunks = split_into_chunks(document_text)
        if not chunks:
            return document_text[:MAX_CONTEXT_CHARS], []
        scored = score_chunks(chunks, question)
        top    = scored[:6]
        max_sc = top[0].score if top else 1.0
        sources = [
            {{
                "chunk_index":    c.index,
                "text":           c.text,
                "score":          round(c.score / max(max_sc, 0.001), 4),
                "document_id":    document_id,
                "document_title": document_title,
            }}
            for c in top
        ]
        context = "\\n\\n---\\n\\n".join(c.text for c in top)
        return context[:MAX_CONTEXT_CHARS], sources
    except Exception as e:
        logger.debug("Chunk error: %s", e)
        return document_text[:MAX_CONTEXT_CHARS], []


def _build_messages(question, context, history, document_title):
    sep = "=" * 50
    first_text = (
        SYSTEM_PROMPT + "\\n\\n"
        + sep + "\\nDOCUMENT: " + document_title + "\\n" + sep + "\\n"
        + context + "\\n" + sep + "\\nEND OF CONTEXT\\n" + sep
        + "\\n\\nQuestion: " + question
    )
    contents = []
    if history:
        recent = history[-(MAX_HISTORY_PAIRS * 2):]
        for i, m in enumerate(recent):
            role = "user" if m["role"] == "user" else "model"
            text = m["content"]
            if i == 0 and role == "user":
                text = (
                    SYSTEM_PROMPT + "\\n\\nDOCUMENT (" + document_title
                    + "):\\n" + context + "\\n\\nQuestion: " + text
                )
            contents.append({{"role": role, "parts": [{{"text": text}}]}})
        contents.append({{"role": "user", "parts": [{{"text": question}}]}})
    else:
        contents.append({{"role": "user", "parts": [{{"text": first_text}}]}})
    return contents


def _call_gemini_sync(contents):
    if not API_KEY:
        raise ValueError("GEMINI_API_KEY not set in .env")
    url  = BASE_URL + "/" + MODEL_NAME + ":generateContent?key=" + API_KEY
    body = {{"contents": contents}}
    logger.info("[GEMINI] calling %s", MODEL_NAME)
    resp = httpx.post(url, json=body, timeout=TIMEOUT)
    if resp.status_code == 429:
        raise RuntimeError("Gemini quota exhausted. Please wait and try again.")
    if resp.status_code != 200:
        raise RuntimeError(
            "Gemini API error " + str(resp.status_code) + ": " + resp.text[:300]
        )
    return _parse_gemini_response(resp.json())


async def ask_question(
    *,
    question: str,
    document_text: str,
    document_id: str = "",
    history: Optional[List[dict]] = None,
    document_title: str = "the document",
    user_id: Optional[str] = None,
):
    logger.info("[QA 1] question received doc=%s", document_id)
    context, sources = await asyncio.to_thread(
        _get_sources_sync, document_text, question, document_id, document_title
    )
    logger.info("[QA 2] context=%d chars", len(context))
    contents = _build_messages(question, context, history or [], document_title)
    logger.info("[QA 3] calling Gemini...")
    try:
        answer = await asyncio.wait_for(
            asyncio.to_thread(_call_gemini_sync, contents),
            timeout=TIMEOUT,
        )
    except asyncio.TimeoutError:
        raise RuntimeError("Gemini timed out. Please try again.")
    logger.info("[QA 4] answer len=%d", len(answer))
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
    answer, sources = await ask_question(
        question=question, document_text=document_text,
        document_id=document_id, history=history,
        document_title=document_title, user_id=user_id,
    )
    yield "__SOURCES__" + json.dumps(sources)
    words = answer.split(" ")
    for i, word in enumerate(words):
        yield word + (" " if i < len(words) - 1 else "")
        await asyncio.sleep(0.015)


async def predict_exam_topics(
    *,
    document_text: str,
    document_title: str = "the document",
    user_id: Optional[str] = None,
) -> dict:
    import re
    context  = document_text[:MAX_CONTEXT_CHARS * 2]
    prompt   = (
        "You are an exam coach. Analyse this document:\\n"
        "1. KEY TOPICS (5-10)\\n"
        "2. PREDICTED QUESTIONS (8-12, format Q: <question>)\\n"
        "3. HIGH-PRIORITY AREAS\\n4. STUDY TIPS\\n\\n"
        "DOCUMENT: " + document_title + "\\n" + ("=" * 50) + "\\n" + context
    )
    contents = [{{"role": "user", "parts": [{{"text": prompt}}]}}]
    raw = await asyncio.wait_for(
        asyncio.to_thread(_call_gemini_sync, contents), timeout=TIMEOUT
    )
    def _ext(h):
        m = re.search(
            r"(?i)" + re.escape(h) + r".*?\\n(.*?)(?=\\n[A-Z]{{3,}}|$)",
            raw, re.DOTALL
        )
        if not m: return []
        return [
            i.strip()
            for i in re.findall(r"(?:^|\\n)[\\-\\*\\d+\\.\\s]*(.+)", m.group(1))
            if i.strip()
        ]
    return {{
        "topics":              _ext("KEY TOPICS"),
        "predicted_questions": re.findall(r"Q:\\s*(.+)", raw) or _ext("PREDICTED QUESTIONS"),
        "high_priority_areas": _ext("HIGH-PRIORITY"),
        "study_tips":          _ext("STUDY TIPS"),
        "raw":                 raw,
    }}
'''

Path("app/services/qa_service.py").write_text(QA_SERVICE, encoding="utf-8")
print("✓ qa_service.py written")
print(f"\nRestart: uvicorn app.main:app --reload")
print("Then ask a question — watch for [QA 1..4] in the uvicorn console.\n")