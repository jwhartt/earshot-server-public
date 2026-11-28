# Changelog

## Unreleased
- iOS compatibility: restore self-service account deletion (`DELETE /api/me`, password required, last administrator protected), per-finish completion history (`completions` table, `DELETE /api/completions/{bid}`, completion fields in `/api/stats`), listening history (`GET /api/sessions` by year/month) and "remove from In progress" (`progress.dismissed`). Additive, idempotent migration.
- Sliding session expiry: tokens renew on use; 30 days idle (`TOKEN_TTL_SECONDS`), 180-day absolute cap (`TOKEN_MAX_AGE_SECONDS`).
- Validate `tzOffset` range on stats and history.
- Remove unused pip and ensurepip from runtime image (ES-049).
- Classify routine HTTP client disconnects without full tracebacks (ES-050).
- Add disconnect and log classifier regressions, runtime installer absence checks and improved portable verification (ES-051).
- Restore optional Pushover book-request notifications using existing PUSHOVER_TOKEN and PUSHOVER_USER settings; add optional device selection.
Repository accuracy, operational tooling, security and regression-test improvements under development on staging.

## Internal baseline — 2026-11-26
- Promoted hardened server candidate 343c13f to main via PR #2 (4e3c97f).
- Non-root Alpine container; restricted filesystem and capabilities.
- Hashed expiring tokens, legacy migration, revocation, bounded login checks, request size limits and security headers.
- Library path containment, symlink filtering, HTTPS notification validation and scanner compatibility tests.
- CI server checks, Bandit, Gitleaks, Syft and Trivy.
- Private production deployment reported; final operational acceptance pending (see release readiness).
- No public version tag or license approval implied.