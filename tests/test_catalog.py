import io
import json
import unittest
from unittest.mock import patch

from earshot import ai, audible, booklookup, catalog, config, db, embeddings, recommend

import test_recommendations
from test_meaning_search import fake_embed
from test_recommendations import parse_numbers


def product(asin, title, author, minutes=600, summary="", language="english", kind="SinglePartBook",
            abridged=False, series=None):
    return {"asin": asin, "title": title, "authors": [{"name": author}], "runtime_length_min": minutes,
            "language": language, "content_delivery_type": kind, "format_type": "abridged" if abridged else "unabridged",
            "merchandising_summary": summary, "release_date": "2015-01-01",
            "series": [{"asin": "B0SER00001", "title": series, "sequence": "1"}] if series else []}


SIMILAR = [product("B0SIM00001", "The Lost World", "Arthur Conan Doyle", 480, "Explorers find dinosaurs on a plateau."),
           product("B0SIM00002", "Twenty Thousand Leagues Under the Sea", "Jules Verne", 720,
                   "A submarine voyage with Captain Nemo."),
           product("B0SIM00003", "The Lost World", "Arthur Conan Doyle", 470, ""),        # another edition
           product("B0SIM00004", "Le Monde perdu", "Arthur Conan Doyle", 470, "x", language="french"),
           product("B0SIM00005", "A Princess of Mars", "Edgar Rice Burroughs", 420, "Owned already."),
           product("B0SIM00006", "Short Ghost Stories", "M. R. James", 200, "Cozy, gentle ghost stories for the fire."),
           dict(product("0123456789", "Print edition", "Somebody"), content_delivery_type=None)]
POPULAR = {"100": [product("B0POP00001", "The Silent Patient", "Alex Michaelides", 520,
                           "A psychological thriller about a woman who stops speaking after a murder.")],
           "101": [product("B0POP00002", "Gone Girl", "Gillian Flynn", 1150,
                           "A marriage, a disappearance and a gripping psychological thriller.")]}
BY_AUTHOR = {"Bram Stoker": [product("B0AUT00001", "The Lair of the White Worm", "Bram Stoker", 400,
                                     "A monstrous worm haunts an English estate."),
                             product("B0AUT00002", "Stoker Studies", "Somebody Else", 300, "About Stoker.")]}


class CatalogTests(unittest.TestCase):
    setUp_base = test_recommendations.RecommendationTests.setUp
    close_db = test_recommendations.RecommendationTests.close_db
    finish = test_recommendations.RecommendationTests.finish

    def setUp(self):
        self.setUp_base()
        p = patch.multiple(config, CATALOG_LOOKUP="audible", CATALOG_LANGUAGE="english", AI_PROVIDER="ollama",
                           AI_EMBED_MODEL="test-embed")
        p.start()
        self.addCleanup(p.stop)
        for bid, asin in (("pom", "B0POM00001"), ("dra", "B0DRA00001")):
            db.execute("UPDATE books SET asin=? WHERE id=?", (asin, bid))
        self.calls = []
        g = patch.object(audible, "get", side_effect=self.fake_get)
        g.start()
        self.addCleanup(g.stop)
        e = patch.object(ai, "embed", side_effect=fake_embed)
        e.start()
        self.addCleanup(e.stop)
        embeddings._unavailable_until = 0.0
        embeddings._catalog_cache.update(model=None, version=-1, vectors={})

    def fake_get(self, path, params):
        self.calls.append((path, dict(params)))
        audible.requests_made += 1
        if path == "/1.0/catalog/categories":
            return {"categories": [
                {"id": "100", "name": "Mystery, Thriller & Suspense", "children": [{"id": "101", "name": "Thriller"}]},
                {"id": "200", "name": "Erotica", "children": [{"id": "201", "name": "Anything"}]},
                # Audible lists some subcategories under two parents (this crashed the first production run).
                {"id": "300", "name": "Literature & Fiction", "children": [{"id": "101", "name": "Thriller"}]}]}
        if "category_id" in params:
            return {"products": POPULAR.get(params["category_id"], [])}
        if path.endswith("/sims"):
            return {"similar_products": SIMILAR if "B0POM00001" in path else []}
        if "author" in params:
            return {"products": BY_AUTHOR.get(params["author"], [])}
        if "title" in params:  # finding an ASIN for a library book that has none
            return {"products": []}
        return {"products": []}

    def test_store_keeps_one_english_unabridged_audiobook_per_title(self):
        added = catalog.store(SIMILAR, "similar")
        titles = sorted(r["title"] for r in db.query("SELECT title FROM catalog_books"))
        self.assertEqual(titles, ["A Princess of Mars", "Short Ghost Stories", "The Lost World",
                                  "Twenty Thousand Leagues Under the Sea"])
        self.assertEqual(added, 4)
        self.assertEqual(catalog.lookup("The Lost World", "A. C. Doyle")["asin"], "B0SIM00001")  # kept the described one
        self.assertIsNone(catalog.lookup("The Lost World", "Somebody Else"))
        self.assertEqual(catalog.store(SIMILAR, "similar"), 0)  # nothing new the second time

    def test_seed_runs_each_step_once_and_resumes(self):
        result = catalog.seed()
        self.assertEqual(result["errors"], 0)
        sims = [c for c in self.calls if c[0].endswith("/sims")]
        self.assertEqual(sorted(c[0] for c in sims), ["/1.0/catalog/products/B0DRA00001/sims",
                                                      "/1.0/catalog/products/B0POM00001/sims"])
        self.assertEqual(sims[0][1]["response_groups"], audible.DETAIL_GROUPS)
        authors = [c[1]["author"] for c in self.calls if "author" in c[1]]
        self.assertIn("Bram Stoker", authors)
        self.assertIsNotNone(catalog.lookup("The Lair of the White Worm", "Bram Stoker"))
        self.assertIsNone(catalog.lookup("Stoker Studies", "Somebody Else"))  # not by the author asked for
        made = len(self.calls)
        catalog.seed()
        self.assertEqual(len(self.calls), made)  # everything done: no requests
        self.assertEqual(catalog.pending(), {"series": 0, "popular": 0, "similar": 0, "authors": 0})

    def test_popular_step_covers_every_category_but_excluded_ones(self):
        catalog.seed(steps=("popular",))
        asked = [(c[1]["category_id"], c[1]["num_results"], c[1]["products_sort_by"])
                 for c in self.calls if "category_id" in c[1]]
        self.assertEqual(asked, [("100", "50", "BestSellers"), ("300", "50", "BestSellers"),
                                 ("101", "20", "BestSellers")])  # Erotica skipped; 101 once
        self.assertEqual(db.one("SELECT COUNT(*) FROM catalog_categories")[0], 5)
        self.assertIsNotNone(catalog.lookup("Gone Girl", "Gillian Flynn"))
        made = len(self.calls)
        catalog.seed(steps=("popular",))
        self.assertEqual(len(self.calls), made)  # done for a month (categories cached too)
        db.execute("UPDATE catalog_seed_done SET done_at=done_at-?", (catalog.POPULAR_MAX_AGE + 1,))
        db.execute("UPDATE catalog_categories SET fetched_at=fetched_at-?", (catalog.POPULAR_MAX_AGE + 1,))
        catalog.seed(steps=("popular",))
        self.assertEqual(len(self.calls), made + 4)  # categories again + the three bestseller lists

    def test_books_without_an_asin_are_found_first(self):
        catalog.seed(steps=("similar",))
        finds = [c for c in self.calls if "title" in c[1]]
        self.assertEqual(len(finds), len(test_recommendations.BOOKS) - 2)  # every book without an ASIN

    def test_request_budget_and_refusal_stop_the_run(self):
        result = catalog.seed(max_requests=3)
        self.assertEqual(result["requests"], 3)
        self.assertGreater(sum(catalog.pending().values()), 0)

        def refuse(path, params):
            raise audible.AudibleUnavailable("backing off")
        with patch.object(audible, "get", side_effect=refuse):
            result = catalog.seed()
        self.assertEqual((result["errors"], result["stopped"]), (1, "backing off"))

    def test_series_members_are_fetched_in_batches(self):
        db.execute("INSERT INTO series_catalog (series_asin, title, region, language, members, fetched_at) "
                   "VALUES ('B0SER00001','Barsoom','us','english',?,0)",
                   (json.dumps([{"asin": "B0POM00001"}, {"asin": "B0THU00004"}, {"asin": "B0CHE00005"}]),))
        catalog.seed(steps=("series",))
        self.assertEqual([c[1]["asins"] for c in self.calls if "asins" in c[1]], ["B0THU00004,B0CHE00005"])
        catalog.seed(steps=("series",))  # the fake keeps none of them; they aren't fetched again
        self.assertEqual(len([c for c in self.calls if "asins" in c[1]]), 1)
        self.assertEqual(catalog.pending()["series"], 0)

    def test_status_and_turned_off(self):
        catalog.seed()
        out = io.StringIO()
        with patch("sys.stdout", out):
            catalog.status()
        self.assertIn("Catalogue: 7 books (authors 1, popular 2, similar 4)", out.getvalue())
        with patch.object(config, "CATALOG_LOOKUP", "none"):
            self.assertEqual(catalog.seed(), {"skipped": "CATALOG_LOOKUP is not audible"})
            with self.assertRaises(SystemExit):
                catalog.main(["status"])

    # --- the catalogue in Ask ---------------------------------------------------------

    def indexed(self):
        catalog.seed()
        while embeddings.index_catalog():
            pass
        embeddings.index(recommend.load_books())

    def test_catalogue_index_is_built_in_batches(self):
        catalog.seed()
        self.assertEqual(embeddings.index_catalog(limit=4), 4)
        self.assertEqual(embeddings.catalog_indexed(), 4)
        while embeddings.index_catalog(limit=4):
            pass
        self.assertEqual(embeddings.catalog_indexed(), 7)
        self.assertEqual(embeddings.index_catalog(), 0)
        self.assertEqual(len(next(iter(embeddings.catalog_vectors().values()))), 32)  # fake model: 32 numbers

    def test_ask_offers_real_books_from_the_catalogue(self):
        self.indexed()
        seen = {}

        def model(system, user, schema, **kw):
            seen.update(system=system, user=user, schema=schema)
            shop = parse_numbers(user.split("NOT ON SHELF:\n")[1].split("\nREQUEST")[0])
            return {"reply": "Enjoy these.", "requested_authors": [], "on_shelf": [],
                    "not_on_shelf": [{"id": shop["Short Ghost Stories"], "reason": "Gentle ghost stories by the fire."}],
                    "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model), \
                patch.object(booklookup, "verify_many", side_effect=AssertionError("no Open Library needed")):
            r = recommend.ask(self.user["id"], "Something cozy")
        self.assertIn("choose up to 3 books from NOT ON SHELF", seen["system"])
        self.assertEqual(seen["schema"]["properties"]["not_on_shelf"]["items"]["required"], ["id", "reason"])
        shop = seen["user"].split("NOT ON SHELF:\n")[1]
        self.assertTrue(shop.startswith("501. "))
        self.assertNotIn("A Princess of Mars", shop)  # owned: never offered
        self.assertEqual(r["notOnShelf"], [{"title": "Short Ghost Stories", "author": "M. R. James",
                                            "reason": "Gentle ghost stories by the fire.", "openLibraryKey": None,
                                            "asin": "B0SIM00006"}])

    def test_author_not_on_the_shelf_gets_their_real_books(self):
        self.indexed()
        db.execute("DELETE FROM books WHERE id='dra'")

        def model(system, user, schema, **kw):
            return {"reply": "", "requested_authors": ["Bram Stoker"], "on_shelf": [], "not_on_shelf": [],
                    "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model):
            r = recommend.ask(self.user["id"], "Something by Bram Stoker")
        self.assertIn("Bram Stoker", r["note"])
        self.assertEqual([i["title"] for i in r["notOnShelf"]], ["The Lair of the White Worm"])

    def test_thin_shelf_leads_with_books_to_request(self):
        self.indexed()
        seen = {}

        def model(system, user, schema, **kw):
            seen["user"] = user
            lib = parse_numbers(user.split("LIBRARY:\n")[1].split("\nNOT ON SHELF")[0])
            shop = parse_numbers(user.split("NOT ON SHELF:\n")[1].split("\nREQUEST")[0])
            return {"reply": "Here you go.", "requested_authors": [],
                    "on_shelf": [{"id": n, "reason": "Fits."} for n in list(lib.values())[:3]],
                    "not_on_shelf": [{"id": shop["Gone Girl"], "reason": "A gripping psychological thriller."}],
                    "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model):
            r = recommend.ask(self.user["id"], "A gripping psychological thriller")
        self.assertTrue(r["thinShelf"])
        self.assertIn("SHELF FIT: the library has little that fits", seen["user"])
        self.assertLessEqual(len(r["onShelf"]), 1)
        self.assertEqual(r["note"], recommend.THIN_NOTE)
        self.assertIn("Gone Girl", [i["title"] for i in r["notOnShelf"]])

    def test_thin_needs_a_weak_library_fit_not_just_a_closer_catalogue(self):
        self.indexed()

        def model(system, user, schema, **kw):
            return {"reply": "", "requested_authors": [], "on_shelf": [], "not_on_shelf": [], "follow_ups": []}
        real = recommend.catalog_candidates

        def shop(*a, **k):
            out = real(*a, **k)
            k["fit"]["catalog"] = 0.8
            return out
        for library, expected in ((0.7, False), (0.45, True)):  # "cozy" with cozy books on the shelf; vs. none
            with patch.object(ai, "chat_json", side_effect=model), \
                    patch.object(recommend, "catalog_candidates", side_effect=shop), \
                    patch.object(embeddings, "fit_score", return_value=library):
                r = recommend.ask(self.user["id"], "A gripping psychological thriller")
            self.assertEqual(r["thinShelf"], expected, library)
            self.assertEqual({k: r["fit"][k] for k in ("library", "catalog")}, {"library": library, "catalog": 0.8})

    def test_a_request_the_library_fits_is_not_thin(self):
        self.indexed()

        def model(system, user, schema, **kw):
            return {"reply": "Spooky picks.", "requested_authors": [], "on_shelf": [], "not_on_shelf": [],
                    "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model):
            r = recommend.ask(self.user["id"], "Something scary with a vampire")
        self.assertFalse(r["thinShelf"])

    def test_short_requests_only_offer_short_catalogue_books(self):
        self.indexed()
        q = embeddings.query_vectors(["anything"])[0]
        with patch.object(recommend, "CATALOG_MARGIN", 10.0):  # length only; the closeness floor is tested below
            got = recommend.catalog_candidates(q, recommend.load_books(), set(), [], True, False)
        self.assertEqual([d["title"] for d in got], ["Short Ghost Stories"])
        got = recommend.catalog_candidates(q, recommend.load_books(), set(), [], False, True)
        self.assertNotIn("Short Ghost Stories", [d["title"] for d in got])

    def test_catalogue_books_far_from_the_request_are_not_offered(self):
        # A short psychological thriller isn't in the catalogue; the only short book (cozy ghost stories) is
        # far from the request, so nothing is offered rather than the next-closest short book.
        self.indexed()
        q = embeddings.query_vectors(["A gripping psychological thriller"])[0]
        got = recommend.catalog_candidates(q, recommend.load_books(), set(), [], True, False)
        self.assertEqual(got, [])
        got = recommend.catalog_candidates(q, recommend.load_books(), set(), [], False, False)
        self.assertEqual({d["title"] for d in got[:2]}, {"Gone Girl", "The Silent Patient"})

    def test_without_the_catalogue_ask_uses_open_library_as_before(self):
        with patch.object(config, "CATALOG_LOOKUP", "none"):
            seen = {}

            def model(system, user, schema, **kw):
                seen.update(system=system, user=user)
                return {"reply": "", "requested_authors": [], "on_shelf": [],
                        "not_on_shelf": [{"title": "The Lost World", "author": "Arthur Conan Doyle",
                                          "reason": "Explorers and dinosaurs."}], "follow_ups": []}
            with patch.object(ai, "chat_json", side_effect=model), \
                    patch.object(booklookup, "verify_many", return_value=[
                        {"title": "The Lost World", "author": "Arthur Conan Doyle", "openLibraryKey": "/works/OL1W"}]):
                r = recommend.ask(self.user["id"], "Adventure")
        self.assertNotIn("NOT ON SHELF", seen["user"])
        self.assertEqual(r["notOnShelf"][0]["openLibraryKey"], "/works/OL1W")

    def test_titles_named_from_memory_are_confirmed_locally_first(self):  # noqa: D102
        catalog.store(SIMILAR, "similar")
        with patch.object(recommend, "catalog_candidates", return_value=[]):
            def model(system, user, schema, **kw):
                return {"reply": "", "requested_authors": [], "on_shelf": [],
                        "not_on_shelf": [{"title": "The Lost World", "author": "Arthur Conan Doyle",
                                          "reason": "Explorers and dinosaurs."}], "follow_ups": []}
            with patch.object(ai, "chat_json", side_effect=model), \
                    patch.object(booklookup, "verify_many", return_value=[]) as ol:
                r = recommend.ask(self.user["id"], "Adventure")
        self.assertEqual(r["notOnShelf"][0]["asin"], "B0SIM00001")
        ol.assert_not_called()  # nothing left for Open Library


if __name__ == "__main__":
    unittest.main()
