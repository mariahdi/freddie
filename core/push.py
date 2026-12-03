"""Web Push — out-of-app + lock-screen notifications for the PWA.

The VAPID keypair is generated once and stored in AppConfig (DB), so no env
setup or secret handling is needed; the public key is handed to browsers, the
private key stays server-side. Sending is best-effort and fully guarded: if the
library is missing or a send fails, the request is never affected.

On iPhone, Web Push only fires when the app is added to the Home Screen (Apple).
"""
import base64
import json

from django.conf import settings
from django.utils import timezone

from . import models as m


def in_quiet_hours(cfg):
    """True if the member's 'quiet hours' window is active right now."""
    qf, qt = (cfg or {}).get("quiet_from"), (cfg or {}).get("quiet_to")
    if not (qf and qt):
        return False
    now = timezone.localtime().strftime("%H:%M")
    return (qf <= now < qt) if qf <= qt else (now >= qf or now < qt)


def _b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _generate():
    """Return (application_server_key_b64url, private_key_pem)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_point = priv.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    pem = priv.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode()
    return _b64u(pub_point), pem


def get_keys():
    """(public_key, private_pem), generating + persisting once if needed."""
    cfg = m.AppConfig.objects.first() or m.AppConfig()
    if not (cfg.vapid_public and cfg.vapid_private):
        try:
            cfg.vapid_public, cfg.vapid_private = _generate()
        except Exception:
            return "", ""
        cfg.save()
    return cfg.vapid_public, cfg.vapid_private


def public_key():
    return get_keys()[0]


def save_subscription(user, sub):
    """sub = the browser PushSubscription JSON ({endpoint, keys:{p256dh, auth}})."""
    endpoint = sub.get("endpoint")
    keys = sub.get("keys") or {}
    if not (endpoint and keys.get("p256dh") and keys.get("auth")):
        return None
    obj, _ = m.PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={"user": user, "p256dh": keys["p256dh"], "auth": keys["auth"]})
    return obj


def send_to_user(user, title, body, url, tag=None):
    """Push to every device this user has registered. Best-effort. Returns the
    number of devices successfully sent to."""
    try:
        from pywebpush import webpush, WebPushException
    except Exception:
        return 0
    _pub, priv = get_keys()
    if not priv:
        return 0
    claims = {"sub": settings.VAPID_CLAIMS_EMAIL}
    payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag})
    sent = 0
    for s in list(m.PushSubscription.objects.filter(user=user)):
        try:
            webpush(
                subscription_info={"endpoint": s.endpoint,
                                   "keys": {"p256dh": s.p256dh, "auth": s.auth}},
                data=payload, vapid_private_key=priv, vapid_claims=dict(claims))
            sent += 1
        except WebPushException as e:
            resp = getattr(e, "response", None)
            if resp is not None and resp.status_code in (404, 410):
                s.delete()  # subscription expired — drop it
        except Exception:
            pass
    return sent


def notify_users(users, title, body, url, tag=None):
    seen = set()
    for u in users:
        uid = getattr(u, "pk", u)
        if uid and uid not in seen:
            seen.add(uid)
            send_to_user(u, title, body, url, tag)


def notify_circle_users(circle, users, title, body, url, tag=None):
    """Like notify_users but skips anyone whose quiet hours are active."""
    ids = [getattr(u, "pk", u) for u in users]
    quiet = {cm.user_id for cm in m.CircleMember.objects.filter(circle=circle, user_id__in=ids)
             if in_quiet_hours(cm.notif_channels)}
    notify_users([u for u in users if getattr(u, "pk", u) not in quiet], title, body, url, tag)


def notify_stream(circle, kind, actor, title, body, url):
    """Push to circle members who follow `kind` (not the actor, not in quiet hours)."""
    from . import activity
    actor_id = getattr(actor, "pk", actor)
    recipients = []
    for cm in m.CircleMember.objects.filter(circle=circle).select_related("user"):
        if cm.user_id == actor_id:
            continue
        if in_quiet_hours(cm.notif_channels):
            continue
        followed = activity.followed_kinds(cm)   # None = follows everything
        if followed is None or kind in followed:
            recipients.append(cm.user)
    notify_users(recipients, title, body, url, tag=kind)
