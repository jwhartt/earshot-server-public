# Server architecture

Python 3.12 standard-library HTTP API in a restricted Docker container. A background scanner reads media and metadata, invokes FFprobe and indexes SQLite. Authenticated API serves library metadata, covers, byte-range audio, user progress, collections, bookmarks, statistics and requests. SMTP, Twilio, ntfy and Pushover are optional outbound integrations.

```mermaid
flowchart LR
  C[Client] -->|HTTPS| P[Trusted proxy]
  P -->|HTTP on private network| A[Earshot API]
  A --> D[(SQLite read/write)]
  A --> M[Media read-only]
  S[Scanner / FFprobe] --> M
  S --> D
  A --> N[Optional notifications]
```

Three environments: staging (development), demo (beta), main (production). Reference ports 8486, 8485, 8484 respectively; internal port 8484. Each has separate data, settings and unique Docker service/container aliases. Demo and production may share a proxy network, never a service alias. Promote immutable image identity, not a rebuild. Keep actual infrastructure configuration private.

Trust boundaries: client/proxy, proxy/API, API/database/media, outbound notification providers, build/release chain. iOS source was not assessed. Built-in HTTP server requires proxy and resource controls before public exposure.