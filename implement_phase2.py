#!/usr/bin/env python3
"""
trace_qa.py
===========
Run from your backend directory (with venv active):

    cd backend
    python trace_qa.py

This script:
  1. Tests Gemini directly with the new API key
  2. Runs ask_question() exactly as the endpoint does, with print at every step
  3. Identifies the exact line where it hangs or fails
  4. Patches qa_service.py with step-by-step logging so you see
     progress in the uvicorn console when a real request comes in
"""
import asyncio
import os
import sys
import threading
import time
from pathlib import Path

G = "\033[92m"; Y = "\033[93m"; R = "\033[91m"; B = "\033[1m"; C = "\033[96m"; X = "\033[0m"
def ok(m):   print(f"{G}  ✓  {m}{X}", flush=True)
def fail(m): print(f"{R}  ✗  {m}{X}", flush=True)
def info(m): print(f"{C}  →  {m}{X}", flush=True)
def head(m): print(f"\n{B}{'─'*55}\n  {m}\n{'─'*55}{X}", flush=True)

sys.path.insert(0, str(Path.cwd()))
try:
    from dotenv import load_dotenv; load_dotenv()
except ImportError:
    pass

API_KEY = os.getenv("GEMINI_API_KEY", "")
if not API_KEY:
    fail("GEMINI_API_KEY not set in .env"); sys.exit(1)
ok(f"API key loaded (len={len(API_KEY)}, starts={API_KEY[:6]}...)")

SAMPLE_TEXT = (
    "Photosynthesis is the process by which plants use sunlight, water, "
    "and carbon dioxide to produce oxygen and energy in the form of glucose. "
    "It occurs in the chloroplasts of plant cells. "
    "The light-dependent reactions occur in the thylakoid membranes. "
    "The Calvin cycle occurs in the stroma."
)

# ══════════════════════════════════════════════════════════════════════════════
# TRACE 1 — direct Gemini call (no app code involved)
# ══════════════════════════════════════════════════════════════════════════════
head("Trace 1 — Raw Gemini call (bypasses all app code)")

def _raw_gemini():
    from google import genai
    from google.genai import types
    info("  Creating client...")
    client = genai.Client(api_key=API_KEY)
    info("  Sending request...")
    response = client.models.generate_content(
        model="gemini-1.5-flash-8b",
        contents=[types.Content(
            role="user",
            parts=[types.Part(text="What is photosynthesis? Answer in one sentence.")]
        )],
    )
    return getattr(response, "text", None) or str(response)

result = [None]; error = [None]; done = threading.Event()
def _worker():
    try: result[0] = _raw_gemini()
    except Exception as e: error[0] = e
    finally: done.set()

t0 = time.time()
threading.Thread(target=_worker, daemon=True).start()
finished = done.wait(timeout=30)
elapsed = round(time.time() - t0, 2)

if not finished:
    fail(f"HUNG after 30s — Gemini never responded")
    fail("This means the SDK itself is blocking. Check Windows firewall / antivirus.")
    sys.exit(1)
elif error[0]:
    fail(f"Gemini error ({elapsed}s): {error[0]}")
    # Try other models
    FALLBACK_MODELS = ["gemini-1.5-flash", "gemini-2.0-flash-lite", "gemini-1.5-pro"]
    working = None
    for model in FALLBACK_MODELS:
        info(f"  Trying {model}...")
        def _try(m=model):
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=API_KEY)
            r = client.models.generate_content(
                model=m,
                contents=[types.Content(role="user", parts=[types.Part(text="Say OK")])],
            )
            return getattr(r, "text", "") or ""
        r2 = [None]; e2 = [None]; d2 = threading.Event()
        def _w2(fn=_try):
            try: r2[0] = fn()
            except Exception as ex: e2[0] = ex
            finally: d2.set()
        threading.Thread(target=_w2, daemon=True).start()
        d2.wait(timeout=20)
        if r2[0] and not e2[0]:
            ok(f"  {model} works!")
            working = model
            break
        else:
            fail(f"  {model}: {e2[0]}")
    if not working:
        fail("No model works with this API key.")
        print(f"""
  {B}Possible causes:{X}
    1. New API key not yet activated (can take 1-2 minutes)
    2. Project has no billing and free tier is region-restricted
    3. Key was created for a different API (e.g. Maps, not Gemini)

  {B}Verify your key works here:{X}
    https://aistudio.google.com/app/apikey
    Click "Test API key" next to your key

  {B}Also try this in a fresh terminal:{X}
    curl -H "Content-Type: application/json" ^
         -d "{{\\"contents\\":[{{\\"parts\\":[{{\\"text\\":\\"hi\\"}}]}}]}}" ^
         "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={API_KEY[:8]}..."
""")
        sys.exit(1)
    else:
        # Patch the model in qa_service.py
        import re
        svc = Path("app/services/qa_service.py")
        if svc.exists():
            txt = svc.read_text(encoding="utf-8")
            txt = re.sub(r'MODEL_NAME\s*=\s*["\'][^"\']+["\']', f'MODEL_NAME = "{working}"', txt)
            svc.write_text(txt, encoding="utf-8")
            ok(f"Patched MODEL_NAME = '{working}' in qa_service.py")
else:
    ok(f"Gemini responded in {elapsed}s: {str(result[0])[:80]}")

# ══════════════════════════════════════════════════════════════════════════════
# TRACE 2 — asyncio.to_thread wrapper (how qa_service calls Gemini)
# ══════════════════════════════════════════════════════════════════════════════
head("Trace 2 — asyncio.to_thread wrapper")

async def _test_to_thread():
    from google import genai
    from google.genai import types
    def _sync():
        client = genai.Client(api_key=API_KEY)
        r = client.models.generate_content(
            model="gemini-1.5-flash-8b",
            contents=[types.Content(
                role="user",
                parts=[types.Part(text="Say READY in one word")]
            )],
        )
        return getattr(r, "text", "") or ""
    info("  Calling asyncio.to_thread(_sync)...")
    result = await asyncio.wait_for(asyncio.to_thread(_sync), timeout=25)
    return result

t0 = time.time()
try:
    val = asyncio.run(_test_to_thread())
    elapsed = round(time.time() - t0, 2)
    ok(f"asyncio.to_thread works ({elapsed}s): {val.strip()[:60]}")
except asyncio.TimeoutError:
    fail(f"asyncio.to_thread HUNG — event loop is blocking")
    fail("This is the core problem. The fix_hanging.py changes didn't take effect.")
except Exception as e:
    fail(f"asyncio.to_thread error: {e}")

# ══════════════════════════════════════════════════════════════════════════════
# TRACE 3 — chunk_service
# ══════════════════════════════════════════════════════════════════════════════
head("Trace 3 — chunk_service")

def _test_chunks():
    from app.services.chunk_service import split_into_chunks, score_chunks
    chunks = split_into_chunks(SAMPLE_TEXT * 10)
    scored = score_chunks(chunks, "What is photosynthesis?")
    return len(scored), scored[0].text[:50] if scored else ""

r3 = [None]; e3 = [None]; d3 = threading.Event()
def _w3():
    try: r3[0] = _test_chunks()
    except Exception as ex: e3[0] = ex
    finally: d3.set()
threading.Thread(target=_w3, daemon=True).start()
if d3.wait(timeout=6):
    if e3[0]: fail(f"chunk_service error: {e3[0]}")
    else: ok(f"chunk_service OK — {r3[0][0]} chunks, top: '{r3[0][1]}'")
else:
    fail("chunk_service HUNG — split_into_chunks is blocking")

# ══════════════════════════════════════════════════════════════════════════════
# TRACE 4 — full ask_question() pipeline
# ══════════════════════════════════════════════════════════════════════════════
head("Trace 4 — Full ask_question() pipeline")

async def _test_pipeline():
    from app.services.qa_service import ask_question
    info("  Calling ask_question()...")
    return await ask_question(
        question="What is photosynthesis?",
        document_text=SAMPLE_TEXT,
        document_id="trace-test-id",
        document_title="Biology Notes",
        user_id="trace-test-user",
    )

t0 = time.time()
pipeline_result = [None]; pipeline_error = [None]; pipeline_done = threading.Event()
def _pipeline_worker():
    try: pipeline_result[0] = asyncio.run(_test_pipeline())
    except Exception as e: pipeline_error[0] = e
    finally: pipeline_done.set()

threading.Thread(target=_pipeline_worker, daemon=True).start()
finished = pipeline_done.wait(timeout=40)
elapsed  = round(time.time() - t0, 2)

if not finished:
    fail(f"ask_question() HUNG after 40s")
    fail("The function never returned. Patching qa_service.py with extra logging...")

    # ── Patch qa_service.py to log every step ────────────────────────────────
    svc = Path("app/services/qa_service.py")
    if svc.exists():
        txt = svc.read_text(encoding="utf-8")

        # Add step logging inside ask_question
        old_ask = "    if not _CLIENT:\n        raise ValueError(\"GEMINI_API_KEY is not set.\")"
        new_ask = """\
    logger.info("[QA STEP 1] ask_question called for doc_id=%s", document_id)
    if not _CLIENT:
        raise ValueError("GEMINI_API_KEY is not set.")
    logger.info("[QA STEP 1] client OK")"""

        old_get = "    context, sources = await _get_sources("
        new_get = """\
    logger.info("[QA STEP 2] calling _get_sources...")
    context, sources = await _get_sources("""

        old_build = "    contents = _build_contents("
        new_build = """\
    logger.info("[QA STEP 3] building prompt, context_len=%d, sources=%d", len(context), len(sources))
    contents = _build_contents("""

        old_gemini = "    try:\n        answer = await asyncio.wait_for("
        new_gemini = """\
    logger.info("[QA STEP 4] calling Gemini (model=%s)...", MODEL_NAME)
    try:
        answer = await asyncio.wait_for("""

        old_return = "    return answer, sources"
        new_return = """\
    logger.info("[QA STEP 5] Gemini responded, answer_len=%d", len(answer))
    return answer, sources"""

        for old, new in [
            (old_ask, new_ask), (old_get, new_get),
            (old_build, new_build), (old_gemini, new_gemini),
            (old_return, new_return),
        ]:
            if old in txt:
                txt = txt.replace(old, new, 1)

        svc.write_text(txt, encoding="utf-8")
        ok("qa_service.py patched with step logging")
        print(f"""
  {B}Now restart your backend and ask a question.{X}
  Watch the uvicorn console — you will see:
    [QA STEP 1] ask_question called...
    [QA STEP 2] calling _get_sources...
    [QA STEP 3] building prompt...
    [QA STEP 4] calling Gemini...
    [QA STEP 5] Gemini responded...

  Whichever step is LAST before it hangs is the problem.
  Share those log lines and I will fix it immediately.
""")
elif pipeline_error[0]:
    fail(f"ask_question() error ({elapsed}s): {pipeline_error[0]}")
else:
    answer, sources = pipeline_result[0]
    ok(f"ask_question() works in {elapsed}s!")
    ok(f"Answer: {str(answer)[:100]}")
    ok(f"Sources: {len(sources)}")
    print(f"""
  {G}{B}Everything works end-to-end.{X}

  The problem is in the FastAPI endpoint, not the service.
  Most likely cause: the /ask endpoint is using the OLD qa_service
  that doesn't use asyncio.to_thread.

  Fix: restart the backend — uvicorn may be serving a cached version.
    1. Press Ctrl+C to stop uvicorn
    2. uvicorn app.main:app --reload
    3. Ask a question
""")

head("Summary")
print("  Run: uvicorn app.main:app --reload")
print("  Then ask a question and watch the console for [QA STEP N] lines.")
print("  Share the output if it still hangs.\n")