# Unraid Dashboard

Touch dashboard for a small screen (1024×768) attached directly to an Unraid server: media, system stats, Docker and power control.

The user interface is in German.

![Overview](screenshots/uebersicht.png)

## Features
- Latest imports from Radarr and Sonarr, weather, storage, system stats with warning colours
- Detail views for movies and series with main cast, seasons and episodes
- Search with an on-screen keyboard, fetch missing titles directly
- Dice: suggestions for what is still missing or what to watch
- Downloads and history, trigger a search for missing titles
- Docker list with update, stop and restart
- Reboot and shutdown (hold the button), Unraid update
- Standby with clock and weather

## Views

| | |
|---|---|
| **Recently added** ![](screenshots/zuletzt.png) | **Start** ![](screenshots/start.png) |
| **Movie** ![](screenshots/film.png) | **Series** ![](screenshots/serie.png) |
| **Season** ![](screenshots/staffel.png) | **Search** ![](screenshots/suche.png) |
| **Dice** ![](screenshots/wuerfeln.png) | **Docker** ![](screenshots/docker.png) |
| **Standby** ![](screenshots/standby.png) | |

## Layout
| File | Purpose |
|---|---|
| `app.py`, `index.html`, `Dockerfile` | Dashboard (Python without extra packages, port 8080 inside the container) |
| `kiosk/` | Display: Xorg and Chromium for the HDMI output with touch |
| `unraid/status.sh` | writes the system stats to `data/status.json` |

## Setup
Run the commands in the Unraid terminal, inside the repository folder.

**1. Dashboard**
```sh
docker build -t dashboard .
docker run -d --name dashboard --restart unless-stopped -p 8090:8080 \
  -v /mnt/user/appdata/dashboard/data:/data \
  -v /var/run/docker.sock:/var/run/docker.sock \
  --env-file dashboard.env dashboard
```
Create `dashboard.env` yourself and never commit it (`*.env` is in `.gitignore`):

| Variable | Content |
|---|---|
| `RADARR_URL`, `RADARR_KEY` | Radarr |
| `SONARR_URL`, `SONARR_KEY` | Sonarr |
| `SAB_URL`, `SAB_KEY` | SABnzbd |
| `TAUTULLI_URL`, `TAUTULLI_KEY` | Tautulli (current streams) |
| `LIDARR_`, `PROWLARR_`, `CHAPTARR_` with `URL`/`KEY` | messages from these apps (optional) |
| `STATUS_URL` | `file:///data/status.json` (system stats) |
| `ACTION_KEY` | a secret of your choice; actions are only allowed with it |
| `TZ` | time zone |

Weather location: file `data/weather.txt` containing `latitude,longitude,name`.

**2. System stats**
Copy `unraid/status.sh` to `/boot/config/dashboard/` and run it every 10 seconds with a User Script started at array start.

**3. Display**
Replace `SERVER-IP` in `kiosk/start.sh`.
```sh
docker build -t dashboard-kiosk kiosk
docker run -d --name dashboard-kiosk --restart on-failure --network host \
  --device /dev/dri --device /dev/tty0 --device /dev/tty7 \
  --cap-add SYS_TTY_CONFIG --cap-add SYS_ADMIN \
  --device-cgroup-rule 'c 13:* rmw' \
  -v /dev/input:/dev/input -v /run/udev:/run/udev-host:ro \
  -e URL='http://SERVER-IP:8090/#key=YOUR_ACTION_KEY' dashboard-kiosk
```

## Security
The dashboard has access to the Docker socket and can reboot the server. Run it on your own network only and never expose it to the internet.
