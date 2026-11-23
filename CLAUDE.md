# Lampa DLNA Downloader

Python 3.12 / FastAPI service for a NAS or home server: downloads video streams sent from Lampa into the media folder that Lampac (DLNA module) serves.

## Commands

- `make test` — build the `test` Docker stage and run the whole suite inside it (ffmpeg, aria2, yt-dlp available, so integration tests run too).
- `make test-unit` — local run without integration tests: `uv run --python 3.12 pytest -m "not integration"`.
- `make test-plugin` — plugin tests (`plugin/`, npm).
- `make up` — `docker compose up -d --build` (services `downloader` on 8787 and `lampac` on 9118).
- Local compose without touching the real media paths: `MEDIA_HOST_DIR=./.local-data/media STATE_HOST_DIR=./.local-data/state docker compose up -d --build downloader`.

## Layout

- `app/` — service code:
  - `main.py` app factory and lifespan (database, worker); `config.py` env settings; `logs.py` JSON logging and URL redaction; `health.py` `/health` with tool versions.
  - `api.py` — `/api/downloads` (create, list, get, retry, delete/hide) and `/api/library`, plus the token and body-size guard.
  - `db.py` — SQLite task store (`TaskRecord`, statuses, additive column migrations).
  - `worker.py` — download queue: preflight, free-space check, yt-dlp process groups, progress, stall watchdog, retries, expired links, finalizing leftovers after a restart.
  - `downloader.py` — yt-dlp/aria2c command line, progress parsing, failure classification.
  - `postprocess.py` — ffprobe checks, remux (`-c copy`) and the move into the library.
  - `naming.py` — target folders and file names, sanitizing, duplicate detection.
  - `streams.py` — HLS vs direct detection, quality and reserve-link choice; `urlguard.py` — SSRF checks and redirect-aware preflight.
  - `lampac_meta.py` — TMDB JSON and thumbnails for Lampac DLNA (`tmdb/`, `thumbs/`); `urls.py` — public addresses of this service and Lampac.
  - `messages.py` — every user-facing message under a stable code; error answers and tasks carry the code and values so the plugin shows them in the viewer's language (add a new message here and its `err_<code>` translations to `L10N` in `plugin.js`).
  - `plugin_route.py` serves `/plugin.js`; `cors.py` CORS and Private Network Access.
- `plugin/` — the Lampa plugin: `plugin.js` (ES5, one IIFE; the service fills in its address and token when serving it; `L10N` holds every text in Lampa's 13 languages) and `test/` (Node `node:test` suite with a Lampa stub; `make test-plugin`).
- `tests/` — pytest suite (`asyncio_mode = auto`; mark tests needing external tools with `@pytest.mark.integration`); `tests/support/` has the faulty HTTP server, ffmpeg fixtures and worker helpers.
- `lampac/init.conf` — Lampac config mounted into the `lampac` container; enables DLNA over `/media`.
- `.local-data/` — local media and state for development (gitignored).

## Rules

- Commit titles follow semantic-release (`feat(scope): ...`), in English.
