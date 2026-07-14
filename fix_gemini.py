
import os
import sys
import requests
from datetime import datetime

print("=" * 55)
print("  BREVO EMAIL DIAGNOSTIC")
print("=" * 55)

# ── 1. CHECK ENV VARS ─────────────────────────────────────
print("\n--- 1. ENVIRONMENT VARIABLES ---")

brevo_key = os.environ.get("BREVO_API_KEY", "")
from_email = os.environ.get("BREVO_FROM_EMAIL", "")
from_name  = os.environ.get("BREVO_FROM_NAME", "")

if brevo_key:
    print("OK  BREVO_API_KEY is set: " + brevo_key[:12] + "...")
else:
    print("FAIL  BREVO_API_KEY is NOT set")

if from_email:
    print("OK  BREVO_FROM_EMAIL: " + from_email)
else:
    print("WARN  BREVO_FROM_EMAIL not set - Brevo will use account default")

if from_name:
    print("OK  BREVO_FROM_NAME: " + from_name)
else:
    print("WARN  BREVO_FROM_NAME not set")

if not brevo_key:
    print("\nFATAL: Cannot continue without BREVO_API_KEY")
    sys.exit(1)

# ── 2. VALIDATE API KEY ────────────────────────────────────
print("\n--- 2. BREVO API KEY VALIDATION ---")

headers = {
    "accept": "application/json",
    "api-key": brevo_key
}

try:
    r = requests.get("https://api.brevo.com/v3/account", headers=headers, timeout=10)
    if r.status_code == 200:
        data = r.json()
        print("OK  API key is valid")
        print("OK  Account email: " + data.get("email", "unknown"))
        print("OK  Account plan: " + str(data.get("plan", [{}])[0].get("type", "unknown") if data.get("plan") else "unknown"))
    elif r.status_code == 401:
        print("FAIL  API key is INVALID or expired")
        print("      Go to app.brevo.com -> Settings -> API Keys -> create new key")
        sys.exit(1)
    else:
        print("FAIL  Unexpected response: " + str(r.status_code))
        print("      " + r.text[:200])
except Exception as e:
    print("FAIL  Cannot reach Brevo API: " + str(e))
    sys.exit(1)

# ── 3. CHECK SENDER VERIFICATION ──────────────────────────
print("\n--- 3. SENDER EMAIL VERIFICATION ---")

try:
    r = requests.get("https://api.brevo.com/v3/senders", headers=headers, timeout=10)
    if r.status_code == 200:
        senders = r.json().get("senders", [])
        if senders:
            print("OK  Verified senders:")
            for s in senders:
                active = "ACTIVE" if s.get("active") else "INACTIVE"
                print("    " + active + "  " + s.get("email", "") + " (" + s.get("name", "") + ")")
        else:
            print("FAIL  No verified senders found")
            print("      Go to app.brevo.com -> Senders & IP -> Add a sender email")
    else:
        print("WARN  Could not fetch senders: " + str(r.status_code))
except Exception as e:
    print("WARN  Could not check senders: " + str(e))

# ── 4. SEND A REAL TEST EMAIL ──────────────────────────────
print("\n--- 4. SEND TEST EMAIL ---")

# Use the from_email if set, otherwise use account email
sender_email = from_email if from_email else data.get("email", "")
sender_name  = from_name  if from_name  else "NoteAI Test"
to_email     = "tolulopesunday10@gmail.com"

print("Sending test email...")
print("  From: " + sender_email)
print("  To:   " + to_email)

payload = {
    "sender": {"name": sender_name, "email": sender_email},
    "to": [{"email": to_email, "name": "Spencer"}],
    "subject": "NoteAI Email Test - " + datetime.now().strftime("%H:%M:%S"),
    "htmlContent": """
        <div style='font-family:sans-serif;padding:32px;max-width:480px'>
            <h2 style='color:#E8742A'>NoteAI Email Test</h2>
            <p>If you can see this email, Brevo is configured correctly.</p>
            <p style='color:#888;font-size:12px'>Sent at """ + datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC") + """</p>
        </div>
    """,
}

try:
    r = requests.post(
        "https://api.brevo.com/v3/smtp/email",
        headers={**headers, "content-type": "application/json"},
        json=payload,
        timeout=15
    )
    if r.status_code in (200, 201):
        resp = r.json()
        msg_id = resp.get("messageId", "unknown")
        print("OK  Email sent successfully!")
        print("OK  Message ID: " + msg_id)
        print("")
        print(">>> Check your inbox at " + to_email)
        print(">>> Also check spam/junk folder")
        print(">>> If nothing arrives in 2 minutes, check step 5 below")
    else:
        print("FAIL  Brevo rejected the email: " + str(r.status_code))
        print("      " + r.text[:300])
except Exception as e:
    print("FAIL  Could not send email: " + str(e))

# ── 5. CHECK RECENT EMAIL LOGS ─────────────────────────────
print("\n--- 5. RECENT EMAIL LOGS (last 10) ---")

try:
    r = requests.get(
        "https://api.brevo.com/v3/smtp/emails?limit=10&sort=desc",
        headers=headers,
        timeout=10
    )
    if r.status_code == 200:
        emails = r.json().get("transactionalEmails", [])
        if emails:
            print("Recent emails sent through Brevo:")
            for e in emails[:10]:
                status = e.get("event", "unknown")
                subject = e.get("subject", "no subject")[:40]
                to = e.get("email", "unknown")
                date = e.get("date", "")[:16]
                print("  " + date + "  " + status.upper().ljust(12) + "  " + to + "  |  " + subject)
        else:
            print("No emails found in Brevo logs")
            print("This means your backend is NOT actually calling Brevo")
            print("The 200 response is coming from your endpoint BEFORE calling Brevo")
    else:
        print("WARN  Could not fetch email logs: " + str(r.status_code))
except Exception as e:
    print("WARN  Could not fetch logs: " + str(e))

# ── 6. CHECK SMTP SETTINGS ────────────────────────────────
print("\n--- 6. SMTP CONFIGURATION CHECK ---")

smtp_vars = ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "SMTP_FROM"]
for var in smtp_vars:
    val = os.environ.get(var, "")
    if val:
        display = val[:20] + "..." if len(val) > 20 else val
        print("OK  " + var + " = " + display)
    else:
        print("--  " + var + " not set")

# ── SUMMARY ───────────────────────────────────────────────
print("\n" + "=" * 55)
print("  SUMMARY")
print("=" * 55)
print("")
print("If step 4 shows OK but you still get no email:")
print("  1. Check app.brevo.com -> Logs -> Email logs")
print("     Look for bounced or blocked emails")
print("  2. Your sender email may not be verified")
print("     Go to Brevo -> Senders & IP -> verify your domain")
print("  3. Gmail may be filtering Brevo emails")
print("     Check ALL Mail folder, not just Spam")
print("")
print("If step 5 shows no emails in Brevo logs:")
print("  Your backend forgot_password route returns 200")
print("  WITHOUT actually calling Brevo")
print("  Check app/api/auth.py forgot_password function")
print("  Look for early return before the email send call")
print("")
