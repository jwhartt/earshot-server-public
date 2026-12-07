"""Read-only client for Audible's public catalogue, shared by the series lists and the local book catalogue.

Requests are paced across every process that uses this database (the server's background jobs and any
`python -m earshot...` command run with docker exec): each request reserves the next free slot in the
`audible_pacing` row, AUDIBLE_REQUEST_GAP_SECONDS apart. After a 403, 429 or server error every process pauses
for BACKOFF_SECONDS. No account, key or cookie is sent, and nothing about listeners.
"""
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from . import config, db

HOSTS = {"us": "api.audible.com", "uk": "api.audible.co.uk", "ca": "api.audible.ca", "au": "api.audible.com.au",
         "de": "api.audible.de", "fr": "api.audible.fr", "it": "api.audible.it", "es": "api.audible.es",
         "jp": "api.audible.co.jp", "in": "api.audible.in"}
ASIN = re.compile(r"^[0-9A-Z]{10}$")
BOOK_TYPES = {"SinglePartBook", "MultiPartBook"}
TIMEOUT_SECONDS = 15
MAX_BYTES = 4 * 1024 * 1024
BACKOFF_SECONDS = 3600
DETAIL_GROUPS = "product_desc,product_attrs,contributors,series"
USER_AGENT = "Earshot-Server (self-hosted audiobook server)"

requests_made = 0


class AudibleUnavailable(Exception):
    pass


def host():
    return HOSTS.get(config.AUDIBLE_REGION, HOSTS["us"])


def gap():
    return config.AUDIBLE_REQUEST_GAP_SECONDS


# --- shared pacing ----------------------------------------------------------------------

def _state(conn):
    conn.execute("INSERT OR IGNORE INTO audible_pacing (id, next_at, backoff_until) VALUES (1, 0, 0)")
    return conn.execute("SELECT next_at, backoff_until FROM audible_pacing WHERE id=1").fetchone()


def backing_off():
    row = db.one("SELECT backoff_until FROM audible_pacing WHERE id=1")
    return bool(row) and time.time() < row["backoff_until"]


def reserve_slot():
    """Wait for this process's turn. Raises AudibleUnavailable while every process is backing off."""
    with db.transaction() as conn:
        next_at, backoff_until = _state(conn)
        now = time.time()
        if now < backoff_until:
            raise AudibleUnavailable("backing off")
        slot = max(now, next_at)
        conn.execute("UPDATE audible_pacing SET next_at=? WHERE id=1", (slot + gap(),))
    if slot > now:
        time.sleep(slot - now)


def _back_off():
    db.execute("UPDATE audible_pacing SET backoff_until=? WHERE id=1", (time.time() + BACKOFF_SECONDS,))


def get(path, params):
    """One paced, read-only catalogue request. Raises AudibleUnavailable on any failure."""
    global requests_made
    reserve_slot()
    requests_made += 1
    url = f"https://{host()}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as r:  # nosec B310 - fixed https host
            raw = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429) or e.code >= 500:
            _back_off()
        raise AudibleUnavailable(f"HTTP {e.code}") from None
    except (OSError, urllib.error.URLError) as e:
        raise AudibleUnavailable(type(e).__name__) from None
    if len(raw) > MAX_BYTES:
        raise AudibleUnavailable("response too large")
    try:
        data = json.loads(raw)
    except ValueError:
        raise AudibleUnavailable("invalid JSON") from None
    if not isinstance(data, dict):
        raise AudibleUnavailable("unexpected response")
    return data


# --- parsing ----------------------------------------------------------------------------

def text(v, limit=300):
    return re.sub(r"\s+", " ", str(v)).strip()[:limit] if isinstance(v, (str, int, float)) and str(v).strip() else ""


def normalize(value):
    t = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
    t = re.split(r"[:(\[]", t, maxsplit=1)[0]
    t = re.sub(r"\b(book|volume|vol|part)\s*\d+\b", " ", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    t = re.sub(r"^(the|a|an) ", "", t.strip())
    return re.sub(r"\s+", " ", t).strip()


def surnames(names):
    return {normalize(n).split()[-1] for n in names if normalize(n)}


def _summary(p):
    raw = p.get("merchandising_summary") or p.get("publisher_summary") or ""
    t = re.sub(r"<[^>]*>", " ", str(raw))
    return re.sub(r"\s+", " ", t).replace("<<<", "").replace(">>>", "").strip()[:1500]


def parse_product(p):
    """A catalogue product as Earshot stores it, or None for anything that isn't an audiobook in this store
    (print/ebook IDs, other stores' editions, podcasts, series records)."""
    if not isinstance(p, dict) or not ASIN.match(str(p.get("asin", ""))):
        return None
    title = text(p.get("title"), 300)
    kind = p.get("content_delivery_type")
    if not title or (kind and kind not in BOOK_TYPES):
        return None
    authors = [text(a.get("name"), 120) for a in p.get("authors") or [] if isinstance(a, dict) and a.get("name")]
    narrators = [text(a.get("name"), 120) for a in p.get("narrators") or [] if isinstance(a, dict) and a.get("name")]
    series = [{"asin": s["asin"], "name": text(s.get("title"), 200), "sequence": text(s.get("sequence"), 20)}
              for s in p.get("series") or [] if isinstance(s, dict) and ASIN.match(str(s.get("asin", "")))]
    runtime = p.get("runtime_length_min")
    return {
        "asin": p["asin"], "title": title, "subtitle": text(p.get("subtitle"), 300), "authors": authors[:4],
        "narrators": narrators[:4], "series": series[:4],
        "runtimeMin": int(runtime) if isinstance(runtime, (int, float)) and runtime > 0 else 0,
        "releaseDate": text(p.get("release_date") or p.get("issue_date"), 10),
        "language": text(p.get("language"), 40).lower(),
        "abridged": text(p.get("format_type"), 20).lower() == "abridged",
        "kind": kind or "",
        "summary": _summary(p),
    }
