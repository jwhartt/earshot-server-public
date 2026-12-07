"""Complete series lists from Audible's public catalogue, so listeners can see (and request) the books in a series
that aren't in the library.

Turned on with SERIES_LOOKUP=audible. A background job, never a listener's action, looks up each library series:

1. GET /1.0/catalog/products/{owned book ASIN}?response_groups=series,product_attrs
   -> the Audible series the book belongs to (matched to the library's series name).
   Books without an ASIN are found by title and author instead (same single request):
   GET /1.0/catalog/products?title=...&author=...&num_results=10&response_groups=series,product_desc,product_attrs,
   contributors -> accepted only when the title and an author's surname both match the library's book.
2. GET /1.0/catalog/products/{series ASIN}?response_groups=relationships
   -> every member's ASIN and position.
3. GET /1.0/catalog/products?asins=...&response_groups=product_desc,product_attrs,contributors   (up to 50 per
   request; titles are only in product_desc)
   -> titles, authors, runtimes, release dates; print/ebook editions and other stores' editions drop out.

Only book IDs (or, for a book without one, its title and first author) are sent; no account, key or cookie, and
nothing about listeners. Requests are
paced (AUDIBLE_REQUEST_GAP_SECONDS apart, shared with every other Audible job on the server), results are cached in SQLite and refreshed weekly, and if Audible is unreachable
the last good list stays. The endpoints are undocumented and may change; then the job logs a warning and the app
just shows the books the library has.

Run it now and see coverage:  python -m earshot.seriescatalog refresh   |   python -m earshot.seriescatalog status
"""
import argparse
import json
import re
import threading
import time

from . import config, db

from . import audible  # noqa: E402 - shared client, paced across processes

ASIN = audible.ASIN
BOOK_TYPES = audible.BOOK_TYPES
AudibleUnavailable = audible.AudibleUnavailable
DETAILS_BATCH = 50
SERIES_MAX_AGE = 7 * 24 * 3600        # refresh member lists weekly (new releases)
NO_MATCH_RETRY = 7 * 24 * 3600         # series Audible didn't know: try again weekly
RUN_INTERVAL_SECONDS = 6 * 3600
START_DELAY_SECONDS = 120
# Bump when matching improves, so series an older version couldn't find are tried again at once instead of a week
# later. 2: books without an ASIN are found by title and author.
MATCHER_VERSION = 2
NO_MATCH = f"no_match:{MATCHER_VERSION}"

_run_lock = threading.Lock()


def enabled():
    return config.SERIES_LOOKUP == "audible"


def host():
    return audible.host()


def _get(path, params):
    return audible.get(path, params)


def _str(v, limit=300):
    return audible.text(v, limit)


def book_series(asin):
    """[(series_asin, series_title, position)] for an owned book, plus the book's language."""
    product = _get(f"/1.0/catalog/products/{asin}", {"response_groups": "series,product_attrs"}).get("product") or {}
    out = []
    for s in product.get("series") or []:
        if isinstance(s, dict) and ASIN.match(str(s.get("asin", ""))):
            out.append((s["asin"], _str(s.get("title"), 200), _str(s.get("sequence"), 20)))
    return out, _str(product.get("language"), 40).lower()


def _surnames(names):
    return {normalize(n).split()[-1] for n in names if normalize(n)}


def find_book(title, authors):
    """The catalogue's series for a book with no ASIN, found by title and author: ([(series_asin, title, pos)],
    language), or ([], "") when nothing matches closely. Sends the book's title and first author only."""
    want_title, want_authors = normalize(title), _surnames(authors)
    if not want_title or not want_authors:
        return [], ""
    data = _get("/1.0/catalog/products", {
        "title": title[:150], "author": (authors[0] if authors else "")[:100], "num_results": "10",
        "products_sort_by": "Relevance", "response_groups": "series,product_desc,product_attrs,contributors"})
    for p in data.get("products") or []:
        if not isinstance(p, dict) or not ASIN.match(str(p.get("asin", ""))):
            continue
        names = [a.get("name") for a in p.get("authors") or [] if isinstance(a, dict) and a.get("name")]
        if normalize(p.get("title")) != want_title or not (_surnames(names) & want_authors):
            continue
        if p.get("content_delivery_type") and p["content_delivery_type"] not in BOOK_TYPES:
            continue
        out = [(x["asin"], _str(x.get("title"), 200), _str(x.get("sequence"), 20))
               for x in p.get("series") or [] if isinstance(x, dict) and ASIN.match(str(x.get("asin", "")))]
        if out:
            return out, _str(p.get("language"), 40).lower()
    return [], ""


def series_member_ids(series_asin):
    """[(asin, position, sort)] of every member Audible lists for a series."""
    product = _get(f"/1.0/catalog/products/{series_asin}", {"response_groups": "relationships"}).get("product") or {}
    out = []
    for r in product.get("relationships") or []:
        if (isinstance(r, dict) and r.get("relationship_type") == "series" and r.get("relationship_to_product") == "child"
                and ASIN.match(str(r.get("asin", "")))):
            out.append((r["asin"], _str(r.get("sequence"), 20), _str(r.get("sort"), 20)))
    return out


def details(asins):
    """{asin: {...}} for audiobook editions in this store. Print/ebook IDs and other stores' editions come back
    without a title or type and are left out."""
    found = {}
    for i in range(0, len(asins), DETAILS_BATCH):
        chunk = asins[i:i + DETAILS_BATCH]
        data = _get("/1.0/catalog/products", {"asins": ",".join(chunk),
                                              "response_groups": "product_desc,product_attrs,contributors"})
        for p in data.get("products") or []:
            if not isinstance(p, dict) or not ASIN.match(str(p.get("asin", ""))):
                continue
            title = _str(p.get("title"), 300)
            kind = p.get("content_delivery_type")
            if not title or (kind and kind not in BOOK_TYPES):
                continue
            authors = [_str(a.get("name"), 120) for a in p.get("authors") or [] if isinstance(a, dict) and a.get("name")]
            runtime = p.get("runtime_length_min")
            found[p["asin"]] = {
                "title": title, "subtitle": _str(p.get("subtitle"), 300), "authors": authors[:4],
                "runtimeMin": int(runtime) if isinstance(runtime, (int, float)) and runtime > 0 else 0,
                "releaseDate": _str(p.get("release_date") or p.get("issue_date"), 10),
                "language": _str(p.get("language"), 40).lower(),
                "abridged": _str(p.get("format_type"), 20).lower() == "abridged",
            }
    return found


# --- cleaning ---------------------------------------------------------------------------

def normalize(text):
    return audible.normalize(text)


_SERIES_WORDS = re.compile(r"\b(series|saga|trilogy|chronicles|cycle|sequence)\b")


def _series_key(name):
    """A library or Audible series name without articles, punctuation and words like "series" or "saga"."""
    t = normalize(name)
    return " ".join(_SERIES_WORDS.sub(" ", t).split()) or t


def same_series(library_name, audible_title):
    a, b = _series_key(library_name), _series_key(audible_title)
    if not a or not b:
        return False
    wa, wb = set(a.split()), set(b.split())
    if wa <= wb or wb <= wa:  # "Cradle" vs "Cradle Series"; whole words only
        return True
    return len(wa & wb) / len(wa | wb) >= 0.6


def _position(seq):
    """A sortable position, or None for unnumbered entries and omnibus ranges ("1-3", "1, 2")."""
    s = str(seq or "").strip()
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        return None
    return float(s)


def clean_members(ids, info, language):
    """One audiobook per (position, title), in the series' language, numbered entries only, in order."""
    best = {}
    for asin, seq, sort in ids:
        pos = _position(seq)
        d = info.get(asin)
        if pos is None or not d or (language and d["language"] and d["language"] != language):
            continue
        key = (pos, normalize(d["title"]))
        rank = (d["abridged"], -d["runtimeMin"], asin)
        if key not in best or rank < best[key][0]:
            best[key] = (rank, dict(d, asin=asin, position=seq.strip()))
    members = [m for _, m in best.values()]
    members.sort(key=lambda m: (_position(m["position"]), m["title"].lower()))
    for m in members:
        m.pop("abridged", None)
        m.pop("language", None)
    return members


# --- the job ----------------------------------------------------------------------------

def library_series():
    """{key: {"name", "books": [{"position", "asin", "id", "title", "authors"}]}} from the library's own series
    names, books in series order."""
    out = {}
    for r in db.query("SELECT id, asin, title, authors, series FROM books WHERE missing=0"):
        try:
            series = json.loads(r["series"] or "[]")
        except ValueError:
            continue
        for s in series if isinstance(series, list) else []:
            if not isinstance(s, dict) or not s.get("name"):
                continue
            key = _series_key(s["name"])
            if not key:
                continue
            entry = out.setdefault(key, {"name": s["name"], "books": []})
            asin = str(r["asin"] or "").strip().upper()
            try:
                authors = json.loads(r["authors"] or "[]")
            except ValueError:
                authors = []
            entry["books"].append({"position": _position(s.get("sequence")) or 0.0,
                                   "asin": asin if ASIN.match(asin) else "", "id": r["id"], "title": r["title"] or "",
                                   "authors": [str(a) for a in authors if isinstance(a, str)] if isinstance(authors, list)
                                   else []})
    for entry in out.values():
        entry["books"].sort(key=lambda b: (b["position"], b["title"].lower()))
    return out


def _link(key):
    return db.one("SELECT * FROM series_links WHERE library_key=?", (key,))


def _save_link(key, name, series_asin, status):
    db.execute("INSERT OR REPLACE INTO series_links (library_key, library_name, series_asin, status, checked_at) "
               "VALUES (?,?,?,?,?)", (key, name[:200], series_asin, status, time.time()))


def _save_series(series_asin, title, language, members):
    db.execute("INSERT OR REPLACE INTO series_catalog (series_asin, title, region, language, members, fetched_at) "
               "VALUES (?,?,?,?,?,?)",
               (series_asin, title[:200], config.AUDIBLE_REGION, language, json.dumps(members), time.time()))


def fetch_series(series_asin, title, language):
    ids = series_member_ids(series_asin)
    members = clean_members(ids, details([a for a, _, _ in ids]), language)
    _save_series(series_asin, title, language, members)
    return members


def _not_found(link):
    return bool(link) and str(link["status"]).startswith("no_match")


def refresh(max_requests=None, log=print, retry_not_found=False):
    """Look up library series that have no list yet (or a stale one). Series not found earlier are retried after a
    week, after an upgrade that improves matching, or now with retry_not_found. Returns a summary dict."""
    if not enabled():
        return {"skipped": "SERIES_LOOKUP is not audible"}
    if not _run_lock.acquire(blocking=False):
        return {"skipped": "already running"}
    start_requests = _request_count()
    done = {"linked": 0, "no_match": 0, "refreshed": 0, "errors": 0}
    try:
        now = time.time()
        for key, entry in sorted(library_series().items()):
            if max_requests is not None and _request_count() - start_requests >= max_requests:
                break
            link = _link(key)
            try:
                if link and link["status"] == "matched":
                    row = db.one("SELECT * FROM series_catalog WHERE series_asin=?", (link["series_asin"],))
                    if row and now - row["fetched_at"] < SERIES_MAX_AGE:
                        continue
                    fetch_series(link["series_asin"], row["title"] if row else entry["name"],
                                 row["language"] if row else "")
                    done["refreshed"] += 1
                    continue
                if (link and not retry_not_found and link["status"] == NO_MATCH
                        and now - link["checked_at"] < NO_MATCH_RETRY):
                    continue
                matched = False
                # Try up to two owned books: by ASIN when the library has one, otherwise by title and author.
                for book in entry["books"][:2]:
                    if book["asin"]:
                        candidates, language = book_series(book["asin"])
                    else:
                        candidates, language = find_book(book["title"], book["authors"])
                    for series_asin, title, _ in candidates:
                        if same_series(entry["name"], title):
                            fetch_series(series_asin, title, language)
                            _save_link(key, entry["name"], series_asin, "matched")
                            done["linked"] += 1
                            matched = True
                            break
                    if matched:
                        break
                if not matched:
                    _save_link(key, entry["name"], None, NO_MATCH)
                    done["no_match"] += 1
            except AudibleUnavailable as e:
                done["errors"] += 1
                if audible.backing_off():
                    log(f"Series lookup paused for an hour: Audible answered {e}", flush=True)
                    break
    finally:
        _run_lock.release()
    done["requests"] = _request_count() - start_requests
    return done


def _request_count():
    return audible.requests_made


def start_background_job():
    if not enabled():
        return

    def loop():
        time.sleep(START_DELAY_SECONDS)
        while True:
            try:
                s = refresh()
                if any(s.get(k) for k in ("linked", "refreshed", "no_match", "errors")):
                    print(f"Series lookup: {s['linked']} new, {s['refreshed']} refreshed, {s['no_match']} not on "
                          f"Audible, {s['errors']} errors, {s['requests']} requests", flush=True)
            except Exception as e:  # noqa: BLE001 - never stop the loop
                print(f"Series lookup failed: {type(e).__name__}", flush=True)
            time.sleep(RUN_INTERVAL_SECONDS)
    threading.Thread(target=loop, daemon=True, name="series-lookup").start()


# --- what the app sees ------------------------------------------------------------------

def _requests_by_asin(user_id):
    out = {}
    for r in db.query("SELECT title, notes, status FROM book_requests WHERE user_id=?", (user_id,)):
        m = re.search(r"Audible ASIN ([0-9A-Z]{10})", r["notes"] or "")
        if m:
            out[m.group(1)] = r["status"]
        out.setdefault("title:" + normalize(r["title"]), r["status"])
    return out


def series_view(library_name, user_id):
    """Every numbered book in a library series, owned or not, for the series page."""
    base = {"series": library_name, "available": False, "members": []}
    if not enabled():
        return base
    key = _series_key(library_name)
    link = _link(key) if key else None
    if not link or link["status"] != "matched":
        return base
    row = db.one("SELECT * FROM series_catalog WHERE series_asin=?", (link["series_asin"],))
    if not row:
        return base
    owned = library_series().get(key, {"books": []})["books"]
    by_asin = {b["asin"]: b["id"] for b in owned if b["asin"]}
    titles = {normalize(b["title"]): b["id"] for b in owned}
    requested = _requests_by_asin(user_id)
    today = time.strftime("%Y-%m-%d", time.gmtime())
    members = []
    for m in json.loads(row["members"]):
        book_id = by_asin.get(m["asin"]) or titles.get(normalize(m["title"]))
        status = requested.get(m["asin"]) or requested.get("title:" + normalize(m["title"]))
        members.append({
            "position": m["position"], "title": m["title"], "subtitle": m["subtitle"] or None,
            "authors": m["authors"], "runtimeMin": m["runtimeMin"], "releaseDate": m["releaseDate"] or None,
            "asin": m["asin"], "bookId": book_id,
            "comingSoon": bool(m["releaseDate"] and m["releaseDate"] > today),
            "requestStatus": None if book_id else status,
        })
    return {"series": library_name, "available": True, "audibleTitle": row["title"],
            "updatedAt": row["fetched_at"], "members": members}


def member(library_name, asin):
    """The catalogue entry for a book in a library series, or None."""
    key = _series_key(library_name)
    link = _link(key) if key else None
    if not link or link["status"] != "matched":
        return None
    row = db.one("SELECT * FROM series_catalog WHERE series_asin=?", (link["series_asin"],))
    for m in json.loads(row["members"]) if row else []:
        if m["asin"] == asin:
            return dict(m, seriesTitle=row["title"])
    return None


# --- command line -----------------------------------------------------------------------

def status():
    lib = library_series()
    links = {r["library_key"]: r for r in db.query("SELECT * FROM series_links")}
    matched = [k for k in lib if links.get(k) and links[k]["status"] == "matched"]
    missing_total = 0
    for k in matched:
        row = db.one("SELECT members FROM series_catalog WHERE series_asin=?", (links[k]["series_asin"],))
        owned_asins = {b["asin"] for b in lib[k]["books"] if b["asin"]}
        owned_titles = {normalize(b["title"]) for b in lib[k]["books"]}
        missing_total += sum(1 for m in json.loads(row["members"])
                             if m["asin"] not in owned_asins and normalize(m["title"]) not in owned_titles) if row else 0
    no_match = [lib[k]["name"] for k in lib if _not_found(links.get(k))]
    print(f"Library series: {len(lib)}; matched on Audible: {len(matched)}; not found: {len(no_match)}; "
          f"not looked up yet: {len(lib) - len(matched) - len(no_match)}")
    print(f"Books in matched series that aren't in the library (approx.): {missing_total}")
    for n in sorted(no_match)[:20]:
        print(f"  not found: {n}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m earshot.seriescatalog", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("refresh", help="look up series now (paced; the first full run can take an hour or more)")
    r.add_argument("--max-requests", type=int, default=None, help="stop after this many Audible requests")
    r.add_argument("--retry-not-found", action="store_true",
                   help="look up series that weren't found earlier now, instead of waiting a week")
    sub.add_parser("status", help="how many library series have a complete list")
    args = p.parse_args(argv)
    if not enabled():
        raise SystemExit("SERIES_LOOKUP is not set to audible on this server")
    if args.command == "refresh":
        started = time.monotonic()
        s = refresh(max_requests=args.max_requests, retry_not_found=args.retry_not_found)
        print(f"Done in {time.monotonic() - started:.0f}s: {s}")
    else:
        status()


if __name__ == "__main__":
    main()
