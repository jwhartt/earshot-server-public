"""Regression checks for client disconnect classification."""
import contextlib
import io
import unittest
from socketserver import BaseServer
from unittest.mock import patch

from earshot import api


class DisconnectTests(unittest.TestCase):
    def setUp(self):
        self.server = api.BoundedHTTPServer(("127.0.0.1", 0), api.Handler)
        self.addCleanup(self.server.server_close)

    def test_expected_disconnects_do_not_emit_traceback(self):
        for kind in (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            with self.subTest(kind=kind), patch.object(BaseServer, "handle_error") as fallback:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    try:
                        raise kind("synthetic disconnect")
                    except kind:
                        self.server.handle_error(None, ("127.0.0.1", 0))
                fallback.assert_not_called()
                self.assertEqual(output.getvalue().strip(), "HTTP client disconnected")

    def test_unexpected_errors_still_reach_default_handler(self):
        with patch.object(BaseServer, "handle_error") as fallback:
            try:
                raise RuntimeError("synthetic unexpected error")
            except RuntimeError:
                self.server.handle_error(None, ("127.0.0.1", 0))
            fallback.assert_called_once_with(None, ("127.0.0.1", 0))

    def test_worker_slot_released_after_disconnect(self):
        self.assertTrue(self.server._slots.acquire(False))
        with patch.object(api.ThreadingHTTPServer, "process_request_thread",
                          side_effect=ConnectionResetError):
            with self.assertRaises(ConnectionResetError):
                self.server.process_request_thread(None, ("127.0.0.1", 0))
        for _ in range(64):
            self.assertTrue(self.server._slots.acquire(False))
        self.assertFalse(self.server._slots.acquire(False))
        for _ in range(64):
            self.server._slots.release()
