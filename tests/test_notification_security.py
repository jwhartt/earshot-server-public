import hashlib
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

from earshot import notify, scanner


class NotificationTests(unittest.TestCase):
    def test_reject_unsafe_urls(self):
        for url in ("file:///etc/passwd", "http://example.org/topic",
                    "ftp://example.org/topic", "https://user:pass@example.org/topic",
                    "https://example.org:99999/topic", "https://example.org/topic#fragment",
                    "https://example.org\\evil/topic", "https://example.org/\n"):
            with self.subTest(url=url), patch.object(notify.urllib.request, "build_opener") as build:
                with self.assertRaises(ValueError):
                    notify._post_https(url, b"test", {})
                build.assert_not_called()

    def test_expected_host(self):
        with self.assertRaises(ValueError):
            notify._https_url("https://example.org/topic", "api.twilio.com")
        with self.assertRaises(ValueError):
            notify._https_url("https://api.twilio.com:8443/topic", "api.twilio.com")

    def test_https_post(self):
        with patch.object(notify.urllib.request, "build_opener") as build:
            opener = build.return_value
            opener.open.return_value.__enter__.return_value.status = 200
            notify._post_https("https://example.org/topic", b"test", {"Authorization": "Bearer test"})
            request = opener.open.call_args.args[0]
            self.assertEqual(request.full_url, "https://example.org/topic")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.data, b"test")

    def test_redirect_refused(self):
        request = urllib.request.Request("https://example.org/topic")
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code), self.assertRaises(urllib.error.HTTPError):
                notify._NoRedirect().redirect_request(request, None, code, "", {}, "https://other.example/topic")


class ScannerCompatibilityTests(unittest.TestCase):
    def test_legacy_book_id(self):
        path = "Author/Book"
        self.assertEqual(scanner.book_id_for(path), hashlib.sha1(path.encode(), usedforsecurity=False).hexdigest()[:16])

    def test_signature_changes_with_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "book.mp3"
            media.write_bytes(b"test")
            first = scanner._signature(tmp, [str(media)])
            self.assertEqual(len(first), 64)
            self.assertEqual(first, scanner._signature(tmp, [str(media)]))
            media.write_bytes(b"changed")
            self.assertNotEqual(first, scanner._signature(tmp, [str(media)]))
