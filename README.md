# Earshot Server

Your books. Your server. Your freedom.

A self-hosted audiobook server using Python 3.12, SQLite and FFmpeg. This repository contains the server, not the iOS client. Released under the [MIT License](LICENSE).

## Features
- MP3, M4B, M4A and MP4 library indexing with metadata.json, embedded tags, chapters and cover art.
- Authenticated byte-range streaming, accounts, favorites, bookmarks, collections, progress, listening statistics and book requests.
- Optional SMTP, Twilio, ntfy and Pushover notifications. See [notification setup](docs/NOTIFICATIONS.md).
- "Up next for you" recommendations from each listener's history, plus optional AI picks and an Ask conversation using a local [Ollama](https://ollama.com) model on your own server. See [recommendations](docs/RECOMMENDATIONS.md).
- Optional complete series lists and a local catalogue of books the library doesn't have, from Audible's public catalogue, so listeners can request them. See [series lists](docs/SERIES.md) and [catalogue](docs/CATALOG.md).

## Install
Follow the step-by-step [installation guide](docs/INSTALL.md) to run Earshot on your own Linux server with Docker.

Quick start, if you already know Docker: copy `.env.example` to `.env`, set AUDIOBOOKS_DIR and a unique initial ADMIN_PASSWORD of at least 12 characters, and chmod 600 the file. Create the data directory with `sudo install -d -m 0700 -o 10001 -g 10001 data` and the external proxy network with `docker network create proxy`. Run `docker compose up -d --build`, then check `curl http://127.0.0.1:8484/api/health`. Use TLS through a trusted reverse proxy or a private network; do not expose raw HTTP directly to the internet.

## Use it on iPhone
The companion iPhone app, **Athenaeum Earshot**, connects to your own Earshot server. Install the server first (see [installation guide](docs/INSTALL.md)), then in the app enter your server address (for example `https://earshot.example.com`) and an account the admin created. The app can also send Cloudflare Access service-token headers if your server sits behind Cloudflare Access. Listening progress, bookmarks, favorites, collections, finished-book history and statistics sync through the server, and users can delete their own account from the app.

The app is a client only: it ships with no books and connects to no server run by the developer.

## Contributing
Bug reports, fixes and improvements are welcome. Read [contributing](CONTRIBUTING.md) first, and report security issues privately as described in [security](SECURITY.md). Never include real credentials, server addresses or copyrighted audio in issues or pull requests.

## API
POST /api/login returns a bearer token. Send Authorization: Bearer <token>. Tokens renew while in use and expire after 30 idle days or 180 days total by default; query tokens are disabled by default. Routes include /api/books, /api/me, /api/progress, /api/favorites, /api/collections, /api/bookmarks, /api/sessions, /api/stats, /api/requests and DELETE /api/me (self-service account deletion). Administrators manage users and scans.

## Development checks
Run `python -m compileall -q earshot` and `python -m unittest discover -s tests -v`. CI builds the container and security workflows scan code, history and image dependencies.

See [architecture](docs/ARCHITECTURE.md), [security](SECURITY.md), [contributing](CONTRIBUTING.md) and [changelog](CHANGELOG.md).

## License
Earshot server is released under the [MIT License](LICENSE). Copyright (c) 2026 Jonathan Hartt. The container image also installs FFmpeg and other Alpine packages, which keep their own licenses.
