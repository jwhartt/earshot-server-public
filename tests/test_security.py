import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from earshot.api import Handler

class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_health(self):
        self.assertEqual(self.request("GET", "/api/health")[0], 200)

    def test_non_object_json(self):
        self.assertEqual(self.request("POST", "/api/login", "[]")[0], 400)

    def test_oversize(self):
        self.assertEqual(self.request("POST", "/api/login", b"", {"Content-Length": "4194305"})[0], 413)

    def test_invalid_length(self):
        self.assertEqual(self.request("POST", "/api/login", b"", {"Content-Length": "abc"})[0], 400)
