import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from earshot import api, config, db


class ClientFeatureTests(unittest.TestCase):
    """Account deletion, completion history, dismissed progress and session history used by the iOS app."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch = patch.multiple(config, DATA_DIR=self.tmp.name, LIBRARY_DIR=self.tmp.name,
                                    ADMIN_PASSWORD="test-only-long-password")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.close_db)
        db.init()
        self.admin = dict(db.one("SELECT * FROM users"))
        uid = db.create_user("listener", "listener-password-123")
        self.user = dict(db.one("SELECT * FROM users WHERE id=?", (uid,)))
        db.execute("INSERT INTO books (id,rel_path,title,authors,added_at,updated_at) VALUES (?,?,?,?,?,?)",
                   ("b1", "b1", "Treasure Island", '["Robert Louis Stevenson"]', 0, 0))

    def close_db(self):
        db.connect().close()
        del db._local.conn

    def put(self, user, body, bid="b1"):
        return api.set_progress(None, user, body, {}, bid)

    # --- account deletion -------------------------------------------------------
    def test_delete_me_requires_password(self):
        with self.assertRaises(api.HTTPError) as e:
            api.delete_me(None, self.user, {"password": "wrong"}, {})
        self.assertEqual(e.exception.status, 400)
        self.assertIsNotNone(db.one("SELECT id FROM users WHERE id=?", (self.user["id"],)))

    def test_delete_me_removes_user_and_data(self):
        token = db.issue_token(self.user["id"])
        self.put(self.user, {"position": 5, "updatedAt": 10})
        api.delete_me(None, self.user, {"password": "listener-password-123"}, {})
        self.assertIsNone(db.one("SELECT id FROM users WHERE id=?", (self.user["id"],)))
        self.assertIsNone(db.user_for_token(token))
        self.assertEqual(db.one("SELECT COUNT(*) FROM progress")[0], 0)

    def test_last_admin_cannot_delete_self(self):
        with self.assertRaises(api.HTTPError) as e:
            api.delete_me(None, self.admin, {"password": "test-only-long-password"}, {})
        self.assertEqual(e.exception.status, 409)
        db.execute("UPDATE users SET is_admin=1 WHERE id=?", (self.user["id"],))
        api.delete_me(None, self.admin, {"password": "test-only-long-password"}, {})
        self.assertIsNone(db.one("SELECT id FROM users WHERE id=?", (self.admin["id"],)))

    # --- completions ----------------------------------------------------------------
    def test_each_finish_counts_and_undo_removes_latest(self):
        self.put(self.user, {"position": 100, "finished": True, "updatedAt": time.time() - 30})
        self.put(self.user, {"position": 100, "finished": True, "updatedAt": time.time() - 20})  # no transition
        self.put(self.user, {"position": 0, "finished": False, "updatedAt": time.time() - 10})
        self.put(self.user, {"position": 100, "finished": True, "updatedAt": time.time()})      # re-listen
        self.assertEqual(db.one("SELECT COUNT(*) FROM completions")[0], 2)
        stats = api.stats(None, self.user, {}, {})
        self.assertEqual(stats["completedLast7"], 2)
        self.assertEqual(stats["completedThisYear"], 2)
        self.assertEqual(stats["completedByYear"], [{"year": datetime.now(timezone.utc).year, "count": 2}])
        self.assertEqual(stats["completions"][0]["title"], "Treasure Island")
        self.assertEqual(stats["completions"][0]["authors"], ["Robert Louis Stevenson"])
        api.undo_completion(None, self.user, {}, {}, "b1")
        self.assertEqual(db.one("SELECT COUNT(*) FROM completions")[0], 1)

    def test_stale_finish_does_not_count(self):
        self.put(self.user, {"position": 50, "updatedAt": 200})
        self.assertTrue(self.put(self.user, {"position": 100, "finished": True, "updatedAt": 100})["stale"])
        self.assertEqual(db.one("SELECT COUNT(*) FROM completions")[0], 0)

    def test_completions_are_private(self):
        self.put(self.user, {"position": 100, "finished": True})
        self.assertEqual(api.stats(None, self.admin, {}, {})["completions"], [])

    # --- dismissed --------------------------------------------------------------
    def test_dismissed_round_trip_and_cleared_by_play(self):
        self.put(self.user, {"position": 42, "dismissed": True, "updatedAt": 10})
        p = api.all_progress(None, self.user, {}, {})[0]
        self.assertTrue(p["dismissed"])
        self.assertEqual(p["position"], 42)
        self.put(self.user, {"position": 50, "updatedAt": 20})
        self.assertFalse(api.all_progress(None, self.user, {}, {})[0]["dismissed"])

    def test_old_database_gains_dismissed_column(self):
        conn = db.connect()
        conn.execute("ALTER TABLE progress DROP COLUMN dismissed")
        conn.commit()
        db.init()
        self.put(self.user, {"position": 1, "dismissed": True})
        self.assertTrue(api.all_progress(None, self.user, {}, {})[0]["dismissed"])

    def test_legacy_completions_table_is_preserved(self):
        conn = db.connect()
        conn.executescript("DROP TABLE completions; CREATE TABLE completions (user_id INTEGER, book_id TEXT, completed_at REAL);")
        conn.execute("INSERT INTO completions VALUES (?,?,?)", (self.user["id"], "b1", 1234.0))
        conn.commit()
        db.init()
        row = db.one("SELECT user_id, book_id, finished_at FROM completions")
        self.assertEqual(tuple(row), (self.user["id"], "b1", 1234.0))
        legacy = db.one("SELECT COUNT(*) FROM completions_legacy")[0]
        self.assertEqual(legacy, 1)
        db.init()  # second start: already migrated, nothing changes
        self.assertEqual(db.one("SELECT COUNT(*) FROM completions")[0], 1)

    # --- session history -------------------------------------------------------------
    def test_session_history_filters_by_local_month(self):
        tz = timezone(timedelta(hours=-8))
        times = [datetime(2026, 10, 31, 23, 30, tzinfo=tz), datetime(2026, 11, 1, 0, 30, tzinfo=tz),
                 datetime(2026, 11, 20, 12, tzinfo=tz)]
        api.upload_sessions(None, self.user, {"sessions": [
            {"id": f"s{i}", "bookId": "b1", "startedAt": t.timestamp(), "endedAt": t.timestamp() + 600, "seconds": 600}
            for i, t in enumerate(times)]}, {})
        q = {"tzOffset": "-480"}
        self.assertEqual([s["id"] for s in api.session_history(None, self.user, {}, q)], ["s2", "s1", "s0"])
        nov = api.session_history(None, self.user, {}, {**q, "year": "2026", "month": "11"})
        self.assertEqual([s["id"] for s in nov], ["s2", "s1"])
        self.assertEqual(nov[0]["title"], "Treasure Island")
        self.assertEqual(len(api.session_history(None, self.user, {}, {**q, "year": "2026"})), 3)
        self.assertEqual(api.stats(None, self.user, {}, q)["sessionYears"], [2026])
        self.assertEqual(api.session_history(None, self.admin, {}, q), [])

    def test_session_history_rejects_bad_values(self):
        for q in ({"year": "2026", "month": "13"}, {"tzOffset": "100000"}):
            with self.subTest(q=q), self.assertRaises(api.HTTPError):
                api.session_history(None, self.user, {}, q)


if __name__ == "__main__":
    unittest.main()
