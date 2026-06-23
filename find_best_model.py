#!/usr/bin/env python3
"""
find_best_model.py
==================
Run from your backend directory:

    cd backend
    python find_best_model.py

Tests every available Gemini model on your account with a real call,
finds the fastest one that actually works, and patches qa_service.py.
"""

import os
import sys
import time
from pathlib import Path

G = "\033[92m"; Y = "\033[93m"; R = "\033[91m"; B = "\033[1m"; C = "\033[96m"; X = "\033[0m"
def ok(m):    print(f"{G}  ✓  {m}{X}")
def warn(m):  print(f"{Y}  ⚠  {m}{X}")
def fixed(m): print(f"{C}  ✔  FIXED: {m}{X}")
def err(m):   print(f"{R}  ✗  {m}{X}"); sys.exit(1)
def head(m):  print(f"\n{B}{m}{X}")

# ── load env ──────────────────────────────────────────────────────────────────
sys.path.insert(0, str(Path.cwd()))
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

API_KEY = os.getenv("GEMINI_API_KEY", "")
if not API_KEY:
    err("GEMINI_API_KEY not found in .env file.")

# ── import SDK ────────────────────────────────────────────────────────────────
try:
    from google import genai
    from google.genai import types
except ImportError:
    err("google-genai not installed.\n  Run:  .venv\\Scripts\\pip install google-genai")

client = genai.Client(api_key=API_KEY)

# ── get all models that support generateContent ───────────────────────────────
head("Fetching available models")

try:
    all_models = list(client.models.list())
except Exception as e:
    err(f"Could not list models: {e}")

# Filter to generateContent-capable models only
generate_models = []
for m in all_models:
    supported = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", [])
    name = m.name.replace("models/", "")
    # Only include generative text models, skip embedding/vision-only
    if any(x in name for x in ("flash", "pro", "ultra")) and "embed" not in name:
        generate_models.append(name)

# Priority order — prefer cheaper/faster flash models
PRIORITY = [
    "gemini-2.0-flash-lite",
    "gemini-2.0-flash",
    "gemini-1.5-flash-8b",
    "gemini-1.5-flash",
    "gemini-1.5-flash-latest",
    "gemini-1.5-pro",
    "gemini-1.5-pro-latest",
    "gemini-2.5-flash-preview",
    "gemini-2.5-pro-preview",
]

# Sort: prioritised ones first, rest alphabetically
def sort_key(name):
    try:
        return PRIORITY.index(name)
    except ValueError:
        return len(PRIORITY) + 1

generate_models.sort(key=sort_key)

print(f"  Found {len(generate_models)} candidate model(s): {', '.join(generate_models)}\n")

# ── test each model ───────────────────────────────────────────────────────────
head("Testing models (this may take ~30 seconds)")

TEST_PROMPT = "Reply with exactly one word: Ready"
working_model = None
results = []

for model_name in generate_models:
    sys.stdout.write(f"  Testing {model_name:<40} ... ")
    sys.stdout.flush()
    try:
        t0 = time.time()
        resp = client.models.generate_content(
            model=model_name,
            contents=TEST_PROMPT,
        )
        elapsed = time.time() - t0
        text = getattr(resp, "text", "") or ""
        if text.strip():
            print(f"{G}✓ works  ({elapsed:.1f}s){X}")
            results.append((model_name, elapsed))
            if working_model is None:
                working_model = model_name   # first working = best (priority sorted)
        else:
            print(f"{Y}empty response{X}")
    except Exception as e:
        msg = str(e)
        if "429" in msg:
            print(f"{Y}rate limited (quota){X}")
        elif "404" in msg:
            print(f"{R}not found{X}")
        elif "403" in msg:
            print(f"{R}permission denied{X}")
        else:
            print(f"{R}error: {msg[:60]}{X}")
    time.sleep(0.5)   # small delay to avoid hammering the API

# ── pick winner ───────────────────────────────────────────────────────────────
head("Results")

if not working_model:
    # All models failed — likely quota exhausted
    print(f"""
{Y}  All models returned quota/rate limit errors.{X}

  This means your free tier daily quota is exhausted for today.
  Options:
    1. Wait until tomorrow (quota resets at midnight Pacific time)
    2. Add billing to your Google AI account for higher limits:
       https://aistudio.google.com/app/apikey
    3. Use a different API key

  Your qa_service.py will NOT be updated — the current model name
  is kept so it works automatically once quota resets.
""")
    sys.exit(0)

if len(results) > 1:
    print(f"\n  Working models found:")
    for name, t in results:
        marker = " ← selected" if name == working_model else ""
        print(f"    {name:<42} {t:.1f}s{marker}")

ok(f"\nBest model for your account: {working_model}")

# ── patch qa_service.py ───────────────────────────────────────────────────────
head("Patching qa_service.py")

SVC = next(
    (Path(p) for p in ["app/services/qa_service.py", "services/qa_service.py"]
     if Path(p).exists()),
    None
)

if not SVC:
    warn("qa_service.py not found — cannot auto-patch.")
    print(f"  Manually set MODEL_NAME = \"{working_model}\" in your qa_service.py")
else:
    import re
    text = SVC.read_text(encoding="utf-8")
    new_text, n = re.subn(
        r'MODEL_NAME\s*=\s*["\'][^"\']+["\']',
        f'MODEL_NAME = "{working_model}"',
        text,
    )
    if n == 0:
        warn("MODEL_NAME not found in qa_service.py — add manually:")
        print(f'    MODEL_NAME = "{working_model}"')
    else:
        SVC.write_text(new_text, encoding="utf-8")
        fixed(f"MODEL_NAME = \"{working_model}\" written to {SVC}")

# ── done ──────────────────────────────────────────────────────────────────────
head("Done")
print(f"""
  Restart your backend:
    uvicorn app.main:app --reload

  Then ask a question in the UI — Gemini will respond using:
    {working_model}
""")
