"""Database file and directory permission regression tests on disposable SQLite databases (Linux/POSIX)."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from earshot import config, db, __main__ as entry


class DatabasePermissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"
        self.addCleanup(self.close_db)
        self.settings = patch.multiple(config, DATA_DIR=str(self.data),
                                       ADMIN_PASSWORD="test-only-long-password")
        self.settings.start()
        self.addCleanup(self.settings.stop)

    def close_db(self):
        conn = getattr(db._local, "conn", None)
        if conn is not None:
            conn.close()
            del db._local.conn

    def test_new_database_and_sidecars_under_ordinary_umask(self):
        previous = os.umask(0o022)
        try:
            db.init()
            self.assertEqual(stat.S_IMODE(self.data.stat().st_mode), 0o700)
            for suffix in ("", "-wal", "-shm"):
                p = self.data / ("earshot.db" + suffix)
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
                self.assertEqual(p.stat().st_uid, os.geteuid())
                self.assertEqual(p.stat().st_gid, os.getegid())
            self.assertEqual(db.one("PRAGMA integrity_check")[0], "ok")
        finally:
            os.umask(previous)

    def test_existing_database_preserved(self):
        db.init()
        uid = db.one("SELECT id FROM users")[0]
        self.close_db()
        db.init()
        self.assertEqual(db.one("SELECT id FROM users")[0], uid)

    def test_reject_insecure_existing_database_without_changing_it(self):
        self.data.mkdir(mode=0o700)
        p = self.data / "earshot.db"
        p.write_bytes(b"legacy")
        p.chmod(0o644)
        with self.assertRaises(RuntimeError):
            db.connect()
        self.assertEqual(p.read_bytes(), b"legacy")
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o644)

    def test_reject_symlink(self):
        self.data.mkdir(mode=0o700)
        outside = Path(self.tmp.name) / "outside"
        outside.write_bytes(b"unchanged")
        outside.chmod(0o600)
        (self.data / "earshot.db").symlink_to(outside)
        with self.assertRaises(RuntimeError):
            db.connect()
        self.assertEqual(outside.read_bytes(), b"unchanged")

    def test_reject_insecure_sidecar(self):
        self.data.mkdir(mode=0o700)
        p = self.data / "earshot.db"
        p.touch(mode=0o600)
        wal = self.data / "earshot.db-wal"
        wal.touch(mode=0o644)
        wal.chmod(0o644)
        with self.assertRaises(RuntimeError):
            db.connect()

    def test_reject_insecure_directory(self):
        self.data.mkdir(mode=0o755)
        self.data.chmod(0o755)
        with self.assertRaises(RuntimeError):
            db.connect()

    def test_entry_point_sets_umask_before_initialization(self):
        previous = os.umask(0o022)
        def check():
            current = os.umask(0o077)
            self.assertEqual(current, 0o077)
        try:
            with patch.object(entry.db, "init", side_effect=check), \
                 patch.object(entry.scanner, "start_background_scanner", side_effect=check), \
                 patch.object(entry.api, "serve", side_effect=check):
                entry.main()
        finally:
            os.umask(previous)
