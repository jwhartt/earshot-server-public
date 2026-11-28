import tempfile
import unittest
import time
from pathlib import Path
from unittest.mock import patch
from earshot import config, db, api, scanner

class AuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = patch.multiple(config, DATA_DIR=self.tmp.name, ADMIN_PASSWORD="test-only-long-password", TOKEN_TTL_SECONDS=60,
                                    TOKEN_MAX_AGE_SECONDS=600)
        self.p.start()
        self.addCleanup(self.p.stop)
        self.addCleanup(self.close_db)
        db.init()
        self.uid = db.one("SELECT id FROM users")["id"]

    def close_db(self):
        db.connect().close()
        del db._local.conn

    def test_token_storage_and_revocation(self):
        token = db.issue_token(self.uid)
        self.assertIsNotNone(db.user_for_token(token))
        self.assertEqual(db.one("SELECT token FROM tokens")["token"], db.token_digest(token))
        db.revoke_token(token)
        self.assertIsNone(db.user_for_token(token))

    def test_expired_when_idle(self):
        token = db.issue_token(self.uid)
        db.execute("UPDATE tokens SET last_used=?", (time.time()-61,))
        self.assertIsNone(db.user_for_token(token))

    def test_use_renews_session(self):
        token = db.issue_token(self.uid)
        # Older than the idle window, but used recently: still valid, and use refreshes it.
        db.execute("UPDATE tokens SET created_at=?, last_used=?", (time.time()-300, time.time()-90))
        with patch.object(config, "TOKEN_TTL_SECONDS", 120):
            self.assertIsNotNone(db.user_for_token(token))
        self.assertGreater(db.one("SELECT last_used FROM tokens")["last_used"], time.time()-5)

    def test_absolute_max_age(self):
        token = db.issue_token(self.uid)
        db.execute("UPDATE tokens SET created_at=?", (time.time()-601,))
        self.assertIsNone(db.user_for_token(token))

    def test_migration(self):
        now = time.time()
        db.execute("INSERT INTO tokens VALUES (?,?,?,?)", ("legacy-test-token", self.uid, now, now))
        db.init()
        self.assertIsNotNone(db.user_for_token("legacy-test-token"))
        self.assertEqual(db.one("SELECT token FROM tokens")["token"], db.token_digest("legacy-test-token"))

    def test_password_change_revokes(self):
        token = db.issue_token(self.uid)
        db.set_password(self.uid, "new-test-password")
        self.assertIsNone(db.user_for_token(token))

class LibraryTests(unittest.TestCase):
    def test_containment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "library"
            root.mkdir()
            outside = Path(tmp) / "private.mp3"
            outside.write_bytes(b"test")
            (root / "link.mp3").symlink_to(outside)
            (root / "safe.mp3").write_bytes(b"test")
            with patch.object(config, "LIBRARY_DIR", str(root)):
                self.assertEqual(api.library_file("safe.mp3"), str(root / "safe.mp3"))
                with self.assertRaises(api.HTTPError):
                    api.library_file("link.mp3")
                with self.assertRaises(api.HTTPError):
                    api.library_file("../private.mp3")
                self.assertEqual(scanner.discover(str(root)), [(str(root), [str(root / "safe.mp3")])])
