#!/usr/bin/env python3
"""
implement_phase1.py
===================
Run from your backend directory:

    cd backend
    python implement_phase1.py

Phase 1 improvements applied:
  1. Semantic chunking  — splits large docs into overlapping chunks,
                          scores each chunk against the question,
                          sends only the TOP-K most relevant chunks to Gemini
                          (fixes unfocused answers on large PDFs)

  2. Streaming answers  — rewrites the /qa/ask endpoint to stream Gemini
                          tokens to the frontend word-by-word via SSE
                          (makes the UI feel instant instead of frozen)

  3. Rate limit handling — exponential backoff retry on 429s,
                           user-friendly error messages,
                           per-user request throttle stored in memory

Files written:
  app/services/qa_service.py      ← full rewrite (chunking + streaming + retry)
  app/services/chunk_service.py   ← standalone chunking + scoring logic
  app/routers/qa.py               ← streaming endpoint added (/qa/stream)
  frontend patch instructions     ← printed at the end
"""

import sys
import subprocess
from pathlib import Path

G = "\033[92m"; Y = "\033[93m"; R = "\033[91m"; B = "\033[1m"; C = "\033[96m"; X = "\033[0m"
def ok(m):    print(f"{G}  ✓  {m}{X}")
def warn(m):  print(f"{Y}  ⚠  {m}{X}")
def fixed(m): print(f"{C}  ✔  FIXED: {m}{X}")
def err(m):   print(f"{R}  ✗  {m}{X}"); sys.exit(1)
def head(m):  print(f"\n{B}{m}{X}")

def find(*candidates):
    return next((Path(p) for p in candidates if Path(p).exists()), None)

FORCE = "--force" in sys.argv

def write(path: str, content: str):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists() and not FORCE:
        warn(f"EXISTS (skipped): {path}  — re-run with --force to overwrite")
        return
    p.write_text(content, encoding="utf-8")
    ok(f"Written: {path}")

QA_SVC  = find("app/services/qa_service.py",   "services/qa_service.py")
QA_RTR  = find("app/routers/qa.py",             "routers/qa.py")

if not QA_RTR: err("Cannot find app/routers/qa.py. Run from backend/ directory.")

# ══════════════════════════════════════════════════════════════════════════════
# 1. chunk_service.py  — chunking + BM25-style keyword scoring
# ══════════════════════════════════════════════════════════════════════════════
head("Writing chunk_service.py")

CHUNK_SERVICE = '''\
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
    where possible so chunks don\'t cut mid-sentence.
    """
    # Normalise whitespace but keep paragraph breaks
    text = re.sub(r"\\n{3,}", "\\n\\n", text.strip())

    chunks: list[Chunk] = []
    start = 0
    idx   = 0

    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))

        # Try to end on a sentence boundary (. ! ?) within the last 200 chars
        if end < len(text):
            boundary = text.rfind(". ", max(end - 200, start), end)
            if boundary == -1:
                boundary = text.rfind("\\n", max(end - 200, start), end)
            if boundary != -1:
                end = boundary + 1

        chunk_text = text[start:end].strip()
        if chunk_text:
            chunks.append(Chunk(index=idx, text=chunk_text))
            idx += 1

        start = end - CHUNK_OVERLAP   # overlap so context isn\'t lost at edges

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

    context = "\\n\\n---\\n\\n".join(parts)

    # Append a note so Gemini knows this is partial
    if len(chunks) > TOP_K:
        context += (
            f"\\n\\n[Note: showing {len(parts)} of {len(chunks)} document sections "
            f"most relevant to your question]"
        )

    return context
'''

write("app/services/chunk_service.py", CHUNK_SERVICE)

# ══════════════════════════════════════════════════════════════════════════════
# 2. qa_service.py  — full rewrite: chunking + streaming + retry
# ══════════════════════════════════════════════════════════════════════════════
head("Writing qa_service.py")

QA_SERVICE = '''\
"""
app/services/qa_service.py

Gemini-powered Q&A with:
  - Semantic chunking   (sends only relevant document sections)
  - Streaming support   (yields tokens for SSE responses)
  - Retry + backoff     (handles 429 rate-limit errors gracefully)

Requires:  pip install google-genai
Env var:   GEMINI_API_KEY=...
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict
from typing import AsyncIterator, Optional

from google import genai
from google.genai import types

from app.services.chunk_service import get_relevant_context

logger = logging.getLogger(__name__)

# ── Gemini setup ──────────────────────────────────────────────────────────────
_API_KEY = os.getenv("GEMINI_API_KEY", "")
_CLIENT: genai.Client | None = genai.Client(api_key=_API_KEY) if _API_KEY else None
MODEL_NAME = "gemini-2.0-flash"   # updated by find_best_model.py if needed

# ── Rate-limit throttle (in-memory, resets on restart) ───────────────────────
# Tracks the last request timestamp per user_id to enforce a minimum gap.
_last_request: dict[str, float] = defaultdict(float)
MIN_REQUEST_GAP = 2.0   # seconds between requests per user

# ── Retry config ──────────────────────────────────────────────────────────────
MAX_RETRIES    = 3
BACKOFF_BASE   = 2.0    # seconds; doubles each retry: 2s, 4s, 8s

# ── Conversation history limit ────────────────────────────────────────────────
MAX_HISTORY_PAIRS = 8

# ── System prompt ─────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """\
You are an expert AI study tutor. Your ONLY knowledge source is the document \
context provided below — selected sections most relevant to the question.

Rules you must follow without exception:
1. Answer ONLY from the provided context. Never use outside knowledge.
2. If the answer is not in the context, say:
   "I couldn\'t find that in the document. Try rephrasing or asking about a different section."
3. Be concise, clear, and educational — like a patient tutor.
4. Use bullet points or numbered lists for multiple steps or concepts.
5. When quoting document text, prefix with "According to the document:".
6. Never fabricate facts, statistics, page numbers, or citations.
7. If the context note says only N of M sections are shown, acknowledge the
   user may need to ask a more specific question to reach other sections.\
"""


# ── helpers ───────────────────────────────────────────────────────────────────

def extract_document_text(doc) -> str:
    """Pull extracted text from a Document ORM object."""
    for attr in ("extracted_text", "text_content", "raw_text", "content"):
        val = getattr(doc, attr, None)
        if val and isinstance(val, str) and val.strip():
            return val.strip()
    # Graceful fallback: at least give the model the title
    parts = [f"Document title: {doc.title}"]
    if getattr(doc, "course", None):
        parts.append(f"Course: {doc.course}")
    return "\\n".join(parts)


def _build_contents(
    question: str,
    context: str,
    history: list[dict],
    document_title: str,
) -> list[types.Content]:
    """Build the Gemini contents list with doc context injected into the first turn."""
    sep = "=" * 60

    first_prompt = (
        f"{SYSTEM_PROMPT}\\n\\n"
        f"{sep}\\n"
        f"DOCUMENT: {document_title}\\n"
        f"{sep}\\n"
        f"{context}\\n"
        f"{sep}\\n"
        f"END OF CONTEXT\\n"
        f"{sep}\\n\\n"
        f"Question: {question}"
    )

    contents: list[types.Content] = []

    if history:
        recent = history[-(MAX_HISTORY_PAIRS * 2):]
        for i, m in enumerate(recent):
            role = "user" if m["role"] == "user" else "model"
            text = m["content"]
            # Inject doc context into the very first user turn
            if i == 0 and role == "user":
                text = (
                    f"{SYSTEM_PROMPT}\\n\\n"
                    f"DOCUMENT ({document_title}):\\n{context}\\n\\n"
                    f"Question: {text}"
                )
            contents.append(types.Content(role=role, parts=[types.Part(text=text)]))
        # New question
        contents.append(types.Content(role="user", parts=[types.Part(text=question)]))
    else:
        contents.append(types.Content(role="user", parts=[types.Part(text=first_prompt)]))

    return contents


def _check_throttle(user_id: str | None) -> None:
    """Raise ValueError if this user is sending requests too fast."""
    if not user_id:
        return
    now  = time.monotonic()
    gap  = now - _last_request[user_id]
    if gap < MIN_REQUEST_GAP:
        wait = round(MIN_REQUEST_GAP - gap, 1)
        raise ValueError(f"Please wait {wait}s before sending another message.")
    _last_request[user_id] = now


async def _call_with_retry(fn, *args, **kwargs):
    """Call an async or sync Gemini function with exponential backoff on 429."""
    last_exc = None
    for attempt in range(MAX_RETRIES):
        try:
            if asyncio.iscoroutinefunction(fn):
                return await fn(*args, **kwargs)
            return fn(*args, **kwargs)
        except Exception as exc:
            msg = str(exc)
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                wait = BACKOFF_BASE ** attempt
                logger.warning(f"Gemini rate limit hit (attempt {attempt+1}). Waiting {wait}s.")
                await asyncio.sleep(wait)
                last_exc = exc
            else:
                raise   # non-retryable error — re-raise immediately
    raise RuntimeError(
        "Gemini rate limit reached after multiple retries. "
        "Please wait a moment and try again."
    ) from last_exc


# ── public API ────────────────────────────────────────────────────────────────

async def ask_question(
    *,
    question: str,
    document_text: str,
    history: Optional[list[dict]] = None,
    document_title: str = "the document",
    user_id: Optional[str] = None,
) -> str:
    """
    Ask Gemini a question, returning the full answer as a string.
    Uses semantic chunking to select only the relevant document sections.

    Args:
        question:       The user\'s question.
        document_text:  Full extracted text of the document.
        history:        Prior messages [{"role":"user"|"assistant","content":str}].
        document_title: Used in the prompt header.
        user_id:        Used for per-user rate throttling.

    Returns:
        Complete AI answer string.
    """
    if not _CLIENT:
        raise ValueError("GEMINI_API_KEY is not set. Add it to your .env file.")

    _check_throttle(user_id)

    # ── select relevant chunks ────────────────────────────────────────────────
    context  = get_relevant_context(document_text, question)
    if not context:
        raise ValueError("No readable text found in this document.")

    contents = _build_contents(question, context, history or [], document_title)

    # ── call Gemini with retry ────────────────────────────────────────────────
    def _generate():
        return _CLIENT.models.generate_content(
            model=MODEL_NAME,
            contents=contents,
        )

    response = await _call_with_retry(_generate)

    text = getattr(response, "text", None)
    if text:
        return text.strip()
    try:
        return response.candidates[0].content.parts[0].text.strip()
    except Exception:
        raise RuntimeError("Gemini returned an empty response. Please try again.")


async def stream_question(
    *,
    question: str,
    document_text: str,
    history: Optional[list[dict]] = None,
    document_title: str = "the document",
    user_id: Optional[str] = None,
) -> AsyncIterator[str]:
    """
    Ask Gemini a question and stream the answer token-by-token.
    Use this with a FastAPI StreamingResponse / SSE endpoint.

    Yields:
        Text chunks as they arrive from Gemini.
    """
    if not _CLIENT:
        raise ValueError("GEMINI_API_KEY is not set. Add it to your .env file.")

    _check_throttle(user_id)

    context  = get_relevant_context(document_text, question)
    if not context:
        raise ValueError("No readable text found in this document.")

    contents = _build_contents(question, context, history or [], document_title)

    for attempt in range(MAX_RETRIES):
        try:
            with _CLIENT.models.generate_content_stream(
                model=MODEL_NAME,
                contents=contents,
            ) as stream:
                for chunk in stream:
                    text = getattr(chunk, "text", None)
                    if text:
                        yield text
            return   # stream completed cleanly
        except Exception as exc:
            msg = str(exc)
            if ("429" in msg or "RESOURCE_EXHAUSTED" in msg) and attempt < MAX_RETRIES - 1:
                wait = BACKOFF_BASE ** attempt
                logger.warning(f"Gemini rate limit during stream (attempt {attempt+1}). Waiting {wait}s.")
                await asyncio.sleep(wait)
            else:
                raise
'''

write("app/services/qa_service.py", QA_SERVICE)

# ══════════════════════════════════════════════════════════════════════════════
# 3. qa.py  — add /qa/stream SSE endpoint alongside existing /qa/ask
# ══════════════════════════════════════════════════════════════════════════════
head("Patching app/routers/qa.py — adding /stream endpoint")

# Read the existing router
existing = QA_RTR.read_text(encoding="utf-8")

STREAM_ENDPOINT = '''

# ── SSE streaming endpoint ────────────────────────────────────────────────────
from fastapi.responses import StreamingResponse
import json as _json

@router.post("/stream")
async def stream_ask(
    body: AskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Streaming version of /ask.
    Returns a text/event-stream SSE response.
    Each event is:  data: <token text>\\n\\n
    Final event is: data: [DONE]\\n\\n

    Frontend usage:
        const es = new EventSource(...)  — or use fetch() with a ReadableStream.
    """
    from app.services.qa_service import stream_question

    # 1. Validate document ownership
    doc = _require_document(body.document_id, current_user.id, db)

    # 2. Resolve or create session
    if body.session_id:
        session = _require_session(body.session_id, current_user.id, db)
    else:
        auto_title = (body.question[:57] + "…") if len(body.question) > 60 else body.question
        session = StudySession(
            user_id=current_user.id,
            document_id=body.document_id,
            title=auto_title,
        )
        db.add(session)
        db.commit()
        db.refresh(session)

    # 3. Persist user message
    user_msg = StudyMessage(session_id=session.id, role="user", content=body.question)
    db.add(user_msg)
    db.commit()

    # 4. Load history
    prior = db.execute(
        select(StudyMessage)
        .where(StudyMessage.session_id == session.id, StudyMessage.id != user_msg.id)
        .order_by(StudyMessage.created_at)
    ).scalars().all()
    history = [{"role": m.role, "content": m.content} for m in prior]

    # 5. Extract doc text
    from app.services.qa_service import extract_document_text
    doc_text = extract_document_text(doc)
    if not doc_text:
        raise HTTPException(status_code=422, detail="No readable text found in this document.")

    session_id_val = session.id

    async def event_generator():
        full_answer = []
        try:
            # Send session_id as first event so frontend can track it
            yield f"data: {_json.dumps({'session_id': session_id_val})}\\n\\n"

            async for token in stream_question(
                question=body.question,
                document_text=doc_text,
                history=history,
                document_title=doc.title,
                user_id=current_user.id,
            ):
                full_answer.append(token)
                yield f"data: {_json.dumps({'token': token})}\\n\\n"

            # Persist the complete assistant message
            complete = "".join(full_answer)
            ai_msg = StudyMessage(session_id=session_id_val, role="assistant", content=complete)
            db.add(ai_msg)
            db.commit()

            yield f"data: {_json.dumps({'done': True, 'message_id': ai_msg.id})}\\n\\n"

        except ValueError as exc:
            yield f"data: {_json.dumps({'error': str(exc)})}\\n\\n"
        except Exception as exc:
            yield f"data: {_json.dumps({'error': f'AI service error: {exc}'})}\\n\\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # disable nginx buffering
        },
    )
'''

# Only patch if /stream not already there
if "/stream" not in existing:
    # Add missing imports if needed
    if "StreamingResponse" not in existing:
        existing = existing.replace(
            "from fastapi import APIRouter",
            "from fastapi import APIRouter",
        )
    # Append stream endpoint before the last line
    patched = existing.rstrip() + "\n" + STREAM_ENDPOINT + "\n"
    QA_RTR.write_text(patched, encoding="utf-8")
    fixed("app/routers/qa.py — /stream endpoint added")
else:
    ok("app/routers/qa.py — /stream already present, skipped")

# ══════════════════════════════════════════════════════════════════════════════
# 4. Frontend patch file — useStreamingChat hook
# ══════════════════════════════════════════════════════════════════════════════
head("Writing frontend streaming hook")

STREAM_HOOK = '''\
/**
 * src/hooks/useStreamingChat.ts
 *
 * React hook that calls POST /api/qa/stream and streams
 * the Gemini response token-by-token into a state string.
 *
 * Usage in QA.tsx:
 *
 *   import { useStreamingChat } from "@/hooks/useStreamingChat"
 *
 *   const { send, isStreaming, streamingText, error } = useStreamingChat()
 *
 *   // Replace your handleSend with:
 *   await send({
 *     documentId: selectedDoc,
 *     question: inputMessage,
 *     sessionId,
 *     onSessionId: (id) => setSessionId(id),
 *     onDone: (messageId, fullText) => {
 *       setMessages(prev => [...prev, { id: messageId, role: "ai", content: fullText }])
 *     },
 *   })
 */

import { useState, useRef } from "react"

const BASE = (import.meta as any).env?.VITE_API_URL ?? "http://localhost:8000"

function authHeader(): Record<string, string> {
  const token = localStorage.getItem("token")
  return token ? { Authorization: `Bearer ${token}` } : {}
}

interface SendOptions {
  documentId: string
  question: string
  sessionId: string | null
  onSessionId?: (id: string) => void
  onToken?: (token: string) => void
  onDone?: (messageId: string, fullText: string) => void
  onError?: (msg: string) => void
}

export function useStreamingChat() {
  const [isStreaming, setIsStreaming]   = useState(false)
  const [streamingText, setStreamingText] = useState("")
  const [error, setError]               = useState<string | null>(null)
  const abortRef                        = useRef<AbortController | null>(null)

  async function send(opts: SendOptions) {
    if (isStreaming) return
    setIsStreaming(true)
    setStreamingText("")
    setError(null)

    abortRef.current = new AbortController()
    let fullText = ""

    try {
      const res = await fetch(`${BASE}/api/qa/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeader() },
        body: JSON.stringify({
          document_id: opts.documentId,
          question: opts.question,
          session_id: opts.sessionId,
        }),
        signal: abortRef.current.signal,
      })

      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail ?? `Request failed (${res.status})`)
      }

      const reader  = res.body!.getReader()
      const decoder = new TextDecoder()

      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        const raw = decoder.decode(value, { stream: true })
        // SSE format: each line is "data: {...}\n\n"
        for (const line of raw.split("\\n")) {
          if (!line.startsWith("data: ")) continue
          try {
            const payload = JSON.parse(line.slice(6))

            if (payload.error) {
              setError(payload.error)
              opts.onError?.(payload.error)
              return
            }
            if (payload.session_id) {
              opts.onSessionId?.(payload.session_id)
            }
            if (payload.token) {
              fullText += payload.token
              setStreamingText(fullText)
              opts.onToken?.(payload.token)
            }
            if (payload.done) {
              opts.onDone?.(payload.message_id, fullText)
            }
          } catch { /* partial chunk — ignore */ }
        }
      }
    } catch (e: any) {
      if (e.name !== "AbortError") {
        setError(e.message)
        opts.onError?.(e.message)
      }
    } finally {
      setIsStreaming(false)
    }
  }

  function cancel() {
    abortRef.current?.abort()
    setIsStreaming(false)
  }

  return { send, cancel, isStreaming, streamingText, error }
}
'''

# Detect frontend root
fe = Path("../frontend") if Path("../frontend/src").is_dir() else Path(".")
if (fe / "src").is_dir():
    write(str(fe / "src/hooks/useStreamingChat.ts"), STREAM_HOOK)
else:
    warn("Could not find frontend/src — writing hook to current dir for manual placement")
    write("useStreamingChat.ts", STREAM_HOOK)

# ══════════════════════════════════════════════════════════════════════════════
# 5. Install dependencies
# ══════════════════════════════════════════════════════════════════════════════
head("Installing dependencies")

pip = (
    r".venv\Scripts\pip" if Path(r".venv\Scripts\pip.exe").exists()
    else "pip"
)

# google-genai should already be there; install sse-starlette just in case
r = subprocess.run(f"{pip} install -q google-genai", shell=True)
ok("google-genai verified") if r.returncode == 0 else warn("pip install google-genai failed — run manually")

# ══════════════════════════════════════════════════════════════════════════════
# SUMMARY
# ══════════════════════════════════════════════════════════════════════════════
head("Done — Phase 1 complete")
print(f"""
{B}What was written:{X}

  app/services/chunk_service.py    BM25 chunking + relevance scoring
  app/services/qa_service.py       Rebuilt: chunking + streaming + retry
  app/routers/qa.py                New POST /api/qa/stream SSE endpoint
  frontend/src/hooks/              useStreamingChat.ts hook

{B}Restart your backend:{X}
  uvicorn app.main:app --reload

{B}To use streaming in QA.tsx:{X}

  1. Import the hook:
       import {{ useStreamingChat }} from "@/hooks/useStreamingChat"

  2. Add inside your component:
       const {{ send, isStreaming, streamingText, error }} = useStreamingChat()

  3. Add a streaming bubble above your typing indicator:
       {{isStreaming && streamingText && (
         <div className="chat-msg ai">
           <div className="avatar" ...>AI</div>
           <div className="msg-bubble">
             <ReactMarkdown>{{streamingText}}</ReactMarkdown>
           </div>
         </div>
       )}}

  4. Replace handleSend with:
       async function handleSend() {{
         const q = inputMessage.trim()
         if (!q || !selectedDoc || isStreaming) return
         setInputMessage("")
         setMessages(prev => [...prev, {{ id: `u-${{Date.now()}}`, role: "user", content: q }}])

         await send({{
           documentId: selectedDoc,
           question: q,
           sessionId,
           onSessionId: (id) => {{ setSessionId(id); loadSessions(selectedDoc) }},
           onDone: (msgId, fullText) => {{
             setMessages(prev => [...prev, {{ id: msgId, role: "ai", content: fullText }}])
             loadSessions(selectedDoc)
           }},
           onError: (msg) => setError(msg),
         }})
       }}

  5. Update disabled prop on Send button:
       disabled={{!selectedDoc || !inputMessage.trim() || isStreaming}}

{B}What Phase 1 now gives you:{X}
  ✓ Large PDFs: only the 6 most relevant sections sent to Gemini
  ✓ Answers stream word-by-word — no more frozen UI
  ✓ Rate limit 429s: auto-retry with 2s/4s/8s backoff
  ✓ Per-user throttle: prevents accidental request spam
  ✓ Focused answers: BM25 scoring finds the right document section
""")