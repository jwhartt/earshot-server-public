"""SQLite storage. One connection per thread; WAL mode for concurrent readers."""
import hashlib
import hmac
import os
import secrets
import sqlite3
import stat
import threading
import time

from . import config

_local = threading.local()
_write_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    last_used REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    rel_path TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    subtitle TEXT,
    authors TEXT NOT NULL DEFAULT '[]',
    narrators TEXT NOT NULL DEFAULT '[]',
    series TEXT NOT NULL DEFAULT '[]',
    genres TEXT NOT NULL DEFAULT '[]',
    tags TEXT NOT NULL DEFAULT '[]',
    description TEXT,
    publisher TEXT,
    published_year TEXT,
    isbn TEXT,
    asin TEXT,
    language TEXT,
    explicit INTEGER NOT NULL DEFAULT 0,
    abridged INTEGER NOT NULL DEFAULT 0,
    duration REAL NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    chapters TEXT NOT NULL DEFAULT '[]',
    tracks TEXT NOT NULL DEFAULT '[]',
    cover TEXT,
    metadata_raw TEXT,
    signature TEXT,
    added_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    missing INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS probe_cache (
    path TEXT PRIMARY KEY,
    sig TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (user_id, book_id)
);
CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS collection_books (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    added_at REAL NOT NULL,
    PRIMARY KEY (collection_id, book_id)
);
CREATE TABLE IF NOT EXISTS bookmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    position REAL NOT NULL,
    title TEXT NOT NULL,
    note TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS progress (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    position REAL NOT NULL DEFAULT 0,
    finished INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    dismissed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, book_id)
);
CREATE TABLE IF NOT EXISTS completions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    finished_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS listening_sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL,
    seconds REAL NOT NULL,
    start_position REAL,
    end_position REAL,
    device TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user_time ON listening_sessions(user_id, started_at);
CREATE TABLE IF NOT EXISTS recommendation_cache (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS recommendation_dismissals (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    until REAL NOT NULL,
    PRIMARY KEY (user_id, book_id)
);
CREATE TABLE IF NOT EXISTS book_embeddings (
    book_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    vector BLOB NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audible_pacing (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    next_at REAL NOT NULL,
    backoff_until REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_books (
    asin TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    authors TEXT NOT NULL,
    data TEXT NOT NULL,
    title_key TEXT NOT NULL,
    source TEXT NOT NULL,
    fetched_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS catalog_books_title_key ON catalog_books (title_key);
CREATE TABLE IF NOT EXISTS catalog_seed_done (
    step TEXT NOT NULL,
    item TEXT NOT NULL,
    done_at REAL NOT NULL,
    PRIMARY KEY (step, item)
);
CREATE TABLE IF NOT EXISTS catalog_categories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    parent TEXT,
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_embeddings (
    asin TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    vector BLOB NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS series_links (
    library_key TEXT PRIMARY KEY,
    library_name TEXT NOT NULL,
    series_asin TEXT,
    status TEXT NOT NULL,
    checked_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS series_catalog (
    series_asin TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    region TEXT NOT NULL,
    language TEXT NOT NULL,
    members TEXT NOT NULL,
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS book_lookup_cache (
    lookup_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS book_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    author TEXT,
    notes TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    admin_note TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""


def prepare_database():
    """Create the database privately, or reject unsafe existing SQLite files.

    The data directory must be controlled by the operator and application UID.
    This is not protection against concurrent mutation by a privileged host.
    """
    os.makedirs(config.DATA_DIR, mode=0o700, exist_ok=True)
    directory = os.lstat(config.DATA_DIR)
    if not stat.S_ISDIR(directory.st_mode) or stat.S_IMODE(directory.st_mode) != 0o700:
        raise RuntimeError("DATA_DIR must be a real directory with mode 0700")
    path = os.path.join(config.DATA_DIR, "earshot.db")
    # O_EXCL prevents changing an existing database; no symlink following.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            info = os.lstat(path + suffix)
        except FileNotFoundError:
            if suffix:
                continue
            raise
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
                or info.st_nlink != 1):
            raise RuntimeError("SQLite files must be private regular files owned by the application; check database and sidecar permissions")
    return path


def connect():
    conn = getattr(_local, "conn", None)
    if conn is None:
        path = prepare_database()
        conn = sqlite3.connect(path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
    return conn


def query(sql, args=()):
    return connect().execute(sql, args).fetchall()


def one(sql, args=()):
    return connect().execute(sql, args).fetchone()


def execute(sql, args=()):
    with _write_lock:
        conn = connect()
        cur = conn.execute(sql, args)
        conn.commit()
        return cur


class transaction:
    """Serialize a multi-statement write: `with db.transaction() as conn: ...`."""
    def __enter__(self):
        _write_lock.acquire()
        self.conn = connect()
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            _write_lock.release()
        return False


def executemany(sql, rows):
    with _write_lock:
        conn = connect()
        conn.executemany(sql, rows)
        conn.commit()


def init():
    conn = connect()
    conn.executescript(SCHEMA)
    conn.commit()
    migrate(conn)
    # Preserve existing sessions by hashing legacy raw tokens before serving.
    with conn:
        for row in conn.execute("SELECT token FROM tokens").fetchall():
            value = row["token"]
            if not value.startswith("sha256:"):
                conn.execute("UPDATE tokens SET token=? WHERE token=?", (token_digest(value), value))
    purge_expired_tokens()
    if one("SELECT COUNT(*) AS n FROM users")["n"] == 0:
        password = config.ADMIN_PASSWORD
        if not password or len(password) < 12 or password == "change-me-please":
            raise RuntimeError("Set a unique ADMIN_PASSWORD of at least 12 characters before first run")
        create_user(config.ADMIN_USERNAME, password, is_admin=True)
        print("Created initial administrator", flush=True)


COMPLETIONS_TABLE = """CREATE TABLE completions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id TEXT NOT NULL,
    finished_at REAL NOT NULL
)"""


# Ordered by preference: the first timestamp column present in a legacy table is used.
LEGACY_COMPLETION_COPIES = (
    ("finished_at", "INSERT INTO completions (user_id, book_id, finished_at) SELECT user_id, book_id, finished_at "
                    "FROM completions_legacy WHERE user_id IN (SELECT id FROM users)"),
    ("completed_at", "INSERT INTO completions (user_id, book_id, finished_at) SELECT user_id, book_id, completed_at "
                     "FROM completions_legacy WHERE user_id IN (SELECT id FROM users)"),
    ("created_at", "INSERT INTO completions (user_id, book_id, finished_at) SELECT user_id, book_id, created_at "
                   "FROM completions_legacy WHERE user_id IN (SELECT id FROM users)"),
)


def migrate(conn):
    """Additive, idempotent schema changes for databases created by older releases."""
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(progress)")}
    if "dismissed" not in columns:
        with conn:
            conn.execute("ALTER TABLE progress ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0")
    # An early prototype may have left a completions table with another layout.
    # Keep it untouched as completions_legacy and copy what can be mapped. Every statement
    # is a fixed string: no SQL is assembled from values at runtime.
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(completions)")}
    if not {"id", "user_id", "book_id", "finished_at"} <= columns:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='completions_legacy'").fetchone():
            raise RuntimeError("completions has an unexpected layout and completions_legacy already exists; "
                               "resolve manually from a backup before starting")
        with conn:
            conn.execute("DROP INDEX IF EXISTS idx_completions_user_time")
            conn.execute("ALTER TABLE completions RENAME TO completions_legacy")
            conn.execute(COMPLETIONS_TABLE)
            if {"user_id", "book_id"} <= columns:
                for column, statement in LEGACY_COMPLETION_COPIES:
                    if column in columns:
                        conn.execute(statement)
                        break
    with conn:
        conn.execute("CREATE INDEX IF NOT EXISTS idx_completions_user_time ON completions(user_id, finished_at)")


# --- users / auth -----------------------------------------------------------

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 240_000)
    return digest.hex(), salt


def create_user(username, password, is_admin=False):
    h, salt = hash_password(password)
    cur = execute(
        "INSERT INTO users (username, password_hash, salt, is_admin, created_at) VALUES (?,?,?,?,?)",
        (username.strip(), h, salt, 1 if is_admin else 0, time.time()),
    )
    return cur.lastrowid


def set_password(user_id, password):
    h, salt = hash_password(password)
    with _write_lock:
        conn = connect()
        with conn:
            conn.execute("UPDATE users SET password_hash=?, salt=? WHERE id=?", (h, salt, user_id))
            conn.execute("DELETE FROM tokens WHERE user_id=?", (user_id,))


def check_login(username, password):
    row = one("SELECT * FROM users WHERE username=?", (username.strip(),))
    if not row:
        hash_password(password)  # constant-ish time
        return None
    h, _ = hash_password(password, row["salt"])
    if hmac.compare_digest(h, row["password_hash"]):
        return row
    return None


def token_digest(token):
    return "sha256:" + hashlib.sha256(token.encode()).hexdigest()


def revoke_token(token):
    if token:
        execute("DELETE FROM tokens WHERE token=?", (token_digest(token),))


def purge_expired_tokens():
    now = time.time()
    execute("DELETE FROM tokens WHERE last_used<=? OR created_at<=?",
            (now - config.TOKEN_TTL_SECONDS, now - config.TOKEN_MAX_AGE_SECONDS))


def issue_token(user_id):
    purge_expired_tokens()
    token = secrets.token_urlsafe(32)
    now = time.time()
    execute("INSERT INTO tokens (token, user_id, created_at, last_used) VALUES (?,?,?,?)",
            (token_digest(token), user_id, now, now))
    return token


def user_for_token(token):
    if not token:
        return None
    digest = token_digest(token)
    now = time.time()
    # Sliding expiry: valid while used within TOKEN_TTL_SECONDS, never beyond TOKEN_MAX_AGE_SECONDS.
    row = one("SELECT u.* FROM tokens t JOIN users u ON u.id=t.user_id "
              "WHERE t.token=? AND t.last_used>? AND t.created_at>?",
              (digest, now - config.TOKEN_TTL_SECONDS, now - config.TOKEN_MAX_AGE_SECONDS))
    if row:
        # touch at most once a minute to avoid write churn during streaming
        execute("UPDATE tokens SET last_used=? WHERE token=? AND last_used < ?", (now, digest, now - 60))
    return row


def delete_own_account(user_id):
    """Delete a user and all of their data. Refuses to remove the last administrator."""
    with _write_lock:
        conn = connect()
        with conn:
            row = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                return False
            if row["is_admin"]:
                admins = conn.execute("SELECT COUNT(*) AS n FROM users WHERE is_admin=1").fetchone()["n"]
                if admins <= 1:
                    raise ValueError("last administrator")
            conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    return True
