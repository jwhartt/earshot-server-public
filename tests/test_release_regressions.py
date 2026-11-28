import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from earshot import api, config, db, scanner, notify
from http.client import HTTPConnection
import threading


class ReleaseRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch = patch.multiple(config, DATA_DIR=self.tmp.name,
                                    LIBRARY_DIR=self.tmp.name,
                                    ADMIN_PASSWORD="test-only-long-password")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.close_db)
        db.init()
        self.uid = db.one("SELECT id FROM users")["id"]

    def close_db(self):
        db.connect().close()
        del db._local.conn

    def test_stale_progress_does_not_replace(self):
        user = {"id": self.uid}
        api.set_progress(None, user, {"position": 20, "updatedAt": 200}, {}, "book")
        result = api.set_progress(None, user, {"position": 10, "updatedAt": 100}, {}, "book")
        self.assertTrue(result["stale"])
        self.assertEqual(db.one("SELECT position FROM progress")[0], 20)

    def test_invalid_progress(self):
        for value in (-1, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(api.HTTPError):
                api.set_progress(None, {"id": self.uid}, {"position": value}, {}, "book")

    def test_expired_token_cleanup(self):
        db.issue_token(self.uid)
        db.execute("UPDATE tokens SET last_used=?", (time.time()-config.TOKEN_TTL_SECONDS-1,))
        db.issue_token(self.uid)
        self.assertEqual(db.one("SELECT COUNT(*) FROM tokens")[0], 1)

    def test_token_past_max_age_cleanup(self):
        db.issue_token(self.uid)
        db.execute("UPDATE tokens SET created_at=?", (time.time()-config.TOKEN_MAX_AGE_SECONDS-1,))
        db.issue_token(self.uid)
        self.assertEqual(db.one("SELECT COUNT(*) FROM tokens")[0], 1)

    def test_index_failure_preserves_book(self):
        book = Path(self.tmp.name) / "book"
        book.mkdir()
        media = book / "audio.mp3"
        media.write_bytes(b"sample")
        bid = scanner.book_id_for("book")
        db.execute("INSERT INTO books (id,rel_path,title,added_at,updated_at) VALUES (?,?,?,?,?)",
                   (bid,"book","Test",0,0))
        with patch.object(scanner,"index_book",side_effect=ValueError):
            scanner.scan()
        self.assertEqual(db.one("SELECT missing FROM books WHERE id=?", (bid,))[0], 0)

    def test_incomplete_discovery_preserves_missing_flags(self):
        db.execute("INSERT INTO books (id,rel_path,title,added_at,updated_at) VALUES (?,?,?,?,?)",
                   ("old","old","Test",0,0))
        def incomplete(root,on_error=None):
            on_error(PermissionError())
            return []
        with patch.object(scanner,"discover",side_effect=incomplete):
            scanner.scan()
        self.assertEqual(db.one("SELECT missing FROM books WHERE id='old'")[0],0)

    def test_collection_isolation(self):
        other = db.create_user("other","other-long-password")
        collection = api.create_collection(None,{"id":self.uid},{"name":"private"},{})
        with self.assertRaises(api.HTTPError) as err:
            api.own_collection(collection["id"],other)
        self.assertEqual(err.exception.status,404)

    def test_notification_channel_requires_credentials(self):
        with patch.multiple(config,TWILIO_ACCOUNT_SID="AC"+"0"*32,
                            TWILIO_AUTH_TOKEN=None,TWILIO_FROM="+15550000000",NOTIFY_SMS=["+15550000001"]):
            self.assertFalse(notify.channels()["sms"])


class HTTPReleaseTests(unittest.TestCase):
    def test_server_header(self):
        server=api.BoundedHTTPServer(("127.0.0.1",0),api.Handler)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        conn=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
        try:
            conn.request("GET","/api/health")
            response=conn.getresponse()
            self.assertEqual(response.status,200)
            self.assertEqual(response.getheader("Server"),"Earshot")
            self.assertEqual(response.getheader("X-Content-Type-Options"),"nosniff")
            response.read()
        finally:
            conn.close()
            server.shutdown()
            server.server_close()
            worker.join()

    def test_connection_limit(self):
        server=api.BoundedHTTPServer(("127.0.0.1",0),api.Handler,max_connections=1)
        self.assertTrue(server._slots.acquire(False))
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        conn=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
        try:
            conn.request("GET","/api/health")
            response=conn.getresponse()
            self.assertEqual(response.status,503)
            response.read()
        finally:
            conn.close()
            server._slots.release()
            server.shutdown()
            server.server_close()
            worker.join()
