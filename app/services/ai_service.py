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
_PREFERRED_MODELS = ['gemini-1.5-flash', 'gemini-1.5-flash-latest', 'gemini-1.5-pro', 'gemini-1.5-pro-latest', 'gemini-1.0-pro', 'gemini-pro']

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
    match = re.search(r"\[.*\]", raw, re.DOTALL)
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


# ═══════════════════════════════════════════════════════════════════════════════
# Summary generation
# ═══════════════════════════════════════════════════════════════════════════════

SUMMARY_PROMPT = """You are an expert academic assistant. Read the following document text and produce a structured study summary.

Return ONLY a valid JSON object with exactly these keys:
  "overview"        — string, 2-3 sentences capturing the core subject and purpose
  "key_concepts"    — array of strings, each one key concept/idea (max 8 items)
  "important_facts" — array of strings, significant facts/dates/figures (empty array [] if none)
  "exam_tips"       — array of strings, what a student should focus on for an exam (max 6 items)

No markdown, no explanation outside the JSON.

Text:
---
{text}
---"""


def generate_summary(text: str) -> dict:
    """
    Generate a structured document summary using Gemini.
    Returns dict with keys: overview, key_concepts, important_facts, exam_tips
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")

    _configure(api_key)
    model_name = _discover_model(api_key)

    from app.services.document_parser import chunk_text
    chunks = chunk_text(text, max_chars=14_000)
    selected = chunks[0]

    prompt = SUMMARY_PROMPT.format(text=selected)
    raw    = _generate_with_model(model_name, prompt)
    if not raw or not raw.strip():
        raise ValueError("Empty response from Gemini (summary)")

    raw = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise ValueError("No JSON object in summary response")

    data = json.loads(match.group(0))
    return {
        "overview":        str(data.get("overview", "")).strip(),
        "key_concepts":    [str(x) for x in data.get("key_concepts", [])],
        "important_facts": [str(x) for x in data.get("important_facts", [])],
        "exam_tips":       [str(x) for x in data.get("exam_tips", [])],
    }


# ═══════════════════════════════════════════════════════════════════════════════
# Quiz generation
# ═══════════════════════════════════════════════════════════════════════════════

QUIZ_PROMPT = """You are an expert teacher. Based on the following text, generate {count} multiple-choice quiz questions.

Rules:
- Each question has exactly 4 answer options
- Exactly one option is correct
- correct_index is 0-based index of the correct option in the options array
- Distractors should be plausible, not obviously wrong
- Include a brief explanation for the correct answer
- Do NOT duplicate questions

Return ONLY a valid JSON array. Each object must have:
  "question"      — string
  "options"       — array of exactly 4 strings
  "correct_index" — integer 0-3
  "explanation"   — string (1-2 sentences)

No markdown, no explanation outside the JSON.

Text:
---
{text}
---"""


def generate_quiz(text: str, count: int = 10) -> list[dict]:
    """
    Generate multiple-choice quiz questions using Gemini.
    Returns list of dicts: question, options[4], correct_index, explanation
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")

    _configure(api_key)
    model_name = _discover_model(api_key)

    from app.services.document_parser import chunk_text
    chunks = chunk_text(text, max_chars=12_000)
    selected = chunks[0]

    count  = min(max(count, 3), 20)
    prompt = QUIZ_PROMPT.format(text=selected, count=count)
    raw    = _generate_with_model(model_name, prompt)
    if not raw or not raw.strip():
        raise ValueError("Empty response from Gemini (quiz)")

    raw   = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()
    match = re.search(r"\[.*\]", raw, re.DOTALL)
    if not match:
        raise ValueError("No JSON array in quiz response")

    data = json.loads(match.group(0))
    validated = []
    for item in data:
        if not isinstance(item, dict):
            continue
        opts = item.get("options", [])
        if not isinstance(opts, list) or len(opts) != 4:
            continue
        ci = int(item.get("correct_index", 0))
        if ci not in range(4):
            ci = 0
        validated.append({
            "question":      str(item.get("question", "")).strip(),
            "options":       [str(o).strip() for o in opts],
            "correct_index": ci,
            "explanation":   str(item.get("explanation", "")).strip(),
        })
    logger.info("Quiz: parsed %d questions", len(validated))
    return validated


# ═══════════════════════════════════════════════════════════════════════════════
# Study Guide generation
# ═══════════════════════════════════════════════════════════════════════════════

STUDY_GUIDE_PROMPT = """You are an expert study coach. Based on the following text, generate a comprehensive study guide.

Return ONLY a valid JSON object with exactly these keys:
  "key_concepts"    — array of objects: {{"concept": "...", "explanation": "one sentence"}}  (max 10)
  "definitions"     — array of objects: {{"term": "...", "definition": "..."}}  (max 10)
  "important_facts" — array of strings — key facts, dates, figures  (empty [] if none)
  "exam_questions"  — array of strings — likely exam questions  (max 8)
  "memory_aids"     — array of strings — mnemonics or patterns worth noting  (empty [] if none)

No markdown, no explanation outside the JSON.

Text:
---
{text}
---"""


def generate_study_guide(text: str) -> dict:
    """
    Generate a structured study guide using Gemini.
    Returns dict: key_concepts, definitions, important_facts, exam_questions, memory_aids
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")

    _configure(api_key)
    model_name = _discover_model(api_key)

    from app.services.document_parser import chunk_text
    chunks = chunk_text(text, max_chars=14_000)
    selected = chunks[0]

    prompt = STUDY_GUIDE_PROMPT.format(text=selected)
    raw    = _generate_with_model(model_name, prompt)
    if not raw or not raw.strip():
        raise ValueError("Empty response from Gemini (study guide)")

    raw   = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise ValueError("No JSON object in study guide response")

    data = json.loads(match.group(0))
    return {
        "key_concepts":    data.get("key_concepts",    []),
        "definitions":     data.get("definitions",     []),
        "important_facts": data.get("important_facts", []),
        "exam_questions":  data.get("exam_questions",  []),
        "memory_aids":     data.get("memory_aids",     []),
    }
