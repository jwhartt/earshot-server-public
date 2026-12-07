import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from earshot import audible, config, db

import test_recommendations


class AudibleClientTests(unittest.TestCase):
    setUp_base = test_recommendations.RecommendationTests.setUp
    close_db = test_recommendations.RecommendationTests.close_db

    def setUp(self):
        self.setUp_base()
        p = patch.multiple(config, AUDIBLE_REGION="uk", AUDIBLE_REQUEST_GAP_SECONDS=10.0)
        p.start()
        self.addCleanup(p.stop)
        self.now = 1_000_000.0
        self.slept = []
        t = patch.object(audible.time, "time", side_effect=lambda: self.now)
        t.start()
        self.addCleanup(t.stop)

        def sleep(s):
            self.slept.append(round(s, 3))
            self.now += s
        z = patch.object(audible.time, "sleep", side_effect=sleep)
        z.start()
        self.addCleanup(z.stop)

    def respond(self, body=b"{}", error=None):
        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout):
            self.url, self.headers = req.full_url, dict(req.header_items())
            if error:
                raise error
            return R(body)
        return patch("urllib.request.urlopen", side_effect=urlopen)

    def test_regional_store_and_no_credentials(self):
        with self.respond(json.dumps({"product": {}}).encode()):
            self.assertEqual(audible.get("/1.0/catalog/products/B0POM00001", {"response_groups": "series"}),
                             {"product": {}})
        self.assertEqual(self.url, "https://api.audible.co.uk/1.0/catalog/products/B0POM00001?response_groups=series")
        self.assertNotIn("Authorization", self.headers)
        self.assertNotIn("Cookie", self.headers)

    def test_requests_are_spaced_across_processes(self):
        with self.respond():
            audible.get("/x", {})
            audible.get("/x", {})
            self.now += 4  # some time passes
            audible.get("/x", {})
        self.assertEqual(self.slept, [10.0, 6.0])
        # The next free slot lives in the database, so another process (a docker exec command) waits for it too.
        self.assertEqual(db.one("SELECT next_at FROM audible_pacing")[0], self.now + 10)

    def test_refusal_pauses_every_process(self):
        with self.respond(error=urllib.error.HTTPError("u", 429, "Too Many", {}, None)), \
                self.assertRaises(audible.AudibleUnavailable):
            audible.get("/x", {})
        self.assertTrue(audible.backing_off())
        with self.respond() as urlopen, self.assertRaises(audible.AudibleUnavailable):
            audible.get("/x", {})
        urlopen.assert_not_called()
        self.now += audible.BACKOFF_SECONDS + 1
        self.assertFalse(audible.backing_off())

    def test_bad_answers_raise(self):
        for body in (b"not json", b"[]", b"x" * (audible.MAX_BYTES + 2)):
            with self.respond(body), self.assertRaises(audible.AudibleUnavailable):
                audible.get("/x", {})
        self.assertFalse(audible.backing_off())  # only refusals pause

    def test_parse_product_keeps_audiobooks_only(self):
        book = {"asin": "B0POM00001", "title": "A Princess of Mars", "content_delivery_type": "SinglePartBook",
                "authors": [{"name": "Edgar Rice Burroughs"}], "narrators": [{"name": "Scott Brick"}],
                "series": [{"asin": "B0SERIES01", "title": "Barsoom", "sequence": "1"}], "runtime_length_min": 420,
                "release_date": "2010-01-01", "language": "English", "format_type": "unabridged",
                "merchandising_summary": "<p>John Carter wakes on <b>Mars</b>.</p>"}
        d = audible.parse_product(book)
        self.assertEqual((d["title"], d["authors"], d["narrators"], d["runtimeMin"], d["language"], d["summary"]),
                         ("A Princess of Mars", ["Edgar Rice Burroughs"], ["Scott Brick"], 420, "english",
                          "John Carter wakes on Mars ."))
        self.assertEqual(d["series"], [{"asin": "B0SERIES01", "name": "Barsoom", "sequence": "1"}])
        for bad in ({"asin": "0123456789"}, dict(book, content_delivery_type="BookSeries"), dict(book, asin="x"),
                    dict(book, title="")):
            self.assertIsNone(audible.parse_product(bad))


if __name__ == "__main__":
    unittest.main()
