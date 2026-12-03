"""Text (SMS) delivery via Twilio (optional).

Works only when TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM are set.
Same posture as core/email.py — stdlib urllib, no dependency, and fails soft so
a missing setting or a network hiccup never breaks a request or a cron run.

TWILIO_FROM may be a Twilio phone number (+1…) or a Messaging Service SID (MG…).
"""
import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings


def to_e164(phone):
    """Best-effort normalize a (US) phone number to +1XXXXXXXXXX for Twilio.
    Returns None if it doesn't look usable."""
    if not phone:
        return None
    p = phone.strip()
    if p.startswith("+"):
        digits = re.sub(r"\D", "", p)
        return ("+" + digits) if len(digits) >= 11 else None
    digits = re.sub(r"\D", "", p)
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return None


def send_sms(to, body, detail=False):
    """Send one text. Returns True/False (or, if detail=True, a (ok, reason)
    tuple for diagnostics)."""
    def out(ok, reason):
        return (ok, reason) if detail else ok

    sid = settings.TWILIO_ACCOUNT_SID
    token = settings.TWILIO_AUTH_TOKEN
    frm = settings.TWILIO_FROM
    if not (sid and token and frm):
        return out(False, "No text service connected yet — set TWILIO_* in Render.")
    num = to_e164(to)
    if not num:
        return out(False, "No usable phone number on your profile.")
    fields = {"To": num, "Body": (body or "")[:1000]}
    fields["MessagingServiceSid" if frm.startswith("MG") else "From"] = frm
    data = urllib.parse.urlencode(fields).encode()
    auth = base64.b64encode(f"{sid}:{token}".encode()).decode()
    req = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        data=data, method="POST",
        headers={"Authorization": f"Basic {auth}",
                 "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            ok = 200 <= getattr(resp, "status", resp.getcode()) < 300
            return out(ok, "sent" if ok else "unexpected response")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode())
            reason = payload.get("message") or str(payload)
        except Exception:
            reason = ""
        return out(False, f"Twilio {e.code}: {reason}")
    except (urllib.error.URLError, ValueError, TimeoutError) as e:
        return out(False, f"Couldn't reach the text service ({e}).")
