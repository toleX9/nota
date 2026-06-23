#!/usr/bin/env python3
"""
create_qa_migration.py
======================
Run from your backend directory (where alembic.ini lives):

    cd backend
    python create_qa_migration.py

What it does:
  1. Verifies qa_models is imported so SQLAlchemy knows about the tables
  2. Runs:  alembic revision --autogenerate -m "add_qa_tables"
  3. Runs:  alembic upgrade head
  4. Confirms the tables exist in the DB
"""

import subprocess
import sys
from pathlib import Path

G = "\033[92m"; R = "\033[91m"; B = "\033[1m"; X = "\033[0m"
def ok(m):  print(f"{G}  ✓  {m}{X}")
def err(m): print(f"{R}  ✗  {m}{X}"); sys.exit(1)
def run(cmd):
    print(f"\n  $ {cmd}")
    result = subprocess.run(cmd, shell=True)
    if result.returncode != 0:
        err(f"Command failed: {cmd}")

# ── sanity checks ─────────────────────────────────────────────────────────────

if not Path("alembic.ini").exists():
    err(
        "alembic.ini not found.\n"
        "  Make sure you are running this from your backend/ directory:\n"
        "    cd backend\n"
        "    python create_qa_migration.py"
    )

if not Path("app/models/qa_models.py").exists():
    err(
        "app/models/qa_models.py not found.\n"
        "  Run implement_qa.py first to generate the model file."
    )

# ── check qa_models is imported in main.py ────────────────────────────────────

main_py = Path("app/main.py")
if main_py.exists():
    content = main_py.read_text(encoding="utf-8")
    if "qa_models" not in content:
        err(
            "qa_models is not imported in app/main.py.\n"
            "  Alembic won't see the new tables without this import.\n\n"
            "  Add this line to app/main.py alongside your other model imports:\n"
            "    from app.models import qa_models  # noqa: F401"
        )
    else:
        ok("qa_models import found in main.py")
else:
    # Try env.py directly
    env_py = Path("alembic/env.py")
    if env_py.exists():
        content = env_py.read_text(encoding="utf-8")
        if "qa_models" not in content:
            print(f"\n{B}  ⚠  qa_models not found in alembic/env.py{X}")
            print("     Adding import now...")
            # Inject after the first 'from app.models' import line
            lines = content.splitlines(keepends=True)
            for i, line in enumerate(lines):
                if "from app.models" in line or "import app.models" in line:
                    lines.insert(i + 1, "from app.models import qa_models  # noqa: F401\n")
                    env_py.write_text("".join(lines), encoding="utf-8")
                    ok(f"Injected qa_models import into {env_py}")
                    break

# ── generate migration ────────────────────────────────────────────────────────

print(f"\n{B}Step 1 — Generate migration{X}")
run('alembic revision --autogenerate -m "add_qa_tables"')

# ── apply migration ───────────────────────────────────────────────────────────

print(f"\n{B}Step 2 — Apply migration{X}")
run("alembic upgrade head")

# ── verify tables exist ───────────────────────────────────────────────────────

print(f"\n{B}Step 3 — Verify tables{X}")
try:
    # Load env to get DB URL
    sys.path.insert(0, str(Path.cwd()))
    from app.core.database import engine
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    tables    = inspector.get_table_names()

    for t in ("study_sessions", "study_messages"):
        if t in tables:
            ok(f"Table exists: {t}")
        else:
            print(f"{R}  ✗  Table missing: {t}  — check the migration file in alembic/versions/{X}")

except Exception as e:
    print(f"  Could not verify tables automatically: {e}")
    print("  Check manually: open your DB and look for study_sessions + study_messages")

print(f"\n{G}{B}Done. Restart your backend and the Q&A endpoints will work.{X}\n")
