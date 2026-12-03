from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

from core import email as emailmod
from core import models as m
from core.services import create_circle

from .forms import SignupForm
from .models import User


def landing(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    try:
        has_video = m.LandingVideo.objects.exists()
    except Exception:
        has_video = False   # the homepage must never 500 over the video check
    return render(request, "landing.html", {"has_video": has_video})


def signup(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        nxt = request.POST.get("next") or request.GET.get("next")
        if nxt and nxt.startswith("/"):  # local-only, no open redirect
            return redirect(nxt)
        return redirect("dashboard")
    return render(request, "signup.html", {"form": form})


def _reset_email_html(user, link):
    A = "#68785A"
    first = (user.full_name or "").split()[0] if user.full_name else "there"
    return f"""\
<div style="max-width:520px;margin:0 auto;font-family:-apple-system,Segoe UI,Inter,sans-serif;background:#EFEDE3;padding:24px;border-radius:16px">
  <div style="font-size:22px;font-weight:700;color:#2E322B;margin-bottom:10px">Reset your password 🌿</div>
  <p style="font-size:15px;color:#2E322B;line-height:1.5">Hi {first} — tap the button to set a new password for Willow Village. This link works for a few days and only for you.</p>
  <a href="{link}" style="display:inline-block;background:{A};color:#fff;text-decoration:none;font-weight:700;font-size:16px;padding:12px 22px;border-radius:12px;margin:10px 0">Set a new password</a>
  <p style="font-size:13px;color:#8C9082;margin-top:16px">If you didn't ask for this, you can ignore this email — your password won't change.</p>
</div>"""


def password_reset_request(request):
    """Ask for an email, then send a reset link (via Resend). Never reveals
    whether an account exists."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    sent = False
    if request.method == "POST":
        email = (request.POST.get("email") or "").strip()
        sent = True
        user = User.objects.filter(email__iexact=email).first()
        if user and user.email:
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            link = request.build_absolute_uri(reverse("password_reset_confirm", args=[uid, token]))
            emailmod.send_email(user.email, "Reset your Willow Village password", _reset_email_html(user, link))
    return render(request, "password_reset_request.html", {"sent": sent})


def password_reset_confirm(request, uidb64, token):
    """Validate the emailed link and let the user set a new password."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    try:
        user = User.objects.filter(pk=urlsafe_base64_decode(uidb64).decode()).first()
    except (ValueError, TypeError, OverflowError):
        user = None
    if user is None or not default_token_generator.check_token(user, token):
        return render(request, "password_reset_confirm.html", {"invalid": True})
    form = SetPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect(f"{reverse('login')}?reset=1")
    return render(request, "password_reset_confirm.html", {"form": form})


@login_required
def set_phone(request):
    if request.method == "POST":
        request.user.phone = (request.POST.get("phone") or "").strip()
        request.user.save(update_fields=["phone"])
    nxt = request.POST.get("next") or ""
    return redirect(nxt if nxt.startswith("/") else "dashboard")


@login_required
def profile(request):
    """View & edit your own profile — name and phone (CARE-24). Email is the
    login and isn't editable here."""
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
    """Organizer previews the app as another role. Stored in the session; only
    'caregiver' / 'viewer' preview (anything else clears it, back to their own
    view). preview_role() ignores it unless the user is really an organizer, so
    this can never grant access — it only ever shows less."""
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
    # RLS-scoped: the middleware set app.current_user_id to this user, so this
    # returns only the circles they belong to.
    circles = m.Circle.objects.all()
    share_text = (
        "Hi — I set up a shared place for our family to keep up with appointments, "
        "medications, and day-to-day updates, all in one spot. Take a look:")
    try:
        has_video = m.LandingVideo.objects.exists()
    except Exception:
        has_video = False
    return render(request, "dashboard.html", {
        "circles": circles,
        "share_text": share_text,
        "welcome_url": request.build_absolute_uri(reverse("welcome")),
        "has_video": has_video,
    })


@login_required
def new_circle(request):
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        if name:
            create_circle(request.user, name)
    return redirect("dashboard")
