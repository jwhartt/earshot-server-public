# Complete series lists

When a series is only partly in the library, the app's series page can show the missing books in order, as dimmed placeholders that listeners can request with one tap. The full list comes from Audible's public catalogue.

## Turn it on

In the environment's `.env`:

```
SERIES_LOOKUP=audible
AUDIBLE_REGION=us        # us, uk, ca, au, de, fr, it, es, jp, in
```

Recreate the container (as for any `.env` change), then either wait (the job starts about 2 minutes after startup and runs every 6 hours) or run it now and check coverage:

```bash
docker exec earshot python -m earshot.seriescatalog refresh
docker exec earshot python -m earshot.seriescatalog status
```

Requests are paced `AUDIBLE_REQUEST_GAP_SECONDS` apart (default 10), shared with the local catalogue (docs/CATALOG.md). At about 3 requests per series, a first run over a few hundred series takes two to four hours; the weekly refresh about half that. `refresh --max-requests 30` does a short trial. Series that weren't found are normally retried weekly, and right away after an upgrade that improves matching; `refresh --retry-not-found` retries them now.

## What is sent

A background job, never a listener's action, makes read-only HTTPS `GET` requests to `api.audible.<store>/1.0/catalog/products`:

1. the ASIN of one owned book in the series, to find its Audible series. If the library's book has no ASIN, its title and first author are searched instead (`/1.0/catalog/products?title=…&author=…`), and the result is used only when the title and an author's surname both match;
2. the series ASIN, to list its members and positions;
3. up to 50 member ASINs at a time (`response_groups=product_desc,product_attrs,contributors`), for titles, authors, runtimes and release dates.

No account, key or cookie is used, and nothing about listeners is sent: only book IDs, or a book's title and author when it has no ID. Results are stored in `series_catalog` and `series_links` and refreshed weekly; series Audible doesn't know are retried weekly. After a 403, 429 or server error every Audible job pauses for an hour. If Audible is unreachable, the last good list stays.

## Cleaning

Audible lists several editions per position. The server keeps one audiobook per position and title, in the language of the library's edition; it drops print and ebook IDs, other stores' editions, omnibus ranges ("1-3") and unnumbered entries, and prefers unabridged editions. A library book counts as owned when its ASIN matches, or else its title. Books with a future release date are shown as coming soon and can't be requested yet.

## Requests

`POST /api/series/request {"series": "<library series name>", "asin": "<ASIN>"}` creates a normal book request. The title, author and position come from the server's catalogue, not from the app, and the notes read "Book 4 of <series>. Audible ASIN <ASIN>. Requested from the series page." Requesting the same book again returns the existing pending or approved request; owned books are refused.

## Caveat

Audible's catalogue endpoints are undocumented and may change or be blocked. Then the job logs a warning and the app shows only the books the library has; nothing else is affected.
