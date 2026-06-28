#!/usr/bin/env python3
import os, sys

SEP = '─' * 55
PASS  = '✓'
FAIL  = '✗'
WARN  = '⚠'

def ok(msg, detail=''):
    print(f'  {PASS}  {msg}')
    if detail: print(f'       {detail}')

def fail(msg, detail=''):
    print(f'  {FAIL}  {msg}')
    if detail: print(f'       {detail}')

def warn(msg, detail=''):
    print(f'  {WARN}  {msg}')
    if detail: print(f'       {detail}')

def section(title):
    print(f'\n{SEP}')
    print(f'  {title}')
    print(SEP)

# ── 1. ENVIRONMENT ──────────────────────────────────────
section('1. ENVIRONMENT VARIABLES')

db_url      = os.environ.get('DATABASE_URL', '')
secret      = os.environ.get('SECRET_KEY', '')
railway_env = os.environ.get('RAILWAY_ENVIRONMENT', '')
railway_id  = os.environ.get('RAILWAY_PROJECT_ID', '')

if db_url:
    safe = db_url[:40] + '...' if len(db_url) > 40 else db_url
    ok('DATABASE_URL is set', safe)
else:
    fail('DATABASE_URL is NOT set', 'Go to Railway → Variables → add DATABASE_URL')

if db_url.startswith('postgres://'):
    warn('DATABASE_URL uses postgres:// — rewriting to postgresql://')
    db_url = db_url.replace('postgres://', 'postgresql://', 1)
elif db_url.startswith('postgresql://'):
    ok('DATABASE_URL uses correct postgresql:// prefix')
elif db_url:
    fail('DATABASE_URL has unexpected prefix', db_url[:40])

if secret:
    ok('SECRET_KEY is set')
else:
    fail('SECRET_KEY is NOT set', 'Add SECRET_KEY to Railway Variables')

if railway_env or railway_id:
    ok(f'Running on Railway: RAILWAY_ENVIRONMENT={railway_env}')
else:
    warn('RAILWAY_ENVIRONMENT not detected — may be running locally')

# ── 2. DATABASE CONNECTION ───────────────────────────────
section('2. DATABASE CONNECTION')

engine = None
existing_tables = set()

if not db_url:
    fail('Skipping — no DATABASE_URL')
else:
    try:
        from sqlalchemy import create_engine, text, inspect as sa_inspect
        engine = create_engine(db_url, pool_pre_ping=True)
        with engine.connect() as conn:
            result = conn.execute(text('SELECT version()')).scalar()
            ok('Connected to database', str(result)[:80])

        dialect = engine.dialect.name
        if dialect == 'postgresql':
            ok('Database is PostgreSQL')
        elif dialect == 'sqlite':
            fail('Database is SQLite — should be PostgreSQL on Railway')
        else:
            warn(f'Unexpected dialect: {dialect}')

        inspector = sa_inspect(engine)
        existing_tables = set(inspector.get_table_names())

    except Exception as e:
        fail('Cannot connect to database', str(e)[:120])
        sys.exit(1)

# ── 3. TABLES ────────────────────────────────────────────
section('3. DATABASE TABLES')

required_tables = [
    'users', 'documents', 'flashcards', 'flashcard_sets',
    'summaries', 'quizzes', 'quiz_questions', 'quiz_attempts',
    'study_guides', 'study_mode_questions', 'payments',
    'qa_conversations', 'activity',
]

print(f'  Tables found in database: {len(existing_tables)}')
print()

missing = []
for table in required_tables:
    if table in existing_tables: