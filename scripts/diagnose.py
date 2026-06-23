"""
diagnose_upload.py
==================
Run this from your project root:
    python diagnose_upload.py

It will probe every layer of the upload → DB pipeline and print a clear
PASS / FAIL / WARNING for each check, then give a prioritised fix list.
"""

import os
import sys
import uuid
import importlib
import traceback
from pathlib import Path
from datetime import datetime

# ─── ANSI colours ────────────────────────────────────────────────────────────
GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

def ok(msg):    print(f"  {GREEN}✔ PASS{RESET}  {msg}")
def fail(msg):  print(f"  {RED}✖ FAIL{RESET}  {msg}")
def warn(msg):  print(f"  {YELLOW}⚠ WARN{RESET}  {msg}")
def info(msg):  print(f"  {CYAN}ℹ INFO{RESET}  {msg}")
def section(t): print(f"\n{BOLD}{CYAN}{'─'*60}\n  {t}\n{'─'*60}{RESET}")

issues   = []   # (priority, description, fix)
findings = {}   # key facts collected during probing

# ══════════════════════════════════════════════════════════════════════════════
# 1. ENVIRONMENT
# ══════════════════════════════════════════════════════════════════════════════
section("1 · Environment")

# .env / environment variables
env_file = Path(".env")
if env_file.exists():
    ok(".env file found")
    raw = env_file.read_text()
    findings["env_raw"] = raw
    # look for DB URL
    db_url = None
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip().upper()
        if k in ("DATABASE_URL", "DB_URL", "SQLALCHEMY_DATABASE_URL"):
            db_url = v.strip().strip('"').strip("'")
            findings["db_url"] = db_url
            ok(f"DB URL key found → {k}={db_url[:40]}{'…' if len(db_url)>40 else ''}")
    if not db_url:
        warn("No DATABASE_URL / DB_URL found in .env — using in-memory SQLite?")
        issues.append((1, "No DB URL in .env", "Set DATABASE_URL in .env to a persistent database (e.g. postgresql+asyncpg://...)"))
else:
    warn(".env not found — relying on system env vars")
    db_url = (os.getenv("DATABASE_URL") or os.getenv("DB_URL")
              or os.getenv("SQLALCHEMY_DATABASE_URL"))
    if db_url:
        ok(f"DB URL found in system env → {db_url[:40]}…")
        findings["db_url"] = db_url
    else:
        fail("No database URL found anywhere")
        issues.append((1, "DB URL missing", "Export DATABASE_URL or add it to .env"))

# Upload directory
upload_dir = None
for candidate in ("UPLOAD_DIR", "UPLOAD_FOLDER", "MEDIA_ROOT", "FILES_DIR"):
    val = os.getenv(candidate)
    if val:
        upload_dir = Path(val)
        findings["upload_dir"] = str(upload_dir)
        ok(f"Upload dir env var: {candidate}={val}")
        break
if not upload_dir:
    # scan .env for common keys
    if "env_raw" in findings:
        for line in findings["env_raw"].splitlines():
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            if any(x in k.upper() for x in ("UPLOAD", "MEDIA", "STORAGE")):
                upload_dir = Path(v.strip().strip('"').strip("'"))
                findings["upload_dir"] = str(upload_dir)
                ok(f"Upload dir found in .env: {k}={v}")
                break
if not upload_dir:
    warn("Could not detect upload directory from env — will scan common paths")
    for guess in ("uploads", "media", "files", "static/uploads", "app/uploads"):
        p = Path(guess)
        if p.exists():
            upload_dir = p
            findings["upload_dir"] = str(p)
            info(f"Found existing directory: {p}/")
            break
    if not upload_dir:
        fail("No upload directory found on disk")
        issues.append((2, "Upload directory missing", "Create the directory and set UPLOAD_DIR in .env"))

# ══════════════════════════════════════════════════════════════════════════════
# 2. PROJECT STRUCTURE
# ══════════════════════════════════════════════════════════════════════════════
section("2 · Project Structure")

py_files = list(Path(".").rglob("*.py"))
info(f"Found {len(py_files)} Python files")

# Locate router/endpoint files
router_files = [f for f in py_files if any(
    kw in f.name.lower() for kw in ("router", "route", "view", "endpoint", "document", "upload", "file")
)]
if router_files:
    ok(f"Likely router files: {[str(f) for f in router_files[:6]]}")
    findings["router_files"] = [str(f) for f in router_files]
else:
    warn("No obvious router files detected — check file names")

# Locate model files
model_files = [f for f in py_files if any(
    kw in f.name.lower() for kw in ("model", "schema", "entity", "document", "db")
)]
if model_files:
    ok(f"Likely model files: {[str(f) for f in model_files[:6]]}")
    findings["model_files"] = [str(f) for f in model_files]
else:
    warn("No obvious model/schema files detected")

# ══════════════════════════════════════════════════════════════════════════════
# 3. DATABASE CONNECTIVITY
# ══════════════════════════════════════════════════════════════════════════════
section("3 · Database Connectivity")

db_url = findings.get("db_url", "")

def check_sync_db(url):
    try:
        from sqlalchemy import create_engine, text
        engine = create_engine(url, connect_args={"connect_timeout": 5} if "postgresql" in url else {})
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        ok("SQLAlchemy sync connection successful")
        findings["db_sync_ok"] = True
        return engine
    except Exception as e:
        fail(f"SQLAlchemy sync connection failed: {e}")
        issues.append((1, f"DB connection error: {type(e).__name__}", str(e)))
        findings["db_sync_ok"] = False
        return None

async def check_async_db(url):
    try:
        from sqlalchemy.ext.asyncio import create_async_engine
        engine = create_async_engine(url, connect_args={"timeout": 5} if "sqlite" in url else {})
        async with engine.connect() as conn:
            from sqlalchemy import text
            await conn.execute(text("SELECT 1"))
        ok("SQLAlchemy ASYNC connection successful")
        findings["db_async_ok"] = True
    except Exception as e:
        fail(f"Async DB connection failed: {e}")
        issues.append((1, f"Async DB connection error: {type(e).__name__}", str(e)))
        findings["db_async_ok"] = False

if db_url:
    if "postgresql" in db_url or "sqlite" in db_url or "mysql" in db_url:
        # try sync first
        sync_url = db_url.replace("+asyncpg", "").replace("+aiosqlite", "").replace("+aiomysql", "")
        engine = check_sync_db(sync_url)

        # check async variant
        if "+async" in db_url or "asyncpg" in db_url or "aiosqlite" in db_url:
            import asyncio
            asyncio.run(check_async_db(db_url))
    else:
        warn(f"Unrecognised DB scheme in URL: {db_url[:30]}")
else:
    warn("Skipping DB connectivity — no URL available")

# ══════════════════════════════════════════════════════════════════════════════
# 4. SCAN UPLOAD ENDPOINT CODE
# ══════════════════════════════════════════════════════════════════════════════
section("4 · Upload Endpoint Code Analysis")

DANGER_PATTERNS = {
    "missing_await": (
        r"(?<!\bawait\s)(db\.add|db\.commit|session\.add|session\.commit|\.save\()",
        "DB call without await (async context) — record never persists",
        1,
        "Add `await` before every db.add(), db.commit(), session.commit()"
    ),
    "no_commit": (
        r"db\.add\s*\(|session\.add\s*\(",
        None,  # checked specially below
        1,
        "db.add() found but no db.commit() — transaction never flushed"
    ),
    "bare_except": (
        r"except\s*:",
        "Bare `except:` swallows DB errors silently",
        2,
        "Replace `except:` with `except Exception as e: logger.error(e); raise`"
    ),
    "rollback_eating_error": (
        r"except.*:\s*\n\s*(await\s+)?db\.rollback",
        "Rollback on error but no re-raise — caller sees success, record lost",
        2,
        "After db.rollback(), re-raise the exception so the caller knows it failed"
    ),
    "missing_db_dependency": (
        r"async def.*upload.*\((?!.*db\s*[:=])",
        "Upload endpoint may be missing `db: AsyncSession = Depends(get_db)`",
        1,
        "Add `db: AsyncSession = Depends(get_db)` to the endpoint signature"
    ),
    "sync_session_in_async": (
        r"SessionLocal\(\)|Session\(\)",
        "Sync Session() used inside async endpoint — will deadlock or silently fail",
        1,
        "Use `async with AsyncSessionLocal() as db:` or Depends(get_db) with AsyncSession"
    ),
    "file_saved_before_db": (
        r"shutil\.copy|\.write\b|open\(.*['\"]w",
        None,  # informational
        3,
        "File written before DB record — if DB fails, orphaned file left on disk"
    ),
}

import re

scanned = 0
for fpath in router_files + model_files:
    try:
        src = Path(fpath).read_text(errors="ignore")
    except Exception:
        continue
    scanned += 1

    has_add    = bool(re.search(r"db\.add\s*\(|session\.add\s*\(", src))
    has_commit = bool(re.search(r"(await\s+)?(db|session)\.(commit|flush)\s*\(", src))

    for name, (pattern, msg, priority, fix) in DANGER_PATTERNS.items():
        if name == "no_commit":
            if has_add and not has_commit:
                fail(f"[{fpath}] db.add() present but NO commit/flush found")
                issues.append((priority, f"[{fpath}] Missing commit after db.add()", fix))
            elif has_add and has_commit:
                ok(f"[{fpath}] db.add() + commit both present")
            continue

        matches = re.findall(pattern, src)
        if matches:
            if name == "file_saved_before_db":
                warn(f"[{fpath}] File write detected — ensure DB record created atomically")
            elif msg:
                fail(f"[{fpath}] {msg}")
                issues.append((priority, f"[{fpath}] {msg}", fix))

if scanned == 0:
    warn("No router/model files were scanned — check findings above for file paths")

# ══════════════════════════════════════════════════════════════════════════════
# 5. SESSION / DEPENDENCY INJECTION SETUP
# ══════════════════════════════════════════════════════════════════════════════
section("5 · Session & Dependency Injection")

db_setup_files = [f for f in py_files if any(
    kw in f.name.lower() for kw in ("database", "db", "session", "deps", "depend")
)]

for fpath in db_setup_files:
    try:
        src = Path(fpath).read_text(errors="ignore")
    except Exception:
        continue

    info(f"Scanning {fpath}")

    # async session factory
    if re.search(r"AsyncSession|create_async_engine|async_sessionmaker", src):
        ok(f"  Async session factory found in {fpath}")
        findings["has_async_session"] = True
    elif re.search(r"SessionLocal|create_engine\b", src):
        warn(f"  Sync session factory in {fpath} — may block async event loop")
        issues.append((1,
            f"Sync SessionLocal in {fpath}",
            "Replace with `async_sessionmaker(bind=create_async_engine(...))` and use AsyncSession"
        ))

    # get_db generator
    if re.search(r"def get_db|async def get_db", src):
        ok(f"  get_db dependency found in {fpath}")
        # check it yields
        if not re.search(r"\byield\b", src):
            fail(f"  get_db in {fpath} does NOT yield — session closed before endpoint uses it")
            issues.append((1,
                f"get_db in {fpath} does not yield",
                "Use `yield db` inside get_db so FastAPI keeps the session open for the request"
            ))
        # check finally/commit
        if re.search(r"finally", src):
            ok(f"  get_db has finally block (cleanup present)")
        else:
            warn(f"  get_db in {fpath} has no finally block — session may leak on error")
            issues.append((2,
                f"get_db in {fpath} missing finally block",
                "Add `finally: await db.close()` to get_db"
            ))

# ══════════════════════════════════════════════════════════════════════════════
# 6. ALEMBIC / MIGRATION CHECK
# ══════════════════════════════════════════════════════════════════════════════
section("6 · Migrations")

alembic_ini = Path("alembic.ini")
versions_dir = Path("alembic/versions")

if alembic_ini.exists():
    ok("alembic.ini found")
    if versions_dir.exists():
        migrations = list(versions_dir.glob("*.py"))
        if migrations:
            ok(f"{len(migrations)} migration file(s) found")
        else:
            fail("alembic/versions/ is empty — tables may not exist in DB")
            issues.append((1,
                "No Alembic migrations",
                "Run: alembic revision --autogenerate -m 'initial' && alembic upgrade head"
            ))
    else:
        warn("alembic/versions/ directory not found")
else:
    warn("No alembic.ini — using create_all() or no migrations at all")
    # look for create_all
    for fpath in py_files:
        try:
            src = Path(fpath).read_text(errors="ignore")
        except Exception:
            continue
        if "create_all" in src:
            ok(f"create_all() found in {fpath} — tables created on startup")
            findings["has_create_all"] = True
            break
    if not findings.get("has_create_all"):
        fail("No create_all() and no Alembic — Document table may not exist")
        issues.append((1,
            "No table creation mechanism found",
            "Add Base.metadata.create_all(bind=engine) on startup, or set up Alembic"
        ))

# ══════════════════════════════════════════════════════════════════════════════
# 7. LIVE UPLOAD SIMULATION (dry-run DB insert)
# ══════════════════════════════════════════════════════════════════════════════
section("7 · Live DB Insert Simulation")

db_url = findings.get("db_url", "")
sync_url = db_url.replace("+asyncpg", "").replace("+aiosqlite", "").replace("+aiomysql", "")

if sync_url and findings.get("db_sync_ok"):
    try:
        from sqlalchemy import create_engine, text, MetaData
        engine = create_engine(sync_url)
        meta = MetaData()
        meta.reflect(bind=engine)

        doc_table = None
        for tname in meta.tables:
            if "document" in tname.lower() or "file" in tname.lower() or "upload" in tname.lower():
                doc_table = meta.tables[tname]
                ok(f"Document-like table found: '{tname}'")
                findings["doc_table"] = tname
                break

        if doc_table is None:
            fail("No document/file/upload table found in DB schema")
            issues.append((1,
                "Document table missing in DB",
                "Run migrations: `alembic upgrade head` or call Base.metadata.create_all()"
            ))
        else:
            # Inspect columns
            cols = {c.name: c for c in doc_table.columns}
            info(f"Columns: {list(cols.keys())}")
            findings["doc_columns"] = list(cols.keys())

            # Try a dummy INSERT + immediate ROLLBACK (safe — no real data written)
            test_id = str(uuid.uuid4())
            try:
                with engine.begin() as conn:
                    # Build a minimal insert using whatever columns exist
                    insert_data = {}
                    for col_name, col in cols.items():
                        if col.primary_key and col.autoincrement:
                            continue
                        if col_name in ("id",) and "uuid" in str(col.type).lower():
                            insert_data[col_name] = test_id
                        elif col_name in ("created_at", "updated_at", "uploaded_at"):
                            insert_data[col_name] = datetime.utcnow()
                        elif "name" in col_name or "title" in col_name or "filename" in col_name:
                            insert_data[col_name] = "__diag_test__"
                        elif "path" in col_name or "url" in col_name or "location" in col_name:
                            insert_data[col_name] = "/tmp/__diag_test__"
                        elif "status" in col_name or "state" in col_name:
                            insert_data[col_name] = "pending"
                        elif "size" in col_name:
                            insert_data[col_name] = 0
                        elif not col.nullable and col.default is None:
                            insert_data[col_name] = "__diag__"

                    if insert_data:
                        conn.execute(doc_table.insert().values(**insert_data))
                        # We intentionally DO NOT commit — this is inside begin() which
                        # auto-commits, so we do a manual rollback via exception
                        raise RuntimeError("DIAG_ROLLBACK")  # force rollback
            except RuntimeError as e:
                if "DIAG_ROLLBACK" in str(e):
                    ok("INSERT simulation succeeded (rolled back safely — no data written)")
                    findings["insert_ok"] = True
                else:
                    fail(f"INSERT simulation raised unexpected error: {e}")
                    issues.append((1, "INSERT into document table failed", str(e)))
            except Exception as e:
                fail(f"INSERT simulation failed: {type(e).__name__}: {e}")
                issues.append((1,
                    f"DB INSERT error on '{findings.get('doc_table','document')}' table",
                    f"{type(e).__name__}: {e}"
                ))
    except Exception as e:
        warn(f"Could not run live simulation: {e}")
else:
    warn("Skipping live simulation — DB not reachable or URL unknown")

# ══════════════════════════════════════════════════════════════════════════════
# 8. UPLOAD DIRECTORY PERMISSIONS
# ══════════════════════════════════════════════════════════════════════════════
section("8 · Upload Directory Permissions")

if upload_dir and Path(upload_dir).exists():
    p = Path(upload_dir)
    writable = os.access(p, os.W_OK)
    readable = os.access(p, os.R_OK)
    if writable:
        ok(f"{p}/ is writable")
    else:
        fail(f"{p}/ is NOT writable — file saves will fail")
        issues.append((1, f"Upload dir {p} not writable", f"Run: chmod 755 {p}  or fix ownership"))
    if readable:
        ok(f"{p}/ is readable")
    
    # Check disk space
    import shutil as _shutil
    total, used, free = _shutil.disk_usage(p)
    free_mb = free // (1024 * 1024)
    if free_mb < 100:
        fail(f"Low disk space: {free_mb} MB free")
        issues.append((1, "Low disk space", "Free up space or expand volume"))
    else:
        ok(f"Disk space OK: {free_mb} MB free")
else:
    warn("Upload directory not found — skipping permission check")

# ══════════════════════════════════════════════════════════════════════════════
# FINAL REPORT
# ══════════════════════════════════════════════════════════════════════════════
print(f"\n\n{BOLD}{'═'*60}")
print("  DIAGNOSTIC SUMMARY")
print(f"{'═'*60}{RESET}\n")

if not issues:
    print(f"{GREEN}{BOLD}  No critical issues detected automatically.{RESET}")
    print("  Consider adding logging inside your upload endpoint and checking")
    print("  server logs while uploading a test file.\n")
else:
    issues.sort(key=lambda x: x[0])
    print(f"  {RED}{BOLD}{len(issues)} issue(s) found — ordered by priority:{RESET}\n")
    for i, (priority, desc, fix) in enumerate(issues, 1):
        label = {1: f"{RED}HIGH{RESET}", 2: f"{YELLOW}MED{RESET}", 3: f"{CYAN}LOW{RESET}"}.get(priority, "")
        print(f"  [{label}] {BOLD}{i}. {desc}{RESET}")
        print(f"         → {fix}\n")

print(f"\n{BOLD}  Key findings:{RESET}")
for k, v in findings.items():
    if k != "env_raw":
        print(f"    {k}: {v}")

print(f"\n{CYAN}  Next step:{RESET} Share the output above and I'll give you the exact fix for your code.\n")