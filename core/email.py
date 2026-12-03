"""Email delivery via Resend (optional).

Works only when RESEND_API_KEY is set. Uses stdlib urllib (same posture as
core/jira.py) — no dependency — and fails soft so a missing key or a network
error never breaks a request.
"""
import json
import urllib.error
import urllib.request

from django.conf import settings


def send_email(to, subject, html, detail=False):
    """Send one email. Returns True/False (or, if detail=True, a (ok, reason)
    tuple for diagnostics)."""
    def out(ok, reason):
        return (ok, reason) if detail else ok

    key = settings.RESEND_API_KEY
    if not key:
        return out(False, "No email service connected yet — set RESEND_API_KEY in Render.")
    if not to:
        return out(False, "No email address on your profile.")
    payload = json.dumps({
        "from": settings.EMAIL_FROM, "to": [to], "subject": subject, "html": html,
    }).encode()
    req = urllib.request.Request(
        "https://api.resend.com/emails", data=payload, method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 # Cloudflare in front of Resend 403s the default python-urllib UA (err 1010)
                 "User-Agent": "WillowVillage/1.0 (+https://willowvillage.app)",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            ok = 200 <= getattr(resp, "status", resp.getcode()) < 300
            return out(ok, "sent" if ok else "unexpected response")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode()[:300]
        except Exception:
            body = ""
        return out(False, f"Resend {e.code}: {body}")
    except (urllib.error.URLError, ValueError, TimeoutError) as e:
        return out(False, f"Couldn't reach the email service ({e}).")
