"""HTTP API. Standard library only (http.server), JSON in/out, Bearer-token auth."""
import json
import mimetypes
import math
import sys
import os
import re
import time
import threading
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import ai, config, db, notify, recommend, scanner, seriescatalog

AUDIO_MIME = {"m4b": "audio/mp4", "m4a": "audio/mp4", "mp4": "audio/mp4", "mp3": "audio/mpeg"}
ROUTES = []
_login_lock = threading.Lock()
_login_attempts = deque()
_login_slots = threading.BoundedSemaphore(4)


class HTTPError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def route(method, pattern, auth=True, admin=False):
    rx = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

    def deco(fn):
        ROUTES.append((method, rx, fn, auth, admin))
        return fn
    return deco


# --- serialisation ------------------------------------------------------------

def _j(s, default):
    try:
        return json.loads(s) if s else default
    except ValueError:
        return default


def user_json(u):
    return {"id": u["id"], "username": u["username"], "isAdmin": bool(u["is_admin"]), "createdAt": u["created_at"]}


def progress_json(p, with_book=False):
    d = {"position": p["position"], "finished": bool(p["finished"]), "updatedAt": p["updated_at"],
         "dismissed": bool(p["dismissed"])}
    if with_book:
        d = {"bookId": p["book_id"], **d}
    return d


def book_summary(row, favs, prog):
    p = prog.get(row["id"])
    return {
        "id": row["id"],
        "title": row["title"],
        "subtitle": row["subtitle"],
        "authors": _j(row["authors"], []),
        "narrators": _j(row["narrators"], []),
        "series": _j(row["series"], []),
        "genres": _j(row["genres"], []),
        "publishedYear": row["published_year"],
        "duration": row["duration"],
        "sizeBytes": row["size_bytes"],
        "trackCount": len(_j(row["tracks"], [])),
        "addedAt": row["added_at"],
        "updatedAt": row["updated_at"],
        "hasCover": bool(row["cover"]),
        "isFavorite": row["id"] in favs,
        "progress": (progress_json(p) if p else None),
    }


def book_detail(row, favs, prog, user_id):
    d = book_summary(row, favs, prog)
    tracks = _j(row["tracks"], [])
    d.update({
        "description": row["description"],
        "publisher": row["publisher"],
        "isbn": row["isbn"],
        "asin": row["asin"],
        "language": row["language"],
        "explicit": bool(row["explicit"]),
        "abridged": bool(row["abridged"]),
        "tags": _j(row["tags"], []),
        "chapters": _j(row["chapters"], []),
        "tracks": [{"index": t["index"], "start": t["start"], "duration": t["duration"], "ext": t["ext"],
                    "fileName": os.path.basename(t["file"]),
                    "path": f"/api/books/{row['id']}/tracks/{t['index']}.{t['ext']}"} for t in tracks],
        "folder": row["rel_path"],
        "metadata": _j(row["metadata_raw"], {}),
        "collectionIds": [r["collection_id"] for r in db.query(
            "SELECT cb.collection_id FROM collection_books cb JOIN collections c ON c.id=cb.collection_id "
            "WHERE c.user_id=? AND cb.book_id=?", (user_id, row["id"]))],
    })
    return d


def user_favs(uid):
    return {r["book_id"] for r in db.query("SELECT book_id FROM favorites WHERE user_id=?", (uid,))}


def user_progress(uid):
    return {r["book_id"]: r for r in db.query("SELECT * FROM progress WHERE user_id=?", (uid,))}


def library_file(*parts):
    root = os.path.realpath(config.LIBRARY_DIR)
    path = os.path.realpath(os.path.join(root, *parts))
    if os.path.commonpath([root, path]) != root or not os.path.isfile(path):
        raise HTTPError(404, "File not found")
    return path


def get_book(book_id):
    row = db.one("SELECT * FROM books WHERE id=? AND missing=0", (book_id,))
    if not row:
        raise HTTPError(404, "Book not found")
    return row


def collection_json(c):
    ids = [r["book_id"] for r in db.query(
        "SELECT book_id FROM collection_books WHERE collection_id=? ORDER BY position, added_at", (c["id"],))]
    return {"id": c["id"], "name": c["name"], "description": c["description"], "bookIds": ids,
            "createdAt": c["created_at"], "updatedAt": c["updated_at"]}


def own_collection(cid, uid):
    c = db.one("SELECT * FROM collections WHERE id=? AND user_id=?", (cid, uid))
    if not c:
        raise HTTPError(404, "Collection not found")
    return c


def request_json(r):
    return {"id": r["id"], "title": r["title"], "author": r["author"], "notes": r["notes"], "status": r["status"],
            "adminNote": r["admin_note"], "createdAt": r["created_at"], "updatedAt": r["updated_at"],
            "username": r["username"] if "username" in r.keys() else None}


# --- routes: auth & users -------------------------------------------------------

@route("GET", "/api/health", auth=False)
def health(h, user, body, q):
    return {"ok": True, "name": "Earshot", "version": "1.1"}


@route("POST", "/api/login", auth=False)
def login(h, user, body, q):
    if not _login_slots.acquire(blocking=False):
        raise HTTPError(429, "Too many concurrent login attempts")
    try:
        now = time.monotonic()
        with _login_lock:
            while _login_attempts and _login_attempts[0] <= now - 60:
                _login_attempts.popleft()
            if len(_login_attempts) >= 60:
                raise HTTPError(429, "Too many login attempts")
            _login_attempts.append(now)
        u = db.check_login(str(body.get("username", "")), str(body.get("password", "")))
    finally:
        _login_slots.release()
    if not u:
        time.sleep(1)
        raise HTTPError(401, "Wrong username or password")
    return {"token": db.issue_token(u["id"]), "user": user_json(u)}


@route("POST", "/api/logout")
def logout(h, user, body, q):
    db.revoke_token(h.token)
    return {"ok": True}


@route("GET", "/api/me")
def me(h, user, body, q):
    return user_json(user)


@route("POST", "/api/me/password")
def change_password(h, user, body, q):
    if not db.check_login(user["username"], str(body.get("currentPassword", ""))):
        raise HTTPError(400, "Current password is wrong")
    new = str(body.get("newPassword", ""))
    if len(new) < 12:
        raise HTTPError(400, "New password must be at least 12 characters")
    db.set_password(user["id"], new)
    return {"token": db.issue_token(user["id"])}


@route("DELETE", "/api/me")
def delete_me(h, user, body, q):
    """Self-service account deletion (App Store guideline 5.1.1(v)). Requires the current password."""
    if not db.check_login(user["username"], str(body.get("password", ""))):
        time.sleep(1)
        raise HTTPError(400, "Password is wrong")
    try:
        db.delete_own_account(user["id"])
    except ValueError:
        raise HTTPError(409, "You're the only administrator. Make another user an administrator first.")
    return {"ok": True}


@route("GET", "/api/users", admin=True)
def list_users(h, user, body, q):
    return [user_json(u) for u in db.query("SELECT * FROM users ORDER BY username")]


@route("POST", "/api/users", admin=True)
def create_user(h, user, body, q):
    name, pw = str(body.get("username", "")).strip(), str(body.get("password", ""))
    if not name or len(pw) < 12:
        raise HTTPError(400, "Username required and password must be at least 12 characters")
    if db.one("SELECT id FROM users WHERE username=?", (name,)):
        raise HTTPError(409, "That username is taken")
    uid = db.create_user(name, pw, bool(body.get("isAdmin")))
    return user_json(db.one("SELECT * FROM users WHERE id=?", (uid,)))


@route("DELETE", "/api/users/{uid}", admin=True)
def delete_user(h, user, body, q, uid):
    if int(uid) == user["id"]:
        raise HTTPError(400, "You can't delete yourself")
    db.execute("DELETE FROM users WHERE id=?", (int(uid),))
    return {"ok": True}


@route("POST", "/api/users/{uid}/password", admin=True)
def reset_password(h, user, body, q, uid):
    pw = str(body.get("password", ""))
    if len(pw) < 12:
        raise HTTPError(400, "Password must be at least 12 characters")
    db.set_password(int(uid), pw)
    return {"ok": True}


# --- routes: library -----------------------------------------------------------

SORTS = {
    "title": "title COLLATE NOCASE",
    "author": "json_extract(authors,'$[0]') COLLATE NOCASE",
    "narrator": "json_extract(narrators,'$[0]') COLLATE NOCASE",
    "duration": "duration",
    "added": "added_at",
}


@route("GET", "/api/books")
def list_books(h, user, body, q):
    sort = SORTS.get(q.get("sort", "title"), SORTS["title"])
    order = "DESC" if q.get("order", "asc").lower() == "desc" else "ASC"
    sql, args = "SELECT * FROM books WHERE missing=0", []
    if q.get("q"):
        like = f"%{q['q']}%"
        sql += " AND (title LIKE ? OR authors LIKE ? OR narrators LIKE ? OR series LIKE ?)"
        args += [like] * 4
    sql += f" ORDER BY {sort} {order}, title COLLATE NOCASE ASC"
    favs, prog = user_favs(user["id"]), user_progress(user["id"])
    return [book_summary(r, favs, prog) for r in db.query(sql, args)]


@route("GET", "/api/books/{bid}")
def book(h, user, body, q, bid):
    return book_detail(get_book(bid), user_favs(user["id"]), user_progress(user["id"]), user["id"])


@route("GET", "/api/books/{bid}/cover")
def cover(h, user, body, q, bid):
    row = get_book(bid)
    if not row["cover"]:
        raise HTTPError(404, "No cover")
    path = library_file(row["rel_path"], row["cover"])
    h.send_file(path, mimetypes.guess_type(path)[0] or "image/jpeg", cache=True)


@route("GET", "/api/books/{bid}/tracks/{track}")
def track(h, user, body, q, bid, track):
    row = get_book(bid)
    idx = int(track.split(".")[0])
    tracks = _j(row["tracks"], [])
    if idx < 0 or idx >= len(tracks):
        raise HTTPError(404, "No such track")
    t = tracks[idx]
    path = library_file(row["rel_path"], t["file"])
    h.send_file(path, AUDIO_MIME.get(t["ext"], "application/octet-stream"))


@route("POST", "/api/scan", admin=True)
def rescan(h, user, body, q):
    import threading
    threading.Thread(target=scanner.scan, daemon=True).start()
    return {"started": True}


@route("GET", "/api/scan", admin=True)
def scan_status(h, user, body, q):
    return scanner.last_scan


# --- routes: favorites -----------------------------------------------------------

@route("GET", "/api/favorites")
def favorites(h, user, body, q):
    return sorted(user_favs(user["id"]))


@route("PUT", "/api/favorites/{bid}")
def add_fav(h, user, body, q, bid):
    get_book(bid)
    db.execute("INSERT OR IGNORE INTO favorites (user_id, book_id, created_at) VALUES (?,?,?)",
               (user["id"], bid, time.time()))
    return {"ok": True}


@route("DELETE", "/api/favorites/{bid}")
def del_fav(h, user, body, q, bid):
    db.execute("DELETE FROM favorites WHERE user_id=? AND book_id=?", (user["id"], bid))
    return {"ok": True}


# --- routes: collections -----------------------------------------------------------

@route("GET", "/api/collections")
def collections(h, user, body, q):
    rows = db.query("SELECT * FROM collections WHERE user_id=? ORDER BY name COLLATE NOCASE", (user["id"],))
    return [collection_json(c) for c in rows]


@route("POST", "/api/collections")
def create_collection(h, user, body, q):
    name = str(body.get("name", "")).strip()
    if not name:
        raise HTTPError(400, "Name required")
    now = time.time()
    cid = db.execute("INSERT INTO collections (user_id, name, description, created_at, updated_at) VALUES (?,?,?,?,?)",
                     (user["id"], name, body.get("description"), now, now)).lastrowid
    for i, bid in enumerate(body.get("bookIds") or []):
        db.execute("INSERT OR IGNORE INTO collection_books VALUES (?,?,?,?)", (cid, bid, i, now))
    return collection_json(own_collection(cid, user["id"]))


@route("PATCH", "/api/collections/{cid}")
def update_collection(h, user, body, q, cid):
    c = own_collection(int(cid), user["id"])
    name = str(body.get("name", c["name"])).strip() or c["name"]
    desc = body.get("description", c["description"])
    db.execute("UPDATE collections SET name=?, description=?, updated_at=? WHERE id=?",
               (name, desc, time.time(), c["id"]))
    if isinstance(body.get("bookIds"), list):  # full re-order / replace
        db.execute("DELETE FROM collection_books WHERE collection_id=?", (c["id"],))
        for i, bid in enumerate(body["bookIds"]):
            db.execute("INSERT OR IGNORE INTO collection_books VALUES (?,?,?,?)", (c["id"], bid, i, time.time()))
    return collection_json(own_collection(c["id"], user["id"]))


@route("DELETE", "/api/collections/{cid}")
def delete_collection(h, user, body, q, cid):
    c = own_collection(int(cid), user["id"])
    db.execute("DELETE FROM collections WHERE id=?", (c["id"],))
    return {"ok": True}


@route("PUT", "/api/collections/{cid}/books/{bid}")
def collection_add(h, user, body, q, cid, bid):
    c = own_collection(int(cid), user["id"])
    get_book(bid)
    pos = db.one("SELECT COALESCE(MAX(position),-1)+1 AS p FROM collection_books WHERE collection_id=?", (c["id"],))["p"]
    db.execute("INSERT OR IGNORE INTO collection_books VALUES (?,?,?,?)", (c["id"], bid, pos, time.time()))
    db.execute("UPDATE collections SET updated_at=? WHERE id=?", (time.time(), c["id"]))
    return collection_json(c)


@route("DELETE", "/api/collections/{cid}/books/{bid}")
def collection_remove(h, user, body, q, cid, bid):
    c = own_collection(int(cid), user["id"])
    db.execute("DELETE FROM collection_books WHERE collection_id=? AND book_id=?", (c["id"], bid))
    return collection_json(c)


# --- routes: bookmarks -----------------------------------------------------------

def bookmark_json(b):
    return {"id": b["id"], "bookId": b["book_id"], "position": b["position"], "title": b["title"],
            "note": b["note"], "createdAt": b["created_at"]}


@route("GET", "/api/bookmarks")
def all_bookmarks(h, user, body, q):
    sql, args = "SELECT * FROM bookmarks WHERE user_id=?", [user["id"]]
    if q.get("bookId"):
        sql += " AND book_id=?"
        args.append(q["bookId"])
    return [bookmark_json(b) for b in db.query(sql + " ORDER BY book_id, position", args)]


@route("POST", "/api/bookmarks")
def add_bookmark(h, user, body, q):
    bid = str(body.get("bookId", ""))
    get_book(bid)
    pos = float(body.get("position", 0))
    title = str(body.get("title") or "").strip() or time.strftime("Bookmark")
    bmid = db.execute("INSERT INTO bookmarks (user_id, book_id, position, title, note, created_at) VALUES (?,?,?,?,?,?)",
                      (user["id"], bid, pos, title, body.get("note"), time.time())).lastrowid
    return bookmark_json(db.one("SELECT * FROM bookmarks WHERE id=?", (bmid,)))


@route("PATCH", "/api/bookmarks/{bmid}")
def edit_bookmark(h, user, body, q, bmid):
    b = db.one("SELECT * FROM bookmarks WHERE id=? AND user_id=?", (int(bmid), user["id"]))
    if not b:
        raise HTTPError(404, "Bookmark not found")
    db.execute("UPDATE bookmarks SET title=?, note=?, position=? WHERE id=?",
               (body.get("title", b["title"]), body.get("note", b["note"]),
                float(body.get("position", b["position"])), b["id"]))
    return bookmark_json(db.one("SELECT * FROM bookmarks WHERE id=?", (b["id"],)))


@route("DELETE", "/api/bookmarks/{bmid}")
def delete_bookmark(h, user, body, q, bmid):
    db.execute("DELETE FROM bookmarks WHERE id=? AND user_id=?", (int(bmid), user["id"]))
    return {"ok": True}


# --- routes: progress & listening sessions ------------------------------------------------

@route("GET", "/api/progress")
def all_progress(h, user, body, q):
    return [progress_json(r, with_book=True) for r in db.query("SELECT * FROM progress WHERE user_id=?", (user["id"],))]


@route("PUT", "/api/progress/{bid}")
def set_progress(h, user, body, q, bid):
    updated = float(body.get("updatedAt") or time.time())
    position = float(body.get("position", 0))
    if not math.isfinite(updated) or not math.isfinite(position) or position < 0:
        raise HTTPError(400, "Invalid progress value")
    finished = bool(body.get("finished"))
    dismissed = bool(body.get("dismissed")) and not finished
    with db.transaction() as conn:
        prev = conn.execute("SELECT finished, updated_at FROM progress WHERE user_id=? AND book_id=?",
                            (user["id"], bid)).fetchone()
        cur = conn.execute("""INSERT INTO progress (user_id, book_id, position, finished, updated_at, dismissed)
                              VALUES (?,?,?,?,?,?) ON CONFLICT(user_id, book_id) DO UPDATE SET
                              position=excluded.position, finished=excluded.finished,
                              updated_at=excluded.updated_at, dismissed=excluded.dismissed
                              WHERE progress.updated_at <= excluded.updated_at""",
                           (user["id"], bid, position, int(finished), updated, int(dismissed)))
        applied = cur.rowcount > 0
        if applied and finished and not (prev and prev["finished"]):
            # Each unfinished -> finished transition counts, so a re-listen counts again.
            conn.execute("INSERT INTO completions (user_id, book_id, finished_at) VALUES (?,?,?)",
                         (user["id"], bid, min(updated, time.time())))
    return {"ok": True} if applied else {"ok": True, "stale": True}


@route("DELETE", "/api/completions/{bid}")
def undo_completion(h, user, body, q, bid):
    """Remove the most recent completion of a book ("Mark as not finished")."""
    db.execute("DELETE FROM completions WHERE id=(SELECT id FROM completions WHERE user_id=? AND book_id=? "
               "ORDER BY finished_at DESC, id DESC LIMIT 1)", (user["id"], bid))
    return {"ok": True}


@route("DELETE", "/api/progress/{bid}")
def reset_progress(h, user, body, q, bid):
    db.execute("DELETE FROM progress WHERE user_id=? AND book_id=?", (user["id"], bid))
    return {"ok": True}


@route("POST", "/api/sessions")
def upload_sessions(h, user, body, q):
    rows = []
    for s in body.get("sessions") or []:
        secs = max(0.0, min(float(s.get("seconds", 0)), 24 * 3600))
        if not s.get("id") or secs <= 0:
            continue
        rows.append((str(s["id"]), user["id"], str(s.get("bookId", "")), float(s["startedAt"]), float(s["endedAt"]),
                     secs, s.get("startPosition"), s.get("endPosition"), s.get("device")))
    if rows:
        db.executemany("""INSERT INTO listening_sessions (id, user_id, book_id, started_at, ended_at, seconds,
                          start_position, end_position, device) VALUES (?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(id) DO UPDATE SET ended_at=excluded.ended_at, seconds=excluded.seconds,
                          end_position=excluded.end_position WHERE listening_sessions.user_id=excluded.user_id""", rows)
    return {"saved": len(rows)}


def _tz(q):
    minutes = int(q.get("tzOffset", 0))  # minutes east of UTC
    if not -14 * 60 <= minutes <= 14 * 60:
        raise HTTPError(400, "Invalid tzOffset")
    return timezone(timedelta(minutes=minutes))


@route("GET", "/api/sessions")
def session_history(h, user, body, q):
    """Listening sessions newest first, optionally limited to a local year and month (1-12)."""
    tz = _tz(q)
    sql = ("SELECT s.id, s.book_id, s.started_at, s.ended_at, s.seconds, b.title FROM listening_sessions s "
           "LEFT JOIN books b ON b.id=s.book_id WHERE s.user_id=?")
    args = [user["id"]]
    if q.get("year"):
        year = int(q["year"])
        month = int(q["month"]) if q.get("month") else None
        if not 1970 <= year <= 9999 or (month is not None and not 1 <= month <= 12):
            raise HTTPError(400, "Invalid year or month")
        start = datetime(year, month or 1, 1, tzinfo=tz)
        if month is None or month == 12:
            end = datetime(year + 1, 1, 1, tzinfo=tz)
        else:
            end = datetime(year, month + 1, 1, tzinfo=tz)
        sql += " AND s.started_at>=? AND s.started_at<?"
        args += [start.timestamp(), end.timestamp()]
    rows = db.query(sql + " ORDER BY s.started_at DESC LIMIT 5000", args)
    return [{"id": s["id"], "bookId": s["book_id"], "title": s["title"], "startedAt": s["started_at"],
             "endedAt": s["ended_at"], "seconds": s["seconds"]} for s in rows]


@route("GET", "/api/stats")
def stats(h, user, body, q):
    tz = _tz(q)
    days = max(7, min(int(q.get("days", 30)), 366))
    sessions = db.query("SELECT s.*, b.title FROM listening_sessions s LEFT JOIN books b ON b.id=s.book_id "
                        "WHERE s.user_id=? ORDER BY s.started_at", (user["id"],))
    today = datetime.now(tz).date()
    by_day, by_hour, by_weekday, by_book = {}, [0.0] * 24, [0.0] * 7, {}
    total = 0.0
    for s in sessions:
        start = datetime.fromtimestamp(s["started_at"], tz)
        total += s["seconds"]
        key = start.date().isoformat()
        by_day[key] = by_day.get(key, 0) + s["seconds"]
        by_hour[start.hour] += s["seconds"]
        by_weekday[start.weekday()] += s["seconds"]  # 0 = Monday
        b = by_book.setdefault(s["book_id"], {"bookId": s["book_id"], "title": s["title"] or "Unknown", "seconds": 0.0,
                                              "lastListened": 0})
        b["seconds"] += s["seconds"]
        b["lastListened"] = max(b["lastListened"], s["ended_at"])

    def window(n):
        return sum(by_day.get((today - timedelta(days=i)).isoformat(), 0) for i in range(n))

    streak, d = 0, today
    if by_day.get(d.isoformat(), 0) == 0:
        d -= timedelta(days=1)  # today not started yet doesn't break the streak
    while by_day.get(d.isoformat(), 0) > 0:
        streak += 1
        d -= timedelta(days=1)

    finished = db.one("SELECT COUNT(*) AS n FROM progress WHERE user_id=? AND finished=1", (user["id"],))["n"]

    completions = db.query("SELECT c.book_id, c.finished_at, b.title, b.authors FROM completions c "
                           "LEFT JOIN books b ON b.id=c.book_id WHERE c.user_id=? ORDER BY c.finished_at DESC",
                           (user["id"],))
    completion_dates = [datetime.fromtimestamp(c["finished_at"], tz).date() for c in completions]

    def completed_since(n):  # calendar days including today, like the listening windows
        first = today - timedelta(days=n - 1)
        return sum(1 for d in completion_dates if first <= d <= today)

    by_year = {}
    for d in completion_dates:
        by_year[d.year] = by_year.get(d.year, 0) + 1
    session_years = sorted({datetime.fromtimestamp(s["started_at"], tz).year for s in sessions}, reverse=True)
    return {
        "totalSeconds": total,
        "todaySeconds": window(1),
        "last7Seconds": window(7),
        "last30Seconds": window(30),
        "sessionCount": len(sessions),
        "daysListened": len(by_day),
        "currentStreak": streak,
        "booksFinished": finished,
        "byDay": [{"date": (today - timedelta(days=i)).isoformat(),
                   "seconds": by_day.get((today - timedelta(days=i)).isoformat(), 0)} for i in range(days - 1, -1, -1)],
        "byHour": by_hour,
        "byWeekday": by_weekday,
        "topBooks": sorted(by_book.values(), key=lambda b: -b["seconds"])[:20],
        "recentSessions": [{"id": s["id"], "bookId": s["book_id"], "title": s["title"], "startedAt": s["started_at"],
                            "endedAt": s["ended_at"], "seconds": s["seconds"]} for s in reversed(sessions[-50:])],
        "completedLast7": completed_since(7),
        "completedLast30": completed_since(30),
        "completedLast365": completed_since(365),
        "completedThisYear": by_year.get(today.year, 0),
        "completedByYear": [{"year": y, "count": by_year[y]} for y in sorted(by_year, reverse=True)],
        "completions": [{"bookId": c["book_id"], "title": c["title"] or "Unknown book",
                         "authors": _j(c["authors"], []), "finishedAt": c["finished_at"]} for c in completions],
        "sessionYears": session_years,
    }


# --- routes: recommendations --------------------------------------------------------

@route("GET", "/api/capabilities")
def capabilities(h, user, body, q):
    """Optional features this server offers, so the app can show or hide them."""
    return {"recommendations": True, "ask": ai.enabled(), "bookLookup": config.BOOK_LOOKUP != "none",
            "seriesCatalog": seriescatalog.enabled()}


@route("GET", "/api/recommendations")
def recommendations(h, user, body, q):
    return recommend.shelf(user["id"])


@route("POST", "/api/recommendations/ask")
def ask_recommendations(h, user, body, q):
    if not ai.enabled():
        raise HTTPError(503, "Recommendations are off on this server")
    try:
        return recommend.ask(user["id"], body.get("prompt"), body.get("history"),
                             body.get("seenBookIds"), body.get("seenTitles"))
    except recommend.RateLimited:
        raise HTTPError(429, "You've asked a lot this hour. Try again a little later.") from None
    except recommend.BadPrompt as e:
        raise HTTPError(400, str(e)) from None


@route("POST", "/api/recommendations/{bid}/dismiss")
def dismiss_recommendation(h, user, body, q, bid):
    get_book(bid)
    recommend.dismiss(user["id"], bid)
    return {"ok": True}


@route("DELETE", "/api/recommendations/{bid}/dismiss")
def undismiss_recommendation(h, user, body, q, bid):
    recommend.undismiss(user["id"], bid)
    return {"ok": True}


# --- routes: book requests -----------------------------------------------------------

@route("GET", "/api/requests")
def list_requests(h, user, body, q):
    sql = "SELECT r.*, u.username FROM book_requests r JOIN users u ON u.id=r.user_id"
    if user["is_admin"] and q.get("all") == "1":
        rows = db.query(sql + " ORDER BY r.created_at DESC")
    else:
        rows = db.query(sql + " WHERE r.user_id=? ORDER BY r.created_at DESC", (user["id"],))
    return [request_json(r) for r in rows]


def _insert_request(user, title, author, notes):
    now = time.time()
    rid = db.execute("INSERT INTO book_requests (user_id, title, author, notes, created_at, updated_at) "
                     "VALUES (?,?,?,?,?,?)", (user["id"], title, author, notes, now, now)).lastrowid
    notify.book_requested(user["username"], title, author, notes)
    r = db.one("SELECT r.*, u.username FROM book_requests r JOIN users u ON u.id=r.user_id WHERE r.id=?", (rid,))
    return request_json(r)


@route("POST", "/api/requests")
def create_request(h, user, body, q):
    title = str(body.get("title", "")).strip()
    if not title:
        raise HTTPError(400, "Title required")
    author = (str(body.get("author") or "").strip()) or None
    notes = (str(body.get("notes") or "").strip()) or None
    return _insert_request(user, title, author, notes)


# --- routes: complete series ---------------------------------------------------------

@route("GET", "/api/series/catalog")
def series_catalog(h, user, body, q):
    """Every numbered book in a library series, owned or not (when SERIES_LOOKUP is on)."""
    name = str(q.get("name") or "").strip()
    if not name or len(name) > 200:
        raise HTTPError(400, "Series name required")
    return seriescatalog.series_view(name, user["id"])


@route("POST", "/api/series/request")
def request_series_book(h, user, body, q):
    """Request a missing book of a series. Title, author and position come from the server's catalogue, not the app."""
    if not seriescatalog.enabled():
        raise HTTPError(503, "Series lists are off on this server")
    name, asin = str(body.get("series") or "").strip(), str(body.get("asin") or "").strip().upper()
    if not name or len(name) > 200 or not seriescatalog.ASIN.match(asin):
        raise HTTPError(400, "Series and book required")
    m = seriescatalog.member(name, asin)
    if not m:
        raise HTTPError(404, "That book isn't in this series' list")
    view = seriescatalog.series_view(name, user["id"])
    entry = next((x for x in view["members"] if x["asin"] == asin), None)
    if entry and entry["bookId"]:
        raise HTTPError(409, "That book is already in the library")
    marker = f"Audible ASIN {asin}"
    existing = db.one("SELECT r.*, u.username FROM book_requests r JOIN users u ON u.id=r.user_id "
                      "WHERE r.user_id=? AND r.status IN ('pending','approved') AND r.notes LIKE ?",
                      (user["id"], f"%{marker}%"))
    if existing:
        return request_json(existing)
    notes = f"Book {m['position']} of {m['seriesTitle']}. {marker}. Requested from the series page."
    return _insert_request(user, m["title"], (m["authors"] or [None])[0], notes)


@route("PATCH", "/api/requests/{rid}", admin=True)
def update_request(h, user, body, q, rid):
    status = body.get("status")
    if status not in (None, "pending", "approved", "added", "declined"):
        raise HTTPError(400, "Bad status")
    r = db.one("SELECT * FROM book_requests WHERE id=?", (int(rid),))
    if not r:
        raise HTTPError(404, "Request not found")
    db.execute("UPDATE book_requests SET status=?, admin_note=?, updated_at=? WHERE id=?",
               (status or r["status"], body.get("adminNote", r["admin_note"]), time.time(), r["id"]))
    r = db.one("SELECT r.*, u.username FROM book_requests r JOIN users u ON u.id=r.user_id WHERE r.id=?", (r["id"],))
    return request_json(r)


@route("DELETE", "/api/requests/{rid}")
def delete_request(h, user, body, q, rid):
    if user["is_admin"]:
        db.execute("DELETE FROM book_requests WHERE id=?", (int(rid),))
    else:
        db.execute("DELETE FROM book_requests WHERE id=? AND user_id=?", (int(rid), user["id"]))
    return {"ok": True}


@route("GET", "/api/notifications", admin=True)
def notification_channels(h, user, body, q):
    return notify.channels()


# --- HTTP plumbing --------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "Earshot"
    sys_version = ""

    def version_string(self):
        return self.server_version
    protocol_version = "HTTP/1.1"
    token = None

    def setup(self):
        self.request.settimeout(config.HTTP_TIMEOUT_SECONDS)
        super().setup()

    def log_message(self, fmt, *args):
        if os.environ.get("ACCESS_LOG"):
            print("HTTP request event", flush=True)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def _send_json(self, status, obj):
        data = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_file(self, path, ctype, cache=False):
        try:
            size = os.path.getsize(path)
        except OSError:
            raise HTTPError(404, "File missing on disk")
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        status = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
            if m:
                if m.group(1) == "" and m.group(2):            # suffix range: last N bytes
                    start = max(0, size - int(m.group(2)))
                else:
                    start = int(m.group(1) or 0)
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "private, max-age=86400" if cache else "private, no-transform")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            try:
                while remaining > 0:
                    chunk = f.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True  # player cancelled the request

    def _dispatch(self):
        parsed = urlparse(self.path)
        q = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
        method = "GET" if self.command == "HEAD" else self.command
        try:
            auth = self.headers.get("Authorization", "")
            self.token = auth[7:].strip() if auth.lower().startswith("bearer ") else (q.get("token") if config.ALLOW_QUERY_TOKEN else None)
            body = {}
            if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
                self.close_connection = True
                raise HTTPError(400, "Unsupported request framing")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self.close_connection = True
                raise HTTPError(400, "Invalid Content-Length")
            if n < 0 or n > 4 * 1024 * 1024:
                self.close_connection = True
                raise HTTPError(413 if n > 0 else 400, "Invalid request size")
            if n:
                raw = self.rfile.read(n)
                try:
                    body = json.loads(raw or b"{}")
                    if not isinstance(body, dict):
                        raise HTTPError(400, "Body must be a JSON object")
                except ValueError:
                    raise HTTPError(400, "Body must be JSON")
            path_matched = False
            for m, rx, fn, need_auth, need_admin in ROUTES:
                match = rx.match(parsed.path)
                if not match:
                    continue
                path_matched = True
                if m != method:
                    continue
                user = None
                if need_auth:
                    user = db.user_for_token(self.token)
                    if not user:
                        raise HTTPError(401, "Not signed in")
                    if need_admin and not user["is_admin"]:
                        raise HTTPError(403, "Admins only")
                result = fn(self, user, body, q, **match.groupdict())
                if result is not None:
                    self._send_json(200, result)
                return
            raise HTTPError(405 if path_matched else 404, "Not found")
        except HTTPError as e:
            self._send_json(e.status, {"error": e.message})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except (ValueError, TypeError, OverflowError):
            self._send_json(400, {"error": "Invalid request value"})
        except Exception as e:  # noqa: BLE001
            print(f"HTTP handler error: {type(e).__name__}", flush=True)
            self._send_json(500, {"error": "Internal server error"})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _dispatch


class BoundedHTTPServer(ThreadingHTTPServer):
    """Cap concurrent connections; reserve capacity for the scanner and workers."""
    def __init__(self, address, handler, max_connections=64):
        self._slots = threading.BoundedSemaphore(max_connections)
        super().__init__(address, handler)

    def handle_error(self, request, client_address):
        # socketserver calls this for failures outside dispatch, including
        # request parsing, response headers and final socket flush.
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            print("HTTP client disconnected", flush=True)
            return
        super().handle_error(request, client_address)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 0\r\nRetry-After: 1\r\n\r\n")
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def serve():
    httpd = BoundedHTTPServer((config.HOST, config.PORT), Handler)
    httpd.daemon_threads = True
    print(f"Earshot listening on http://{config.HOST}:{config.PORT}  library={config.LIBRARY_DIR}", flush=True)
    httpd.serve_forever()
