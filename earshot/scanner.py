"""Walks the library folder and indexes books.

A "book" is either:
  * a folder that contains metadata.json (audio may sit in sub-folders, e.g. CD1/CD2), or
  * a folder that directly contains audio files and is not inside another book.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time

from . import config, db

_scan_lock = threading.Lock()
last_scan = {"started": None, "finished": None, "books": 0, "added": 0, "error": None, "running": False}


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def book_id_for(rel_path):
    # Stable legacy identifier, not an authentication or integrity primitive.
    return hashlib.sha1(rel_path.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


# --- metadata.json parsing ---------------------------------------------------

def _as_list(v):
    if v is None:
        return []
    if isinstance(v, str):
        # "A, B & C" style strings
        parts = re.split(r"\s*(?:,|;|&| and )\s*", v)
        return [p.strip() for p in parts if p.strip()]
    if isinstance(v, list):
        out = []
        for item in v:
            if isinstance(item, str):
                if item.strip():
                    out.append(item.strip())
            elif isinstance(item, dict) and item.get("name"):
                out.append(str(item["name"]).strip())
        return out
    return []


def _parse_series(meta):
    """Return [{'name': str, 'sequence': str|None}] from many common shapes."""
    raw = meta.get("series")
    out = []
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                m = re.match(r"^(.*?)\s*#\s*([\w.\-]+)\s*$", item.strip())
                if m:
                    out.append({"name": m.group(1).strip(), "sequence": m.group(2)})
                else:
                    out.append({"name": item.strip(), "sequence": None})
            elif isinstance(item, dict) and item.get("name"):
                seq = item.get("sequence") or item.get("position") or item.get("number")
                out.append({"name": str(item["name"]).strip(), "sequence": str(seq) if seq not in (None, "") else None})
    # Some tools write series + seriesSequence / seriesPart
    if not out and isinstance(meta.get("seriesName"), str):
        out.append({"name": meta["seriesName"], "sequence": None})
    seq = meta.get("seriesSequence") or meta.get("seriesPart") or meta.get("volumeNumber")
    if out and seq not in (None, "") and out[0]["sequence"] is None:
        out[0]["sequence"] = str(seq)
    return out


def _first(meta, *keys):
    for k in keys:
        v = meta.get(k)
        if v not in (None, "", []):
            return v
    return None


def parse_metadata(meta):
    return {
        "title": _first(meta, "title"),
        "subtitle": _first(meta, "subtitle"),
        "authors": _as_list(_first(meta, "authors", "author")),
        "narrators": _as_list(_first(meta, "narrators", "narrator", "narratedBy")),
        "series": _parse_series(meta),
        "genres": _as_list(_first(meta, "genres", "genre")),
        "tags": _as_list(_first(meta, "tags")),
        "description": _first(meta, "description", "summary"),
        "publisher": _first(meta, "publisher"),
        "published_year": str(_first(meta, "publishedYear", "published_year", "year", "publishedDate") or "")[:10] or None,
        "isbn": _first(meta, "isbn"),
        "asin": _first(meta, "asin"),
        "language": _first(meta, "language"),
        "explicit": bool(meta.get("explicit")),
        "abridged": bool(meta.get("abridged")),
        "chapters": [
            {"title": str(c.get("title") or f"Chapter {i + 1}"),
             "start": float(c.get("start") or 0),
             "end": float(c.get("end") or 0)}
            for i, c in enumerate(meta.get("chapters") or []) if isinstance(c, dict)
        ],
    }


# --- ffprobe -----------------------------------------------------------------

def probe(path):
    st = os.stat(path)
    sig = f"{st.st_size}:{int(st.st_mtime)}"
    row = db.one("SELECT sig, result FROM probe_cache WHERE path=?", (path,))
    if row and row["sig"] == sig:
        return json.loads(row["result"])
    result = {"duration": 0.0, "chapters": [], "tags": {}}
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_chapters", path],
            capture_output=True, timeout=120, check=False,
        ).stdout
        data = json.loads(out or b"{}")
        fmt = data.get("format") or {}
        result["duration"] = float(fmt.get("duration") or 0)
        result["tags"] = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
        for i, ch in enumerate(data.get("chapters") or []):
            result["chapters"].append({
                "title": (ch.get("tags") or {}).get("title") or f"Chapter {i + 1}",
                "start": float(ch.get("start_time") or 0),
                "end": float(ch.get("end_time") or 0),
            })
    except Exception as e:  # noqa: BLE001
        print(f"ffprobe failed for {path}: {e}", flush=True)
    db.execute("INSERT OR REPLACE INTO probe_cache (path, sig, result) VALUES (?,?,?)",
               (path, sig, json.dumps(result)))
    return result


# --- discovery ---------------------------------------------------------------

def _is_audio(name):
    return os.path.splitext(name)[1].lower() in config.AUDIO_EXTENSIONS and not name.startswith("._")


def discover(root, on_error=None):
    """Yield (book_dir, [audio_paths]) for every book under root."""
    books = []

    def walk(d):
        try:
            entries = sorted(os.scandir(d), key=lambda e: natural_key(e.name))
        except OSError as e:
            if on_error:
                on_error(e)
            return
        files = [e for e in entries if e.is_file(follow_symlinks=False)]
        dirs = [e for e in entries if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
        has_meta = any(e.name == "metadata.json" for e in files)
        direct_audio = [e.path for e in files if _is_audio(e.name)]
        if has_meta:
            audio = []
            for dp, dns, fns in os.walk(d, onerror=on_error):
                dns[:] = sorted([n for n in dns if not n.startswith(".")], key=natural_key)
                audio.extend(os.path.join(dp, f) for f in sorted(fns, key=natural_key) if _is_audio(f) and not os.path.islink(os.path.join(dp, f)) and os.path.isfile(os.path.join(dp, f)))
            if audio:
                books.append((d, audio))
            return
        if direct_audio:
            books.append((d, direct_audio))
            # still descend: a sub-folder with its own metadata.json is a separate book
        for sub in dirs:
            walk(sub.path)

    walk(root)
    return books


def _find_cover(book_dir):
    names = {n.lower(): n for n in os.listdir(book_dir) if os.path.isfile(os.path.join(book_dir, n)) and not os.path.islink(os.path.join(book_dir, n))}
    for c in config.COVER_NAMES:
        if c in names:
            return os.path.join(book_dir, names[c])
    for n in sorted(names.values()):
        if n.lower().endswith((".jpg", ".jpeg", ".png")) and not n.startswith("._"):
            return os.path.join(book_dir, n)
    return None


def _signature(book_dir, audio):
    parts = []
    for p in audio + [os.path.join(book_dir, "metadata.json")] + ([_find_cover(book_dir)] if _find_cover(book_dir) else []):
        try:
            st = os.stat(p)
            parts.append(f"{p}:{st.st_size}:{int(st.st_mtime)}")
        except OSError:
            pass
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def index_book(book_dir, audio, root):
    rel = os.path.relpath(book_dir, root)
    bid = book_id_for(rel)
    sig = _signature(book_dir, audio)
    existing = db.one("SELECT signature, added_at FROM books WHERE id=?", (bid,))
    if existing and existing["signature"] == sig:
        db.execute("UPDATE books SET missing=0 WHERE id=?", (bid,))
        return bid, False

    meta_raw = {}
    meta_path = os.path.join(book_dir, "metadata.json")
    if os.path.isfile(meta_path) and not os.path.islink(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8-sig") as f:
                meta_raw = json.load(f)
        except Exception as e:  # noqa: BLE001
            print(f"Bad metadata.json in {book_dir}: {e}", flush=True)
    meta = parse_metadata(meta_raw if isinstance(meta_raw, dict) else {})

    tracks, offset, size = [], 0.0, 0
    probe_chapters = []
    first_tags = {}
    for i, path in enumerate(audio):
        info = probe(path)
        if i == 0:
            first_tags = info["tags"]
        dur = info["duration"]
        size += os.path.getsize(path)
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        tracks.append({"index": i, "file": os.path.relpath(path, book_dir), "ext": ext,
                       "start": offset, "duration": dur})
        for ch in info["chapters"]:
            probe_chapters.append({"title": ch["title"], "start": ch["start"] + offset, "end": ch["end"] + offset})
        offset += dur
    duration = offset

    chapters = meta["chapters"] or probe_chapters
    if not chapters:
        if len(tracks) > 1:
            chapters = [{"title": os.path.splitext(os.path.basename(t["file"]))[0],
                         "start": t["start"], "end": t["start"] + t["duration"]} for t in tracks]
        else:
            chapters = [{"title": meta["title"] or os.path.basename(book_dir), "start": 0, "end": duration}]

    # Fallbacks from embedded tags / folder names
    title = meta["title"] or first_tags.get("album") or first_tags.get("title") or os.path.basename(book_dir)
    authors = meta["authors"] or _as_list(first_tags.get("album_artist") or first_tags.get("artist"))
    if not authors:
        parent = os.path.basename(os.path.dirname(book_dir))
        if parent and os.path.dirname(book_dir) != root.rstrip("/"):
            authors = [parent]
    narrators = meta["narrators"] or _as_list(first_tags.get("composer"))

    cover = _find_cover(book_dir)
    now = time.time()
    try:
        added_at = existing["added_at"] if existing else os.stat(book_dir).st_mtime
    except OSError:
        added_at = now

    db.execute(
        """INSERT OR REPLACE INTO books (id, rel_path, title, subtitle, authors, narrators, series, genres, tags,
           description, publisher, published_year, isbn, asin, language, explicit, abridged, duration, size_bytes,
           chapters, tracks, cover, metadata_raw, signature, added_at, updated_at, missing)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
        (bid, rel, str(title), meta["subtitle"], json.dumps(authors), json.dumps(narrators),
         json.dumps(meta["series"]), json.dumps(meta["genres"]), json.dumps(meta["tags"]),
         meta["description"], meta["publisher"], meta["published_year"], meta["isbn"], meta["asin"],
         meta["language"], int(meta["explicit"]), int(meta["abridged"]), duration, size,
         json.dumps(chapters), json.dumps(tracks), os.path.relpath(cover, book_dir) if cover else None,
         json.dumps(meta_raw), sig, added_at, now),
    )
    return bid, existing is None


def scan():
    if not _scan_lock.acquire(blocking=False):
        return last_scan
    try:
        last_scan.update(started=time.time(), running=True, error=None, added=0)
        root = config.LIBRARY_DIR
        if not os.path.isdir(root):
            raise RuntimeError(f"Library folder not found: {root}")
        seen, added = set(), 0
        discovery_errors = []
        for book_dir, audio in discover(root, on_error=discovery_errors.append):
            # A discovered book remains present even if refreshing its metadata fails.
            seen.add(book_id_for(os.path.relpath(book_dir, root)))
            try:
                bid, is_new = index_book(book_dir, audio, root)
                seen.add(bid)
                added += int(is_new)
            except Exception as e:  # noqa: BLE001
                print(f"Failed to index {book_dir}: {e}", flush=True)
        all_ids = {r["id"] for r in db.query("SELECT id FROM books")}
        gone = all_ids - seen
        if discovery_errors:
            last_scan["error"] = "Incomplete library discovery; missing flags retained"
            gone = set()
        if gone:
            db.executemany("UPDATE books SET missing=1 WHERE id=?", [(g,) for g in gone])
        last_scan.update(books=len(seen), added=added)
        print(f"Scan complete: {len(seen)} books ({added} new, {len(gone)} missing)", flush=True)
    except Exception as e:  # noqa: BLE001
        last_scan["error"] = str(e)
        print(f"Scan error: {e}", flush=True)
    finally:
        last_scan.update(finished=time.time(), running=False)
        _scan_lock.release()
    return last_scan


def start_background_scanner():
    def loop():
        while True:
            scan()
            time.sleep(max(1, config.SCAN_INTERVAL_MINUTES) * 60)
    threading.Thread(target=loop, daemon=True, name="scanner").start()
