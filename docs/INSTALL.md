# Installing Earshot on your own server

This guide takes you from a bare Linux machine to a running Earshot audiobook server that you and the people you invite can stream from. It assumes you are comfortable typing commands into a terminal, but not that you are a Docker expert.

Plan on about 30 minutes, plus however long it takes to tidy up your audiobook folders.

**Contents**

1. [What you are building](#1-what-you-are-building)
2. [Requirements](#2-requirements)
3. [Install Docker](#3-install-docker)
4. [Download Earshot](#4-download-earshot)
5. [Prepare your audiobook library](#5-prepare-your-audiobook-library)
6. [Let Earshot read your library](#6-let-earshot-read-your-library)
7. [Create the data folder](#7-create-the-data-folder)
8. [Configure Earshot](#8-configure-earshot)
9. [Build and start the server](#9-build-and-start-the-server)
10. [First login and adding users](#10-first-login-and-adding-users)
11. [Reaching Earshot from your devices](#11-reaching-earshot-from-your-devices)
12. [Optional: book request notifications](#12-optional-book-request-notifications)
13. [Backups and restoring](#13-backups-and-restoring)
14. [Updating Earshot](#14-updating-earshot)
15. [Troubleshooting](#15-troubleshooting)
16. [Uninstalling](#16-uninstalling)

---

## 1. What you are building

Earshot is a small server written in Python. It:

- scans a folder of audiobooks (MP3, M4B, M4A, MP4) every 30 minutes and reads titles, authors, chapters and cover art,
- keeps user accounts, listening progress, bookmarks, favorites, collections and statistics in a SQLite database,
- streams audio to signed-in clients over an HTTP API on port **8484**.

It runs inside a locked-down Docker container. The container runs as an unprivileged user (UID/GID **10001**), it can only *read* your audiobooks, and it can only write to one data folder.

```
 your phone ──HTTPS──▶ reverse proxy / VPN ──▶ Earshot container :8484
                                                  │            │
                                        audiobooks (read-only)  data/ (database)
```

This repository is the **server only**. The client app is distributed separately.

## 2. Requirements

| You need | Notes |
|---|---|
| A 64-bit Linux machine that stays on | Ubuntu, Debian, Fedora, RHEL/Rocky/Alma or similar. x86-64 and ARM64 (for example a Raspberry Pi 4/5 running a 64-bit OS) both work. Earshot itself is lightweight. |
| Docker Engine with the Compose plugin | Installed in step 3. You need Compose v2 (the `docker compose` command, with a space). |
| `git` and `curl` | `sudo apt install git curl` or `sudo dnf install git curl` |
| An audiobook folder on that machine | A local disk or a mounted NAS share. |
| `sudo` access | To set folder ownership. |

If you want to listen away from home, you also need one of these (see step 11): a VPN such as Tailscale or WireGuard (easiest and safest), or a domain name and a reverse proxy that handles HTTPS.

## 3. Install Docker

If `docker compose version` already prints a version, skip to step 4.

Use Docker's own repositories rather than your distribution's older packages. Follow the guide for your OS at <https://docs.docker.com/engine/install/>. On Ubuntu or Debian, the short version is:

```bash
curl -fsSL https://get.docker.com -o get-docker.sh
less get-docker.sh          # read what it does before running it
sudo sh get-docker.sh
sudo systemctl enable --now docker
```

Then check it works:

```bash
sudo docker run --rm hello-world
docker compose version
```

Optionally, run `sudo usermod -aG docker $USER` and log out and back in so you can use `docker` without `sudo`. Membership in the `docker` group is effectively root access, so only do this for your own admin account. The rest of this guide writes commands without `sudo docker`. Add `sudo` if you skipped this.

## 4. Download Earshot

Pick a home for the server. This guide uses `~/earshot`.

```bash
git clone https://github.com/jwhartt/earshot-server-public.git ~/earshot
cd ~/earshot
```

Every remaining command runs from inside `~/earshot` unless stated otherwise.

## 5. Prepare your audiobook library

Earshot decides what counts as one book by looking at folders.

- A **folder that contains audio files directly** is one book.
- A **folder that contains `metadata.json`** is one book, and its audio may sit in sub-folders (for example `CD1/`, `CD2/`).
- Folders whose names start with `.` and files whose names start with `._` (macOS clutter) are ignored.
- **Symbolic links are skipped.** If your library is assembled with symlinks, copy the files or bind-mount the real folder instead.

A layout that works well:

```
/srv/audiobooks/
├── Andy Weir/
│   └── Project Hail Mary/
│       ├── Project Hail Mary.m4b
│       └── cover.jpg
├── Frank Herbert/
│   └── Dune/
│       ├── metadata.json
│       ├── cover.jpg
│       ├── CD1/ 01.mp3 02.mp3 ...
│       └── CD2/ 01.mp3 02.mp3 ...
```

**Where the details come from**, from highest to lowest priority:

1. `metadata.json` in the book folder
2. tags embedded in the audio files (read with FFprobe, including chapters)
3. the folder name

**Cover art:** Earshot looks for `cover.jpg`, `cover.jpeg`, `folder.jpg` or `cover.png`, and otherwise uses the first JPEG or PNG in the book folder.

**`metadata.json`** is optional but gives you full control. See [`examples/metadata/metadata.json`](../examples/metadata/metadata.json) for an example:

```json
{
  "title": "Dune",
  "authors": ["Frank Herbert"],
  "narrators": ["Scott Brick", "Orlagh Cassidy"],
  "series": [{ "name": "Dune", "sequence": "1" }],
  "genres": ["Science Fiction"],
  "description": "…",
  "publishedYear": "1965",
  "language": "en",
  "chapters": [
    { "title": "Book One: Dune", "start": 0, "end": 31415 }
  ]
}
```

Authors, narrators, genres and tags may be a single string or a list. Chapter `start` and `end` are in seconds. If you already use Audiobookshelf, its `metadata.json` files use the same field names and Earshot can read the same folder.

> **Tip:** Book IDs are derived from each book's path. Renaming or moving a book folder makes it a new book, and listening progress for the old one is lost. Settle on your folder structure before inviting listeners.

## 6. Let Earshot read your library

The container runs as user **10001**, so that user must be able to read every folder and file in your library. Choose **one** of these options.

**Option A — make the library world-readable (simplest).** This is fine on a single-user machine:

```bash
sudo chmod -R o+rX /srv/audiobooks
```

**Option B — grant access to UID 10001 only, using ACLs.** This leaves other permissions unchanged:

```bash
sudo setfacl -R -m u:10001:rX /srv/audiobooks
sudo setfacl -R -d -m u:10001:rX /srv/audiobooks   # also covers books you add later
```

(Install `acl` if `setfacl` is missing.)

**Option C — run Earshot as the user who already owns the library.** Find that user's IDs with `id yourname`, then set `EARSHOT_UID` and `EARSHOT_GID` to them in step 8. The data folder in step 7 must then be owned by that same UID/GID instead of 10001.

Whichever you choose, **never** recursively `chown` a library that other programs use.

To check access, run a throwaway container as UID 10001:

```bash
docker run --rm --user 10001:10001 -v /srv/audiobooks:/a:ro alpine ls -R /a | head
```

If you see your folders, Earshot will too. "Permission denied" means the option above didn't take effect.

**RHEL, Fedora, Rocky and Alma (SELinux):** containers are blocked from reading host folders that aren't labeled for them. If the test above fails even though the permissions look right, add `,z` to the volume options in `docker-compose.yml` (for example `:/audiobooks:ro,z` and `./data:/data:z`). Use lowercase `z`, which means shared. Uppercase `Z` would relabel the folder for Earshot alone and lock out other apps.

## 7. Create the data folder

Earshot stores its database in `~/earshot/data`. For safety, it **refuses to start** unless this folder has mode `0700` and is owned by the container user.

```bash
sudo install -d -m 0700 -o 10001 -g 10001 ~/earshot/data
```

(If you chose option C in step 6, replace `10001` with your `EARSHOT_UID` and `EARSHOT_GID`.)

Don't create this folder with a plain `mkdir`, and don't let Docker create it for you. Either way it ends up with the wrong owner or mode.

## 8. Configure Earshot

Copy the example settings file and lock it down. It will hold passwords.

```bash
cp .env.example .env
chmod 600 .env
```

Generate a strong first-run admin password. This one is 32 characters and safe to paste anywhere:

```bash
openssl rand -base64 32 | tr -d '/+=' | cut -c1-32
```

Open `.env` in an editor (`nano .env`) and set at least these:

```ini
ADMIN_USERNAME=admin
ADMIN_PASSWORD=paste-the-generated-password-here

AUDIOBOOKS_DIR=/srv/audiobooks      # absolute path to your library
BIND_ADDRESS=127.0.0.1              # see step 11 before changing this
```

Save the password in your password manager.

All settings:

| Setting | Default | What it does |
|---|---|---|
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | `admin` / *(none)* | Creates the first admin **only when the database has no users**. The password must be at least 12 characters. |
| `AUDIOBOOKS_DIR` | *(required)* | Host folder mounted read-only at `/audiobooks`. |
| `BIND_ADDRESS` | `127.0.0.1` | Host address that port 8484 is published on. `127.0.0.1` means this machine only. |
| `SCAN_INTERVAL_MINUTES` | `30` | How often the library is rescanned. A scan also runs at startup. |
| `PUBLIC_URL` | *(blank)* | Your server's address. It is only used in notification text. |
| `TOKEN_TTL_SECONDS` | `2592000` (30 days) | How long a sign-in can go unused before the user must sign in again. Each use renews it. |
| `TOKEN_MAX_AGE_SECONDS` | `15552000` (180 days) | The longest a sign-in can last, even if it is used every day. |
| `ALLOW_QUERY_TOKEN` | `false` | Allows tokens in URLs. This is for old clients only; leave it off. |
| `HTTP_TIMEOUT_SECONDS` | `30` | Socket timeout for slow clients. |
| `EARSHOT_UID` / `EARSHOT_GID` | `10001` | The user the container runs as (see step 6, option C). |
| SMTP / Twilio / ntfy / Pushover | *(blank)* | Optional notifications (step 12). Leave them blank to disable. |

Docker Compose reads this one `.env` file twice. It uses it to fill in `docker-compose.yml` (library path, bind address, UID) and it passes the same settings into the container. **Keep it out of git**: it is already listed in `.gitignore`.

### The `proxy` network

`docker-compose.yml` attaches Earshot to an existing Docker network called `proxy`, so that a containerized reverse proxy can reach it as `http://earshot:8484`. Create that network once, even if you don't use a reverse proxy yet:

```bash
docker network create proxy
```

(If you'll never use a container proxy, you can instead delete the `networks:` sections from `docker-compose.yml`.)

## 9. Build and start the server

```bash
docker compose up -d --build
```

The first build downloads the Python base image and FFmpeg, which takes a minute or two. Then check on it:

```bash
docker compose ps                 # STATUS should become "healthy" within about a minute
docker compose logs -f earshot    # Ctrl+C to stop following
```

A good first start logs:

```
Created initial administrator
Earshot listening on http://0.0.0.0:8484  library=/audiobooks
Scan complete: 42 books (42 new, 0 missing)
```

Test the API from the server itself:

```bash
curl http://127.0.0.1:8484/api/health
# {"ok": true, "name": "Earshot", "version": "1.0"}
```

If the container keeps restarting, look at the last log lines and find the matching message in [Troubleshooting](#15-troubleshooting).

## 10. First login and adding users

User management is done through the API. The commands below keep passwords and tokens out of your shell history and out of the process list. Run them on the server.

**Sign in as admin and save the token in a private file:**

```bash
read -rsp 'Admin password: ' PW; echo
printf '{"username":"admin","password":"%s"}' "$PW" \
  | curl -sS -H 'Content-Type: application/json' --data-binary @- \
      http://127.0.0.1:8484/api/login \
  | python3 -c 'import sys,json; print("Authorization: Bearer " + json.load(sys.stdin)["token"])' \
  > ~/.earshot-auth
chmod 600 ~/.earshot-auth; unset PW
```

**Add a small helper for this terminal session:**

```bash
es() { curl -sS -H @"$HOME/.earshot-auth" -H 'Content-Type: application/json' "http://127.0.0.1:8484/api$1" "${@:2}"; echo; }
```

**Check the library:**

```bash
es /me            # who you are
es /scan          # last scan result: books found, errors
es /books | head -c 600
es /scan -X POST  # start a rescan now, for example after adding books
```

**Change the admin password.** Do this now: the first-run password is still in `.env`.

```bash
read -rsp 'Current: ' OLD; echo; read -rsp 'New (12+ chars): ' NEW; echo
printf '{"currentPassword":"%s","newPassword":"%s"}' "$OLD" "$NEW" | es /me/password -X POST --data-binary @-
unset OLD NEW
```

The response contains a new token. Sign in again with the first command to refresh `~/.earshot-auth`. Then edit `.env`, **blank out** `ADMIN_PASSWORD=` (it is only used while the database has no users) and run `docker compose up -d` to apply the change.

**Create accounts for your listeners:**

```bash
read -rsp 'Password for new user: ' PW; echo
printf '{"username":"alex","password":"%s","isAdmin":false}' "$PW" | es /users -X POST --data-binary @-
unset PW
```

Other admin tasks:

```bash
es /users                                    # list users
es /users/2 -X DELETE                        # delete user id 2
printf '{"password":"%s"}' "$PW" | es /users/2/password -X POST --data-binary @-   # reset a password
es '/requests?all=1'                         # book requests from all users
```

The commands above build JSON with `printf`, so avoid `"` and `\` in passwords (generated passwords are fine). Passwords must be at least 12 characters. When you're done, remove the token file with `rm ~/.earshot-auth`.

The full list of routes is in [API.md](API.md).

## 11. Reaching Earshot from your devices

The built-in web server is meant to sit **behind** something else. It is not meant to face the internet directly. Pick one of these options.

### Option 1 — Home network only

Publish port 8484 on the server's LAN address. In `.env`:

```ini
BIND_ADDRESS=192.168.1.50     # this server's LAN IP
```

Apply it with `docker compose up -d`. Then point your client at `http://192.168.1.50:8484`. If you use a firewall (`ufw`, `firewalld`), allow port 8484 from your LAN only. Traffic is unencrypted, so only do this on a network you trust.

### Option 2 — VPN (recommended for listening away from home)

Install Tailscale or WireGuard on the server and on your phone. Set `BIND_ADDRESS` to the server's VPN address (for example its `100.x.y.z` Tailscale IP) and connect to `http://100.x.y.z:8484`. Nothing is exposed to the public internet, and the VPN encrypts the traffic.

### Option 3 — Public HTTPS through a reverse proxy

Use this if you want a normal web address such as `https://books.example.com`. You need a domain whose DNS points at your home IP, and ports 80 and 443 forwarded to the server. Leave `BIND_ADDRESS=127.0.0.1` so that only the proxy can reach Earshot.

Below is a minimal example using **Caddy**, which obtains HTTPS certificates for you automatically. Create `~/caddy/Caddyfile`:

```
books.example.com {
    reverse_proxy earshot:8484
}
```

and `~/caddy/docker-compose.yml`:

```yaml
services:
  caddy:
    image: caddy:2
    restart: unless-stopped
    ports: ["80:80", "443:443"]
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - ./caddy-data:/data
    networks: [proxy]
networks:
  proxy:
    external: true
```

Start it with `cd ~/caddy && docker compose up -d`, then set your client to `https://books.example.com`.

**Nginx Proxy Manager, Traefik and the like:** attach the proxy to the `proxy` network and forward to host `earshot`, port `8484`, scheme `http`. Leave buffering on and allow uploads of at least 4 MiB.

**Cloudflare Tunnel:** forward the tunnel to `http://earshot:8484`. Uncomment the `cf-tunnel` network lines in `docker-compose.yml` if `cloudflared` runs on its own network.

Before you expose Earshot publicly:

- Earshot already limits login attempts across the whole server (60 per minute). Add per-client rate limiting at your proxy as well.
- Give every user a unique password of 12 or more characters, and remove accounts that are no longer used.
- Keep your proxy's access logs private.

## 12. Optional: book request notifications

Listeners can request books from inside the client. Earshot can notify you of each request through any combination of the services below. Fill in the relevant lines in `.env`.

| Service | Settings | Notes |
|---|---|---|
| Email (SMTP) | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `NOTIFY_EMAIL` | For Gmail use `smtp.gmail.com`, port 587 and an App Password. For implicit TLS on port 465, set `SMTP_SSL=true`. `NOTIFY_EMAIL` can be a comma-separated list, including your carrier's email-to-SMS address. |
| Twilio SMS | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM`, `NOTIFY_SMS` | Phone numbers in `+15551234567` format. |
| ntfy | `NTFY_URL` (for example `https://ntfy.sh/a-long-random-topic`), optional `NTFY_TOKEN` | Use a hard-to-guess topic name or a token. |
| Pushover | `PUSHOVER_TOKEN`, `PUSHOVER_USER`, optional `PUSHOVER_DEVICE` | Both keys are required. See [NOTIFICATIONS.md](NOTIFICATIONS.md). |

**A plain restart does not reload `.env`.** Recreate the container instead:

```bash
docker compose up -d --force-recreate
es /notifications          # shows which channels are configured (not whether delivery works)
```

To test, submit a request from a test account and confirm the alert arrives. The request title, author, notes and `PUBLIC_URL` are sent to the provider.

## 13. Backups and restoring

Everything that can't be recreated lives in `~/earshot/data`: accounts, progress, bookmarks, collections, statistics and requests. Your audiobooks are never modified, but back them up separately.

**Back up** by briefly stopping the server, so the SQLite files are consistent:

```bash
cd ~/earshot
docker compose stop
sudo tar -C ~/earshot -czpf ~/earshot-backup-$(date +%F).tar.gz data .env
docker compose start
sudo chmod 600 ~/earshot-backup-*.tar.gz
```

This archive contains password hashes and your `.env` secrets. Store it somewhere private, ideally off the machine and encrypted. To automate it, put these lines in a script and run it nightly from root's crontab (`sudo crontab -e`).

**Restore** (to the same machine or a new one, after steps 3–4 and 6):

```bash
cd ~/earshot
docker compose down
sudo rm -rf data
sudo tar -C ~/earshot -xzpf ~/earshot-backup-YYYY-MM-DD.tar.gz
sudo chown -R 10001:10001 data && sudo chmod 700 data && sudo chmod 600 data/*
docker compose up -d --build
```

Earshot checks on startup that the database files are private (mode `0600`), owned by the container user, and are regular files rather than links. The `chown`/`chmod` lines above satisfy that check.

Test a restore at least once, for example on a spare machine or with a copy in another folder, before you need one.

## 14. Updating Earshot

```bash
cd ~/earshot
# back up first (step 13)
git pull
docker compose build --pull
docker compose up -d
docker compose logs --tail 20 earshot
```

Read [CHANGELOG.md](../CHANGELOG.md) before updating. Database changes are applied automatically at startup, which is why a backup comes first: rolling back to older code may require the pre-update backup.

To also pick up security fixes in the base image when Earshot itself hasn't changed, repeat `docker compose build --pull && docker compose up -d` every few weeks.

## 15. Troubleshooting

Start with `docker compose logs --tail 50 earshot`.

| Symptom or log message | Cause and fix |
|---|---|
| `Set a unique ADMIN_PASSWORD of at least 12 characters before first run` | The database has no users and `ADMIN_PASSWORD` is blank or too short. Set it in `.env`, then run `docker compose up -d`. |
| `DATA_DIR must be a real directory with mode 0700` | Run `sudo chmod 700 ~/earshot/data`. If Docker created the folder itself, redo step 7. |
| `SQLite files must be private regular files owned by the application…` | The ownership or mode of the database files is wrong, usually after a copy or restore. Run `sudo chown -R 10001:10001 data && sudo chmod 600 data/*`. |
| `PermissionError` / `unable to open database file` | The `data` folder isn't owned by the container UID. Redo step 7, or on SELinux hosts add `:z` (step 6). |
| `Set AUDIOBOOKS_DIR in .env` when running `docker compose` | `AUDIOBOOKS_DIR` is missing, or you aren't running the command from `~/earshot`. |
| `network proxy declared as external, but could not be found` | Run `docker network create proxy` (step 8). |
| `Bind for 127.0.0.1:8484 failed: port is already allocated` | Another program is using port 8484. Find it with `sudo ss -ltnp | grep 8484`. |
| `Scan complete: 0 books` | Check that UID 10001 can read the library (step 6 test command), that the file extensions are `.mp3`, `.m4b`, `.m4a` or `.mp4`, and that the books aren't symlinks. `es /scan` shows scan errors. |
| `ffprobe failed for …` | A damaged or unusual audio file. Test it with `ffprobe` on the host, or re-encode it. |
| A book shows the wrong title or author | Add a `metadata.json` (step 5). It takes priority over tags. |
| Edits to `.env` have no effect | Use `docker compose up -d --force-recreate`, not `restart`. |
| `401 Wrong username or password` | Usernames are not case-sensitive. Passwords are. Admins can reset a password (step 10). |
| `401` on a client that used to work | The sign-in expired (30 days unused, or 180 days total, by default). Sign in again. |
| `429 Too many login attempts` | More than 60 logins in a minute. Wait a minute. If this recurs on a public server, add proxy rate limiting. |
| Playback fails through the proxy but works on the LAN | Make sure the proxy passes `Range` headers and doesn't cache or transform audio responses. |

For a fuller health check, [`scripts/earshot-verify.sh`](../scripts/earshot-verify.sh) checks the container's hardening, health, headers and database integrity without changing anything:

```bash
IMAGE=$(docker image inspect earshot-earshot --format '{{.Id}}')
bash scripts/earshot-verify.sh earshot http://127.0.0.1:8484 - "$IMAGE"
```

(`earshot-earshot` is the image name Compose gives a project cloned into `~/earshot`. Run `docker images` to find yours.)

## 16. Uninstalling

```bash
cd ~/earshot
docker compose down --rmi local     # stops and removes the container and its image
docker network rm proxy             # only if nothing else uses it
# Your library is untouched. Remove the data only after you have a backup you no longer need:
sudo rm -rf ~/earshot
```
