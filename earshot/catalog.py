"""A local catalogue of audiobooks the library doesn't have, grown outward from the library's own books, so Ask can
suggest real books (with length and series) and requests are filled in from known data.

Turned on with CATALOG_LOOKUP=audible. Seeding (python -m earshot.catalog seed) runs three steps, each resumable:

  series   members of the library's series (from the series lists) that aren't in the library: details in batches
           of 50 per request
  popular  bestsellers in every Audible category and subcategory (50 per top-level category, 20 per subcategory;
           CATALOG_EXCLUDE_CATEGORIES skipped), so genres the library barely has are covered; refreshed monthly
  similar  for each library book: Audible's "listeners also enjoyed" list (one request per book; a book without
           an ASIN costs one more request to find it by title and author)
  authors  for each library author: their other audiobooks (one request per author, up to 50 books)

Requests go through earshot.audible: paced AUDIBLE_REQUEST_GAP_SECONDS apart across every process, paused for an
hour after a refusal, no credentials, book metadata only. A daily background run picks up new library books, series
and authors; finished items are never repeated.
"""
import argparse
import json
import threading
import time

from . import audible, config, db

SEED_STEPS = ("series", "popular", "similar", "authors")
RESULTS_PER_REQUEST = 50
SUBCATEGORY_RESULTS = 20
POPULAR_MAX_AGE = 30 * 24 * 3600  # bestseller lists and the category list change: redo monthly
RUN_INTERVAL_SECONDS = 24 * 3600
START_DELAY_SECONDS = 10 * 60

_run_lock = threading.Lock()


def enabled():
    return config.CATALOG_LOOKUP == "audible"


# --- storage ----------------------------------------------------------------------------

def _keep(d):
    """Audiobooks only (a typed single- or multi-part book), unabridged, in the catalogue's language."""
    return (d and d["kind"] in audible.BOOK_TYPES and not d["abridged"]
            and (not d["language"] or d["language"] == config.CATALOG_LANGUAGE))


def store(products, source):
    """Save audiobooks from a catalogue answer. One edition per title and author: a new ASIN for a title already
    stored (same normalized title, an author surname in common) is skipped unless it adds a description.
    Returns how many books were new."""
    added = 0
    now = time.time()
    for p in products or []:
        d = audible.parse_product(p)
        if not _keep(d):
            continue
        key = audible.normalize(d["title"])
        if not key:
            continue
        names = audible.surnames(d["authors"])
        existing = db.query("SELECT asin, authors, data FROM catalog_books WHERE title_key=?", (key,))
        same = [r for r in existing if r["asin"] == d["asin"]
                or audible.surnames(json.loads(r["authors"])) & names]
        if not same:
            added += 1
        elif all(r["asin"] != d["asin"] for r in same):
            # Another edition of a stored book: keep the stored one unless this one adds a description.
            if json.loads(same[0]["data"]).get("summary") or not d["summary"]:
                continue
            db.execute("DELETE FROM catalog_books WHERE asin=?", (same[0]["asin"],))
        db.execute("INSERT INTO catalog_books (asin, title, authors, data, title_key, source, fetched_at) "
                   "VALUES (?,?,?,?,?,?,?) ON CONFLICT(asin) DO UPDATE SET title=excluded.title, "
                   "authors=excluded.authors, data=excluded.data, title_key=excluded.title_key, "
                   "fetched_at=excluded.fetched_at",
                   (d["asin"], d["title"], json.dumps(d["authors"]), json.dumps(d), key, source, now))
    return added


def entry(asin):
    r = db.one("SELECT data FROM catalog_books WHERE asin=?", (asin,))
    return json.loads(r["data"]) if r else None


def lookup(title, author):
    """A stored book with this title and author, or None. Local only: no request is made."""
    key, names = audible.normalize(title), audible.surnames([author] if author else [])
    if not key:
        return None
    for r in db.query("SELECT data FROM catalog_books WHERE title_key=?", (key,)):
        d = json.loads(r["data"])
        if not names or audible.surnames(d["authors"]) & names:
            return d
    return None


def all_entries():
    return [json.loads(r["data"]) for r in db.query("SELECT data FROM catalog_books")]


# --- seeding ----------------------------------------------------------------------------

def _done(step, max_age=None):
    since = time.time() - max_age if max_age else 0
    return {r["item"] for r in db.query("SELECT item FROM catalog_seed_done WHERE step=? AND done_at>=?",
                                        (step, since))}


def _mark(step, item):
    db.execute("INSERT OR REPLACE INTO catalog_seed_done (step, item, done_at) VALUES (?,?,?)",
               (step, item, time.time()))


def _excluded(*names):
    return any(x in (n or "").lower() for n in names for x in config.CATALOG_EXCLUDE_CATEGORIES)


def categories(fetch=True):
    """[(id, name, parent name or None)] of Audible's categories, cached for a month (one request to refresh)."""
    rows = db.query("SELECT id, name, parent, fetched_at FROM catalog_categories")
    if rows and time.time() - min(r["fetched_at"] for r in rows) < POPULAR_MAX_AGE or not fetch:
        names = {r["id"]: r["name"] for r in rows}
        return [(r["id"], r["name"], names.get(r["parent"])) for r in rows]
    data = audible.get("/1.0/catalog/categories", {})
    found, seen, now = [], set(), time.time()

    def add(cid, name, parent):
        # Audible files some subcategories under more than one parent: keep each category once.
        if cid not in seen:
            seen.add(cid)
            found.append((cid, name, parent))
    tops = [t for t in data.get("categories") or [] if isinstance(t, dict) and str(t.get("id", "")).isdigit()]
    for top in tops:
        add(top["id"], audible.text(top.get("name"), 120), None)
    for top in tops:
        for child in top.get("children") or []:
            if isinstance(child, dict) and str(child.get("id", "")).isdigit():
                add(child["id"], audible.text(child.get("name"), 120), top["id"])
    if found:
        with db.transaction() as conn:
            conn.execute("DELETE FROM catalog_categories")
            conn.executemany("INSERT OR REPLACE INTO catalog_categories (id, name, parent, fetched_at) VALUES (?,?,?,?)",
                             [(i, n, p, now) for i, n, p in found])
    names = {i: n for i, n, _ in found}
    return [(i, n, names.get(p)) for i, n, p in found]


def _popular_todo(fetch=True):
    done = _done("popular", POPULAR_MAX_AGE)
    return [(i, n, p) for i, n, p in categories(fetch) if i not in done and not _excluded(n, p)]


def _library():
    out = []
    for r in db.query("SELECT id, asin, title, authors FROM books WHERE missing=0"):
        try:
            authors = [a for a in json.loads(r["authors"] or "[]") if isinstance(a, str)]
        except ValueError:
            authors = []
        asin = str(r["asin"] or "").strip().upper()
        out.append({"id": r["id"], "asin": asin if audible.ASIN.match(asin) else "", "title": r["title"] or "",
                    "authors": authors})
    return out


def _series_todo():
    """Series-list members the library doesn't have, the catalogue doesn't hold, and no run has checked yet
    (members left out on purpose, such as abridged or other-language editions, aren't fetched again)."""
    owned = {b["asin"] for b in _library() if b["asin"]}
    have = {r["asin"] for r in db.query("SELECT asin FROM catalog_books")} | _done("series")
    todo = []
    for r in db.query("SELECT members FROM series_catalog"):
        for m in json.loads(r["members"]):
            if m["asin"] not in owned and m["asin"] not in have and m["asin"] not in todo:
                todo.append(m["asin"])
    return todo


def _authors():
    seen, out = set(), []
    for b in _library():
        for a in b["authors"][:2]:
            key = audible.normalize(a)
            if key and key not in seen and len(key.split()) >= 2:
                seen.add(key)
                out.append((key, a))
    return sorted(out)


def _find_asin(book):
    """An ASIN for a library book that has none, by title and first author (one request)."""
    if not book["authors"]:
        return ""
    data = audible.get("/1.0/catalog/products", {
        "title": book["title"][:150], "author": book["authors"][0][:100], "num_results": "5",
        "products_sort_by": "Relevance", "response_groups": "product_attrs,contributors"})
    want, names = audible.normalize(book["title"]), audible.surnames(book["authors"])
    for p in data.get("products") or []:
        d = audible.parse_product(p)
        if d and audible.normalize(d["title"]) == want and audible.surnames(d["authors"]) & names:
            return d["asin"]
    return ""


def pending():
    """{step: items left} for status and estimates."""
    lib = _library()
    known = categories(fetch=False)
    return {"series": (len(_series_todo()) + RESULTS_PER_REQUEST - 1) // RESULTS_PER_REQUEST,
            "popular": len(_popular_todo(fetch=False)) if known else 1,
            "similar": len([b for b in lib if (b["asin"] or b["id"]) not in _done("similar")]),
            "authors": len([k for k, _ in _authors() if k not in _done("authors")])}


def seed(steps=SEED_STEPS, max_requests=None, progress=None):
    """Run the seeding steps, skipping work already done. Returns a summary dict."""
    if not enabled():
        return {"skipped": "CATALOG_LOOKUP is not audible"}
    if not _run_lock.acquire(blocking=False):
        return {"skipped": "already running"}
    start = audible.requests_made
    summary = {"added": 0, "errors": 0, "stopped": None}

    def budget_left():
        return max_requests is None or audible.requests_made - start < max_requests

    def report(step, done, total):
        if progress:
            progress(step, done, total, summary["added"], audible.requests_made - start)

    try:
        if "series" in steps:
            todo = _series_todo()
            for i in range(0, len(todo), RESULTS_PER_REQUEST):
                if not budget_left():
                    break
                chunk = todo[i:i + RESULTS_PER_REQUEST]
                data = audible.get("/1.0/catalog/products",
                                   {"asins": ",".join(chunk), "response_groups": audible.DETAIL_GROUPS})
                summary["added"] += store(data.get("products"), "series")
                db.executemany("INSERT OR REPLACE INTO catalog_seed_done (step, item, done_at) VALUES ('series',?,?)",
                               [(a, time.time()) for a in chunk])
                report("series", min(i + RESULTS_PER_REQUEST, len(todo)), len(todo))
        if "popular" in steps and budget_left():
            todo = _popular_todo()
            for n, (cid, name, parent) in enumerate(todo, 1):
                if not budget_left():
                    break
                data = audible.get("/1.0/catalog/products", {
                    "category_id": cid, "products_sort_by": "BestSellers",
                    "num_results": str(SUBCATEGORY_RESULTS if parent else RESULTS_PER_REQUEST),
                    "response_groups": audible.DETAIL_GROUPS})
                summary["added"] += store(data.get("products"), "popular")
                _mark("popular", cid)
                report("popular", n, len(todo))
        if "similar" in steps:
            done = _done("similar")
            books = [b for b in _library() if (b["asin"] or b["id"]) not in done]
            for n, b in enumerate(books, 1):
                if not budget_left():
                    break
                asin = b["asin"] or _find_asin(b)
                if asin and budget_left():
                    data = audible.get(f"/1.0/catalog/products/{asin}/sims", {
                        "similarity_type": "RawSimilarities", "num_results": str(RESULTS_PER_REQUEST),
                        "response_groups": audible.DETAIL_GROUPS})
                    summary["added"] += store(data.get("similar_products"), "similar")
                _mark("similar", b["asin"] or b["id"])
                report("similar", n, len(books))
        if "authors" in steps:
            done = _done("authors")
            todo = [(k, a) for k, a in _authors() if k not in done]
            for n, (key, name) in enumerate(todo, 1):
                if not budget_left():
                    break
                data = audible.get("/1.0/catalog/products", {
                    "author": name[:100], "num_results": str(RESULTS_PER_REQUEST), "products_sort_by": "Relevance",
                    "response_groups": audible.DETAIL_GROUPS})
                names = audible.surnames([name])
                mine = [p for p in data.get("products") or [] if isinstance(p, dict)
                        and audible.surnames([a.get("name", "") for a in p.get("authors") or []
                                              if isinstance(a, dict)]) & names]
                summary["added"] += store(mine, "authors")
                _mark("authors", key)
                report("authors", n, len(todo))
    except audible.AudibleUnavailable as e:
        summary["errors"] += 1
        summary["stopped"] = str(e)
    finally:
        _run_lock.release()
    summary["requests"] = audible.requests_made - start
    return summary


def start_background_job():
    """Daily: new library books, series and authors only (finished items are never repeated)."""
    if not enabled():
        return

    def loop():
        time.sleep(START_DELAY_SECONDS)
        while True:
            try:
                s = seed()
                if s.get("added") or s.get("errors"):
                    print(f"Catalogue: {s['added']} books added, {s['requests']} requests"
                          + (f", stopped: {s['stopped']}" if s.get("stopped") else ""), flush=True)
            except Exception as e:  # noqa: BLE001 - never stop the loop
                print(f"Catalogue update failed: {type(e).__name__}", flush=True)
            time.sleep(RUN_INTERVAL_SECONDS)
    threading.Thread(target=loop, daemon=True, name="catalog-seed").start()


# --- command line -----------------------------------------------------------------------

def status():
    from . import embeddings
    total = db.one("SELECT COUNT(*) FROM catalog_books")[0]
    by_source = {r[0]: r[1] for r in db.query("SELECT source, COUNT(*) FROM catalog_books GROUP BY source")}
    left = pending()
    requests_left = sum(left.values())
    print(f"Catalogue: {total} books ({', '.join(f'{k} {v}' for k, v in sorted(by_source.items())) or 'none yet'})")
    print(f"Meaning-search index: {embeddings.catalog_indexed()} of {total}")
    print(f"Seeding left: series {left['series']} requests, popular {left['popular']} categories, "
          f"similar {left['similar']} books, "
          f"authors {left['authors']} authors")
    if requests_left:
        hours = requests_left * config.AUDIBLE_REQUEST_GAP_SECONDS / 3600
        print(f"About {requests_left} requests to go: roughly {hours:.1f} hours at one every "
              f"{config.AUDIBLE_REQUEST_GAP_SECONDS:g} seconds")
    if audible.backing_off():
        print("Audible refused a recent request: all lookups are paused for up to an hour")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m earshot.catalog", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("seed", help="grow the catalogue now (resumable; Ctrl+C or a restart loses nothing)")
    s.add_argument("--steps", default=",".join(SEED_STEPS), help="comma-separated: series,popular,similar,authors")
    s.add_argument("--max-requests", type=int, default=None, help="stop after this many Audible requests")
    sub.add_parser("status", help="catalogue size, index coverage and what's left to seed")
    args = p.parse_args(argv)
    if not enabled():
        raise SystemExit("CATALOG_LOOKUP is not set to audible on this server")
    if args.command == "status":
        status()
        return
    steps = tuple(x.strip() for x in args.steps.split(",") if x.strip())
    if not set(steps) <= set(SEED_STEPS):
        raise SystemExit(f"Unknown step; choose from {', '.join(SEED_STEPS)}")
    started = time.monotonic()

    def progress(step, done, total, added, requests):
        print(f"  {step}: {done}/{total}, {added} books added, {requests} requests, "
              f"{(time.monotonic() - started) / 60:.0f} min", flush=True)
    result = seed(steps, args.max_requests, progress)
    print(f"Done in {(time.monotonic() - started) / 60:.0f} min: {result}")


if __name__ == "__main__":
    main()
