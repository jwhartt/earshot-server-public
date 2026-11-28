import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("classify_logs", Path(__file__).resolve().parents[1] / "scripts/classify_logs.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class LogClassificationTests(unittest.TestCase):
    def test_legacy_disconnect_is_one_event(self):
        self.assertEqual(module.classify(["Exception occurred during processing of request", "Traceback (most recent call last):", "ConnectionResetError: synthetic"]), (1, 0))

    def test_new_disconnect_and_real_error(self):
        self.assertEqual(module.classify(["HTTP client disconnected", "Notification via pushover failed: HTTPError", "Traceback (most recent call last):", "RuntimeError: synthetic"]), (1, 2))

    def test_truncated_traceback_is_not_ignored(self):
        self.assertEqual(module.classify(["Traceback (most recent call last):"]), (0, 1))
