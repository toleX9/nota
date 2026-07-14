
import os

import sys

# Replace this with your actual public Railway PostgreSQL URL

DB_URL = "postgresql://postgres:XuNVBhIGZiikWJqqLPyetFZznPWYKISg@reseau.proxy.rlwy.net:40261/railway"

from sqlalchemy import create_engine, text, inspect

engine = create_engine(DB_URL)

cols = [

    "ALTER TABLE users ADD COLUMN IF NOT EXISTS reset_token_hash VARCHAR",

    "ALTER TABLE users ADD COLUMN IF NOT EXISTS reset_token_expiry TIMESTAMP",

    "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN DEFAULT FALSE",

    "ALTER TABLE users ADD COLUMN IF NOT EXISTS verification_token_hash VARCHAR",

]

with engine.connect() as conn:

    for sql in cols:

        try:

            conn.execute(text(sql))

            conn.commit()

            print("OK: " + sql[30:65])

        except Exception as e:

            print("SKIP: " + str(e)[:80])

print("")

print("Verifying...")

existing = [c["name"] for c in inspect(engine).get_columns("users")]

targets = ["reset_token_hash", "reset_token_expiry", "email_verified", "verification_token_hash"]

for col in targets:

    status = "OK" if col in existing else "STILL MISSING"

    print("  " + status + "  " + col)

