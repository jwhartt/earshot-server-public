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

# --- Recommendations ("Up next for you" and Ask) ------------------------------
# Rule-based picks always work. AI_PROVIDER=ollama adds the Ask feature and
# AI-ranked picks using a model served by Ollama on your own network.
AI_PROVIDER = (_env("AI_PROVIDER", "none") or "none").strip().lower()
if AI_PROVIDER not in ("none", "ollama"):
    AI_PROVIDER = "none"
OLLAMA_URL = (_env("OLLAMA_URL", "http://ollama:11434") or "").rstrip("/")
OLLAMA_MODEL = _env("OLLAMA_MODEL", "llama3.1:8b")
AI_TIMEOUT_SECONDS = min(120, max(3, int(_env("AI_TIMEOUT_SECONDS", "20"))))
AI_ASK_PER_HOUR = max(1, int(_env("AI_ASK_PER_HOUR", "20")))
# How long Ollama keeps the model loaded after a request (e.g. "30m", "24h", "-1" = always).
# Empty = use Ollama's own OLLAMA_KEEP_ALIVE setting.
AI_KEEP_ALIVE = (_env("AI_KEEP_ALIVE", "") or "").strip()
# Longest wait for a background model load (cold start from a slow disk).
AI_LOAD_TIMEOUT_SECONDS = min(900, max(30, int(_env("AI_LOAD_TIMEOUT_SECONDS", "300"))))
# Tokens the model can read per request. Ollama silently drops the start of a prompt (the rules)
# when it doesn't fit, so this is sized for the book list plus a conversation. Every request and the
# background load use the same value, so the model isn't reloaded between requests.
AI_NUM_CTX = min(32768, max(2048, int(_env("AI_NUM_CTX", "8192"))))
# Small local model that turns book descriptions and requests into vectors for "meaning search"
# (requests like "something cozy" find books whose descriptions fit, not just ones sharing a word).
# Empty = keyword search only. Pull it once: docker exec ollama ollama pull nomic-embed-text
AI_EMBED_MODEL = (_env("AI_EMBED_MODEL", "nomic-embed-text") or "").strip()
# Complete series lists (books in a series the library doesn't have, which listeners can request), looked up in
# Audible's public catalogue by a background job: "audible" or "none". Only book IDs are sent, never listener data.
SERIES_LOOKUP = (_env("SERIES_LOOKUP", "none") or "none").strip().lower()
# Which Audible store: us, uk, ca, au, de, fr, it, es, jp, in.
AUDIBLE_REGION = (_env("AUDIBLE_REGION", "us") or "us").strip().lower()
# Seconds between Audible catalogue requests, shared by every job and command on this server (minimum 3).
AUDIBLE_REQUEST_GAP_SECONDS = max(3.0, float(_env("AUDIBLE_REQUEST_GAP_SECONDS", "10")))
# Local book catalogue (books not in the library, for Ask's suggestions and requests), built from Audible's
# catalogue around the library's own books: "audible" or "none".
CATALOG_LOOKUP = (_env("CATALOG_LOOKUP", "none") or "none").strip().lower()
# Keep catalogue books in this language (as Audible names it).
CATALOG_LANGUAGE = (_env("CATALOG_LANGUAGE", "english") or "english").strip().lower()
# Audible categories whose bestsellers are never added to the catalogue (comma-separated; matched within a
# category's or its parent's name).
CATALOG_EXCLUDE_CATEGORIES = [c.strip().lower() for c in (_env("CATALOG_EXCLUDE_CATEGORIES", "Erotica") or "")
                              .split(",") if c.strip()]
# Lower = more consistent picks.
AI_TEMPERATURE = min(1.0, max(0.0, float(_env("AI_TEMPERATURE", "0.2"))))
# Confirms that suggested books outside the library exist. Only the suggested
# title and author are sent. "none" hides suggestions that aren't in the library.
BOOK_LOOKUP = (_env("BOOK_LOOKUP", "openlibrary") or "openlibrary").strip().lower()
if BOOK_LOOKUP not in ("none", "openlibrary"):
    BOOK_LOOKUP = "none"

AUDIO_EXTENSIONS = {".m4b", ".m4a", ".mp4", ".mp3"}
COVER_NAMES = ("cover.jpg", "cover.jpeg", "folder.jpg", "cover.png")
