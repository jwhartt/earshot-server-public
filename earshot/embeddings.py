"""Meaning search for Ask: each book's title, author, genres and description become a vector (a list of numbers
that captures what the book is about), computed once by a small local model (AI_EMBED_MODEL in Ollama) and stored
in SQLite. A request is turned into a vector the same way, and the closest books are offered to the chat model,
so "something cozy" finds cozy books even when no description uses that word.

Everything stays on this server: only book text and the listener's request go to the local Ollama container.
Without the embedding model, Ask falls back to keyword matching.
"""
import array
import hashlib
import json
import math
import operator
import threading
import time

from . import ai, config, db

BATCH = 16
INDEX_INTERVAL_SECONDS = 10 * 60
RETRY_SECONDS = 10 * 60
COLD_START_RETRY_SECONDS = 60
DOC_CHARS = 1500

_lock = threading.Lock()
_cache = {"model": None, "version": -1, "vectors": {}}
_version = 0
# The local catalogue can hold tens of thousands of books. Its vectors keep only their first CATALOG_DIMS numbers
# (nomic-embed-text is trained so a prefix still works), which keeps a search in pure Python well under a second.
CATALOG_DIMS = 256
CATALOG_BATCH_PAUSE_SECONDS = 2  # between indexing batches, so listeners' requests don't queue behind it
_catalog_cache = {"model": None, "version": -1, "vectors": {}}
_catalog_version = 0
_unavailable_until = 0.0
_last_error_log = 0.0


def enabled():
    return ai.enabled() and bool(config.AI_EMBED_MODEL)


def available():
    return enabled() and time.monotonic() >= _unavailable_until


def _mark_unavailable(reason, retry_seconds=RETRY_SECONDS):
    global _unavailable_until, _last_error_log
    _unavailable_until = time.monotonic() + retry_seconds
    if time.monotonic() - _last_error_log > 3600 or not _last_error_log:
        _last_error_log = time.monotonic()
        print(f"Meaning search unavailable ({reason}); using keyword matching. "
              f"Is {config.AI_EMBED_MODEL} pulled in Ollama?", flush=True)


def doc_text(b):
    parts = [b["title"]]
    if b["authors"]:
        parts.append("By " + ", ".join(b["authors"][:3]))
    if b["genres"]:
        parts.append("Genres: " + ", ".join(b["genres"][:6]))
    if b["series"]:
        parts.append("Series: " + b["series"][0]["name"])
    if b["description"]:
        parts.append(" ".join(b["description"].split())[:DOC_CHARS])
    # nomic-embed-text expects a task prefix; other models ignore it.
    return "search_document: " + ". ".join(parts)


def _hash(text):
    return hashlib.sha256((config.AI_EMBED_MODEL + "\n" + text).encode()).hexdigest()


def _normalize(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _pack(v):
    return array.array("f", v).tobytes()


def _unpack(blob):
    a = array.array("f")
    a.frombytes(blob)
    return list(a)


def index(books, progress=None):
    """Embed books whose text changed or that have no vector yet. Returns (embedded, total with vectors)."""
    global _version
    if not available():
        return 0, 0
    model = config.AI_EMBED_MODEL
    stored = {r["book_id"]: (r["model"], r["text_hash"])
              for r in db.query("SELECT book_id, model, text_hash FROM book_embeddings")}
    todo = []
    for b in books:
        text = doc_text(b)
        h = _hash(text)
        if stored.get(b["id"]) != (model, h):
            todo.append((b["id"], text, h))
    done = 0
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        try:
            vectors = ai.embed([t for _, t, _ in chunk], timeout=config.AI_LOAD_TIMEOUT_SECONDS)
        except ai.AIUnavailable as e:
            _mark_unavailable(e)
            break
        now = time.time()
        db.executemany("INSERT OR REPLACE INTO book_embeddings (book_id, model, text_hash, vector, updated_at) "
                       "VALUES (?,?,?,?,?)", [(bid, model, h, _pack(_normalize(v)), now)
                                              for (bid, _, h), v in zip(chunk, vectors)])
        done += len(chunk)
        if progress:
            progress(done, len(todo))
    if done:
        with _lock:
            _version += 1
    total = db.one("SELECT COUNT(*) AS n FROM book_embeddings WHERE model=?", (model,))["n"]
    return done, total


def vectors():
    """{book_id: unit vector} for the current model, cached in memory until the index changes."""
    model = config.AI_EMBED_MODEL
    with _lock:
        if _cache["model"] == model and _cache["version"] == _version:
            return _cache["vectors"]
        version = _version
    loaded = {r["book_id"]: _unpack(r["vector"])
              for r in db.query("SELECT book_id, vector FROM book_embeddings WHERE model=?", (model,))}
    with _lock:
        _cache.update(model=model, version=version, vectors=loaded)
    return loaded


def query_vectors(texts):
    """Unit vectors for request-like texts, or None if meaning search isn't available."""
    if not available() or not texts:
        return None
    try:
        return [_normalize(v) for v in ai.embed(["search_query: " + t for t in texts])]
    except ai.AIUnavailable as e:
        if str(e) == "TimeoutError":
            # Most likely a cold start: load the model in the background and try again soon, not in 10 minutes.
            _mark_unavailable(e, COLD_START_RETRY_SECONDS)
            ai.warm_up_async()
        else:
            _mark_unavailable(e)
        return None


# math.sumprod (Python 3.12+, the container's version) does this in C, about ten times faster.
_dot = getattr(math, "sumprod", None) or (lambda a, b: sum(map(operator.mul, a, b)))


def search(text, books, limit=30):
    """Books ranked by closeness to `text`, best first: [(score, book)]. Empty if unavailable."""
    q = query_vectors([text])
    return search_vector(q[0], books, limit) if q else []


def search_vector(q, books, limit=30):
    """Library books ranked by closeness to a query vector."""
    vecs = vectors()
    scored = [(_dot(q, vecs[b["id"]]), b) for b in books if b["id"] in vecs]
    scored.sort(key=lambda x: (-x[0], x[1]["title"].lower()))
    return scored[:limit]


def similarity(q, v):
    """Closeness of two full-length unit vectors (a query or book vector and a book's vector), or None."""
    return _dot(q, v) if q is not None and v is not None else None


def book_vector(book_id):
    """A library book's stored vector, or None."""
    return vectors().get(book_id) if enabled() else None


# --- the local catalogue ------------------------------------------------------------------

def catalog_doc_text(d):
    parts = [d["title"]]
    if d.get("authors"):
        parts.append("By " + ", ".join(d["authors"][:3]))
    if d.get("series"):
        parts.append("Series: " + d["series"][0]["name"])
    if d.get("summary"):
        parts.append(d["summary"][:DOC_CHARS])
    return "search_document: " + ". ".join(parts)


def _short(v):
    return _normalize(v[:CATALOG_DIMS])


def index_catalog(limit=64):
    """Embed up to `limit` catalogue books that have no vector (or a changed text). Returns how many."""
    global _catalog_version
    if not available():
        return 0
    model = config.AI_EMBED_MODEL
    # Only books with no vector for this model, or fetched again since they were embedded.
    rows = db.query("SELECT b.asin, b.data, e.text_hash FROM catalog_books b LEFT JOIN catalog_embeddings e "
                    "ON e.asin = b.asin AND e.model = ? WHERE e.asin IS NULL OR b.fetched_at > e.updated_at "
                    "LIMIT ?", (model, limit))
    todo, unchanged = [], []
    for r in rows:
        text = catalog_doc_text(json.loads(r["data"]))
        h = _hash(text)
        (unchanged if r["text_hash"] == h else todo).append((r["asin"], text, h))
    if unchanged:
        db.executemany("UPDATE catalog_embeddings SET updated_at=? WHERE asin=? AND model=?",
                       [(time.time(), a, model) for a, _, _ in unchanged])
    done = 0
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        try:
            vecs = ai.embed([t for _, t, _ in chunk], timeout=config.AI_LOAD_TIMEOUT_SECONDS)
        except ai.AIUnavailable as e:
            _mark_unavailable(e)
            break
        now = time.time()
        db.executemany("INSERT OR REPLACE INTO catalog_embeddings (asin, model, text_hash, vector, updated_at) "
                       "VALUES (?,?,?,?,?)", [(a, model, h, _pack(_short(_normalize(v))), now)
                                              for (a, _, h), v in zip(chunk, vecs)])
        done += len(chunk)
    if done:
        with _lock:
            _catalog_version += 1
    return done + len(unchanged)


def fit_score(q, v):
    """Closeness on the catalogue's shortened scale, so library and catalogue books can be compared fairly."""
    return _dot(_short(q), _short(v)) if q is not None and v is not None else None


def catalog_indexed():
    return db.one("SELECT COUNT(*) FROM catalog_embeddings WHERE model=?", (config.AI_EMBED_MODEL,))[0]


def catalog_vectors():
    model = config.AI_EMBED_MODEL
    with _lock:
        if _catalog_cache["model"] == model and _catalog_cache["version"] == _catalog_version:
            return _catalog_cache["vectors"]
        version = _catalog_version
    # Kept as packed 4-byte floats (1 KB a book), not Python lists (about 8 KB a book).
    loaded = {}
    for r in db.query("SELECT asin, vector FROM catalog_embeddings WHERE model=?", (model,)):
        v = array.array("f")
        v.frombytes(r["vector"])
        loaded[r["asin"]] = v
    with _lock:
        _catalog_cache.update(model=model, version=version, vectors=loaded)
    return loaded


def search_catalog(q, keep=lambda asin: True, limit=40):
    """Catalogue ASINs ranked by closeness to a (full-length) query vector: [(score, asin)]."""
    if not enabled() or q is None:
        return []
    qs = _short(q)
    scored = [(_dot(qs, v), a) for a, v in catalog_vectors().items() if keep(a)]
    scored.sort(key=lambda x: (-x[0], x[1]))
    return scored[:limit]


def search_by_book(book_id, books, limit=30):
    """Books closest to a library book's own stored vector ("something like X"). No model call needed."""
    if not enabled():
        return []
    vecs = vectors()
    q = vecs.get(book_id)
    if q is None:
        return []
    scored = [(_dot(q, vecs[b["id"]]), b) for b in books if b["id"] in vecs and b["id"] != book_id]
    scored.sort(key=lambda x: (-x[0], x[1]["title"].lower()))
    return scored[:limit]


def mismatched(texts_by_book, margin=0.05, rank=3):
    """Book ids whose model-written description reads much more like another book in the library.

    For each (book_id, text): if the book isn't among the `rank` closest books to the text, and the closest
    book is at least `margin` closer than it, the text most likely describes that other book (e.g. Northanger
    Abbey's "parody of gothic novels" attached to Mansfield Park)."""
    items = [(bid, t) for bid, t in texts_by_book.items() if t]
    q = query_vectors([t for _, t in items])
    if not q:
        return set()
    vecs = vectors()
    out = set()
    for (bid, _), qv in zip(items, q):
        own = vecs.get(bid)
        if own is None:
            continue
        own_score = _dot(qv, own)
        better = sorted((_dot(qv, v) for k, v in vecs.items() if k != bid), reverse=True)
        if len(better) >= rank and better[rank - 1] > own_score and better[0] - own_score >= margin:
            out.add(bid)
    return out


def start_background_indexer(load_books):
    """Keep the index current: shortly after startup, then every INDEX_INTERVAL_SECONDS (new or changed books)."""
    if not enabled():
        return

    def loop():
        time.sleep(30)  # let the chat model's warm-up finish first
        while True:
            try:
                started = time.monotonic()
                done, total = index(load_books())
                if done:
                    print(f"Meaning search: indexed {done} books in {time.monotonic() - started:.0f}s "
                          f"({total} total)", flush=True)
                # Then the local catalogue, in small batches with pauses, until it's caught up.
                catalog_done = 0
                while True:
                    n = index_catalog()
                    catalog_done += n
                    if not n:
                        break
                    time.sleep(CATALOG_BATCH_PAUSE_SECONDS)
                if catalog_done:
                    print(f"Meaning search: indexed {catalog_done} catalogue books", flush=True)
            except Exception as e:  # noqa: BLE001 - never stop the loop
                print(f"Meaning search indexing failed: {type(e).__name__}", flush=True)
            time.sleep(INDEX_INTERVAL_SECONDS)
    threading.Thread(target=loop, daemon=True, name="embed-indexer").start()
