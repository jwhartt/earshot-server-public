import io
import re
import time
import unittest
from unittest.mock import patch

from earshot import ai, config, db, embeddings, evaluate, recommend

import test_recommendations
from test_recommendations import parse_numbers

# A tiny stand-in for an embedding model: words with the same meaning share a dimension, so "cozy" and
# "comforting" are close although they share no letters. Anything else is hashed into the remaining dimensions.
MEANINGS = [
    {"cozy", "comforting", "warm", "gentle", "tea", "kindness"},
    {"funny", "comedy", "humorous", "witty", "laugh", "hilarious", "parody"},
    {"scary", "horror", "vampire", "monster", "gothic", "dread"},
    {"space", "mars", "planet", "martian", "time", "machine", "future"},
    {"sea", "pirates", "treasure", "island", "adventure"},
    {"thriller", "psychological", "gripping", "suspense", "disappearance", "murder"},
]
DIMS = 32


def fake_vector(text):
    v = [0.0] * DIMS
    for w in re.findall(r"[a-z]+", text.lower()):
        for i, group in enumerate(MEANINGS):
            if w in group:
                v[i] += 3.0
                break
        else:
            v[len(MEANINGS) + sum(map(ord, w)) % (DIMS - len(MEANINGS))] += 0.2
    return v


def fake_embed(texts, timeout=None):
    return [fake_vector(t) for t in texts]


DESCRIPTIONS = {
    "pom": "John Carter wakes on Mars and fights across a dying planet.",
    "gom": "John Carter returns to Mars.",
    "wom": "John Carter's war across Mars.",
    "dra": "Jonathan Harker visits a vampire's castle; dread follows him to England.",
    "fra": "Victor builds a monster and flees from it.",
    "tre": "Jim Hawkins sails with pirates in search of buried treasure on an island.",
    "car": "Scrooge learns kindness on a gentle, comforting Christmas night with warm tea.",
    "tim": "A traveller builds a machine and visits the far future.",
}


class MeaningSearchTests(unittest.TestCase):
    setUp_base = test_recommendations.RecommendationTests.setUp
    close_db = test_recommendations.RecommendationTests.close_db
    finish = test_recommendations.RecommendationTests.finish

    def setUp(self):
        self.setUp_base()
        p = patch.multiple(config, AI_PROVIDER="ollama", AI_EMBED_MODEL="test-embed")
        p.start()
        self.addCleanup(p.stop)
        for bid, text in DESCRIPTIONS.items():
            db.execute("UPDATE books SET description=? WHERE id=?", (text, bid))
        embeddings._unavailable_until = 0.0
        embeddings._cache.update(model=None, version=-1, vectors={})
        e = patch.object(ai, "embed", side_effect=fake_embed)
        self.embed = e.start()
        self.addCleanup(e.stop)

    def test_index_stores_vectors_and_only_redoes_changed_books(self):
        books = recommend.load_books()
        self.assertEqual(embeddings.index(books), (len(books), len(books)))
        self.assertEqual(embeddings.index(books), (0, len(books)))  # nothing changed
        db.execute("UPDATE books SET description=? WHERE id='tre'", ("Pirates and a map.",))
        self.assertEqual(embeddings.index(recommend.load_books()), (1, len(books)))
        vecs = embeddings.vectors()
        self.assertAlmostEqual(sum(x * x for x in vecs["car"]), 1.0, places=4)  # stored normalized

    def test_meaning_search_finds_books_without_shared_words(self):
        books = recommend.load_books()
        embeddings.index(books)
        self.assertEqual(embeddings.search("something cozy", books, limit=1)[0][1]["id"], "car")
        # Keyword matching alone finds nothing for "cozy" here ...
        state = recommend.user_state(self.user["id"])
        matches, _ = recommend._keyword_matches("something cozy", books, set())
        self.assertNotIn("car", [b["id"] for b in matches])
        # ... but the fused candidate list puts the cozy book first.
        semantic = [b for _, b in embeddings.search("something cozy", books)]
        candidates, _ = recommend.ask_candidates("something cozy", books, state, semantic=semantic)
        self.assertEqual(candidates[0]["id"], "car")

    def test_description_of_another_book_is_detected(self):
        embeddings.index(recommend.load_books())
        bad = embeddings.mismatched({"tim": "Pirates sail to an island for buried treasure.",
                                     "dra": "A vampire and creeping dread."})
        self.assertEqual(bad, {"tim"})

    def test_ask_replaces_a_description_that_fits_another_book(self):
        embeddings.index(recommend.load_books())

        def model(system, user, schema, **kw):
            nums = parse_numbers(user.split("LIBRARY:\n")[1].split("\nREQUEST")[0])
            return {"reply": "Enjoy these.", "requested_authors": [],
                    "on_shelf": [{"id": nums["The Time Machine"], "reason": "Pirates hunt treasure on an island."},
                                 {"id": nums["Dracula"], "reason": "A vampire brings dread."}],
                    "not_on_shelf": [], "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model):
            r = recommend.ask(self.user["id"], "Something exciting")
        reasons = {i["bookId"]: i["reason"] for i in r["onShelf"]}
        self.assertEqual(reasons["tim"], DESCRIPTIONS["tim"])  # replaced by the catalogue's own sentence
        self.assertEqual(reasons["dra"], "A vampire brings dread.")  # fits its own book: kept

    def test_picks_far_from_the_request_are_dropped(self):
        embeddings.index(recommend.load_books())

        def model(system, user, schema, **kw):
            nums = parse_numbers(user.split("LIBRARY:\n")[1].split("\nREQUEST")[0])
            return {"reply": "Enjoy these.", "requested_authors": [],
                    "on_shelf": [{"id": nums["A Christmas Carol"], "reason": "Scrooge learns kindness."},
                                 {"id": nums["Treasure Island"], "reason": "Jim sails with pirates."}],
                    "not_on_shelf": [], "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model):
            r = recommend.ask(self.user["id"], "Something cozy and comforting")
        self.assertEqual([i["bookId"] for i in r["onShelf"]], ["car"])  # the pirate book isn't cozy
        self.assertIn("car", r["fit"]["picks"])

    def test_filler_words_do_not_steer_meaning_search(self):
        embeddings.index(recommend.load_books())
        seen = []

        def model(system, user, schema, **kw):
            return {"reply": "", "requested_authors": [], "on_shelf": [], "not_on_shelf": [], "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model), \
                patch.object(embeddings, "query_vectors", wraps=embeddings.query_vectors) as qv:
            recommend.ask(self.user["id"], "Something cozy please")
            seen = [c.args[0] for c in qv.call_args_list]
        self.assertIn(["cozy"], seen)

    def test_reason_sharing_no_word_with_the_book_is_replaced(self):
        embeddings.index(recommend.load_books())

        def model(system, user, schema, **kw):
            nums = parse_numbers(user.split("LIBRARY:\n")[1].split("\nREQUEST")[0])
            return {"reply": "Enjoy.", "requested_authors": [],
                    "on_shelf": [{"id": nums["Dracula"], "reason": "A mysterious folder reveals a cover-up."}],
                    "not_on_shelf": [], "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model):
            r = recommend.ask(self.user["id"], "Something scary")
        self.assertEqual(r["onShelf"][0]["reason"], DESCRIPTIONS["dra"])

    def test_long_requests_drop_short_books(self):
        def model(system, user, schema, **kw):
            nums = parse_numbers(user.split("LIBRARY:\n")[1].split("\nREQUEST")[0])
            return {"reply": "Here you go.", "requested_authors": [],
                    "on_shelf": [{"id": nums["A Christmas Carol"], "reason": "Short."},
                                 {"id": nums["Treasure Island"], "reason": "Pirates hunt treasure."}],
                    "not_on_shelf": [], "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model):
            r = recommend.ask(self.user["id"], "Something funny for a long drive")
        self.assertEqual([i["bookId"] for i in r["onShelf"]], ["tre"])  # the 3-hour book is dropped
        self.assertFalse(recommend.LONG_REQUEST.search("I had a long day, something short"))

    def test_like_a_library_book_searches_from_that_book(self):
        embeddings.index(recommend.load_books())
        seen = {}

        def model(system, user, schema, **kw):
            seen["user"] = user
            nums = parse_numbers(user.split("LIBRARY:\n")[1].split("\nREQUEST")[0])
            return {"reply": "Enjoy.", "requested_authors": [], "on_shelf": [{"id": n, "reason": "Fits."}
                    for n in list(nums.values())[:1]], "not_on_shelf": [], "follow_ups": []}
        calls_before = self.embed.call_count
        with patch.object(ai, "chat_json", side_effect=model):
            recommend.ask(self.user["id"], "Something like Treasure Island but different")
        user = seen["user"]
        self.assertIn("LIKE: Treasure Island by Robert Louis Stevenson: Jim Hawkins sails", user)
        library = user.split("LIBRARY:\n")[1].split("\nREQUEST")[0]
        self.assertNotIn(". Treasure Island |", library)  # the book itself isn't offered
        first = [l for l in library.splitlines() if l.startswith("1. ")][0]
        self.assertTrue(first.endswith("| best match"), first)
        # The search used the stored vector: only the (untrusted, short) description check called the model.
        self.assertLessEqual(self.embed.call_count - calls_before, 1)

    def test_last_finished_book_is_the_reference(self):
        self.finish("dra")
        books, state = recommend.load_books(), recommend.user_state(self.user["id"])
        by_id = {b["id"]: b for b in books}
        self.assertEqual(recommend.referenced_book("Like the last book I finished", books, state, by_id)["id"], "dra")
        self.assertEqual(recommend.referenced_book("similar to The Time Machine", books, state, by_id)["id"], "tim")
        self.assertIsNone(recommend.referenced_book("I'd like something funny", books, state, by_id))

    def test_descriptions_echoing_the_catalogue_skip_the_extra_check(self):
        b = {"description": DESCRIPTIONS["tre"]}
        self.assertFalse(recommend._needs_meaning_check("Jim Hawkins sails with pirates for treasure.", b))
        self.assertTrue(recommend._needs_meaning_check("A gentle, comforting Christmas story.", b))

    def test_missing_embedding_model_falls_back_to_keywords(self):
        self.embed.side_effect = ai.AIUnavailable("HTTPError")
        books = recommend.load_books()
        with patch("builtins.print") as printed:
            self.assertEqual(embeddings.index(books), (0, 0))
            self.assertEqual(embeddings.search("something cozy", books), [])
        self.assertIn("Is test-embed pulled in Ollama?", printed.call_args[0][0])
        self.assertFalse(embeddings.available())  # retried later, not on every request

        def model(system, user, schema, **kw):
            return {"reply": "", "requested_authors": [], "on_shelf": [], "not_on_shelf": [], "follow_ups": []}
        with patch.object(ai, "chat_json", side_effect=model):
            r = recommend.ask(self.user["id"], "Treasure")
        self.assertEqual(r["onShelf"][0]["bookId"], "tre")  # keyword fallback still works

    def test_turned_off_without_model_name(self):
        with patch.object(config, "AI_EMBED_MODEL", ""):
            self.assertFalse(embeddings.enabled())
            self.assertEqual(embeddings.search("cozy", recommend.load_books()), [])
        self.embed.assert_not_called()

    def test_metadata_reports_index_coverage_and_index_command(self):
        out = io.StringIO()
        with patch("sys.stdout", out):
            evaluate.main(["index"])
            evaluate.main(["metadata"])
        text = out.getvalue()
        self.assertIn(f"Indexed {len(test_recommendations.BOOKS)} books", text)
        self.assertIn("In the meaning-search index:", text)
        self.assertIn(f"{len(test_recommendations.BOOKS)} / {len(test_recommendations.BOOKS)}", text)


class EmbedClientTests(unittest.TestCase):
    def setUp(self):
        p = patch.multiple(config, AI_PROVIDER="ollama", OLLAMA_URL="http://ollama:11434", AI_EMBED_MODEL="test-embed",
                           AI_KEEP_ALIVE="", AI_TIMEOUT_SECONDS=20)
        p.start()
        self.addCleanup(p.stop)

    def test_embed_validates_the_reply(self):
        with patch.object(ai, "_post_json", return_value={"embeddings": [[0.1, 0.2], [0.3, 0.4]]}) as post:
            self.assertEqual(ai.embed(["a", "b"]), [[0.1, 0.2], [0.3, 0.4]])
        path, payload = post.call_args[0][:2]
        self.assertEqual((path, payload["model"], payload["input"]), ("/api/embed", "test-embed", ["a", "b"]))
        for bad in ({"embeddings": [[0.1]]}, {"embeddings": [["x"], ["y"]]}, {"nope": 1}, {"embeddings": [[], []]}):
            with patch.object(ai, "_post_json", return_value=bad), self.assertRaises(ai.AIUnavailable):
                ai.embed(["a", "b"])


class ColdStartTests(unittest.TestCase):
    def setUp(self):
        p = patch.multiple(config, AI_PROVIDER="ollama", OLLAMA_URL="http://ollama:11434", OLLAMA_MODEL="llama3.1:8b",
                           AI_EMBED_MODEL="test-embed", AI_KEEP_ALIVE="", AI_LOAD_TIMEOUT_SECONDS=300)
        p.start()
        self.addCleanup(p.stop)
        embeddings._unavailable_until = 0.0
        self.addCleanup(setattr, embeddings, "_unavailable_until", 0.0)
        self.addCleanup(setattr, embeddings, "_last_error_log", 0.0)  # the error is printed once an hour

    def test_warm_up_loads_the_embedding_model_too(self):
        sent = []

        def fake_post(path, payload, timeout, **kw):
            sent.append((path, payload["model"], timeout))
            return {}
        with patch.object(ai, "_post_json", side_effect=fake_post):
            ai._warm_up()
        self.assertEqual(sent, [("/api/chat", "llama3.1:8b", 300), ("/api/embed", "test-embed", 300)])

    def test_embedding_model_still_loads_when_the_chat_model_fails(self):
        sent = []

        def fake_post(path, payload, timeout, **kw):
            sent.append(path)
            if path == "/api/chat":
                raise TimeoutError()
            return {}
        with patch.object(ai, "_post_json", side_effect=fake_post):
            ai._warm_up()
        self.assertEqual(sent, ["/api/chat", "/api/embed"])

    def test_no_embedding_warm_up_when_meaning_search_is_off(self):
        with patch.object(config, "AI_EMBED_MODEL", ""), patch.object(ai, "_post_json", return_value={}) as post:
            ai._warm_up()
        self.assertEqual([c[0][0] for c in post.call_args_list], ["/api/chat"])

    def test_timeout_starts_a_background_load_and_retries_soon(self):
        with patch.object(ai, "embed", side_effect=ai.AIUnavailable("TimeoutError")), \
                patch.object(ai, "warm_up_async") as warm, patch("builtins.print"):
            self.assertIsNone(embeddings.query_vectors(["a gripping mystery"]))
        warm.assert_called_once()
        wait = embeddings._unavailable_until - time.monotonic()
        self.assertTrue(0 < wait <= embeddings.COLD_START_RETRY_SECONDS)

    def test_other_errors_back_off_without_loading(self):
        with patch.object(ai, "embed", side_effect=ai.AIUnavailable("URLError")), \
                patch.object(ai, "warm_up_async") as warm, patch("builtins.print"):
            self.assertIsNone(embeddings.query_vectors(["a gripping mystery"]))
        warm.assert_not_called()
        self.assertGreater(embeddings._unavailable_until - time.monotonic(), embeddings.COLD_START_RETRY_SECONDS)


if __name__ == "__main__":
    unittest.main()
