# Threat model

Scope: Python server, SQLite, read-only media mount, reverse proxy, notifications. iOS excluded until source available. Assets: bearer tokens, passwords, library files and metadata, listening history, backups, service credentials.

| Boundary | Threat | Mitigation / residual risk |
|---|---|---|
| Client / API | Credential theft, replay | TLS proxy, hashed expiring tokens, header-only default; client TLS and token storage unverified |
| Public API | Brute force, denial of service | Global bounded login attempts, request size and socket timeout; proxy per-client limits and total concurrency still required |
| API / SQLite | Cross-account access, injection | Parameterized SQL and user scoping; comprehensive authorization tests pending |
| API / filesystem | Traversal, symlinks | Resolved path containment and scanner filtering; concurrent local file mutation is outside current protection |
| Media parser | Malformed file exploit | Non-root container, read-only root and library, current FFmpeg; vulnerability scan pending |
| Notifications | Credential disclosure, external data transfer | SMTP TLS for login, minimized error logs; outbound trust and privacy review pending |
| CI / repository | Malicious contributions, secret exposure | Read-only workflow permissions, review gates proposed; branch protection and full history scan pending |

Assume server operators control the host and library. Do not expose the built-in HTTP service directly to the public internet.
