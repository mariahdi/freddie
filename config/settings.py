"""Django settings for Freddie (Fred's recovery care app)."""
from pathlib import Path
import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(DEBUG=(bool, False))
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")

# Journal AI (optional): set ANTHROPIC_API_KEY in the environment to turn on
# Claude-written categorization + summaries. Absent → built-in categorizer only.
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", default="")
ANTHROPIC_MODEL = env("ANTHROPIC_MODEL", default="claude-haiku-4-5-20251001")
ANTHROPIC_VISION_MODEL = env("ANTHROPIC_VISION_MODEL", default="claude-sonnet-4-6")

# Suggestion box → Jira (optional): set these to auto-file family suggestions as
# tickets. Absent → suggestions are still saved in the app, just not sent to Jira.
JIRA_BASE_URL = env("JIRA_BASE_URL", default="")          # e.g. https://mariahdiharris.atlassian.net
JIRA_EMAIL = env("JIRA_EMAIL", default="")                # Atlassian account email
JIRA_API_TOKEN = env("JIRA_API_TOKEN", default="")        # id.atlassian.com/manage-profile/security/api-tokens
JIRA_PROJECT_KEY = env("JIRA_PROJECT_KEY", default="CARE")

# The suggestion board is limited (for now) to the app owner's own family
# village(s) — circles created by these emails — so other families' villages
# don't file tickets to Mariah's board.
SUGGESTIONS_OWNER_EMAILS = env.list("SUGGESTIONS_OWNER_EMAILS", default=["mariah.di.harris@gmail.com"])

# Web Push (out-of-app + lock-screen notifications). The VAPID keypair is
# generated & stored in the DB on first use; this is just the contact "sub".
VAPID_CLAIMS_EMAIL = env("VAPID_CLAIMS_EMAIL", default="mailto:mariah.di.harris@gmail.com")

# Email delivery (optional): set RESEND_API_KEY to send digests/newsletters.
# EMAIL_FROM must be a Resend-verified sender (the onboarding@resend.dev default
# works for testing to your own address).
RESEND_API_KEY = env("RESEND_API_KEY", default="")
EMAIL_FROM = env("EMAIL_FROM", default="Fred's Care Team <onboarding@resend.dev>")

# Text delivery (optional): set all three to send reminders by SMS via Twilio.
# TWILIO_FROM is a Twilio number (+1…) or a Messaging Service SID (MG…).
TWILIO_ACCOUNT_SID = env("TWILIO_ACCOUNT_SID", default="")
TWILIO_AUTH_TOKEN = env("TWILIO_AUTH_TOKEN", default="")
TWILIO_FROM = env("TWILIO_FROM", default="")

# Canonical base URL for links in texts/emails sent outside a web request.
SITE_URL = env("SITE_URL", default="https://freddie.onrender.com")

# Secret that lets an external scheduler trigger reminder/digest sending
# (GET /cron/run/?token=…&job=reminders|digests). Empty → endpoint disabled.
CRON_TOKEN = env("CRON_TOKEN", default="")

# Allow several browser-resized calendar photos in one request (default is 2.5MB).
DATA_UPLOAD_MAX_MEMORY_SIZE = 48 * 1024 * 1024  # room for a short base64 video greeting
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[
    "localhost", "127.0.0.1", "freddie.onrender.com"])
# Render injects the public hostname at runtime.
_render_host = env("RENDER_EXTERNAL_HOSTNAME", default="")
if _render_host:
    ALLOWED_HOSTS.append(_render_host)
    CSRF_TRUSTED_ORIGINS = [f"https://{_render_host}"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "accounts",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # serve static files in prod
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Sets Postgres GUC app.current_user_id per request so RLS policies resolve.
    # MUST come after AuthenticationMiddleware (needs request.user).
    "core.middleware.CurrentUserMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context.circle_perms",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Postgres only. RLS is Postgres-specific; SQLite cannot enforce our isolation.
# A single ordinary (non-superuser) role: RLS applies to it (FORCE'd), and
# circle bootstrap works without any bypass role (migration 0003). Deploys to
# any managed Postgres.
DATABASES = {"default": env.db("DATABASE_URL")}
# Reuse connections (gentler on a limited DB) and health-check them before reuse
# so a dropped/idle connection is transparently reopened instead of 500ing.
DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=600)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

AUTH_USER_MODEL = "accounts.User"

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/app/"
LOGOUT_REDIRECT_URL = "/"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True  # store timestamptz, not naive wall-clock

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # manifest (hashed) storage in prod only; plain storage in DEBUG so local
    # dev needs no collectstatic and {% static %} resolves directly.
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage" if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Production hardening (Render terminates TLS at its proxy). Off in DEBUG so
# local http still works.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 3600
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
