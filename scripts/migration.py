"""
setup_migrations.py
====================
Run this ONCE from your backend root to:
  1. Delete the stale nota.db
  2. Install alembic (if needed)
  3. Initialise Alembic
  4. Write a correct env.py that reads your DATABASE_URL from .env
  5. Generate the initial migration from your current models
  6. Apply it (creates a fresh, correct database)

Usage:
    python scripts/setup_migrations.py
"""

import os
import sys
import shutil
import subprocess
from pathlib import Path

GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

def run(cmd, check=True):
    print(f"  {CYAN}$ {cmd}{RESET}")
    result = subprocess.run(cmd, shell=True, capture_output=False)
    if check and result.returncode != 0:
        print(f"{RED}Command failed. Fix the error above and re-run.{RESET}")
        sys.exit(1)
    return result

def ok(msg):   print(f"  {GREEN}✔{RESET} {msg}")
def info(msg): print(f"  {CYAN}ℹ{RESET} {msg}")
def warn(msg): print(f"  {YELLOW}⚠{RESET} {msg}")

# ── 0. Must run from backend root ────────────────────────────────────────────
if not Path("app").exists():
    print(f"{RED}Run this from your backend root (where the 'app' folder lives).{RESET}")
    sys.exit(1)

# ── 1. Delete stale SQLite file ───────────────────────────────────────────────
print(f"\n{BOLD}{CYAN}Step 1 · Remove stale database{RESET}")
for db_file in Path(".").glob("*.db"):
    db_file.unlink()
    ok(f"Deleted {db_file}")

# ── 2. Ensure alembic is installed ───────────────────────────────────────────
print(f"\n{BOLD}{CYAN}Step 2 · Check Alembic{RESET}")
result = subprocess.run("alembic --version", shell=True, capture_output=True, text=True)
if result.returncode != 0:
    info("Alembic not found — installing...")
    run("pip install alembic")
else:
    ok(f"Alembic present: {result.stdout.strip()}")

# ── 3. Init Alembic (skip if already exists) ─────────────────────────────────
print(f"\n{BOLD}{CYAN}Step 3 · Initialise Alembic{RESET}")
alembic_ini = Path("alembic.ini")
if alembic_ini.exists():
    warn("alembic.ini already exists — skipping init")
else:
    run("alembic init alembic")
    ok("Alembic initialised")

# ── 4. Write correct env.py ───────────────────────────────────────────────────
print(f"\n{BOLD}{CYAN}Step 4 · Configure alembic/env.py{RESET}")

env_py = Path("alembic/env.py")
env_py.write_text('''\
from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool

from alembic import context

# Load .env so DATABASE_URL is available
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# Import your Base (and all models so they are registered)
from app.core.database import Base          # noqa: E402
import app.models.document                  # noqa: F401  registers Document
import app.models.user                      # noqa: F401  registers User
# Add any other model imports here, e.g.:
# import app.models.flashcard

config = context.config

# Override sqlalchemy.url from env var
config.set_main_option("sqlalchemy.url", os.environ["DATABASE_URL"])

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
''')
ok("alembic/env.py written")

# ── 5. Remove create_all from main.py ─────────────────────────────────────────
print(f"\n{BOLD}{CYAN}Step 5 · Remove create_all() from main.py{RESET}")
main_py = Path("app/main.py")
if main_py.exists():
    src = main_py.read_text()
    if "create_all" in src:
        # Comment it out safely rather than deleting
        patched = src.replace(
            "Base.metadata.create_all",
            "# REMOVED: use `alembic upgrade head` instead\n    # Base.metadata.create_all"
        )
        # Also comment out any on_event startup that only did create_all
        main_py.write_text(patched)
        ok("Commented out create_all() in main.py")
    else:
        info("create_all() not found in main.py — nothing to do")
else:
    warn("app/main.py not found — skipping")

# ── 6. Generate initial migration ────────────────────────────────────────────
print(f"\n{BOLD}{CYAN}Step 6 · Generate initial migration{RESET}")
versions_dir = Path("alembic/versions")
existing = list(versions_dir.glob("*.py")) if versions_dir.exists() else []
if existing:
    warn(f"{len(existing)} migration(s) already exist — skipping autogenerate")
    info("To regenerate: delete alembic/versions/*.py then re-run this script")
else:
    run('alembic revision --autogenerate -m "initial_schema"')
    ok("Migration generated")

# ── 7. Apply migration ────────────────────────────────────────────────────────
print(f"\n{BOLD}{CYAN}Step 7 · Apply migration (alembic upgrade head){RESET}")
run("alembic upgrade head")
ok("Database schema created and up to date")

# ── Done ──────────────────────────────────────────────────────────────────────
print(f"""
{GREEN}{BOLD}{'═'*55}
  ✔  Setup complete!
{'═'*55}{RESET}

  Your database is fresh and schema is correct.
  From now on, whenever you change a model:

    {CYAN}alembic revision --autogenerate -m "describe_change"
    alembic upgrade head{RESET}

  Never delete nota.db manually again — Alembic handles it.

  Start your server:
    {CYAN}uvicorn app.main:app --reload{RESET}
""")