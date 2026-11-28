import io
import unittest
import urllib.parse
from unittest.mock import patch
from earshot import config, notify


class PushoverTests(unittest.TestCase):
    def setUp(self):
        p = patch.multiple(config, PUSHOVER_TOKEN="A"*30,
                           PUSHOVER_USER="B"*30, PUSHOVER_DEVICE=None)
        p.start()
        self.addCleanup(p.stop)

    def test_disabled(self):
        with patch.object(config, "PUSHOVER_USER", None), patch.object(notify, "_post_https") as post:
            notify._pushover("title", "message")
            post.assert_not_called()
            self.assertFalse(notify.channels()["pushover"])

    def test_form_and_device(self):
        with patch.object(config, "PUSHOVER_DEVICE", "phone"), patch.object(notify, "_post_https") as post:
            notify._pushover("T"*300, "é"*1100)
            url, data, headers = post.call_args.args
            fields = urllib.parse.parse_qs(data.decode("ascii"))
            self.assertEqual(url, "https://api.pushover.net/1/messages.json")
            self.assertEqual(fields["token"], ["A"*30])
            self.assertEqual(fields["user"], ["B"*30])
            self.assertEqual(fields["device"], ["phone"])
            self.assertEqual(len(fields["title"][0]), 250)
            self.assertEqual(len(fields["message"][0]), 1024)
            self.assertEqual(headers["Content-Type"], "application/x-www-form-urlencoded")
            self.assertEqual(post.call_args.kwargs, {"expected_host":"api.pushover.net","require_json_success":True})
            self.assertTrue(notify.channels()["pushover"])

    def test_invalid_keys(self):
        with patch.object(config, "PUSHOVER_TOKEN", "invalid"), patch.object(notify, "_post_https") as post:
            with self.assertRaises(ValueError):
                notify._pushover("title", "message")
            post.assert_not_called()

    def test_acknowledgment(self):
        for payload, succeeds in [(b'{"status":1}', True), (b'{"status":0}', False),
                                  (b'{"status":true}', False), (b'not json', False),
                                  (b'[]', False), (b'x'*65537, False)]:
            with self.subTest(payload=payload[:30]), patch.object(notify.urllib.request, "build_opener") as build:
                response = build.return_value.open.return_value.__enter__.return_value
                response.status = 200
                response.read.side_effect = io.BytesIO(payload).read
                if succeeds:
                    notify._pushover("title", "message")
                else:
                    with self.assertRaises(RuntimeError):
                        notify._pushover("title", "message")

    def test_book_request_dispatch_and_provider_independence(self):
        with patch.object(notify, "_enqueue") as enqueue, patch.object(notify, "_email", side_effect=RuntimeError), patch.object(notify, "_twilio"), patch.object(notify, "_ntfy"), patch.object(notify, "_pushover") as push:
            notify.book_requested("reader", "Example", "Author", "notes")
            enqueue.call_args.args[0]()
            self.assertIn("Example", push.call_args.args[0])
            self.assertIn("reader", push.call_args.args[1])
