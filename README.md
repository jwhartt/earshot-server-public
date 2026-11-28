# Earshot Server

Your books. Your server. Your freedom.

A self-hosted audiobook server using Python 3.12, SQLite and FFmpeg. This repository contains the server, not the iOS client. Released under the [MIT License](LICENSE).

## Features
- MP3, M4B, M4A and MP4 library indexing with metadata.json, embedded tags, chapters and cover art.
- Authenticated byte-range streaming, accounts, favorites, bookmarks, collections, progress, listening statistics and book requests.
- Optional SMTP, Twilio, ntfy and Pushover notifications. See [notification setup](docs/NOTIFICATIONS.md).

## Install
Follow the step-by-step [installation guide](docs/INSTALL.md) to run Earshot on your own Linux server with Docker.

Quick start, if you already know Docker: copy `.env.example` to `.env`, set AUDIOBOOKS_DIR and a unique initial ADMIN_PASSWORD of at least 12 characters, and chmod 600 the file. Create the data directory with `sudo install -d -m 0700 -o 10001 -g 10001 data` and the external proxy network with `docker network create proxy`. Run `docker compose up -d --build`, then check `curl http://127.0.0.1:8484/api/health`. Use TLS through a trusted reverse proxy or a private network; do not expose raw HTTP directly to the internet.

## Development and promotion
Develop on staging, promote through demo, then main by reviewed PR and explicit release authorization. Use distinct Compose project/service/container names on shared networks, separate databases and environment files, and promote the identical validated image rather than rebuild. Never use a development library or database in production. See [deployment](docs/DEPLOYMENT.md).

## API
POST /api/login returns a bearer token. Send Authorization: Bearer <token>. Tokens expire after 30 days by default; query tokens are disabled by default. Routes include /api/books, /api/me, /api/progress, /api/favorites, /api/collections, /api/bookmarks, /api/sessions, /api/stats and /api/requests. Administrators manage users and scans.

## Development checks
Run `python -m compileall -q earshot` and `python -m unittest discover -s tests -v`. CI builds the container and security workflows scan code, history and image dependencies.

See [architecture](docs/ARCHITECTURE.md), [security](SECURITY.md), [contributing](CONTRIBUTING.md) and [changelog](CHANGELOG.md).

## License
Earshot server is released under the [MIT License](LICENSE). Copyright (c) 2026 Jonathan Hartt. The container image also installs FFmpeg and other Alpine packages, which keep their own licenses.
