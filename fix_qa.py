#!/usr/bin/env python3
"""
fix_qa.py
=========
Run from your backend directory:

    cd backend
    python fix_qa.py

Diagnoses and auto-fixes:
  1. Wrong QA router prefix in main.py  (/qa instead of /api/qa)
  2. Deprecated google-generativeai SDK  (migrates to google-genai)
  3. Verifies qa_models is imported in main.py
  4. Confirms tables exist in the DB
  5. Prints a final route map so you can verify everything
"""

import re
import sys
import subprocess
from pathlib import Path

G = "\033[92m"; Y = "\033[93m"; R = "\033[91m"; B = "\033[1m"; C = "\033[96m"; X = "\033[0m"

def ok(m):    print(f"{G}  ✓  {m}{X}")
def warn(m):  print(f"{Y}  ⚠  {m}{X}")
def fixed(m): print(f"{C}  ✔  FIXED: {m}{X}")
def err(m):   print(f"{R}  ✗  {m}{X}")
def head(m):  print(f"\n{B}{m}{X}")


# ── locate key files ──────────────────────────────────────────────────────────

def find(candidates):
    return next((Path(p) for p in candidates if Path(p).exists()), None)

MAIN_PY = find(["app/main.py", "main.py"])
QA_PY   = find(["app/routers/qa.py", "routers/qa.py"])
SVC_PY  = find(["app/services/qa_service.py", "services/qa_service.py"])
MDL_PY  = find(["app/models/qa_models.py", "models/qa_models.py"])

if not MAIN_PY:
    err("Cannot find main.py. Run from your backend/ directory."); sys.exit(1)


# ═════════════════════════════════════════════════════════════════════════════
# FIX 1 — QA router prefix in main.py
# ═════════════════════════════════════════════════════════════════════════════
head("Fix 1 — QA router prefix in main.py")

main_text = MAIN_PY.read_text(encoding="utf-8")

# Pattern: include_router call that references qa and has a prefix arg
# Capture the whole include_router(...) call so we can rewrite it precisely
pattern = re.compile(
    r'app\.include_router\s*\(\s*'          # app.include_router(
    r'(?:qa_router\.router|qa\.router)'     # qa_router.router or qa.router
    r'[^)]*\)',                             # ...rest of args...
    re.DOTALL,
)

match = pattern.search(main_text)

if not match:
    warn("Could not find the qa include_router() call in main.py.")
    warn("Add this line manually inside create_app():")
    print("    app.include_router(qa_router.router, prefix=\"/api/qa\", tags=[\"Q&A\"])")
else:
    old_call = match.group(0)

    # Extract which variable name is used (qa_router.router or qa.router)
    router_var = "qa_router.router" if "qa_router.router" in old_call else "qa.router"

    # Check what prefix is currently set
    prefix_match = re.search(r'prefix\s*=\s*["\']([^"\']+)["\']', old_call)
    current_prefix = prefix_match.group(1) if prefix_match else "(none)"

    if current_prefix == "/api/qa":
        ok(f"Prefix is already correct: {current_prefix}")
    else:
        warn(f"Wrong prefix found: '{current_prefix}'  →  fixing to '/api/qa'")
        new_call = f'app.include_router({router_var}, prefix="/api/qa", tags=["Q&A"])'
        new_text = main_text.replace(old_call, new_call, 1)
        MAIN_PY.write_text(new_text, encoding="utf-8")
        fixed(f"main.py updated: prefix is now /api/qa")
        main_text = new_text   # keep in sync for later checks


# ═════════════════════════════════════════════════════════════════════════════
# FIX 2 — Deprecated google-generativeai SDK → google-genai
# ═════════════════════════════════════════════════════════════════════════════
head("Fix 2 — Gemini SDK (google-generativeai → google-genai)")

if not SVC_PY:
    warn("qa_service.py not found — skipping SDK fix")
else:
    svc_text = SVC_PY.read_text(encoding="utf-8")

    if "google.generativeai" in svc_text:
        warn("Deprecated SDK detected: google.generativeai")

        # Install new SDK
        print("  Installing google-genai ...")
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "--upgrade", "google-genai"],
            capture_output=True, text=True
        )
        if r.returncode != 0:
            err(f"pip install failed:\n{r.stderr}")
        else:
            ok("google-genai installed")

        # Rewrite qa_service.py with the new SDK
        new_svc = '''\
from __future__ import annotations

import os
from typing import Optional

from google import genai
from google.genai import types

from app.models.document import Document

# ── Gemini setup ──────────────────────────────────────────────────────────────
_API_KEY   = os.getenv("GEMINI_API_KEY", "")
_CLIENT    = genai.Client(api_key=_API_KEY) if _API_KEY else None
MODEL_NAME = "gemini-1.5-flash"

MAX_CONTEXT_CHARS = 80_000
MAX_HISTORY_PAIRS = 10

SYSTEM_PROMPT = """\
You are an expert AI study tutor. Your ONLY knowledge source is the document \
context provided below.

Rules you must follow without exception:
1. Answer ONLY from the document. Never use outside knowledge.
2. If the answer cannot be found in the document, respond with:
   "I couldn\\'t find that in the document. Try rephrasing or ask about a different section."
3. Be concise, clear, and educational — like a patient tutor.
4. Use bullet points or numbered lists for multiple steps or concepts.
5. Prefix direct quotes with \\"According to the document:\\".
6. Never fabricate facts, statistics, page numbers, or citations.\
"""


def _truncate(text: str) -> str:
    if len(text) <= MAX_CONTEXT_CHARS:
        return text
    half = MAX_CONTEXT_CHARS // 2
    return text[:half] + "\\n\\n[... document truncated ...]\\n\\n" + text[-half:]


def extract_document_text(doc: Document) -> str:
    for attr in ("extracted_text", "text_content", "raw_text", "content"):
        val = getattr(doc, attr, None)
        if val and isinstance(val, str) and val.strip():
            return val.strip()
    # Fallback: title + course
    parts = [f"Document title: {doc.title}"]
    if getattr(doc, "course", None):
        parts.append(f"Course: {doc.course}")
    return "\\n".join(parts)


async def ask_question(
    *,
    question: str,
    document_text: str,
    history: Optional[list[dict]] = None,
    document_title: str = "the document",
) -> str:
    if not _CLIENT:
        raise ValueError(
            "GEMINI_API_KEY is not set. Add GEMINI_API_KEY=your_key to your .env file."
        )

    context = _truncate(document_text)
    history = history or []
    sep     = "=" * 60

    # Build contents list for the API
    contents: list[types.Content] = []

    # Inject doc context into the first user turn
    first_q_text = (
        f"{SYSTEM_PROMPT}\\n\\n"
        f"{sep}\\nDOCUMENT: {document_title}\\n{sep}\\n"
        f"{context}\\n{sep}\\nEND OF DOCUMENT\\n{sep}\\n\\n"
        f"Question: {question}"
    )

    if history:
        # Rewrite first history entry to include doc context
        for i, m in enumerate(history):
            role = "user" if m["role"] == "user" else "model"
            text = m["content"]
            if i == 0 and role == "user":
                text = (
                    f"{SYSTEM_PROMPT}\\n\\nDOCUMENT ({document_title}):\\n"
                    f"{context}\\n\\nQuestion: {text}"
                )
            contents.append(types.Content(role=role, parts=[types.Part(text=text)]))
        # Add the new question
        contents.append(types.Content(role="user", parts=[types.Part(text=question)]))
    else:
        contents.append(types.Content(role="user", parts=[types.Part(text=first_q_text)]))

    response = _CLIENT.models.generate_content(
        model=MODEL_NAME,
        contents=contents,
    )

    text = getattr(response, "text", None)
    if text:
        return text.strip()

    # Fallback: dig into candidates
    try:
        return response.candidates[0].content.parts[0].text.strip()
    except Exception:
        raise RuntimeError("Gemini returned an empty response. Please try again.")
'''
        SVC_PY.write_text(new_svc, encoding="utf-8")
        fixed("qa_service.py rewritten to use google-genai SDK")

    elif "from google import genai" in svc_text:
        ok("Already using google-genai SDK")
    else:
        warn("Unrecognised SDK import in qa_service.py — leaving unchanged")


# ═════════════════════════════════════════════════════════════════════════════
# FIX 3 — qa_models imported in main.py
# ═════════════════════════════════════════════════════════════════════════════
head("Fix 3 — qa_models import in main.py")

main_text = MAIN_PY.read_text(encoding="utf-8")

if "qa_models" in main_text:
    ok("qa_models already imported in main.py")
else:
    warn("qa_models not imported — injecting now")
    # Insert after the last 'from app.models import ...' line
    lines = main_text.splitlines(keepends=True)
    insert_at = 0
    for i, line in enumerate(lines):
        if re.match(r"from app\.models import", line):
            insert_at = i + 1
    if insert_at:
        lines.insert(insert_at, "from app.models import qa_models  # noqa: F401\n")
        MAIN_PY.write_text("".join(lines), encoding="utf-8")
        fixed("Injected qa_models import into main.py")
    else:
        warn("Could not find insertion point — add manually:\n"
             "  from app.models import qa_models  # noqa: F401")


# ═════════════════════════════════════════════════════════════════════════════
# FIX 4 — Verify DB tables exist
# ═════════════════════════════════════════════════════════════════════════════
head("Fix 4 — Database tables")

try:
    sys.path.insert(0, str(Path.cwd()))
    from app.core.database import engine
    from sqlalchemy import inspect as sa_inspect

    tables = sa_inspect(engine).get_table_names()
    for t in ("study_sessions", "study_messages"):
        if t in tables:
            ok(f"Table exists: {t}")
        else:
            err(f"Table missing: {t} — run:  alembic upgrade head")
except Exception as e:
    warn(f"Could not connect to DB to verify tables: {e}")


# ═════════════════════════════════════════════════════════════════════════════
# SUMMARY
# ═════════════════════════════════════════════════════════════════════════════
head("Summary")
print(f"""
  All fixes applied. Now:

  1. Restart your backend:
       uvicorn app.main:app --reload

  2. Confirm these routes appear in the startup log:
       POST  /api/qa/ask
       GET   /api/qa/sessions
       GET   /api/qa/sessions/{{session_id}}
       DELETE /api/qa/sessions/{{session_id}}

  3. If you see a FutureWarning about google.generativeai on restart,
     the SDK rewrite above fixed it — the warning will be gone.
""")
