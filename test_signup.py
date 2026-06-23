#!/usr/bin/env python3
"""
NoteAI Payment Flow Diagnostic
Run: python diagnose_payments.py
"""

import os
import sys
import json
import requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_URL = os.getenv("DIAGNOSTIC_BASE_URL", "http://localhost:8000")
FRONTEND_URL = os.getenv("DIAGNOSTIC_FRONTEND_URL", "http://localhost:8080")

PASS  = "\033[92m✓\033[0m"
FAIL  = "\033[91m✗\033[0m"
WARN  = "\033[93m⚠\033[0m"
INFO  = "\033[94mℹ\033[0m"
SEP   = "─" * 60

results = []

def check(label, passed, detail="", warn=False):
    symbol = WARN if warn else (PASS if passed else FAIL)
    status = "WARN" if warn else ("PASS" if passed else "FAIL")
    print(f"  {symbol}  {label}")
    if detail:
        print(f"       {detail}")
    results.append({"label": label, "status": status, "detail": detail})
    return passed

def section(title):
    print(f"\n{SEP}")
    print(f"  {title}")
    print(SEP)

# ─────────────────────────────────────────────
# 1. ENVIRONMENT VARIABLES
# ─────────────────────────────────────────────
section("1. ENVIRONMENT VARIABLES")

paystack_secret  = os.getenv("PAYSTACK_SECRET_KEY", "")
paystack_public  = os.getenv("PAYSTACK_PUBLIC_KEY", "")
paystack_webhook = os.getenv("PAYSTACK_WEBHOOK_SECRET", "")
vite_public_key  = None

# Check .env.local for frontend key
env_local = Path(".env.local")
env_file  = Path(".env")

if env_local.exists():
    for line in env_local.read_text().splitlines():
        if line.startswith("VITE_PAYSTACK_PUBLIC_KEY"):
            vite_public_key = line.split("=", 1)[-1].strip()

check(
    "PAYSTACK_SECRET_KEY is set",
    bool(paystack_secret),
    "Add PAYSTACK_SECRET_KEY=sk_test_xxx to your .env file" if not paystack_secret else ""
)
check(
    "PAYSTACK_SECRET_KEY is test mode (sk_test_)",
    paystack_secret.startswith("sk_test_") if paystack_secret else False,
    f"Got: {paystack_secret[:12]}..." if paystack_secret else "Key is missing",
    warn=paystack_secret.startswith("sk_live_") if paystack_secret else False
)
check(
    "PAYSTACK_PUBLIC_KEY is set",
    bool(paystack_public),
    "Add PAYSTACK_PUBLIC_KEY=pk_test_xxx to your .env file" if not paystack_public else ""
)
check(
    "PAYSTACK_PUBLIC_KEY is test mode (pk_test_)",
    paystack_public.startswith("pk_test_") if paystack_public else False,
    f"Got: {paystack_public[:12]}..." if paystack_public else "Key is missing",
    warn=paystack_public.startswith("pk_live_") if paystack_public else False
)
check(
    "PAYSTACK_WEBHOOK_SECRET is set",
    bool(paystack_webhook),
    "Add PAYSTACK_WEBHOOK_SECRET=xxx to your .env file — get this from Paystack dashboard > Webhooks" if not paystack_webhook else ""
)
check(
    "VITE_PAYSTACK_PUBLIC_KEY is set in .env.local",
    bool(vite_public_key),
    "Add VITE_PAYSTACK_PUBLIC_KEY=pk_test_xxx to your .env.local file" if not vite_public_key else ""
)
if vite_public_key and paystack_public:
    check(
        "Frontend and backend public keys match",
        vite_public_key == paystack_public,
        f"Frontend: {vite_public_key[:12]}... Backend: {paystack_public[:12]}..." if vite_public_key != paystack_public else ""
    )

# ─────────────────────────────────────────────
# 2. PAYSTACK API CONNECTIVITY
# ─────────────────────────────────────────────
section("2. PAYSTACK API CONNECTIVITY")

if paystack_secret:
    try:
        r = requests.get(
            "https://api.paystack.co/transaction?perPage=1",
            headers={"Authorization": f"Bearer {paystack_secret}"},
            timeout=10
        )
        check(
            "Paystack API reachable",
            r.status_code == 200,
            f"Status: {r.status_code} — {r.json().get('message', '')}"
        )
        if r.status_code == 401:
            check(
                "Paystack API key is valid",
                False,
                "Your secret key is invalid or expired. Re-copy it from Paystack dashboard."
            )
        elif r.status_code == 200:
            check("Paystack API key is valid", True)
    except requests.exceptions.ConnectionError:
        check(
            "Paystack API reachable",
            False,
            "Cannot reach api.paystack.co — check your internet connection"
        )
    except Exception as e:
        check("Paystack API reachable", False, str(e))

    # Check plan amount is set correctly (GHS 50 = 5000 pesewas)
    try:
        r = requests.get(
            "https://api.paystack.co/plan",
            headers={"Authorization": f"Bearer {paystack_secret}"},
            timeout=10
        )
        if r.status_code == 200:
            plans = r.json().get("data", [])
            pro_plan = next((p for p in plans if "pro" in p.get("name", "").lower()), None)
            check(
                "Pro plan exists on Paystack",
                bool(pro_plan),
                "No Pro plan found — create one in Paystack dashboard or your initialize endpoint creates it dynamically"
                if not pro_plan else
                f"Found: {pro_plan['name']} — {pro_plan['amount']} {pro_plan['currency']}"
            )
    except Exception as e:
        check("Paystack plan check", False, str(e))
else:
    check("Paystack API connectivity", False, "Skipped — no secret key set")

# ─────────────────────────────────────────────
# 3. BACKEND SERVER
# ─────────────────────────────────────────────
section("3. BACKEND SERVER")

try:
    r = requests.get(f"{BASE_URL}/", timeout=5)
    check("Backend server is running", True, f"Responding at {BASE_URL}")
except Exception:
    check(
        "Backend server is running",
        False,
        f"Cannot reach {BASE_URL} — make sure your FastAPI server is running"
    )

# Check billing routes exist
billing_routes = [
    ("POST", "/api/billing/initialize",  "Payment initialization"),
    ("GET",  "/api/billing/verify/test", "Payment verification"),
    ("POST", "/api/billing/webhook",     "Webhook handler"),
]

try:
    r = requests.get(f"{BASE_URL}/openapi.json", timeout=5)
    if r.status_code == 200:
        spec   = r.json()
        paths  = spec.get("paths", {})
        for method, path, label in billing_routes:
            exists = path in paths or any(path.rstrip("/test") in p for p in paths)
            check(
                f"Route exists: {method} {path}",
                exists,
                f"Add this route to your billing router — {label}" if not exists else ""
            )
    else:
        check("Backend OpenAPI spec accessible", False, f"Status: {r.status_code}")
except Exception:
    check("Backend routes check", False, "Backend not reachable — skipping route checks")

# ─────────────────────────────────────────────
# 4. DATABASE SCHEMA
# ─────────────────────────────────────────────
section("4. DATABASE SCHEMA")

try:
    # Try to import and inspect the User model directly
    sys.path.insert(0, str(Path(__file__).parent))
    try:
        from models.user import User
        required_fields = [
            "plan",
            "subscription_status",
            "paystack_customer_code",
            "paystack_subscription_code",
            "current_period_end",
            "last_payment_date",
        ]
        for field in required_fields:
            has_field = hasattr(User, field)
            check(
                f"User model has field: {field}",
                has_field,
                f"Add '{field}' column to your User model and run Alembic migration" if not has_field else ""
            )
    except ImportError:
        try:
            from app.models.user import User
            check("User model importable", True)
        except ImportError:
            check(
                "User model importable",
                False,
                "Could not import User model — check your models/user.py path"
            )
except Exception as e:
    check("Database schema check", False, str(e))

# ─────────────────────────────────────────────
# 5. BILLING FLOW — INITIALIZE ENDPOINT
# ─────────────────────────────────────────────
section("5. BILLING FLOW — INITIALIZE ENDPOINT")

print(f"  {INFO}  Note: This test requires a valid auth token.")
print(f"  {INFO}  To test with auth, set TEST_AUTH_TOKEN in your .env file.")
print()

test_token = os.getenv("TEST_AUTH_TOKEN", "")

if test_token:
    try:
        r = requests.post(
            f"{BASE_URL}/api/billing/initialize",
            json={"plan": "pro"},
            headers={
                "Authorization": f"Bearer {test_token}",
                "Content-Type": "application/json"
            },
            timeout=10
        )
        if r.status_code == 200:
            data = r.json()
            has_url = "authorization_url" in data
            has_ref = "reference" in data
            check("Initialize returns authorization_url", has_url, str(data) if not has_url else "")
            check("Initialize returns reference", has_ref, str(data) if not has_ref else "")
            if has_url:
                url = data["authorization_url"]
                check(
                    "Authorization URL points to Paystack",
                    "paystack.co" in url,
                    f"Got: {url[:60]}..."
                )
                print(f"\n  {INFO}  Open this URL in browser to test checkout manually:")
                print(f"       {url}")
        elif r.status_code == 401:
            check("Initialize endpoint auth", False, "Token expired or invalid — refresh your TEST_AUTH_TOKEN")
        elif r.status_code == 403:
            check("Initialize endpoint", False, f"403 Forbidden — {r.text}")
        else:
            check("Initialize endpoint", False, f"Status {r.status_code}: {r.text[:120]}")
    except Exception as e:
        check("Initialize endpoint", False, str(e))
else:
    check(
        "Initialize endpoint test",
        False,
        "Skipped — add TEST_AUTH_TOKEN=your_jwt_token to .env to test this",
        warn=True
    )

# ─────────────────────────────────────────────
# 6. UPGRADE BUTTON REDIRECT — FRONTEND ROUTES
# ─────────────────────────────────────────────
section("6. UPGRADE BUTTON — FRONTEND ROUTE CHECK")

print(f"  {INFO}  Checking if frontend billing routes are defined correctly")
print()

# Scan frontend source for billing routes
src_dir = Path("src")
billing_pages = {
    "/billing/success": False,
    "/billing/failed":  False,
    "/settings/billing": False,
}

if src_dir.exists():
    for tsx_file in src_dir.rglob("*.tsx"):
        content = tsx_file.read_text(errors="ignore")
        for route in list(billing_pages.keys()):
            if route in content or route.replace("/", "") in content.lower():
                billing_pages[route] = True

    for route, found in billing_pages.items():
        check(
            f"Frontend route defined: {route}",
            found,
            f"This page is missing — create it and add it to your router" if not found else ""
        )

    # Check upgrade button calls /api/billing/initialize
    upgrade_files = []
    for tsx_file in src_dir.rglob("*.tsx"):
        content = tsx_file.read_text(errors="ignore")
        if "upgrade" in content.lower() and ("billing" in content.lower() or "paystack" in content.lower()):
            upgrade_files.append(tsx_file.name)

    check(
        "Upgrade button wired to billing API",
        bool(upgrade_files),
        f"Found in: {', '.join(upgrade_files)}" if upgrade_files else
        "No component found calling /api/billing — UpgradeModal may be navigating to /settings instead of calling the payment API"
    )

    # Specifically check UpgradeModal.tsx
    upgrade_modal = src_dir / "components" / "UpgradeModal.tsx"
    if upgrade_modal.exists():
        content = upgrade_modal.read_text()
        check(
            "UpgradeModal calls /api/billing/initialize",
            "/api/billing/initialize" in content,
            "UpgradeModal is NOT calling the billing API — it may just be navigating to /settings. Fix this." if "/api/billing/initialize" not in content else ""
        )
        check(
            "UpgradeModal redirects to Paystack (authorization_url)",
            "authorization_url" in content,
            "UpgradeModal does not redirect to Paystack checkout — it needs window.location.href = authorization_url" if "authorization_url" not in content else ""
        )
        check(
            "UpgradeModal uses window.location.href for redirect",
            "window.location.href" in content,
            "Use window.location.href = authorization_url to send user to Paystack — not navigate() or Link" if "window.location.href" not in content else ""
        )
    else:
        check(
            "UpgradeModal.tsx exists",
            False,
            f"Expected at src/components/UpgradeModal.tsx"
        )
else:
    check("Frontend src directory found", False, "No src/ directory found — run from project root")

# ─────────────────────────────────────────────
# 7. WEBHOOK SECURITY
# ─────────────────────────────────────────────
section("7. WEBHOOK SECURITY")

backend_dir = Path(".")
webhook_files = []
for py_file in backend_dir.rglob("*.py"):
    if "webhook" in py_file.name.lower() or "billing" in py_file.name.lower():
        content = py_file.read_text(errors="ignore")
        if "webhook" in content.lower():
            webhook_files.append((py_file, content))

if webhook_files:
    for py_file, content in webhook_files:
        check(
            f"Webhook signature verification in {py_file.name}",
            "hmac" in content.lower() or "x-paystack-signature" in content.lower(),
            "Webhook is not verifying Paystack signature — add HMAC-SHA512 verification before processing any event"
            if "hmac" not in content.lower() and "x-paystack-signature" not in content.lower() else ""
        )
        check(
            f"Webhook handles charge.success in {py_file.name}",
            "charge.success" in content,
            "Add handler for charge.success event" if "charge.success" not in content else ""
        )
        check(
            f"Webhook handles subscription.disable in {py_file.name}",
            "subscription.disable" in content,
            "Add handler for subscription.disable to downgrade users" if "subscription.disable" not in content else ""
        )
else:
    check(
        "Webhook handler file found",
        False,
        "No billing/webhook Python file found — make sure billing_routes.py or webhook.py exists"
    )

# ─────────────────────────────────────────────
# 8. PLAN GATE
# ─────────────────────────────────────────────
section("8. PLAN GATE")

plan_gate_paths = [
    Path("utils/plan_gate.py"),
    Path("app/utils/plan_gate.py"),
    Path("utils/plan.py"),
]

gate_found = None
for p in plan_gate_paths:
    if p.exists():
        gate_found = p
        break

check(
    "plan_gate.py exists",
    bool(gate_found),
    f"Create utils/plan_gate.py with check_plan_feature() — see previous prompt" if not gate_found else str(gate_found)
)

if gate_found:
    content = gate_found.read_text()
    check(
        "FREE_FEATURES defined in plan_gate",
        "FREE_FEATURES" in content,
        "Define FREE_FEATURES = {'flashcards'} in plan_gate.py"
    )
    check(
        "check_plan_feature function exists",
        "check_plan_feature" in content,
        "Add check_plan_feature(user, feature) function"
    )

# ─────────────────────────────────────────────
# SUMMARY
# ─────────────────────────────────────────────
section("DIAGNOSTIC SUMMARY")

passed = sum(1 for r in results if r["status"] == "PASS")
failed = sum(1 for r in results if r["status"] == "FAIL")
warned = sum(1 for r in results if r["status"] == "WARN")
total  = len(results)

print(f"  {PASS}  Passed:  {passed}/{total}")
print(f"  {FAIL}  Failed:  {failed}/{total}")
print(f"  {WARN}  Warnings: {warned}/{total}")
print()

if failed == 0 and warned == 0:
    print(f"  \033[92mAll checks passed. Payment flow is ready to test.\033[0m")
elif failed > 0:
    print(f"  \033[91mFix the {failed} failed check(s) above before testing payments.\033[0m")
    print()
    print("  Priority fixes:")
    for r in results:
        if r["status"] == "FAIL" and r["detail"]:
            print(f"    → {r['detail']}")

print()
print("  Next steps after all checks pass:")
print("  1. Add your real Paystack test keys to .env")
print("  2. Add TEST_AUTH_TOKEN=<your_jwt> to .env and re-run")
print("  3. Open the authorization_url printed above in your browser")
print("  4. Use Paystack test card: 4084 0840 8408 4081  CVV: 408  Exp: 01/99  PIN: 0000")
print("  5. Confirm /billing/success upgrades the account")
print(SEP)