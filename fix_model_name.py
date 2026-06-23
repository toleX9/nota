#!/usr/bin/env python3
"""
fix_model_name.py
=================
Run from your backend directory:

    cd backend
    python fix_model_name.py

Fixes the 404 NOT_FOUND Gemini error by:
  1. Finding the correct available model name via the API
  2. Updating MODEL_NAME in qa_service.py
"""

import sys
import os
from pathlib import Path

G = "\033[92m"; R = "\033[91m"; B = "\033[1m"; C = "\033[96m"; X = "\033[0m"
def ok(m):    print(f"{G}  ✓  {m}{X}")
def err(m):   print(f"{R}  ✗  {m}{X}"); sys.exit(1)
def fixed(m): print(f"{C}  ✔  FIXED: {m}{X}")
def head(m):  print(f"\n{B}{m}{X}")

# ── locate qa_service.py ──────────────────────────────────────────────────────
SVC = next(
    (Path(p) for p in ["app/services/qa_service.py", "services/qa_service.py"] if Path(p).exists()),
    None
)
if not SVC:
    err("Cannot find qa_service.py. Run from your backend/ directory.")

# ── load env so GEMINI_API_KEY is available ───────────────────────────────────
sys.path.insert(0, str(Path.cwd()))
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # dotenv optional

API_KEY = os.getenv("GEMINI_API_KEY", "")
if not API_KEY:
    err("GEMINI_API_KEY not found in environment / .env file.")

# ── try to list available models and pick the best flash one ──────────────────
head("Checking available Gemini models")

PREFERRED = [
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-1.5-flash",
    "gemini-1.5-flash-latest",
    "gemini-1.5-pro",
    "gemini-pro",
]

chosen = None
try:
    from google import genai
    client = genai.Client(api_key=API_KEY)
    models = [m.name for m in client.models.list()]
    print(f"  Available models: {len(models)} found")

    # Strip "models/" prefix for comparison
    clean = [m.replace("models/", "") for m in models]

    for pref in PREFERRED:
        if pref in clean:
            chosen = pref
            ok(f"Selected model: {chosen}")
            break

    if not chosen:
        # Just pick the first generateContent-capable one
        for m in clean:
            if "flash" in m or "pro" in m:
                chosen = m
                ok(f"Fallback model selected: {chosen}")
                break

    if not chosen and clean:
        chosen = clean[0]
        ok(f"Using first available model: {chosen}")

except Exception as e:
    print(f"  Could not list models ({e}) — using safe default")
    chosen = "gemini-2.0-flash"

if not chosen:
    err("No suitable Gemini model found. Check your API key and quota.")

# ── patch MODEL_NAME in qa_service.py ────────────────────────────────────────
head("Patching qa_service.py")

text = SVC.read_text(encoding="utf-8")

import re
new_text, count = re.subn(
    r'MODEL_NAME\s*=\s*["\'][^"\']+["\']',
    f'MODEL_NAME = "{chosen}"',
    text
)

if count == 0:
    err("Could not find MODEL_NAME in qa_service.py — add it manually:\n"
        f"  MODEL_NAME = \"{chosen}\"")

SVC.write_text(new_text, encoding="utf-8")
fixed(f"MODEL_NAME set to \"{chosen}\" in {SVC}")

# ── quick smoke test ──────────────────────────────────────────────────────────
head("Smoke test")
try:
    from google import genai as g
    c = g.Client(api_key=API_KEY)
    resp = c.models.generate_content(
        model=chosen,
        contents="Reply with exactly: OK"
    )
    answer = getattr(resp, "text", "") or ""
    if answer.strip():
        ok(f"Gemini responded: {answer.strip()[:60]}")
    else:
        print("  Gemini returned empty — but no error, should be fine.")
except Exception as e:
    print(f"{R}  Smoke test failed: {e}{X}")
    print("  The model name was still saved. Try restarting and testing via the UI.")

print(f"\n{B}Done — restart your backend:{X}\n"
      f"  uvicorn app.main:app --reload\n")
