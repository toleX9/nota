#!/usr/bin/env python3
"""
fix_qa_import.py
================
Run from your project ROOT (same folder you ran implement_qa.py from):

    python fix_qa_import.py

What it does:
  Scans app/routers/qa.py for the broken import of get_current_user
  and replaces it with the correct path, trying common locations in order.
"""

import sys
from pathlib import Path

G = "\033[92m"; Y = "\033[93m"; R = "\033[91m"; B = "\033[1m"; X = "\033[0m"
def ok(m):  print(f"{G}  ✓  {m}{X}")
def err(m): print(f"{R}  ✗  {m}{X}"); sys.exit(1)
def info(m):print(f"     {m}")

# ── locate qa.py ──────────────────────────────────────────────────────────────
candidates = [
    Path("backend/app/routers/qa.py"),
    Path("app/routers/qa.py"),
]
qa_path = next((p for p in candidates if p.exists()), None)
if not qa_path:
    err("Cannot find app/routers/qa.py. Run from your project root.")

# ── locate deps.py ────────────────────────────────────────────────────────────
# Try every sensible location; the first one that exists is the right one.
base = qa_path.parent.parent   # = backend/app  or  app

dep_locations = [
    ("app.deps",          base / "deps.py"),
    ("app.api.deps",      base / "api" / "deps.py"),
    ("app.core.deps",     base / "core" / "deps.py"),
    ("app.dependencies",  base / "dependencies.py"),
    ("app.auth.deps",     base / "auth" / "deps.py"),
]

found_module = None
for module_str, file_path in dep_locations:
    if file_path.exists():
        found_module = module_str
        found_file   = file_path
        break

if not found_module:
    # Last resort: walk the whole app dir looking for deps.py / dependencies.py
    for p in base.rglob("*.py"):
        if p.stem in ("deps", "dependencies"):
            # Convert filesystem path → dotted module path
            rel = p.relative_to(base.parent)          # relative to project root
            module_str = str(rel.with_suffix("")).replace("\\", "/").replace("/", ".")
            found_module = module_str
            found_file   = p
            break

if not found_module:
    err(
        "Could not find deps.py / dependencies.py anywhere under the app folder.\n"
        "     Please open backend/app/routers/qa.py and fix the import manually:\n"
        "     Change:  from app.api.deps import get_current_user\n"
        "     To:      from <correct.module.path> import get_current_user"
    )

print(f"\n{B}Found deps at:{X} {found_file}")
print(f"{B}Module path  :{X} {found_module}\n")

# ── patch qa.py ───────────────────────────────────────────────────────────────
text = qa_path.read_text(encoding="utf-8")

# Find the broken import line (whatever path was written)
import re
pattern = re.compile(r"^from\s+\S+\s+import\s+get_current_user.*$", re.MULTILINE)
match = pattern.search(text)

if not match:
    err(
        f"Could not find 'from ... import get_current_user' in {qa_path}.\n"
        f"     Open it and add:  from {found_module} import get_current_user"
    )

old_line = match.group(0)
new_line = f"from {found_module} import get_current_user"

if old_line == new_line:
    ok(f"Import is already correct: {new_line}")
    sys.exit(0)

patched = text.replace(old_line, new_line, 1)
qa_path.write_text(patched, encoding="utf-8")

print(f"  OLD: {old_line}")
print(f"  NEW: {new_line}\n")
ok(f"Patched {qa_path}")
print(f"\n{B}Restart your backend — the error should be gone.{X}\n")
