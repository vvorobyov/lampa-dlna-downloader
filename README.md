# Lampa DLNA Downloader

**English** · [Русский](docs/README.ru.md)

A Docker service for a NAS or home server: it downloads online video you send from Lampa into a folder on disk. Lampac's DLNA module serves that same folder back to Lampa, so downloaded movies and shows play with posters, descriptions and shared watch positions, offline included. A Lampa plugin comes with it.

```
Lampa ──► downloader :8787 ──► download folder ◄── Lampac DLNA :9118 ──► Lampa
"Download to DLNA"  yt-dlp / aria2 / ffmpeg   Фильмы/, Сериалы/      "DLNA" section
```

All it needs is Docker with Compose. amd64 and arm64 both work: Synology, QNAP, Unraid, TrueNAS, Raspberry Pi, a plain Linux server.

> ## WARNING: do not expose ports 8787 and 9118 to the internet
> The service is meant for the home network only. Do not open 8787 and 9118 to the internet (router port forwarding, the NAS vendor's cloud access, a reverse proxy without authentication).
> With `API_TOKEN` empty, any web page open on any device in your home network can quietly queue a download: the API accepts browser requests, because the address Lampa runs from (a browser, a Smart TV, a wrapper app) is not known in advance and cannot be restricted. **Set `API_TOKEN`.**
> When `API_TOKEN` is set, it is embedded in `/plugin.js`, and any page in your local network can read that file (CORS is open so Lampa can load it). The token guards against accidental calls, not against a hostile device on your LAN.

## Installation

### 1. Settings

```bash
git clone <repository_url> lampa-dlna-downloader && cd lampa-dlna-downloader
cp env.example .env
```

In `.env`, set at least:

- `MEDIA_HOST_DIR` — the folder downloads go to (DLNA shows the same folder). Defaults to `./data/media` next to the project.
- `STATE_HOST_DIR` — the folder for the task database. Defaults to `./data/state`.
- `PUID` / `PGID` — the user and group that should own the files. Find them with `id <user>` (the number after `uid=` is `PUID`, after `gid=` is `PGID`).
- `API_TOKEN` — see the warning above.

The other variables are described in `env.example` and in the table below. Compose reads `.env` on its own; it is not committed to git.

### 2. Folders and permissions

Both containers (the downloader and Lampac) run as `PUID:PGID`, so that user must own the folders. Lampac starts as root only to hand its own files over to that user. This also works on a NAS whose folders are guarded by ACLs (Synology): the owner already has access, nothing else needs to be opened.

```bash
mkdir -p "<MEDIA_HOST_DIR>" "<STATE_HOST_DIR>"
sudo chown -R <PUID>:<PGID> "<MEDIA_HOST_DIR>" "<STATE_HOST_DIR>"
```

`make up` creates the folders itself but does not change their owner.

### 3. Start

```bash
make up        # or: docker compose up -d --build
```

Two services start: `downloader` (port 8787, a `python:3.12-alpine` image with ffmpeg and aria2) and `lampac` (port 9118, its DLNA module serves the same folder, `lampac/init.conf`).

On a NAS with a graphical Docker manager (such as Container Manager in Synology DSM), you can create a "project" from the repository folder instead of using SSH: it picks up `docker-compose.yml` and `.env`.

### 4. Check

```bash
curl http://<server>:8787/health
```

A 200 answer means the service is up. If the server has a firewall, allow ports 8787 and 9118 for home network addresses.

## Adding the plugin to Lampa

Add **one** plugin to Lampa:

```
http://<server>:8787/plugin.js
```

(Settings, "Extensions", add plugin.) The plugin loads `dlna.js` from Lampac itself; Lampac does not need to be added separately. After Lampa restarts, the menu gets "Downloads" and "DLNA" items, and the header gets a "Downloads" button right after search.

If `PUBLIC_URL` is not set, the plugin takes the service address from the address it was loaded from. Set `PUBLIC_URL` (and `LAMPAC_URL`) if the server is reachable at several addresses.

Downloaded files keep their original container (mp4, mkv and so on). Browser players usually cannot play mkv or codecs such as HEVC or E-AC3; those need the device's player or an external one (VLC, Infuse and the like).

## How it looks in Lampa

- **"Download to DLNA" item.** A normal click on a video in an online source plays it as before. To download, hold the button on the video (long press): the source's action menu gets "Download to DLNA". It works with Lampac-based online sources (such as showy) that build this menu. The item can be hidden in the plugin settings.
- **When the server is unavailable.** If the server is off or the service did not answer when Lampa started, the plugin does not load and Lampa works as if it were not installed. If the service goes away after Lampa started, "Download to DLNA" shows "DLNA server unavailable", and playback works as usual.
- **"Downloads" screen.** The task list with percent, downloaded and total size, speed and time left (finished downloads show their size), refreshed every 10 seconds. Retry and removal; "Open card" opens the movie or show page in Lampa. For a finished download, "Delete with file" (asks first) erases its file from disk, the folders it leaves empty and their DLNA metadata; for a show only that episode goes. Plugin settings: the "DLNA downloads" section.
- **Canceling and removing an unfinished download.** The task shows as "Deleting" while the service stops the download and erases the partial data, the folders it left empty and their metadata. The record goes last. If the service is interrupted midway, removal continues after a restart. Old failed tasks are removed the same way.
- **DLNA.** Only finished downloads are shown. Files in progress sit in the hidden `.temp/` folder and are not visible in DLNA; the final file appears whole once it is done.
- **The "DLNA" button on a movie or show card** plays files already downloaded. It stays after the task was removed from "Downloads" with "Remove from list": only the list row goes, the file and the button stay. "Delete with file" removes the file, and the button no longer offers it.
- **Language.** The plugin texts and the service's error messages are translated into all 13 Lampa languages (Russian, English, Ukrainian, Belarusian, Chinese, Portuguese, Bulgarian, Hebrew, Czech, Romanian, French, Polish, Spanish) and follow the language chosen in Lampa.
- **Watch positions** sync through the CUB account, so online and DLNA playback share one position.

Folder layout (the top folder names are set with `MOVIES_SUBDIR` and `TV_SUBDIR`):

```
Фильмы/Title (Year)/Title (Year).mp4
Сериалы/Show (Year)/Season 01/Show S01E03.mkv
```

There is no transcoding: video is only repackaged (`-c copy`).

## Network and retries

- After failures a download is retried and resumed.
- If there is no network before a download starts (a dropped link, DNS errors), the service waits for it for up to 30 minutes before recording an error.
- During a download, yt-dlp and aria2c retry requests on their own until the network is back. If not a single byte arrives for 20 minutes, the download is considered stuck and is restarted with resume; after 3 such failed attempts in a row without progress the task gets an error.
- A task that finally failed starts over when you press "Retry": the partial data is removed along with the error.
- If a link has expired (403/404/410 three times in a row), the task gets the error "The link has expired, send it again from Lampa". A reserve link, if there is one, is used automatically.
- Free space must be at least 5 GB and at least the file size (twice that for HLS because of repackaging).

## Updating yt-dlp

yt-dlp is installed without a pinned version. When a site stops downloading, rebuild the image:

```bash
docker compose build --no-cache downloader && docker compose up -d downloader
```

## Environment variables

Set in `.env` (template: `env.example`). `MEDIA_DIR`, `STATE_DIR` and `PORT` are fixed in compose and only matter when running without Docker.

| Variable | Default | Purpose |
|---|---|---|
| `MEDIA_HOST_DIR` | `./data/media` | Download folder on the server (compose, `/media` in the containers) |
| `STATE_HOST_DIR` | `./data/state` | State folder on the server: only the SQLite database (compose, `/state`) |
| `PUID` / `PGID` | `1000` / `1000` | User and group the downloader runs as |
| `MEDIA_DIR` | `/media` | Download folder inside the container |
| `STATE_DIR` | `/state` | State folder inside the container |
| `MOVIES_SUBDIR` | `Фильмы` | Movies subfolder |
| `TV_SUBDIR` | `Сериалы` | Shows subfolder |
| `PORT` | `8787` | Service port |
| `PUBLIC_URL` | empty | Service address for the plugin, when an explicit one is needed |
| `LAMPAC_URL` | empty | Lampac address for the plugin, when an explicit one is needed |
| `MAX_PARALLEL` | `1` | How many downloads run at once |
| `FRAGMENTS` | `8` | Parallel HLS fragments |
| `CONNECTIONS` | `8` | aria2 connections for direct files |
| `API_TOKEN` | empty | API token (see the security warning) |
| `KEEP_FINISHED_DAYS` | `14` | Days to keep failed and canceled tasks in the list (finished downloads stay; this cleanup never deletes files) |

## Troubleshooting

**Lampa cannot see the server.** Check the server IP and port, `curl http://<server>:8787/health` from another device on the network, and the firewall rules. If the plugin shows "DLNA server unavailable", also check `PUBLIC_URL`. Logs:

```bash
docker compose logs -f downloader
```

**"The link has expired".** Links from online sources are short-lived. Send the movie again from Lampa, or press retry in "Downloads" if the link still works.

**A file does not play.** Look at what is inside the file, and at the logs:

```bash
docker compose exec downloader ffprobe "/media/Фильмы/Title (Year)/Title (Year).mp4"
docker compose logs downloader
```

**No picture in DLNA.** The metadata (description, picture) is in `tmdb/` and `thumbs/` inside the download folder. The downloader writes it after a download finishes; Lampac only reads it. Check:

- the logs for metadata write errors (`metadata write failed`): `docker compose logs downloader`;
- that `tmdb/` and `thumbs/` belong to `PUID:PGID` (`ls -ln "<MEDIA_HOST_DIR>"`); if not, repeat the `chown` from "Folders and permissions";
- that `lampac` is running (`docker compose ps`) and the download folder is mounted into it as `/media`.

**No "DLNA" in the menu.** Check that Lampac answers: `curl -I http://<server>:9118/dlna.js`. Set `LAMPAC_URL` if Lampac is reachable at another address.

## Development

```bash
make test-unit      # fast tests without external tools
make test           # the whole suite in Docker (ffmpeg, aria2, yt-dlp)
make test-plugin    # plugin tests
```

Local run: without `.env`, the folders are created in `./data/` next to the project.

```bash
make up
```

## Post-install checklist

A checklist for a manual check on your own server and Lampa device.

- [ ] `/health` answers 200.
- [ ] The plugin is loaded, the menu has "Downloads" and "DLNA", the header has the downloads button after search.
- [ ] A normal click on a video plays it at once; a long press shows "Download to DLNA" in the menu.
- [ ] A task shows percent and speed.
- [ ] While a movie downloads it is not in DLNA; once done it appears with a picture.
- [ ] The finished file is in `Фильмы/Title (Year)/` and plays.
- [ ] An episode is in `Сериалы/…/Season NN/…SNNEMM`.
- [ ] The "DLNA" button on the card works, and the watch position is shared with online playback.
- [ ] Turning the internet off for 60 s does not fail the task.
- [ ] After a container restart the download continues.
- [ ] With the service stopped, Lampa works as without the plugin.
- [ ] With the server fully off, Lampa starts and plays online as usual.
- [ ] Stopping the container after Lampa started: "Download to DLNA" shows "DLNA server unavailable", playback works.
- [ ] After "Remove from list" on a finished download, the "DLNA" button on the card still plays it.
