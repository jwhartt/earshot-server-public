# Privacy

Earshot Server runs on hardware you control. It sends no telemetry, analytics or usage data to the developer or any third party.

## What the server stores
All data is kept in a local SQLite database in the `data/` folder:
- account names, salted password hashes and hashed sign-in tokens;
- library metadata read from your audiobook folder;
- each user's favorites, collections, bookmarks, listening progress, listening history, finished-book history and book requests.

Audio files are read from your library folder and are never copied or modified.

## Optional services
If you configure SMTP, Twilio, ntfy or Pushover, book-request details are sent to that provider. If you use a reverse proxy, VPN or tunnel provider (for example Cloudflare), it may process network metadata. These are off unless you set them up.

## Your responsibilities as an operator
You control access, backups and retention. Protect `.env`, the database and backups, and remove data when you no longer need it.

## Deleting an account
Users can delete their own account and all of its data with `DELETE /api/me` (in the iPhone app: More → **Delete My Profile**). The last administrator account cannot be deleted. Administrators can also remove users. Data in existing backups remains until those backups are deleted.
