# Secure deployment and migration

## Fresh installation
Copy .env.example to .env; set AUDIOBOOKS_DIR, a unique ADMIN_PASSWORD of at least 12 characters, and restrict file permissions. Leave optional notification settings empty unless needed. Create a writable data directory for EARSHOT_UID/GID (default 10001:10001), ensure the configured identity can read the library, and create the external proxy network if absent. Docker runs without root by default, drops capabilities, disables privilege escalation and mounts the root filesystem read-only.

## Upgrade
Back up SQLite with its online backup mechanism or stop the service before copying the full data directory. Test restoration. Add AUDIOBOOKS_DIR to the environment; confirm user/group permissions on a staging copy, including SQLite WAL files. Do not recursively change ownership of the live audiobook library. Default BIND_ADDRESS is 127.0.0.1; explicitly configure trusted LAN access or a reverse proxy as appropriate.

Legacy tokens are hashed on startup. Tokens expire after 30 days without use (TOKEN_TTL_SECONDS) and at most 180 days after creation (TOKEN_MAX_AGE_SECONDS). Startup also adds the progress.dismissed column and the completions table (an older incompatible completions table is kept as completions_legacy). Older sessions may need sign-in again. Rollback to old software requires the pre-migration database backup or fresh sign-in; restoring a backup can lose subsequent changes. ALLOW_QUERY_TOKEN=true is a temporary compatibility option only; avoid URL credentials and redact proxy logs. Test iOS playback and downloads before disabling legacy compatibility on an existing installation.

Configure TLS and proxy rate limits. The built-in HTTP server is not intended for unrestricted internet access. Request bodies are limited to 4 MiB; verify bulk sync. Library symlinks are skipped; review existing library layout. Keep credentials and backups private.

## Controlled promotion
Use the same validated image ID across environments; do not rebuild at promotion. Templates in deploy/ are examples, not live configuration. Keep production and demo service names distinct on shared proxy networks. Preserve the existing networks, library and database mounts, published port, credentials and environment-specific settings. Always specify the correct Compose file and project. No automatic live deployment is configured.

## Data directory permissions
Application startup sets umask 0077 before database initialization and worker threads. DATA_DIR must be a real directory mode 0700; existing database and present WAL/SHM/journal must be regular single-link files owned by runtime UID/GID, mode 0600. New database is explicitly created mode 0600. Do not recursively change media or silently rewrite historical archives. Correct existing permissions under authorized maintenance before upgrading; insecure inputs cause startup refusal. CI exercises new database and sidecars, existing data preservation and rejection of unsafe paths, plus PID 1 umask in the disposable hardened container.
