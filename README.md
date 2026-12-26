# Unraid Dashboard

Touch dashboard for a small screen (1024×768) attached directly to an Unraid server: media, system stats, Docker and server control, styled after the Unraid web interface.

The user interface is in German. The screenshots are taken from the real display.

![Overview](screenshots/overview.png)

## Features
- Tabs: Dashboard, Apps, Plex (current streams), Docker, Settings
- Latest imports from Radarr and Sonarr, weather, storage, system stats with warning colours, SABnzbd
- Detail views for movies and series with main cast, seasons and episodes; storage view with disk temperatures, cache and memory
- Apps: processor, load, 24 h history, network and VPN, log, new and upcoming titles, recently watched, statistics, search with an on-screen keyboard, search for missing titles, suggestions ("dice"), downloads and history
- Docker table with update, stop and restart
- Dark and light mode, side menu with uptime and messages, reboot and shutdown (hold the button), Unraid update
- Quiet hours with a night clock or a Matrix-style screensaver
- TRIM schedule (1 to 12 times a day) and "trim now"

## Views

| | |
|---|---|
| **Movie** ![](screenshots/movie.png) | **Series** ![](screenshots/series.png) |
| **Storage** ![](screenshots/storage.png) | **Apps** ![](screenshots/apps.png) |
| **Dice** ![](screenshots/dice.png) | **Docker** ![](screenshots/docker.png) |
| **Settings** ![](screenshots/settings.png) | **Light mode** ![](screenshots/light.png) |
| **Screensaver** ![](screenshots/screensaver.png) | **Night clock** ![](screenshots/nightclock.png) |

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
  --memory=384m \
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
| `SERVER_IP`, `ROUTER_IP` | shown in the network view (router default `192.168.178.1`, FRITZ!Box via UPnP) |
| `TZ` | time zone |

Weather location: file `data/weather.txt` containing `latitude,longitude,name`.

The TRIM settings use the Dynamix SSD TRIM scheduler that ships with Unraid.

**2. System stats**
Copy `unraid/status.sh` to `/boot/config/dashboard/` and run it every 10 seconds with a User Script started at array start.

**3. Display**
Replace `SERVER-IP` in `kiosk/start.sh`. The script waits for the HDMI screen and an eGalax touchscreen; adjust the check for other touch hardware.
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
