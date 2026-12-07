# Local book catalogue

A local catalogue of audiobooks the library doesn't have, grown outward from the library's own books. Ask suggests books to request from it (real books with author, length and series, picked by number instead of named from the model's memory), and titles named from memory are confirmed against it before Open Library is asked.

## Turn it on

In the environment's settings file:

```
CATALOG_LOOKUP=audible
AUDIBLE_REGION=us
AUDIBLE_REQUEST_GAP_SECONDS=10   # optional; 10 is the default, 3 the minimum
CATALOG_LANGUAGE=english          # optional
```

Recreate the container, then seed it now (it runs in the background and survives closing the terminal):

```bash
docker exec -d earshot python -m earshot.catalog seed
docker exec earshot python -m earshot.catalog status
```

`status` shows the catalogue size, how much of it meaning search has indexed, and what's left with a time estimate. Seeding is resumable: a restart, or running it again, never repeats finished work. A daily background run adds what new library books, series and authors bring.

## Seeding steps

| Step | Request | Count |
|---|---|---|
| `series` | members of the library's series that aren't in the library: details, 50 per request | members / 50 |
| `popular` | bestsellers in every Audible category (50 per top-level category, 20 per subcategory), so genres the library barely has are covered; refreshed monthly; `CATALOG_EXCLUDE_CATEGORIES` (default `Erotica`) skipped | 1 + one per category, about 250 |
| `similar` | Audible's "listeners also enjoyed" for each library book (`/sims`, 50 results) | one per book (+1 to find a book without an ASIN) |
| `authors` | each library author's other audiobooks (50 results, kept only if the author matches) | one per author |

Choose steps with `--steps popular,similar,authors`; try a few with `--max-requests 20`. At a 10-second pace the `popular` step takes about 45 minutes; run it on its own first with `--steps popular` to cover other genres quickly.

## When the library barely fits a request

Ask compares how close the library's best books and the catalogue's best books are to the request (on the same scale). When the library's best is weak (below 0.6) and the catalogue's best is at least 0.05 closer, the shelf is "thin": the model is told so, Ask offers at most one library book, and the note reads "Your library doesn't have much like that yet. Here are some you could request." The answer carries `thinShelf: true` and `fit` (both scores); `earshot.evaluate ask` prints them for every answer, so the two thresholds (`THIN_LIBRARY_BELOW`, `THIN_MARGIN` in `recommend.py`) can be set from a real library.

Only English (`CATALOG_LANGUAGE`), unabridged, single- or multi-part audiobooks are kept, one edition per title and author (the one with a description wins).

## Pacing

Every Audible request, from the series lists and the catalogue, from the server and from `docker exec` commands, reserves the next slot in the database, `AUDIBLE_REQUEST_GAP_SECONDS` apart: at 10 seconds, 360 requests an hour. After a 403, 429 or server error, all of them pause for an hour.

## Meaning search

Catalogue books are indexed by the same background indexer as the library, in batches of 64 with 2-second pauses so listeners' requests don't queue behind it. Their vectors keep their first 256 numbers (1 KB a book): 50,000 books use about 60 MB of memory and a search takes about 0.15 seconds.

## What is sent

Book metadata only: ASINs, titles and author names. No account, key or cookie, and nothing about listeners. Audible's catalogue endpoints are undocumented and may change; then seeding stops with an error, Ask uses the books already stored, and Open Library confirms the rest.
