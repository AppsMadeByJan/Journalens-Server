# Journalens Server

Self-hosted storage for the **Journalens** app. By default the app keeps everything in iCloud; you only need this server if you want your journals on your own hardware.

One container, a SQLite database and your photos in a single folder. There is no web interface: you use the app.

## Install

1. Create a folder, for example `journalens`, and put [`docker-compose.yaml`](docker-compose.yaml) in it.
2. Fill in `ADMIN_PASSWORD`. Use a long, unique password, especially if the server will be reachable from the internet.
3. Start it:

```bash
docker compose up -d
```

4. Check that it runs: `http://<server>:8000/health` returns `{"status":"ok"}`.

## Connect the app

1. In Journalens, open **Settings**.
2. Tap **Own Server**.
3. Enter the address of your server and tap **Connect**.

The app then asks whether to move your iCloud journals to the server. After a successful move you choose whether to remove the copy in iCloud. Disconnecting works the same way in the other direction. Keep the server up to date (`docker compose pull`) before moving.

### HTTPS or HTTP

`COOKIE_SECURE` follows the address you enter in the app:

| Address in the app | `COOKIE_SECURE` |
|---|---|
| `https://journal.example.com` (through a reverse proxy) | `"true"` |
| `http://192.168.x.x:8000` or `http://name.local:8000` (directly, at home) | `"false"` |

HTTPS through a reverse proxy is recommended, and required if the server is reachable from the internet. Plain HTTP only works with an IP address or a `.local` name.

With nginx, allow large uploads (photos and imports):

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 2g;
    proxy_read_timeout 600s;
}
```

### Password

`ADMIN_PASSWORD` is only used to create the user on the first start. Changing it later in `docker-compose.yaml` has no effect: change it in the app, under the server settings, **Account & password** (at least 8 characters). After the first start you can empty the value in the compose file.

Other devices stay logged in for up to 30 days after a password change. To log out everything, delete `data/jwt_secret` and restart the container.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `ADMIN_USERNAME` | `admin` | User name. |
| `ADMIN_PASSWORD` | – | Password on the first start. |
| `PHOTON_URL` | empty | [Photon](https://github.com/komoot/photon) server for place names and place search. |
| `DEFAULT_TIMEZONE` | `Europe/Amsterdam` | For photos and entries without a time zone. |
| `COOKIE_SECURE` | `true` | `false` to connect over plain http. |
| `JWT_SECRET` | automatic | Signs the session; otherwise created in `data/jwt_secret`. |

For another port, change the left number, for example `"3000:8000"`.

### What the server sends out

- With a public Photon such as `https://photon.komoot.io`: the coordinates of your photos and your search terms. Use it sparingly, or run your own Photon.
- For the weather of an entry with a location: coordinates and date to [Open-Meteo](https://open-meteo.com).

## What the server does

Journals, entries with photos, tags, locations (rename and merge), "On This Day", streaks and statistics, weather, Day One import, Apple Journal import (through the app), export (Day One zip or JSON), profile picture and password change. One user. Reminders are handled by the app itself.

Audio and video are not imported; the app warns you when something was left out.

**Large Day One import:** put the `photos/` folder of the export in `data/import-data/photos/` and upload only the JSON file in the app.

## Backup and update

Everything is in `data/`. To back up: stop the container, copy the folder, start again.

```bash
docker compose pull && docker compose up -d
```

The database is migrated automatically on start.

## Development

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/pytest
```

```bash
DATA_DIR=./data ADMIN_PASSWORD=test-password COOKIE_SECURE=false .venv/bin/uvicorn app.main:app
```
