"""
fix_gemini.py
-------------
Fixes the Gemini API integration in app/services/ai_service.py.

Run from your project root (backend folder where app/ lives):
    python fix_gemini.py

What it does:
  1. Detects installed google-generativeai version
  2. Upgrades to the latest SDK if needed
  3. Lists available models on your API key and picks the best one
  4. Rewrites ai_service.py with correct SDK syntax + model fallback chain
  5. Updates GEMINI_MODEL in your .env to a confirmed working model
"""

import subprocess
import sys
import os
import re
import shutil
from pathlib import Path

ROOT    = Path(__file__).parent          # project root
ENV     = ROOT / ".env"
SERVICE = ROOT / "app" / "services" / "ai_service.py"

PREFERRED_MODELS = [
    "gemini-1.5-flash",
    "gemini-1.5-flash-latest",
    "gemini-1.5-pro",
    "gemini-1.5-pro-latest",
    "gemini-1.0-pro",
    "gemini-pro",
]

# ─── helpers ──────────────────────────────────────────────────────────────────

def run(cmd, capture=True):
    r = subprocess.run(cmd, shell=True, capture_output=capture, text=True)
    return r.stdout.strip(), r.returncode

def get_installed_version():
    out, code = run("pip show google-generativeai")
    if code != 0:
        return None
    m = re.search(r"Version:\s*([\d.]+)", out)
    return m.group(1) if m else None

def step(msg):
    print(f"\n{'─'*60}\n  {msg}\n{'─'*60}")

# ─── Step 1: Check / upgrade SDK ──────────────────────────────────────────────
step("1 / 5  Checking installed google-generativeai version")

version = get_installed_version()
if version:
    print(f"  Installed: google-generativeai=={version}")
    major, minor = int(version.split(".")[0]), int(version.split(".")[1])
    if major == 0 and minor < 8:
        print("  ⬆️  Upgrading to >=0.8 ...")
        run(f'"{sys.executable}" -m pip install --upgrade "google-generativeai>=0.8,<1.0"', capture=False)
    else:
        print("  ✅  Version is acceptable.")
else:
    print("  ❌  Not installed — installing now...")
    run(f'"{sys.executable}" -m pip install "google-generativeai>=0.8,<1.0"', capture=False)

version = get_installed_version()
print(f"  Using: google-generativeai=={version}")

# ─── Step 2: Detect correct SDK style ─────────────────────────────────────────
step("2 / 5  Detecting correct SDK API style")

# In 0.8+, both old (genai.GenerativeModel) and new (genai.Client) may exist.
# We detect which generate_content style actually works.
try:
    import importlib
    genai_mod = importlib.import_module("google.generativeai")
    has_client  = hasattr(genai_mod, "Client")
    has_genmodel = hasattr(genai_mod, "GenerativeModel")
    print(f"  genai.Client available:          {has_client}")
    print(f"  genai.GenerativeModel available: {has_genmodel}")
except Exception as e:
    print(f"  ⚠️  Could not import google.generativeai: {e}")
    has_client, has_genmodel = False, True  # assume old style

# ─── Step 3: Discover available models ────────────────────────────────────────
step("3 / 5  Listing available models on your API key")

api_key = None
if ENV.exists():
    for line in ENV.read_text().splitlines():
        if line.startswith("GEMINI_API_KEY="):
            api_key = line.split("=", 1)[1].strip()
            break

if not api_key:
    api_key = os.environ.get("GEMINI_API_KEY", "")

if not api_key:
    print("  ❌  GEMINI_API_KEY not found in .env or environment.")
    print("      Add it to your .env file and re-run this script.")
    sys.exit(1)

print(f"  API key found: {api_key[:8]}{'*' * (len(api_key)-8)}")

available_models = []
chosen_model = None

try:
    import google.generativeai as genai
    genai.configure(api_key=api_key)
    all_models = list(genai.list_models())
    generate_models = [
        m for m in all_models
        if "generateContent" in getattr(m, "supported_generation_methods", [])
    ]
    available_names = [m.name.replace("models/", "") for m in generate_models]
    available_models = available_names
    print(f"\n  Models supporting generateContent on your key:")
    for name in available_names:
        print(f"    • {name}")

    # Pick best available from preference list
    for preferred in PREFERRED_MODELS:
        if preferred in available_names:
            chosen_model = preferred
            break

    if not chosen_model and available_names:
        # Last resort: pick first available
        chosen_model = available_names[0]

    if chosen_model:
        print(f"\n  ✅  Selected model: {chosen_model}")
    else:
        print("  ❌  No suitable generateContent models found on this API key.")
        print("      Check that the Gemini API is enabled in Google AI Studio.")
        sys.exit(1)

except Exception as e:
    print(f"  ⚠️  Could not list models: {e}")
    print("      Falling back to gemini-1.5-flash — update GEMINI_MODEL in .env if it fails.")
    chosen_model = "gemini-1.5-flash"

# ─── Step 4: Update .env ──────────────────────────────────────────────────────
step("4 / 5  Updating GEMINI_MODEL in .env")

if ENV.exists():
    env_text = ENV.read_text()
    if re.search(r"^GEMINI_MODEL=", env_text, re.MULTILINE):
        env_text = re.sub(r"^GEMINI_MODEL=.*$", f"GEMINI_MODEL={chosen_model}", env_text, flags=re.MULTILINE)
    else:
        env_text += f"\nGEMINI_MODEL={chosen_model}\n"
    ENV.write_text(env_text)
    print(f"  ✅  GEMINI_MODEL set to: {chosen_model}")
else:
    print(f"  ⚠️  .env not found — set GEMINI_MODEL={chosen_model} manually.")

# ─── Step 5: Rewrite ai_service.py ────────────────────────────────────────────
step("5 / 5  Rewriting app/services/ai_service.py")

if SERVICE.exists():
    backup = SERVICE.with_suffix(".py.bak")
    shutil.copy(SERVICE, backup)
    print(f"  📦  Backed up to: {backup}")

# Build the available_models list as a Python literal for embedding in the file
models_literal = repr(PREFERRED_MODELS)

NEW_SERVICE = '''\
"""
app/services/ai_service.py

AI provider for flashcard generation using Google Gemini.
Auto-discovers available models on startup and falls back gracefully.
Fixed for google-generativeai >= 0.8.x
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any

import google.generativeai as genai

logger = logging.getLogger(__name__)

# ── Preferred model fallback order ────────────────────────────────────────────
_PREFERRED_MODELS = ''' + models_literal + '''

# ── Prompt ────────────────────────────────────────────────────────────────────
FLASHCARD_PROMPT = """You are an expert study assistant. Based on the following text, generate {count} high-quality flashcards.

Rules:
- Each question should test a distinct key concept
- Questions should be clear and concise (1-2 sentences max)
- Answers should be accurate and complete but concise (1-4 sentences)
- Focus on facts, definitions, processes, and relationships
- Avoid trivial or overly obvious questions
- Do NOT duplicate questions

Return ONLY a valid JSON array with no markdown, no explanation.
Each object must have exactly these keys: "question", "answer", "difficulty"
difficulty must be one of: easy, medium, hard

Example:
[{{"question": "What is X?", "answer": "X is ...", "difficulty": "medium"}}]

Text to analyse:
---
{text}
---"""


def _configure(api_key: str) -> None:
    genai.configure(api_key=api_key)


def _discover_model(api_key: str) -> str:
    """
    Ask the API which models are actually available on this key,
    then pick the best one from the preference list.
    Falls back to env GEMINI_MODEL if discovery fails.
    """
    env_model = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
    try:
        _configure(api_key)
        all_models = list(genai.list_models())
        generate_models = [
            m for m in all_models
            if "generateContent" in getattr(m, "supported_generation_methods", [])
        ]
        available = [m.name.replace("models/", "") for m in generate_models]
        logger.info("Available Gemini models: %s", available)

        for preferred in _PREFERRED_MODELS:
            if preferred in available:
                logger.info("Selected Gemini model: %s", preferred)
                return preferred

        if available:
            logger.warning("No preferred model found, using: %s", available[0])
            return available[0]

    except Exception as e:
        logger.warning("Model discovery failed (%s) — using env GEMINI_MODEL=%s", e, env_model)

    return env_model


def _parse_json_cards(raw: str) -> list[dict]:
    """Parse Gemini output into flashcard dicts, tolerating markdown fences."""
    # Strip markdown code fences
    raw = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()

    # Find the first JSON array
    match = re.search(r"\\[.*\\]", raw, re.DOTALL)
    if not match:
        logger.error("No JSON array in Gemini response: %.500s", raw)
        raise ValueError("No JSON array found in LLM response")

    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as e:
        logger.error("JSON decode error: %s — raw: %.500s", e, match.group(0))
        raise ValueError(f"Invalid JSON in LLM response: {e}")

    if not isinstance(data, list):
        raise ValueError("LLM response is not a JSON array")

    validated = []
    for item in data:
        if isinstance(item, dict) and "question" in item and "answer" in item:
            validated.append({
                "question":   str(item["question"]).strip(),
                "answer":     str(item["answer"]).strip(),
                "difficulty": str(item.get("difficulty", "medium")).lower(),
            })

    logger.info("Parsed %d valid flashcards from Gemini response", len(validated))
    return validated


def _generate_with_model(model_name: str, prompt: str) -> str:
    """
    Call generate_content using whichever SDK style is available.
    Supports both old GenerativeModel API and new genai.Client API.
    """
    # Try new Client-based API first (0.8+)
    if hasattr(genai, "Client"):
        try:
            api_key = os.getenv("GEMINI_API_KEY", "")
            client = genai.Client(api_key=api_key)
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            return response.text
        except Exception as e:
            logger.warning("genai.Client style failed (%s), trying GenerativeModel...", e)

    # Fall back to old GenerativeModel API
    model = genai.GenerativeModel(
        model_name=model_name,
        generation_config={
            "temperature":        0.4,
            "top_p":              0.95,
            "top_k":              40,
            "max_output_tokens":  8192,
        },
    )
    response = model.generate_content(prompt)
    return response.text


def generate_flashcards(text: str, count: int = 10, retries: int = 3) -> list[dict]:
    """
    Generate flashcards using Google Gemini.
    - Auto-discovers the best available model on first call
    - Falls back through the preference list on 404/model errors
    - Retries on rate limits with exponential back-off
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("AI service unavailable: GEMINI_API_KEY is not set")

    _configure(api_key)
    model_name = _discover_model(api_key)
    prompt     = FLASHCARD_PROMPT.format(text=text, count=count)

    # Build fallback chain: chosen model first, then the rest
    fallback_chain = [model_name] + [m for m in _PREFERRED_MODELS if m != model_name]

    last_error: Exception | None = None

    for model in fallback_chain:
        for attempt in range(retries):
            try:
                logger.info(
                    "Gemini generate_content: model=%s attempt=%d/%d",
                    model, attempt + 1, retries,
                )
                raw = _generate_with_model(model, prompt)
                if not raw or not raw.strip():
                    raise ValueError("Empty response from Gemini")

                cards = _parse_json_cards(raw)
                if cards:
                    logger.info("Success: %d cards from model %s", len(cards), model)
                    return cards
                raise ValueError("AI returned an empty flashcard list")

            except Exception as e:
                err_str = str(e).lower()
                last_error = e

                # 404 / not found — break inner loop, try next model
                if "404" in err_str or "not found" in err_str or "not supported" in err_str:
                    logger.warning("Model %s not available: %s — trying next", model, e)
                    break  # next model in fallback chain

                # Rate limit — wait and retry same model
                if "429" in err_str or "resource exhausted" in err_str or "quota" in err_str:
                    wait = (attempt + 1) * 5
                    logger.warning("Rate limit hit, waiting %ds (attempt %d/%d)", wait, attempt + 1, retries)
                    if attempt < retries - 1:
                        time.sleep(wait)
                        continue
                    break  # exhausted retries on this model

                # Transient error — short wait and retry
                logger.warning("Transient error on attempt %d: %s", attempt + 1, e)
                if attempt < retries - 1:
                    time.sleep(2)
                else:
                    break  # next model

    raise RuntimeError(
        f"All Gemini models failed. Last error: {last_error}. "
        "Check your GEMINI_API_KEY and that the Gemini API is enabled."
    )
'''

SERVICE.write_text(NEW_SERVICE, encoding="utf-8")
print(f"  ✅  Rewrote: {SERVICE}")

# ── Final summary ─────────────────────────────────────────────────────────────
print(f"""
{'═'*60}
✅  All fixes applied.

  Selected model : {chosen_model}
  .env updated   : GEMINI_MODEL={chosen_model}
  ai_service.py  : rewritten with fallback chain
  Backup         : app/services/ai_service.py.bak

Next steps:
  1. Restart your FastAPI backend:
       uvicorn app.main:app --reload

  2. Try generating flashcards — watch the logs for:
       "Available Gemini models: [...]"
       "Selected Gemini model: ..."
       "Success: N cards from model ..."

  3. If you still get errors, check:
       - Gemini API is enabled at https://aistudio.google.com
       - Your API key has not hit the free-tier daily limit
       - Run:  python -c "import google.generativeai as g; g.configure(api_key='YOUR_KEY'); print([m.name for m in g.list_models()])"
         to manually confirm available models.

⚠️  SECURITY: Your GEMINI_API_KEY was visible in the uploaded .env.
    Rotate it at https://aistudio.google.com/apikey immediately.
{'═'*60}
""")
