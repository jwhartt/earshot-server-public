"""Runtime configuration, read from environment variables."""
import os


def _env(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def _bool(name, default=False):
    v = _env(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


LIBRARY_DIR = _env("LIBRARY_DIR", "/audiobooks")
DATA_DIR = _env("DATA_DIR", "/data")
HOST = _env("HOST", "127.0.0.1")
PORT = int(_env("PORT", "8484"))
SCAN_INTERVAL_MINUTES = int(_env("SCAN_INTERVAL_MINUTES", "30"))
PUBLIC_URL = _env("PUBLIC_URL", "")  # used in notification text only

# First-run admin account (only created if no users exist yet)
ADMIN_USERNAME = _env("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = _env("ADMIN_PASSWORD")
# Sliding session window: a token stays valid while it keeps being used within
# TOKEN_TTL_SECONDS of its last use, up to an absolute TOKEN_MAX_AGE_SECONDS.
TOKEN_TTL_SECONDS = max(60, int(_env("TOKEN_TTL_SECONDS", "2592000")))
TOKEN_MAX_AGE_SECONDS = max(TOKEN_TTL_SECONDS, int(_env("TOKEN_MAX_AGE_SECONDS", "15552000")))
ALLOW_QUERY_TOKEN = _bool("ALLOW_QUERY_TOKEN", False)
HTTP_TIMEOUT_SECONDS = max(5, int(_env("HTTP_TIMEOUT_SECONDS", "30")))

# --- Notifications for book requests ---------------------------------------
# Email (SMTP). NOTIFY_EMAIL may be a comma-separated list. To get a *text*,
# you can add your carrier's email-to-SMS address here too, e.g.
# 5551234567@vtext.com (Verizon), 5551234567@tmomail.net (T-Mobile).
SMTP_HOST = _env("SMTP_HOST")
SMTP_PORT = int(_env("SMTP_PORT", "587"))
SMTP_USER = _env("SMTP_USER")
SMTP_PASSWORD = _env("SMTP_PASSWORD")
SMTP_FROM = _env("SMTP_FROM", SMTP_USER)
SMTP_SSL = _bool("SMTP_SSL", False)        # True = implicit TLS (port 465)
SMTP_STARTTLS = _bool("SMTP_STARTTLS", True)
NOTIFY_EMAIL = [e.strip() for e in (_env("NOTIFY_EMAIL", "") or "").split(",") if e.strip()]

# Text message via Twilio (optional)
TWILIO_ACCOUNT_SID = _env("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = _env("TWILIO_AUTH_TOKEN")
TWILIO_FROM = _env("TWILIO_FROM")
NOTIFY_SMS = [n.strip() for n in (_env("NOTIFY_SMS", "") or "").split(",") if n.strip()]

# Push notification via ntfy (optional) e.g. https://ntfy.sh/my-secret-topic
NTFY_URL = _env("NTFY_URL")
NTFY_TOKEN = _env("NTFY_TOKEN")

# Pushover push notifications (optional; existing deployment variable names)
PUSHOVER_TOKEN = _env("PUSHOVER_TOKEN")
PUSHOVER_USER = _env("PUSHOVER_USER")
PUSHOVER_DEVICE = _env("PUSHOVER_DEVICE")

AUDIO_EXTENSIONS = {".m4b", ".m4a", ".mp4", ".mp3"}
COVER_NAMES = ("cover.jpg", "cover.jpeg", "folder.jpg", "cover.png")
