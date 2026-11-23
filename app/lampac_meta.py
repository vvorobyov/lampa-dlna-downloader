"""TMDB metadata and thumbnails in the layout Lampac's DLNA module reads from the media folder."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.config import Settings
from app.db import TaskRecord
from app.logs import get_logger, redact_text, redact_url
from app.urlguard import UrlRejected, check_host, check_url_syntax

log = get_logger("app.lampac_meta")

THUMB_MAX_BYTES = 5 * 1024 * 1024
THUMB_TIMEOUT_SECONDS = 10.0
# Limit for the whole picture download: a server trickling bytes would never hit the per-read timeout.
THUMB_TOTAL_TIMEOUT_SECONDS = 20.0


def lampac_key(s: str) -> str:
    """File-name key Lampac derives from a folder name or a '/'-separated relative path."""
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def _dump(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def write_card_meta(media_dir: Path, *, folder_name: str, meta_rel_dirs: list[str], card: dict,
                    media_type: str, season: int | None) -> None:
    """Write the card JSON for the title folder and for every listed directory; never overwrite."""
    card = dict(card)
    if media_type == "tv" and not card.get("number_of_seasons"):
        card["number_of_seasons"] = max(season or 1, 1)
    data = _dump(card)
    for name in dict.fromkeys([folder_name, *meta_rel_dirs]):
        path = media_dir / "tmdb" / f"{lampac_key(name)}.json"
        if not path.exists():
            _write_atomic(path, data)


def _episode_count(path: Path) -> int:
    try:
        episodes = json.loads(path.read_text(encoding="utf-8")).get("episodes")
    except (OSError, ValueError, AttributeError):
        return 0
    return len(episodes) if isinstance(episodes, list) else 0


def write_season_meta(media_dir: Path, tmdb_id: int, season: int, season_data: dict) -> None:
    """Write the season JSON, replacing an existing one only if the new data has more episodes."""
    path = media_dir / "tmdb" / f"{tmdb_id}_season-{season}.json"
    episodes = season_data.get("episodes")
    new_count = len(episodes) if isinstance(episodes, list) else 0
    if path.exists() and new_count <= _episode_count(path):
        return
    _write_atomic(path, _dump(season_data))


async def save_thumb(media_dir: Path, folder_name: str, url: str, *, client: httpx.AsyncClient,
                     allow_private: bool) -> None:
    """Download the folder picture. Any problem (bad URL, redirect, non-image, too big) skips it."""
    path = media_dir / "thumbs" / f"{lampac_key(folder_name)}.jpg"
    if path.exists():
        return
    safe_url = redact_url(url)
    try:
        if allow_private:
            if urlsplit(url).scheme not in ("http", "https"):
                raise UrlRejected("unsupported scheme")
        else:
            check_url_syntax(url)
            await check_host(urlsplit(url).hostname or "")
        body = await asyncio.wait_for(_fetch_image(client, url), THUMB_TOTAL_TIMEOUT_SECONDS)
    except UrlRejected:
        log.info("thumb url rejected", extra={"url": safe_url})
        return
    except TimeoutError:
        log.info("thumb download timed out", extra={"url": safe_url})
        return
    except httpx.HTTPError as exc:
        log.info("thumb download failed", extra={"url": safe_url, "error": redact_text(str(exc))})
        return
    if body is not None:
        _write_atomic(path, body)


async def _fetch_image(client: httpx.AsyncClient, url: str) -> bytes | None:
    async with client.stream("GET", url, follow_redirects=False, timeout=THUMB_TIMEOUT_SECONDS) as response:
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if response.status_code != 200 or not content_type.startswith("image/"):
            log.info("thumb skipped", extra={"url": redact_url(url), "status": response.status_code,
                                             "content_type": content_type})
            return None
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > THUMB_MAX_BYTES:
                log.info("thumb too large", extra={"url": redact_url(url)})
                return None
            chunks.append(chunk)
    return b"".join(chunks) or None


def _log_failure(task: TaskRecord, what: str, exc: Exception) -> None:
    log.warning("metadata write failed", extra={
        "task_id": task.id, "part": what, "error": redact_text(f"{type(exc).__name__}: {exc}"),
    })


async def write_meta(task: TaskRecord, settings: Settings, client: httpx.AsyncClient) -> None:
    """Write whatever metadata the task carries: card JSON, season JSON and folder thumbnail.

    Each part is written on its own: one failing (a full disk, a folder with wrong owner)
    is logged and does not keep the others from being written.
    """
    request = task.request
    card = request.get("card")
    season_data = request.get("season_data")
    thumb_url = request.get("thumb_url")
    media_dir = settings.media_dir
    if task.folder_name and isinstance(card, dict) and card:
        try:
            write_card_meta(media_dir, folder_name=task.folder_name, meta_rel_dirs=task.meta_rel_dirs,
                            card=card, media_type=task.media_type or "movie", season=task.season)
        except Exception as exc:
            _log_failure(task, "card", exc)
    if (task.media_type == "tv" and task.tmdb_id and task.season and isinstance(season_data, dict)
            and season_data):
        try:
            write_season_meta(media_dir, task.tmdb_id, task.season, season_data)
        except Exception as exc:
            _log_failure(task, "season", exc)
    if task.folder_name and isinstance(thumb_url, str) and thumb_url:
        try:
            await save_thumb(media_dir, task.folder_name, thumb_url, client=client,
                             allow_private=settings.allow_private_targets)
        except Exception as exc:
            _log_failure(task, "thumb", exc)
