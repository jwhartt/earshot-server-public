# Changelog

## Unreleased
- Recommendations: an "Up next for you" shelf built from each listener's history (next in series, same author or narrator, genres), with "Not interested" to hide a book for 30 days. Works without AI.
- Optional AI with a local Ollama model (`AI_PROVIDER=ollama`, default `llama3.1:8b`): AI-ordered picks and Ask, a short conversation for finding a book ("something cozy", "more like the last one I finished"). Every suggestion is checked by the server: library picks must be real, unread books, descriptions must match the book's own record, and the server falls back to rule-based picks when the model is slow or unavailable. Optional meaning search with a small embedding model (`AI_EMBED_MODEL`, default `nomic-embed-text`); both models are loaded in the background at startup and after a cold start.
- Books to request: Ask can suggest books the library doesn't have, confirmed by Open Library (`BOOK_LOOKUP`, sends only title and author) or found in a local catalogue built from Audible's public catalogue (`CATALOG_LOOKUP`). When the library has little that fits, Ask says so and leads with books to request.
- Complete series lists (`SERIES_LOOKUP=audible`): a background job looks up each series in Audible's public catalogue so the app can show missing books and request them with a tap (`GET /api/series/catalog`, `POST /api/series/request`). Audible requests are paced (`AUDIBLE_REQUEST_GAP_SECONDS`, default 10) and back off for an hour after an error.
- `GET /api/capabilities` reports which optional features are on. `python -m earshot.evaluate` checks catalogue completeness and scores Ask against your own library.
- `TZ` setting for log timestamps (empty = UTC).
- Container: code is owned by root and read-only for the app user; FFmpeg pinned to a patched version.
- No listener data is sent to any outside service. AI runs on your own server; lookups send only book titles, authors or catalogue IDs.

## 1.0.0 — 2026-11-28
First supported release. Works with the Athenaeum Earshot iPhone app.
- iOS compatibility: restore self-service account deletion (`DELETE /api/me`, password required, last administrator protected), per-finish completion history (`completions` table, `DELETE /api/completions/{bid}`, completion fields in `/api/stats`), listening history (`GET /api/sessions` by year/month) and "remove from In progress" (`progress.dismissed`). Additive, idempotent migration.
- Sliding session expiry: tokens renew on use; 30 days idle (`TOKEN_TTL_SECONDS`), 180-day absolute cap (`TOKEN_MAX_AGE_SECONDS`).
- Validate `tzOffset` range on stats and history.
- Remove unused pip and ensurepip from the runtime image.
- Log routine HTTP client disconnects without full tracebacks.
- Add regression tests for disconnect handling, log classification and the absence of package installers in the image.
- Restore optional Pushover book-request notifications using existing PUSHOVER_TOKEN and PUSHOVER_USER settings; add optional device selection.

## Initial public source — 2026-11-26
- Non-root Alpine container; restricted filesystem and capabilities.
- Hashed expiring tokens, legacy migration, revocation, bounded login checks, request size limits and security headers.
- Library path containment, symlink filtering, HTTPS notification validation and scanner compatibility tests.
- CI server checks, Bandit, Gitleaks, Syft and Trivy.
- Released under the MIT License.