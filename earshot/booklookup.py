"""Confirm that a suggested book exists, using the Open Library search API.

Only the suggested title and author are sent; nothing about the listener.
Results (including "not found") are cached for 7 days.
"""
import hashlib
import json
import re
import ssl
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from . import config, db

SEARCH_URL = "https://openlibrary.org/search.json"
CACHE_SECONDS = 7 * 24 * 3600
TIMEOUT_SECONDS = 3
USER_AGENT = "Earshot/1.1 (+https://github.com/jwhartt/earshot-server-public)"
MAX_RESPONSE_BYTES = 512 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Lookup redirect refused", headers, fp)


def normalize(text):
    """Lowercase, strip accents, punctuation, leading articles and subtitles."""
    t = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    t = re.split(r"[:(\[]", t, maxsplit=1)[0]
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    t = re.sub(r"^(the|a|an) ", "", t.strip())
    return re.sub(r"\s+", " ", t).strip()


def _surname(name):
    parts = normalize(name).split()
    return parts[-1] if parts else ""


def _fetch(title, author):
    params = {"title": title, "limit": "5", "fields": "key,title,author_name,first_publish_year,number_of_pages_median"}
    if author:
        params["author"] = author
    url = SEARCH_URL + "?" + urllib.parse.urlencode(params)
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()), _NoRedirect())
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    # Fixed HTTPS host; redirects are refused.
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("response too large")
    return json.loads(raw)


def _best_match(docs, title, author):
    want_title, want_author = normalize(title), _surname(author)
    for d in docs if isinstance(docs, list) else []:
        if not isinstance(d, dict):
            continue
        got = normalize(d.get("title"))
        if not got or not (got == want_title or (len(want_title) >= 6 and (want_title in got or got in want_title))):
            continue
        authors = [a for a in d.get("author_name") or [] if isinstance(a, str)]
        if want_author and not any(_surname(a) == want_author for a in authors):
            continue
        key = d.get("key") if isinstance(d.get("key"), str) and re.fullmatch(r"/works/OL\d+W", d.get("key", "")) else None
        year = d.get("first_publish_year") if isinstance(d.get("first_publish_year"), int) else None
        pages = d.get("number_of_pages_median")
        pages = pages if isinstance(pages, int) and 0 < pages < 100000 else None
        return {"title": str(d.get("title"))[:200], "author": (authors[0] if authors else author or "")[:200],
                "openLibraryKey": key, "firstPublishYear": year, "pages": pages}
    return None


def _cache_key(title, author):
    # "v2": entries now include page counts; older cached entries are ignored.
    return hashlib.sha256(f"v2|{normalize(title)}|{_surname(author)}".encode()).hexdigest()


def fetch_match(title, author):
    """Network only (safe to run in a worker thread). Returns (ok, match_or_None)."""
    try:
        docs = _fetch(title, author).get("docs")
    except (OSError, ValueError, AttributeError, urllib.error.URLError) as e:
        print(f"Book lookup failed: {type(e).__name__}", flush=True)
        return False, None
    return True, _best_match(docs, title, author)


def verify_many(pairs, max_workers=3):
    """Verify [(title, author), ...]. Returns a list of match-or-None in the same order.

    Database reads and writes stay on the calling thread; only HTTP runs in parallel.
    Failed lookups return None and aren't cached, so they're retried next time.
    """
    if config.BOOK_LOOKUP != "openlibrary":
        return [None] * len(pairs)
    results, misses = [None] * len(pairs), []
    now = time.time()
    for i, (title, author) in enumerate(pairs):
        if not normalize(title):
            continue
        row = db.one("SELECT payload, created_at FROM book_lookup_cache WHERE lookup_key=?", (_cache_key(title, author),))
        if row and row["created_at"] > now - CACHE_SECONDS:
            results[i] = json.loads(row["payload"]) or None
        else:
            misses.append(i)
    if misses:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            fetched = list(pool.map(lambda i: fetch_match(*pairs[i]), misses))
        for i, (ok, match) in zip(misses, fetched):
            results[i] = match
            if ok:
                db.execute("INSERT OR REPLACE INTO book_lookup_cache (lookup_key, payload, created_at) VALUES (?,?,?)",
                           (_cache_key(*pairs[i]), json.dumps(match), now))
    return results
