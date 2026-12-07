import time
import unittest
from unittest.mock import patch

from earshot import api, config, db, notify, seriescatalog
from earshot.api import HTTPError

import test_recommendations

SERIES = "B0SERIES01"

# A stand-in for Audible's catalogue: Barsoom has books 1-3 in the library and 4-6 missing, plus the editions
# Audible lists that must be cleaned out (another store's edition, a print ISBN, an abridged copy, an omnibus,
# a Spanish edition).
CHILDREN = [("B0POM00001", "1"), ("B0GOM00002", "2"), ("B0WOM00003", "3"), ("B0THU00004", "4"),
            ("B0THUUK004", "4"), ("0123456789", "4"), ("B0CHEABR05", "5"), ("B0CHE00005", "5"),
            ("B0OMNI0001", "1-3"), ("B0FUT00006", "6"), ("B0SPA00004", "4")]
DETAILS = {
    "B0POM00001": {"title": "A Princess of Mars", "runtime_length_min": 420},
    "B0GOM00002": {"title": "The Gods of Mars", "runtime_length_min": 480},
    "B0WOM00003": {"title": "The Warlord of Mars", "runtime_length_min": 420},
    "B0THU00004": {"title": "Thuvia, Maid of Mars", "runtime_length_min": 300},
    "B0CHEABR05": {"title": "The Chessmen of Mars", "runtime_length_min": 120, "format_type": "abridged"},
    "B0CHE00005": {"title": "The Chessmen of Mars", "runtime_length_min": 540, "format_type": "unabridged"},
    "B0OMNI0001": {"title": "Barsoom Books 1-3", "runtime_length_min": 1300},
    "B0FUT00006": {"title": "The Master Mind of Mars", "runtime_length_min": 400, "release_date": "2099-01-01"},
    "B0SPA00004": {"title": "Thuvia, doncella de Marte", "runtime_length_min": 300, "language": "spanish"},
}


def fake_audible(book_series=(("B0SERIES01", "Barsoom", "1"), ("B0UNIVERS1", "Burroughs Universe", "")),
                 search_author="Edgar Rice Burroughs"):
    calls = []

    def get(path, params):
        calls.append((path, dict(params)))
        if path == "/1.0/catalog/products" and "title" in params:
            # Title/author search: a near miss first (sequel with a different title), then the real match.
            wanted = params["title"]
            hits = [("B0GOM00002", "The Gods of Mars"), ("B0POM00001", "A Princess of Mars")]
            return {"products": [
                {"asin": a, "title": t, "authors": [{"name": search_author}], "language": "english",
                 "content_delivery_type": "SinglePartBook",
                 "series": [{"asin": x, "title": n, "sequence": q} for x, n, q in book_series]}
                for a, t in hits if t.lower().startswith(wanted.lower()[:5]) or wanted == "A Princess of Mars"]}
        if path == "/1.0/catalog/products":
            products = []
            for asin in params["asins"].split(","):
                d = DETAILS.get(asin)
                if not d:
                    products.append({"asin": asin})  # other store / print edition: no title, no type
                    continue
                products.append({"asin": asin, "title": d["title"], "subtitle": None,
                                 "authors": [{"asin": "B000AUTHOR", "name": "Edgar Rice Burroughs"}],
                                 "runtime_length_min": d["runtime_length_min"],
                                 "release_date": d.get("release_date", "2010-01-01"),
                                 "language": d.get("language", "english"), "format_type": d.get("format_type", "unabridged"),
                                 "content_delivery_type": "SinglePartBook"})
            return {"products": products}
        asin = path.rsplit("/", 1)[1]
        if asin == SERIES:
            return {"product": {"asin": SERIES, "content_delivery_type": "BookSeries", "relationships": [
                {"asin": a, "relationship_type": "series", "relationship_to_product": "child", "sequence": s, "sort": s}
                for a, s in CHILDREN]}}
        return {"product": {"asin": asin, "language": "english",
                            "series": [{"asin": a, "title": t, "sequence": s} for a, t, s in book_series]}}
    return get, calls


class SeriesCatalogTests(unittest.TestCase):
    setUp_base = test_recommendations.RecommendationTests.setUp
    close_db = test_recommendations.RecommendationTests.close_db

    def setUp(self):
        self.setUp_base()
        p = patch.multiple(config, SERIES_LOOKUP="audible", AUDIBLE_REGION="us")
        p.start()
        self.addCleanup(p.stop)
        for bid, asin in (("pom", "B0POM00001"), ("gom", "B0GOM00002"), ("wom", "B0WOM00003")):
            db.execute("UPDATE books SET asin=? WHERE id=?", (asin, bid))
        seriescatalog._backoff_until = 0.0
        self.get, self.calls = fake_audible()
        g = patch.object(seriescatalog, "_get", side_effect=self.get)
        g.start()
        self.addCleanup(g.stop)
        n = patch.object(notify, "book_requested")
        self.notified = n.start()
        self.addCleanup(n.stop)

    def view(self):
        return seriescatalog.series_view("Barsoom", self.user["id"])

    def test_refresh_links_the_series_and_cleans_the_list(self):
        summary = seriescatalog.refresh()
        self.assertEqual((summary["linked"], summary["no_match"], summary["errors"]), (1, 0, 0))
        self.assertEqual(len(self.calls), 3)  # book -> series -> details (one batch)
        self.assertEqual(self.calls[0][1], {"response_groups": "series,product_attrs"})
        # Titles are only returned with product_desc (checked against the live catalogue).
        self.assertEqual(self.calls[2][1]["response_groups"], "product_desc,product_attrs,contributors")
        members = self.view()["members"]
        self.assertEqual([(m["position"], m["title"]) for m in members], [
            ("1", "A Princess of Mars"), ("2", "The Gods of Mars"), ("3", "The Warlord of Mars"),
            ("4", "Thuvia, Maid of Mars"), ("5", "The Chessmen of Mars"), ("6", "The Master Mind of Mars")])
        chess = members[4]
        self.assertEqual((chess["asin"], chess["runtimeMin"]), ("B0CHE00005", 540))  # unabridged edition chosen

    def test_view_marks_owned_missing_and_coming_soon(self):
        seriescatalog.refresh()
        v = self.view()
        self.assertTrue(v["available"])
        self.assertEqual(v["audibleTitle"], "Barsoom")
        self.assertEqual([m["bookId"] for m in v["members"]], ["pom", "gom", "wom", None, None, None])
        self.assertEqual([m["comingSoon"] for m in v["members"]], [False] * 5 + [True])
        self.assertTrue(all(m["requestStatus"] is None for m in v["members"]))
        self.assertTrue(api.capabilities(None, self.user, {}, {})["seriesCatalog"])

    def test_owned_book_matched_by_title_when_asins_differ(self):
        db.execute("UPDATE books SET asin=NULL WHERE id='wom'")
        seriescatalog.refresh()
        self.assertEqual(self.view()["members"][2]["bookId"], "wom")

    def test_one_tap_request_uses_catalogue_data_and_is_not_duplicated(self):
        seriescatalog.refresh()
        r = api.request_series_book(None, self.user, {"series": "Barsoom", "asin": "B0THU00004"}, {})
        self.assertEqual((r["title"], r["author"]), ("Thuvia, Maid of Mars", "Edgar Rice Burroughs"))
        self.assertIn("Book 4 of Barsoom. Audible ASIN B0THU00004.", r["notes"])
        self.notified.assert_called_once()
        again = api.request_series_book(None, self.user, {"series": "Barsoom", "asin": "B0THU00004"}, {})
        self.assertEqual(again["id"], r["id"])
        self.assertEqual(db.one("SELECT COUNT(*) FROM book_requests")[0], 1)
        self.assertEqual(self.view()["members"][3]["requestStatus"], "pending")

    def test_request_rejects_owned_unknown_and_malformed(self):
        seriescatalog.refresh()
        cases = [({"series": "Barsoom", "asin": "B0POM00001"}, 409), ({"series": "Barsoom", "asin": "B0NOTHERE1"}, 404),
                 ({"series": "Barsoom", "asin": "../etc"}, 400), ({"series": "", "asin": "B0THU00004"}, 400),
                 ({"series": "Dune", "asin": "B0THU00004"}, 404)]
        for body, code in cases:
            with self.assertRaises(HTTPError) as e:
                api.request_series_book(None, self.user, body, {})
            self.assertEqual(e.exception.status, code, body)

    def test_books_without_asins_are_found_by_title_and_author(self):
        db.execute("UPDATE books SET asin=NULL")
        summary = seriescatalog.refresh()
        self.assertEqual(summary["linked"], 1)
        path, params = self.calls[0]
        self.assertEqual((path, params["title"], params["author"]),
                         ("/1.0/catalog/products", "A Princess of Mars", "Edgar Rice Burroughs"))
        self.assertNotIn("asins", params)
        self.assertEqual(len(self.calls), 3)  # search replaces the book lookup: still three requests
        # Owned books are recognised by title, so only 4-6 are missing.
        self.assertEqual([m["bookId"] for m in self.view()["members"]], ["pom", "gom", "wom", None, None, None])

    def test_title_search_needs_the_same_title_and_author(self):
        db.execute("UPDATE books SET asin=NULL")
        self.get, self.calls = fake_audible(search_author="Somebody Else")
        with patch.object(seriescatalog, "_get", side_effect=self.get):
            self.assertEqual(seriescatalog.refresh()["no_match"], 1)
        self.assertFalse(self.view()["available"])
        self.assertEqual(seriescatalog.find_book("", ["Edgar Rice Burroughs"]), ([], ""))  # nothing sent
        self.assertEqual(seriescatalog.find_book("A Princess of Mars", []), ([], ""))

    def test_unmatched_series_is_not_looked_up_again_for_a_week(self):
        self.get, self.calls = fake_audible(book_series=(("B0OTHER001", "Tarzan", "1"),))
        with patch.object(seriescatalog, "_get", side_effect=self.get):
            self.assertEqual(seriescatalog.refresh()["no_match"], 1)
            self.assertFalse(self.view()["available"])
            made = len(self.calls)
            seriescatalog.refresh()
            self.assertEqual(len(self.calls), made)

    def test_not_found_from_an_older_matcher_or_on_request_is_retried(self):
        db.execute("INSERT INTO series_links (library_key, library_name, series_asin, status, checked_at) "
                   "VALUES ('barsoom', 'Barsoom', NULL, 'no_match', ?)", (time.time(),))
        self.assertEqual(seriescatalog.refresh()["linked"], 1)  # written by version 1: tried again now
        self.get, self.calls = fake_audible(book_series=(("B0OTHER001", "Tarzan", "1"),))
        db.execute("DELETE FROM series_links")
        with patch.object(seriescatalog, "_get", side_effect=self.get):
            seriescatalog.refresh()
            made = len(self.calls)
            seriescatalog.refresh()
            self.assertEqual(len(self.calls), made)  # current version's "not found": waits a week
            seriescatalog.refresh(retry_not_found=True)
            self.assertGreater(len(self.calls), made)  # unless asked

    def test_lists_are_refreshed_weekly(self):
        seriescatalog.refresh()
        made = len(self.calls)
        seriescatalog.refresh()
        self.assertEqual(len(self.calls), made)  # fresh: nothing to do
        db.execute("UPDATE series_catalog SET fetched_at=?", (time.time() - 8 * 86400,))
        self.assertEqual(seriescatalog.refresh()["refreshed"], 1)
        self.assertEqual(len(self.calls), made + 2)  # members + details, no book lookup

    def test_audible_refusal_pauses_lookups(self):
        def refuse(path, params):
            seriescatalog._backoff_until = time.monotonic() + 3600
            raise seriescatalog.AudibleUnavailable("HTTP 429")
        with patch.object(seriescatalog, "_get", side_effect=refuse), patch("builtins.print"):
            s = seriescatalog.refresh(log=lambda *a, **k: None)
        self.assertEqual((s["errors"], s["linked"]), (1, 0))
        self.assertFalse(self.view()["available"])

    def test_turned_off(self):
        with patch.object(config, "SERIES_LOOKUP", "none"):
            self.assertFalse(api.capabilities(None, self.user, {}, {})["seriesCatalog"])
            self.assertEqual(seriescatalog.refresh(), {"skipped": "SERIES_LOOKUP is not audible"})
            self.assertFalse(self.view()["available"])
            with self.assertRaises(HTTPError) as e:
                api.request_series_book(None, self.user, {"series": "Barsoom", "asin": "B0THU00004"}, {})
            self.assertEqual(e.exception.status, 503)
        self.assertEqual(self.calls, [])

    def test_series_names_match_loosely_but_not_wrongly(self):
        f = seriescatalog.same_series
        self.assertTrue(f("The Stormlight Archive", "Stormlight Archive"))
        self.assertTrue(f("Cradle", "Cradle Series"))
        self.assertTrue(f("He Who Fights with Monsters", "He Who Fights with Monsters"))
        self.assertFalse(f("Cradle", "The Cosmere"))
        self.assertFalse(f("Barsoom", "Burroughs Universe"))


if __name__ == "__main__":
    unittest.main()
