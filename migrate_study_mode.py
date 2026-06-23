"""Create study_mode_questions table and update alembic stamp."""
import sqlite3
DB = r"C:\Users\tolul\Desktop\nota\study-smart-nota\backend\nota.db"
conn = sqlite3.connect(DB, timeout=10)
cur  = conn.cursor()
cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='study_mode_questions'")
if not cur.fetchone():
    cur.execute("""
        CREATE TABLE study_mode_questions (
            id          TEXT PRIMARY KEY,
            document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            question    TEXT NOT NULL,
            answer      TEXT NOT NULL,
            difficulty  TEXT,
            created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    print("Created study_mode_questions")
else:
    print("Already exists")
cur.execute("DELETE FROM alembic_version")
cur.execute("INSERT INTO alembic_version (version_num) VALUES ('add_study_mode_questions')")
conn.commit(); conn.close(); print("Done.")
