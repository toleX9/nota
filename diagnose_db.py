import os
import sys

SEP = "-" * 55


def ok(msg, detail=""):
    print("  PASS  " + msg)
    if detail:
        print("        " + detail)


def fail(msg, detail=""):
    print("  FAIL  " + msg)
    if detail:
        print("        " + detail)


def warn(msg, detail=""):
    print("  WARN  " + msg)
    if detail:
        print("        " + detail)


def section(title):
    print("\n" + SEP)
    print("  " + title)
    print(SEP)


# ── 1. Environment variables ──────────────────────────────────────────────────
section("1. ENVIRONMENT VARIABLES")

db_url      = os.environ.get("DATABASE_URL", "")
secret      = os.environ.get("SECRET_KEY", os.environ.get("JWT_SECRET", ""))
railway_env = os.environ.get("RAILWAY_ENVIRONMENT", "")

if db_url:
    ok("DATABASE_URL is set", db_url[:40] + "...")
else:
    fail("DATABASE_URL is NOT set", "Add it in Railway Variables tab")

if db_url.startswith("postgres://"):
    warn("Rewriting postgres:// to postgresql://")
    db_url = db_url.replace("postgres://", "postgresql://", 1)
elif db_url.startswith("postgresql://"):
    ok("DATABASE_URL prefix is correct")

if secret:
    ok("SECRET_KEY / JWT_SECRET is set")
else:
    fail("SECRET_KEY / JWT_SECRET is NOT set", "Add it in Railway Variables tab")

if railway_env:
    ok("Running on Railway: " + railway_env)
else:
    warn("RAILWAY_ENVIRONMENT not set — may be running locally")


# ── 2. Database connection ────────────────────────────────────────────────────
section("2. DATABASE CONNECTION")

engine          = None
existing_tables = set()

if not db_url:
    fail("Skipping — no DATABASE_URL")
else:
    try:
        from sqlalchemy import create_engine, text, inspect as sa_inspect

        engine = create_engine(db_url, pool_pre_ping=True)
        with engine.connect() as conn:
            ver = conn.execute(text("SELECT version()")).scalar()
            ok("Connected to database", str(ver)[:80])

        dialect = engine.dialect.name
        if dialect == "postgresql":
            ok("Database dialect is PostgreSQL")
        elif dialect == "sqlite":
            fail("Database is SQLite — must be PostgreSQL on Railway")
        else:
            warn("Unexpected dialect: " + dialect)

        inspector = sa_inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception as e:
        fail("Cannot connect", str(e)[:120])
        sys.exit(1)


# ── 3. Database tables ────────────────────────────────────────────────────────
section("3. DATABASE TABLES")

required = [
    "users", "documents", "flashcards", "flashcard_sets",
    "summaries", "quizzes", "quiz_questions", "quiz_attempts",
    "study_guides", "payments",
    "study_sessions", "study_messages",   # Q&A tables
    "activities", "user_streaks",
]

print("  Tables in database: " + str(len(existing_tables)))
print()

missing = []
for t in required:
    if t in existing_tables:
        ok("exists: " + t)
    else:
        fail("MISSING: " + t)
        missing.append(t)


# ── 4. Alembic state ──────────────────────────────────────────────────────────
section("4. ALEMBIC STATE")

if engine:
    try:
        with engine.connect() as conn:
            if "alembic_version" in existing_tables:
                ok("alembic_version table exists")
                rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
                if rows:
                    for row in rows:
                        ok("Current revision: " + str(row[0]))
                else:
                    fail("alembic_version is empty — migrations never ran")
            else:
                fail("alembic_version missing — migrations never ran on this database")
    except Exception as e:
        fail("Could not check alembic", str(e)[:120])


# ── 5. alembic/env.py check ───────────────────────────────────────────────────
section("5. ALEMBIC ENV.PY")

found_env = False
for p in ["alembic/env.py", "migrations/env.py"]:
    if os.path.exists(p):
        found_env = True
        with open(p) as f:
            content = f.read()
        ok("Found: " + p)
        if "DATABASE_URL" in content:
            ok("env.py reads DATABASE_URL from environment")
        else:
            fail(
                "env.py does NOT read DATABASE_URL",
                "Alembic will always use SQLite and ignore Railway PostgreSQL",
            )
        if "postgres://" in content and "postgresql://" in content:
            ok("env.py handles postgres:// rewrite")
        else:
            warn("env.py may not rewrite postgres:// to postgresql://")
        break

if not found_env:
    fail("alembic/env.py not found")


# ── 6. start.sh check ─────────────────────────────────────────────────────────
section("6. START.SH")

found_start = False
for p in ["start.sh", "../start.sh"]:
    if os.path.exists(p):
        found_start = True
        with open(p) as f:
            content = f.read()
        ok("Found: " + p)
        if "alembic upgrade" in content:
            ok("start.sh runs alembic before uvicorn")
        else:
            fail("start.sh does NOT run alembic", "Add: python -m alembic upgrade head")
        if "uvicorn" in content:
            ok("start.sh runs uvicorn")
        else:
            fail("uvicorn not in start.sh")
        break

if not found_start:
    fail("start.sh not found")


# ── 7. Auto-fix missing tables ────────────────────────────────────────────────
section("7. AUTO-FIX MISSING TABLES")

if missing and engine:
    print("  WARN  " + str(len(missing)) + " tables missing — attempting auto-fix...")
    print()
    try:
        sys.path.insert(0, ".")
        from app.core.database import Base

        imports_ok = True
        for module, cls in [
            ("app.models.user",          "User"),
            ("app.models.document",      "Document"),
            ("app.models.flashcard",     "Flashcard"),
            ("app.models.study_content", "Summary"),
            ("app.models.payment",       "Payment"),
            ("app.models.qa_models",     "StudySession"),
            ("app.models.activity",      "Activity"),
            ("app.models.vector_meta",   "VectorMeta"),
        ]:
            try:
                __import__(module, fromlist=[cls])
                ok("Imported: " + cls)
            except Exception as e:
                fail("Import failed: " + module, str(e)[:80])
                imports_ok = False

        if imports_ok:
            print()
            print("  Creating all missing tables...")
            Base.metadata.create_all(bind=engine)

            from sqlalchemy import inspect as sa_inspect2
            new_tables   = set(sa_inspect2(engine).get_table_names())
            created      = new_tables - existing_tables
            still_missing = set(missing) - new_tables

            print()
            for t in sorted(created):
                ok("Created: " + t)

            if still_missing:
                print()
                for t in sorted(still_missing):
                    fail("Still missing: " + t)
            else:
                print()
                ok("ALL TABLES CREATED SUCCESSFULLY")
                ok("Try logging in now")
        else:
            fail("Fix import errors above then re-run")

    except Exception as e:
        fail("Auto-fix failed", str(e)[:120])

elif not missing:
    ok("All required tables exist — no fix needed")


# ── Summary ───────────────────────────────────────────────────────────────────
section("SUMMARY")

if not db_url:
    fail("CRITICAL: DATABASE_URL not set")
elif "sqlite" in db_url:
    fail("CRITICAL: Using SQLite not PostgreSQL")
elif missing:
    warn(str(len(missing)) + " tables were missing — auto-fix attempted above")
    print("  → Try logging in now")
    print("  → If still failing run: python -m alembic upgrade head")
else:
    ok("PostgreSQL connected and all tables exist")
    ok("Login should work — if not check Railway HTTP Logs for 5xx errors")

print("\n" + SEP + "\n")
