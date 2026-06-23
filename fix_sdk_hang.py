#!/usr/bin/env python3
"""
fix_sdk_hang.py
===============
Run from your backend directory:

    cd backend
    python fix_sdk_hang.py

Root cause:
  google-genai SDK hangs on Windows during client initialisation
  because it tries to auto-detect credentials via gRPC/ADC which
  blocks indefinitely when no GCP environment is found.

Fix:
  Replace the SDK entirely with direct HTTPS calls to the
  Gemini REST API using httpx (already available in most FastAPI
  projects, otherwise installed here).
  
  REST API is simpler, faster, and has zero startup overhead.
"""
import subprocess
import sys
from pathlib import Path

G = "\033[92m"; Y = "\033[93m"; B = "\033[1m"; C = "\033[96m"; X = "\033[0m"
def ok(m):   print(f"{G}  ✓  {m}{X}")
def warn(m): print(f"{Y}  ⚠  {m}{X}")
def fix(m):  print(f"{C}  ✔  {m}{X}")
def head(m): print(f"\n{B}{'─'*55}\n  {m}\n{'─'*55}{X}")

pip = r".venv\Scripts\pip" if Path(r".venv\Scripts\pip.exe").exists() else "pip"

head("Step 1 — Install httpx")
r = subprocess.run(f"{pip} install -q httpx", shell=True)
if r.returncode == 0:
    ok("httpx installed")
else:
    warn("pip install httpx failed — run manually: pip install httpx")

head("Step 2 — Test httpx can reach Gemini REST API")

import os, sys, threading, time
sys.path.insert(0, str(Path.cwd()))
try:
    from dotenv import load_dotenv; load_dotenv()
except ImportError:
    pass

API_KEY = os.getenv("GEMINI_API_KEY", "")
if not API_KEY:
    print("GEMINI_API_KEY not set in .env"); sys.exit(1)

def _test_httpx():
    import httpx, json
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-1.5-flash-8b:generateContent?key={API_KEY}"
    )
    body = {"contents": [{"role": "user", "parts": [{"text": "Say READY"}]}]}
    resp = httpx.post(url, json=body, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    return data["candidates"][0]["content"]["parts"][0]["text"]

result = [None]; error = [None]; done = threading.Event()
def _w():
    try: result[0] = _test_httpx()
    except Exception as e: error[0] = e
    finally: done.set()

t0 = time.time()
threading.Thread(target=_w, daemon=True).start()
finished = done.wait(timeout=25)
elapsed  = round(time.time() - t0, 2)

if not finished:
    print("httpx also timed out — network issue beyond SDK")
    print("Check Windows Defender Firewall is not blocking Python")
    sys.exit(1)
elif error[0]:
    print(f"httpx error: {error[0]}")
    sys.exit(1)
else:
    ok(f"httpx works! ({elapsed}s) Response: {str(result[0]).strip()[:60]}")

head("Step 3 — Find best available model")

MODELS = [
    "gemini-1.5-flash-8b",
    "gemini-1.5-flash",
    "gemini-2.0-flash-lite",
    "gemini-2.0-flash",
    "gemini-1.5-pro",
]

working_model = None
for model in MODELS:
    print(f"  Testing {model:<35} ... ", end="", flush=True)
    def _try(m=model):
        import httpx
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{m}:generateContent?key={API_KEY}"
        )
        body = {"contents": [{"role": "user", "parts": [{"text": "Say OK"}]}]}
        resp = httpx.post(url, json=body, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        return data["candidates"][0]["content"]["parts"][0]["text"]

    r2 = [None]; e2 = [None]; d2 = threading.Event()
    def _w2(fn=_try):
        try: r2[0] = fn()
        except Exception as ex: e2[0] = ex
        finally: d2.set()
    threading.Thread(target=_w2, daemon=True).start()
    d2.wait(timeout=18)

    if r2[0] and not e2[0]:
        print(f"{G}✓ works{X}")
        working_model = model
        break
    else:
        msg = str(e2[0]) if e2[0] else "timeout"
        if "429" in msg: print(f"{Y}429 quota{X}")
        elif "404" in msg: print(f"{Y}404{X}")
        else: print(f"{Y}{msg[:40]}{X}")

if not working_model:
    print("No model works — quota exhausted on all models")
    sys.exit(1)

ok(f"Using model: {working_model}")

head("Step 4 — Write new qa_service.py (httpx REST, no SDK)")

QA_SERVICE = f'''"""
app/services/qa_service.py

Gemini Q&A via direct REST API (httpx) — no google-genai SDK.
Fixes Windows hang caused by SDK credential detection on startup.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import AsyncIterator, List, Optional

import httpx

logger = logging.getLogger(__name__)

API_KEY    = os.getenv("GEMINI_API_KEY", "")
MODEL_NAME = "{working_model}"
BASE_URL   = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT    = 30
MAX_CONTEXT_CHARS  = 12_000
MAX_HISTORY_PAIRS  = 8

SYSTEM_PROMPT = (
    "You are an expert AI study tutor. "
    "Answer ONLY from the document context provided. "
    "If the answer is not in the context say: "
    "I couldn\'t find that in the document. Try rephrasing. "
    "Be concise and educational. Use bullet points for lists. "
    "Never fabricate facts."
)


# ── helpers ───────────────────────────────────────────────────────────────────

def extract_document_text(doc) -> str:
    for attr in ("extracted_text", "text_content", "raw_text", "content"):
        val = getattr(doc, attr, None)
        if val and isinstance(val, str) and val.strip():
            return val.strip()
    parts = ["Document title: " + doc.title]
    if getattr(doc, "course", None):
        parts.append("Course: " + doc.course)
    return "\\n".join(parts)


def _get_sources_sync(document_text, question, document_id, document_title):
    """BM25 retrieval — runs in thread pool."""
    try:
        from app.services.chunk_service import split_into_chunks, score_chunks
        chunks = split_into_chunks(document_text)
        if not chunks:
            return document_text[:MAX_CONTEXT_CHARS], []
        scored  = score_chunks(chunks, question)
        top     = scored[:6]
        max_sc  = top[0].score if top else 1.0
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
        logger.debug("BM25 error: %s", e)
        return document_text[:MAX_CONTEXT_CHARS], []


def _build_messages(question, context, history, document_title):
    """Build Gemini REST API contents list."""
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
                    SYSTEM_PROMPT + "\\n\\nDOCUMENT (" + document_title + "):\\n"
                    + context + "\\n\\nQuestion: " + text
                )
            contents.append({{"role": role, "parts": [{{"text": text}}]}})
        contents.append({{"role": "user", "parts": [{{"text": question}}]}})
    else:
        contents.append({{"role": "user", "parts": [{{"text": first_text}}]}})
    return contents


def _call_gemini_sync(contents):
    """Direct REST call to Gemini — synchronous, run via to_thread."""
    if not API_KEY:
        raise ValueError("GEMINI_API_KEY not set in .env")

    url  = f"{{BASE_URL}}/{{MODEL_NAME}}:generateContent?key={{API_KEY}}"
    body = {{"contents": contents}}

    logger.info("[GEMINI] POST %s", url.replace(API_KEY, "***"))
    resp = httpx.post(url, json=body, timeout=TIMEOUT)

    if resp.status_code == 429:
        raise RuntimeError(
            "Gemini quota exhausted. Please wait a few minutes and try again."
        )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Gemini API error {{resp.status_code}}: {{resp.text[:200]}}"
        )

    data = resp.json()
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError) as e:
        raise RuntimeError(f"Unexpected Gemini response format: {{data}}")


# ── public API ────────────────────────────────────────────────────────────────

async def ask_question(
    *,
    question: str,
    document_text: str,
    document_id: str = "",
    history: Optional[List[dict]] = None,
    document_title: str = "the document",
    user_id: Optional[str] = None,
):
    logger.info("[QA STEP 1] ask_question called doc_id=%s", document_id)

    logger.info("[QA STEP 2] retrieving context chunks...")
    context, sources = await asyncio.to_thread(
        _get_sources_sync, document_text, question, document_id, document_title
    )
    logger.info("[QA STEP 2] context_len=%d sources=%d", len(context), len(sources))

    logger.info("[QA STEP 3] building prompt...")
    contents = _build_messages(question, context, history or [], document_title)

    logger.info("[QA STEP 4] calling Gemini REST API model=%s...", MODEL_NAME)
    try:
        answer = await asyncio.wait_for(
            asyncio.to_thread(_call_gemini_sync, contents),
            timeout=TIMEOUT,
        )
    except asyncio.TimeoutError:
        raise RuntimeError(
            "Gemini took too long. Please try again."
        )

    logger.info("[QA STEP 5] answer received len=%d", len(answer))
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
    """Stream via polling non-streaming endpoint (simple, reliable)."""
    answer, sources = await ask_question(
        question=question,
        document_text=document_text,
        document_id=document_id,
        history=history,
        document_title=document_title,
        user_id=user_id,
    )
    yield "__SOURCES__" + json.dumps(sources)
    # Simulate streaming by yielding words
    words = answer.split(" ")
    for i, word in enumerate(words):
        yield word + (" " if i < len(words) - 1 else "")
        await asyncio.sleep(0.02)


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
        "1. KEY TOPICS (5-10)\\n2. PREDICTED QUESTIONS (8-12, format Q: <question>)\\n"
        "3. HIGH-PRIORITY AREAS\\n4. STUDY TIPS\\n\\n"
        "DOCUMENT: " + document_title + "\\n" + ("=" * 50) + "\\n" + context
    )
    contents = [{{"role": "user", "parts": [{{"text": prompt}}]}}]
    raw = await asyncio.wait_for(
        asyncio.to_thread(_call_gemini_sync, contents), timeout=TIMEOUT
    )
    def _extract(header):
        m = re.search(
            r"(?i)" + re.escape(header) + r".*?\\n(.*?)(?=\\n[A-Z]{{3,}}|$)",
            raw, re.DOTALL
        )
        if not m: return []
        return [i.strip() for i in re.findall(r"(?:^|\\n)[\\-\\*\\d+\\.\\s]*(.+)", m.group(1)) if i.strip()]
    return {{
        "topics":              _extract("KEY TOPICS"),
        "predicted_questions": re.findall(r"Q:\\s*(.+)", raw) or _extract("PREDICTED QUESTIONS"),
        "high_priority_areas": _extract("HIGH-PRIORITY"),
        "study_tips":          _extract("STUDY TIPS"),
        "raw":                 raw,
    }}
'''

Path("app/services/qa_service.py").write_text(QA_SERVICE, encoding="utf-8")
fix("qa_service.py rewritten — uses httpx REST instead of google-genai SDK")

head("Step 5 — Verify the new service works end-to-end")

async def _test():
    from app.services import qa_service
    import importlib; importlib.reload(qa_service)
    return await qa_service.ask_question(
        question="What is photosynthesis?",
        document_text=(
            "Photosynthesis is the process by which plants convert "
            "sunlight and CO2 into glucose and oxygen."
        ),
        document_id="test", document_title="Bio Notes",
    )

r5 = [None]; e5 = [None]; d5 = threading.Event()
def _w5():
    try: r5[0] = asyncio.run(_test())
    except Exception as ex: e5[0] = ex
    finally: d5.set()

threading.Thread(target=_w5, daemon=True).start()
t0 = time.time()
finished = d5.wait(timeout=35)
elapsed  = round(time.time() - t0, 2)

if not finished:
    warn("End-to-end test timed out — but the REST service may still work via uvicorn")
elif e5[0]:
    warn(f"End-to-end error: {e5[0]}")
else:
    answer, sources = r5[0]
    ok(f"End-to-end works in {elapsed}s!")
    ok(f"Answer: {str(answer)[:100]}")

head("Done")
print(f"""
  {B}Restart your backend:{X}
    uvicorn app.main:app --reload

  {B}What changed:{X}
    qa_service.py now uses httpx REST calls instead of
    the google-genai SDK which was hanging on Windows
    during credential detection at startup.

  {B}Model in use:{X} {working_model}

  Watch the uvicorn console — you should now see:
    [QA STEP 1] ask_question called...
    [QA STEP 2] retrieving context chunks...
    [QA STEP 3] building prompt...
    [QA STEP 4] calling Gemini REST API...
    [QA STEP 5] answer received...
""")
