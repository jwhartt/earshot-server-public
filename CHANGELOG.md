# Changelog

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