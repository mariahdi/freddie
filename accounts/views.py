import secrets

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from core import email as emailmod
from core import models as m
from core.services import create_circle

from .models import LoginToken, User

_TOKEN_TTL_SECONDS = 900  # 15 minutes


def _magic_link_html(name, link):
    first = name.split()[0] if name else "there"
    return f"""\
<div style="max-width:520px;margin:0 auto;font-family:-apple-system,Segoe UI,Inter,sans-serif;background:#EFEDE3;padding:24px;border-radius:16px">
  <div style="font-size:22px;font-weight:700;color:#2E322B;margin-bottom:10px">Log in to Fred's care app</div>
  <p style="font-size:15px;color:#2E322B;line-height:1.5">Hi {first} — tap the button below to log in. This link works for 15 minutes and only once.</p>
  <a href="{link}" style="display:inline-block;background:#68785A;color:#fff;text-decoration:none;font-weight:700;font-size:16px;padding:12px 22px;border-radius:12px;margin:10px 0">Log in →</a>
  <p style="font-size:13px;color:#8C9082;margin-top:16px">If you didn't request this, ignore it — nothing will change.</p>
</div>"""


def _issue_token(email):
    """Invalidate old tokens for this email and return a fresh one."""
    LoginToken.objects.filter(email__iexact=email, used=False).delete()
    return LoginToken.objects.create(email=email, token=secrets.token_urlsafe(32))


def landing(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    try:
        has_video = m.LandingVideo.objects.exists()
    except Exception:
        has_video = False
    return render(request, "landing.html", {"has_video": has_video})


def request_login(request):
    """Magic link login: enter email → receive a one-time link."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    sent = False
    link = None  # shown on-screen if Resend isn't configured
    if request.method == "POST":
        email = (request.POST.get("email") or "").strip().lower()
        user = User.objects.filter(email__iexact=email).first()
        if user:
            lt = _issue_token(email)
            verify_url = request.build_absolute_uri(reverse("verify_login", args=[lt.token]))
            sent_ok = emailmod.send_email(
                email,
                "Log in to Fred's care app",
                _magic_link_html(user.full_name or "", verify_url),
            )
            if sent_ok:
                sent = True
            else:
                link = verify_url  # fall back to on-screen link when email not configured
        else:
            sent = True  # don't reveal whether account exists
    return render(request, "login.html", {"sent": sent, "link": link})


def verify_login(request, token):
    """Validate a magic link token and log the user in."""
    lt = LoginToken.objects.filter(token=token, used=False).first()
    expired = False
    if lt is None:
        expired = True
    elif (timezone.now() - lt.created_at).total_seconds() > _TOKEN_TTL_SECONDS:
        lt.delete()
        expired = True
    if expired:
        return render(request, "login.html", {"expired": True})
    user = User.objects.filter(email__iexact=lt.email).first()
    if user is None:
        return render(request, "login.html", {"expired": True})
    lt.used = True
    lt.save()
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect("dashboard")


def signup(request):
    """Create an account with just name + email — no password needed."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    error = None
    if request.method == "POST":
        name = (request.POST.get("full_name") or "").strip()
        email = (request.POST.get("email") or "").strip().lower()
        if not name or not email:
            error = "Name and email are both required."
        elif User.objects.filter(email__iexact=email).exists():
            error = "An account with that email already exists."
        else:
            user = User.objects.create_user(
                email=email,
                full_name=name,
                password=secrets.token_hex(32),  # unusable random password; magic links used instead
            )
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            nxt = request.POST.get("next") or request.GET.get("next") or ""
            return redirect(nxt if nxt.startswith("/") else "dashboard")
    return render(request, "signup.html", {"error": error})


@login_required
def set_phone(request):
    if request.method == "POST":
        request.user.phone = (request.POST.get("phone") or "").strip()
        request.user.save(update_fields=["phone"])
    nxt = request.POST.get("next") or ""
    return redirect(nxt if nxt.startswith("/") else "dashboard")


@login_required
def profile(request):
    saved = False
    if request.method == "POST":
        name = (request.POST.get("full_name") or "").strip()
        if name:
            request.user.full_name = name
        request.user.phone = (request.POST.get("phone") or "").strip()
        request.user.save(update_fields=["full_name", "phone"])
        saved = True
    return render(request, "profile.html", {"saved": saved})


@login_required
def set_view_as(request):
    if request.method == "POST":
        role = request.POST.get("role") or ""
        if role in ("caregiver", "viewer"):
            request.session["view_as"] = role
        else:
            request.session.pop("view_as", None)
    nxt = request.POST.get("next") or ""
    return redirect(nxt if nxt.startswith("/") else "dashboard")


@login_required
def dashboard(request):
    circles = m.Circle.objects.all()
    try:
        has_video = m.LandingVideo.objects.exists()
    except Exception:
        has_video = False
    return render(request, "dashboard.html", {
        "circles": circles,
        "has_video": has_video,
        "welcome_url": request.build_absolute_uri(reverse("welcome")),
        "share_text": "Hey — I set up a place for us to coordinate Fred's care. Take a look:",
    })


@login_required
def new_circle(request):
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        if name:
            create_circle(request.user, name)
    return redirect("dashboard")
