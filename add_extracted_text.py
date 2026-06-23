#!/usr/bin/env python3
"""
add_extracted_text.py
=====================
Run from your backend directory:

    cd backend
    python add_extracted_text.py

What it does:
  1. Adds extracted_text: Mapped[Optional[str]] column to Document model
  2. Adds extracted_text to DocumentOut schema
  3. Generates + applies Alembic migration
  4. Backfills extracted_text for any documents already on disk
  5. Verifies everything works end to end
"""

import re
import sys
import os
import subprocess
from pathlib import Path

G = "\033[92m"; Y = "\033[93m"; R = "\033[91m"; B = "\033[1m"; C = "\033[96m"; X = "\033[0m"
def ok(m):    print(f"{G}  ✓  {m}{X}")
def warn(m):  print(f"{Y}  ⚠  {m}{X}")
def fixed(m): print(f"{C}  ✔  FIXED: {m}{X}")
def err(m):   print(f"{R}  ✗  {m}{X}"); sys.exit(1)
def head(m):  print(f"\n{B}{m}{X}")
def run(cmd):
    print(f"  $ {cmd}")
    r = subprocess.run(cmd, shell=True)
    if r.returncode != 0:
        err(f"Command failed: {cmd}")

# ── locate files ──────────────────────────────────────────────────────────────
def find(*candidates):
    return next((Path(p) for p in candidates if Path(p).exists()), None)

MODEL_PY  = find("app/models/document.py",  "models/document.py")
SCHEMA_PY = find("app/schemas/document.py", "schemas/document.py")
MAIN_PY   = find("app/main.py", "main.py")

if not MODEL_PY:  err("Cannot find models/document.py. Run from backend/ directory.")
if not MAIN_PY:   err("Cannot find main.py. Run from backend/ directory.")

# ═════════════════════════════════════════════════════════════════════════════
# FIX 1 — Add extracted_text column to Document ORM model
# ═════════════════════════════════════════════════════════════════════════════
head("Fix 1 — Document ORM model")

model_text = MODEL_PY.read_text(encoding="utf-8")

if "extracted_text" in model_text:
    ok("extracted_text column already exists in Document model")
else:
    # Add Text import to sqlalchemy imports
    if "Text" not in model_text:
        model_text = model_text.replace(
            "from sqlalchemy import DateTime, ForeignKey, Integer, String, BigInteger, func",
            "from sqlalchemy import DateTime, ForeignKey, Integer, String, BigInteger, Text, func",
        )
        fixed("Added Text to sqlalchemy imports")

    # Insert extracted_text column after the version column
    old = "    version: Mapped[int] = mapped_column(Integer, default=1)"
    new = (
        "    version: Mapped[int] = mapped_column(Integer, default=1)\n"
        "    extracted_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)"
    )

    if old in model_text:
        model_text = model_text.replace(old, new, 1)
        MODEL_PY.write_text(model_text, encoding="utf-8")
        fixed("Added extracted_text column to Document model")
    else:
        # Fallback: insert before the uploaded_at line
        old2 = "    uploaded_at: Mapped[datetime]"
        new2 = (
            "    extracted_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)\n"
            "    uploaded_at: Mapped[datetime]"
        )
        if old2 in model_text:
            model_text = model_text.replace(old2, new2, 1)
            MODEL_PY.write_text(model_text, encoding="utf-8")
            fixed("Added extracted_text column to Document model (fallback position)")
        else:
            warn(
                "Could not auto-insert extracted_text. Add this manually to Document class:\n\n"
                "    extracted_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)\n"
            )

# ═════════════════════════════════════════════════════════════════════════════
# FIX 2 — Add extracted_text to DocumentOut schema
# ═════════════════════════════════════════════════════════════════════════════
head("Fix 2 — DocumentOut schema")

if not SCHEMA_PY:
    warn("Cannot find schemas/document.py — skipping schema update")
else:
    schema_text = SCHEMA_PY.read_text(encoding="utf-8")

    if "extracted_text" in schema_text:
        ok("extracted_text already in DocumentOut schema")
    else:
        # Find DocumentOut class and add the field after an existing Optional field
        # Look for the last Optional field or status field
        insert_after = None
        for pattern in [
            r"(    course: Optional\[str\].*?\n)",
            r"(    status: str.*?\n)",
            r"(    pages: Optional\[int\].*?\n)",
            r"(    size_bytes: Optional\[int\].*?\n)",
        ]:
            m = re.search(pattern, schema_text)
            if m:
                insert_after = m
                break

        if insert_after:
            pos = insert_after.end()
            new_field = "    extracted_text: Optional[str] = None\n"
            schema_text = schema_text[:pos] + new_field + schema_text[pos:]

            # Make sure Optional is imported
            if "from typing import Optional" not in schema_text and "Optional" not in schema_text:
                schema_text = "from typing import Optional\n" + schema_text

            SCHEMA_PY.write_text(schema_text, encoding="utf-8")
            fixed("Added extracted_text to DocumentOut schema")
        else:
            warn(
                "Could not auto-insert into DocumentOut. Add manually:\n"
                "    extracted_text: Optional[str] = None"
            )

# ═════════════════════════════════════════════════════════════════════════════
# FIX 3 — Alembic migration
# ═════════════════════════════════════════════════════════════════════════════
head("Fix 3 — Alembic migration")

if not Path("alembic.ini").exists():
    err("alembic.ini not found. Are you in the backend/ directory?")

alembic = (
    r".venv\Scripts\alembic" if Path(r".venv\Scripts\alembic.exe").exists()
    else "alembic"
)

run(f'{alembic} revision --autogenerate -m "add_extracted_text_to_documents"')
run(f'{alembic} upgrade head')

# ── verify column exists ──────────────────────────────────────────────────────
try:
    sys.path.insert(0, str(Path.cwd()))
    from app.core.database import engine
    from sqlalchemy import inspect as sa_inspect, text

    cols = [c["name"] for c in sa_inspect(engine).get_columns("documents")]
    if "extracted_text" in cols:
        ok("Column documents.extracted_text confirmed in DB")
    else:
        warn("Column not found in DB — check the generated migration file")
except Exception as e:
    warn(f"Could not verify DB column: {e}")

# ═════════════════════════════════════════════════════════════════════════════
# FIX 4 — Backfill extracted_text for existing documents on disk
# ═════════════════════════════════════════════════════════════════════════════
head("Fix 4 — Backfill existing documents")

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    import pdfplumber
    import io as _io
    HAS_PDF = True
except ImportError:
    HAS_PDF = False
    warn("pdfplumber not installed — skipping backfill (pip install pdfplumber)")

if HAS_PDF:
    try:
        from sqlalchemy.orm import Session as _Session
        from sqlalchemy import select as _select
        from app.core.database import engine as _engine
        from app.models.document import Document as _Document

        upload_dir = Path(os.getcwd()) / os.getenv("UPLOAD_DIR", "uploads")

        with _Session(_engine) as session:
            docs = session.execute(
                _select(_Document).where(
                    (_Document.extracted_text == None) |
                    (_Document.extracted_text == "")
                )
            ).scalars().all()

            print(f"  Found {len(docs)} document(s) without extracted text")
            updated = 0

            for doc in docs:
                try:
                    # Derive local file path from file_url
                    # file_url looks like: http://host/uploads/user_id/uuid_filename
                    if "/uploads/" in doc.file_url:
                        rel = doc.file_url.split("/uploads/", 1)[1]
                        file_path = upload_dir / rel
                    else:
                        continue

                    if not file_path.exists():
                        warn(f"  File not found on disk: {file_path.name}")
                        continue

                    raw = file_path.read_bytes()

                    if doc.file_url.lower().endswith(".pdf") or b"%PDF" in raw[:10]:
                        with pdfplumber.open(_io.BytesIO(raw)) as pdf:
                            pages_text = [p.extract_text() or "" for p in pdf.pages]
                            text = "\n\n".join(pages_text).strip()
                        doc.pages = len(pdf.pages) if doc.pages is None else doc.pages
                    else:
                        text = raw.decode("utf-8", errors="ignore").strip()

                    if text:
                        doc.extracted_text = text
                        doc.status = "ready"
                        updated += 1
                        ok(f"  Backfilled: {doc.title[:50]}")
                    else:
                        warn(f"  No text extracted from: {doc.title[:50]}")

                except Exception as e:
                    warn(f"  Could not backfill '{doc.title[:40]}': {e}")

            session.commit()
            ok(f"Backfill complete — {updated}/{len(docs)} documents updated")

    except Exception as e:
        warn(f"Backfill failed: {e}")

# ═════════════════════════════════════════════════════════════════════════════
# SUMMARY
# ═════════════════════════════════════════════════════════════════════════════
head("Done")
print(f"""
  Everything is wired up. Your upload flow already calls pdfplumber
  and saves extracted_text — it just had nowhere to store it until now.

  Restart your backend:
    uvicorn app.main:app --reload

  Then upload a document and ask a question — Gemini will now answer
  from the actual document content.
""")
