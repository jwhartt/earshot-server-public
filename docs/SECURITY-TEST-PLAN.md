# Security testing and release gates

Run in a disposable environment. Never use production credentials or library data.

1. Compile and run unit tests: python -m compileall -q earshot; python -m unittest discover -s tests -v.
2. Inspect CI and security workflow outcomes; download SBOM and review container findings. Scan all local refs using gitleaks git --redact --log-opts="--all" . after fetching branches and tags; review secret findings without printing raw values.
3. Build image and start with temporary writable data and synthetic media. Verify uid, health, read-only mounts, password bootstrap, authentication, byte ranges, notifications disabled by default or explicitly configured.
4. Test token migration on a copy of an older database; test expiry, logout, password changes and rollback from backup. Test access isolation for two users and administrator.
5. Test iOS login, streaming, offline download, sync and expiry handling. Test proxy TLS, rate limits and log redaction.
6. Record commit, tool versions, outcomes, evidence, residual risks and owner approval. A missing test is not a pass.

7. For the installer-removal candidate, verify pip and ensurepip imports and pip/pip3 executables are absent in the built image; scan the exact deployed image ID with Trivy, retaining all severity levels. Target zero reported vulnerabilities; unresolved findings require explicit review. Test routine client cancellations and unexpected exceptions; classify logs without disclosing credentials. Re-test live Pushover and streaming on the new image before promotion.

## Current manual release acceptance
Use the [functional acceptance plan](sops/FUNCTIONAL-ACCEPTANCE.md). Missing tests remain outstanding.

## Data directory permissions
Application startup sets umask 0077 before database initialization and worker threads. DATA_DIR must be a real directory mode 0700; existing database and present WAL/SHM/journal must be regular single-link files owned by runtime UID/GID, mode 0600. New database is explicitly created mode 0600. Do not recursively change media or silently rewrite historical archives. Correct existing permissions under authorized maintenance before upgrading; insecure inputs cause startup refusal. CI exercises new database and sidecars, existing data preservation and rejection of unsafe paths, plus PID 1 umask in the disposable hardened container.
