"""Background download worker: claims queued tasks and runs yt-dlp for each of them."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import dataclasses
import functools
import os
import re
import shutil
import signal
import time
import traceback
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from app import lampac_meta, postprocess
from app.config import Settings
from app.db import ACTIVE, Database, Status, TaskRecord
from app.messages import TEXTS
from app.naming import FINAL_EXTENSIONS
from app.downloader import (
    FailureKind,
    Progress,
    build_ytdlp_argv,
    classify_failure,
    parse_aria2_line,
    parse_progress_line,
)
from app.logs import get_logger, redact_text, redact_url
from app.naming import existing_final
from app.streams import Source, StreamType, choose_source, detect_stream_type
from app.urlguard import HostLookupFailed, LinkExpired, Resolver, UrlRejected, default_resolver, preflight

FinalizeFn = Callable[[TaskRecord, Path], Awaitable[Path]]

log = get_logger("app.worker")

DISPATCH_INTERVAL_SECONDS = 2.0
PROGRESS_INTERVAL_SECONDS = 1.0
TERMINATE_GRACE_SECONDS = 5.0
READER_DRAIN_SECONDS = 5.0
PREFLIGHT_TIMEOUT_SECONDS = 20.0
STDERR_TAIL_LINES = 50
# How often a running download checks that its temp folder still exists.
TEMP_CHECK_INTERVAL_SECONDS = 1.0
# Pauses before the 2nd, 3rd, ... attempt; the last value repeats.
RETRY_BACKOFF_SECONDS: tuple[float, ...] = (2.0, 5.0)
MAX_ATTEMPTS = 3
MAX_EXPIRED_HITS = 3
# Expired-link failures a task may have in total, even if progress keeps resetting the run.
MAX_EXPIRED_TOTAL = 10
# While the network is unreachable (no connection at all), wait with a doubling pause
# instead of spending attempts; give up after this much waiting in a row.
NETWORK_BACKOFF_INITIAL_SECONDS = 2.0
NETWORK_BACKOFF_MAX_SECONDS = 60.0
NETWORK_WAIT_LIMIT_SECONDS = 30 * 60.0
PURGE_INTERVAL_SECONDS = 3600.0
# A download whose byte count and fragment number have not moved for this long is stuck
# (yt-dlp and aria2c retry forever on their own): it is killed and counted as a failed attempt.
STALL_TIMEOUT_SECONDS = 20 * 60.0
# Folders in the media folder where Lampac's DLNA module reads TMDB metadata and pictures.
META_SUBDIRS = ("tmdb", "thumbs")

_LINE_SPLIT_RE = re.compile(r"[\r\n]")

MSG_INTERNAL = TEXTS["internal_download"]
MSG_NO_OUTPUT = TEXTS["no_output"]
ERR_EXPIRED = TEXTS["expired"]
ERR_FAILED = TEXTS["failed_attempts"]
ERR_SPACE = TEXTS["no_space"]
ERR_TEMP_GONE = TEXTS["temp_gone"]
MSG_STALLED = TEXTS["stalled"]
MSG_EXIT_CODE = TEXTS["exit_code"]

# Matches an HTTP 403/404/410 in yt-dlp's ("HTTP Error 403") and aria2c's ("status=403") output.
_STALL_EXPIRED_RE = re.compile(r"HTTP Error (?:403|404|410)\b|status=(?:403|404|410)\b")
# Files in the temp folder that are not a finished download: partial data, resume state,
# yt-dlp's per-format pieces before merging ("video.f137.mp4") and ffmpeg's temporary files.
_NOT_OUTPUT_RE = re.compile(r"\.(?:part|ytdl|aria2)\b|\.f[\w-]+\.|\.temp\.")
# Prefix of the remuxed file the finalizer writes next to the download.
_REMUX_PREFIX = "out."

# Key in the task's stored request: set once the main link expired and the reserve link took over.
USE_RESERVE_KEY = "use_reserve"
# Key in the task's stored request: how many expired-link failures the task has had in total.
EXPIRED_TOTAL_KEY = "expired_total"
# Key in the task's stored request: name of the finished download in the temp folder, when it
# is not the usual work file (yt-dlp merged separate video and audio into a file of its own).
WORK_NAME_KEY = "work_name"


def temp_dir(settings: Settings, task_id: str) -> Path:
    """Where an unfinished download lives; Lampac hides folders whose name contains "temp"."""
    return settings.media_dir / ".temp" / task_id


def work_file(temp: Path, stream_type: StreamType) -> Path:
    return temp / ("video.ts" if stream_type is StreamType.HLS else "video.bin")


def resolve_output(temp: Path, expected: Path) -> Path | None:
    """The file yt-dlp produced: `expected` if it exists, else the only finished file in `temp`.

    When a stream has separate video and audio, yt-dlp downloads each and merges them into a
    file whose extension it picks itself, so the expected name may not exist.
    """
    if expected.is_file():
        return expected
    try:
        candidates = [p for p in temp.iterdir() if p.is_file() and not p.is_symlink()
                      and not p.name.startswith(_REMUX_PREFIX) and not _NOT_OUTPUT_RE.search(p.name)]
    except OSError:
        return None
    return candidates[0] if len(candidates) == 1 else None


def present_bytes(temp: Path) -> int:
    """Disk space the task's partial files already take (sparse files count only written data)."""
    total = 0
    try:
        entries = list(temp.rglob("*"))
    except OSError:
        return 0
    for entry in entries:
        try:
            st = entry.lstat()
        except OSError:
            continue
        if entry.is_file():
            total += min(st.st_size, st.st_blocks * 512)
    return total


def source_for(task: TaskRecord) -> Source:
    request = task.request or {}
    return choose_source(
        request.get("url") or "",
        request.get("qualities"),
        request.get("selected_quality"),
        request.get("url_reserve"),
    )


def active_url(task: TaskRecord) -> str:
    """The link to download from now: the reserve one once the main link has expired."""
    source = source_for(task)
    if (task.request or {}).get(USE_RESERVE_KEY) and source.reserve_url:
        return source.reserve_url
    return source.url


def describe_exception(exc: BaseException) -> str:
    """Traceback text with URLs redacted: exception messages often quote the full stream URL."""
    return redact_text("".join(traceback.format_exception(exc)))


def required_free_bytes(settings: Settings, stream_type: StreamType, total: int | None,
                        present: int = 0) -> int:
    """Space a download needs: HLS is stored twice for a while when it is repackaged.

    `present` is what a resumed download already has on disk; only the rest is still needed.
    """
    if not total:
        return settings.min_free_bytes
    need = total * (2 if stream_type is StreamType.HLS else 1) - present
    return max(settings.min_free_bytes, need)


class DownloadError(Exception):
    """The task failed for good; `message` is what the user sees."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class AttemptFailed(Exception):
    """One attempt failed in a way that another attempt may fix."""

    def __init__(self, kind: FailureKind, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason


class Worker:
    """Runs up to `settings.max_parallel` downloads at once.

    Each download runs yt-dlp in its own process group so that stopping kills
    yt-dlp together with its helpers (aria2c, ffmpeg).
    """

    def __init__(
        self,
        db: Database,
        settings: Settings,
        *,
        http: httpx.AsyncClient | None = None,
        finalize: FinalizeFn | None = None,
        resolver: Resolver = default_resolver,
    ) -> None:
        self._db = db
        self._settings = settings
        self._http = http
        self._owns_http = http is None
        self._finalize = finalize or functools.partial(postprocess.finalize, media_dir=settings.media_dir)
        # DNS lookup used to vet download hosts; replaceable so tests can simulate DNS outages.
        self._resolver = resolver
        # URL each running task was actually downloaded from (after redirects).
        self._final_urls: dict[str, str] = {}
        self._wake = asyncio.Event()
        self._dispatcher: asyncio.Task | None = None
        self._housekeeper: asyncio.Task | None = None
        self._jobs: dict[str, asyncio.Task] = {}
        # Removals of deleted tasks still in progress; held here so they are not garbage-collected.
        self._cleanups: dict[str, asyncio.Future] = {}
        # Tasks found in `processing` at start: they only need finalizing and wait for a free slot.
        self._leftovers: deque[TaskRecord] = deque()
        self._stopping = False

    # Lifecycle

    async def start(self) -> None:
        """Recover what a previous run left behind, then start taking tasks from the queue."""
        if self._dispatcher is not None:
            return
        self._stopping = False
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=PREFLIGHT_TIMEOUT_SECONDS)
        requeued = self._db.requeue_downloading()
        if requeued:
            log.info("interrupted downloads requeued", extra={"count": requeued})
        self._make_meta_dirs()
        await self._remove_orphan_temp_dirs()
        # Removals a previous run did not finish go on where they stopped.
        for task in self._db.list_status(Status.deleting):
            self._start_removal(task.id, None)
        self._purge_finished()
        self._leftovers = deque(self._db.list_status(Status.processing))
        self._dispatcher = asyncio.create_task(self._dispatch_loop(), name="worker-dispatcher")
        self._housekeeper = asyncio.create_task(self._housekeeping_loop(), name="worker-housekeeping")

    async def stop(self) -> None:
        """Stop dispatching and kill running downloads; task statuses stay as they are."""
        self._stopping = True
        for background in (self._dispatcher, self._housekeeper):
            if background is not None:
                background.cancel()
                # Whatever it died of, downloads must still be killed below.
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await background
        self._dispatcher = self._housekeeper = None
        jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel()
        # Each job kills its own process group when cancelled.
        await asyncio.gather(*jobs, return_exceptions=True)
        self._jobs.clear()
        # Let deleted downloads finish removing their files.
        await asyncio.gather(*self._cleanups.values(), return_exceptions=True)
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    def wake(self) -> None:
        self._wake.set()

    def active_ids(self) -> set[str]:
        """Tasks with a running job or a deleted download whose files are still being removed."""
        return set(self._jobs) | set(self._cleanups)

    async def delete(self, task_id: str, *, wait: bool = True, files: bool = False) -> TaskRecord | None:
        """Remove a task that has not finished: stop its download, then delete its partial
        files, the folders it left empty and their metadata, and the record last.

        A finished task is left as it is, unless `files` is set: then it goes the same way,
        its file in the library included. Returns the task as it is now. The task is marked
        `deleting` first, so a restart finishes the removal. With `wait=False` it returns
        right after that and the removal goes on in the background.
        """
        record = self._db.get(task_id)
        if record is None or (record.status is Status.done and not files):
            return record
        if record.status is not Status.deleting:
            # Written first, with nothing awaited before the job is told to stop, so the job
            # cannot overwrite it and the dispatcher will not pick the task up again.
            record = self._db.update(task_id, status=Status.deleting, speed_bps=None, eta_seconds=None)
        removal = self._cleanups.get(task_id) or self._start_removal(task_id, self._jobs.get(task_id))
        if wait:
            # Shielded: the removal goes on if our caller goes away.
            await asyncio.shield(removal)
        return record

    def _start_removal(self, task_id: str, job: asyncio.Task | None) -> asyncio.Future:
        if job is not None:
            job.cancel()
        removal = asyncio.ensure_future(self._remove_task(task_id, job))
        self._cleanups[task_id] = removal
        removal.add_done_callback(lambda done, task_id=task_id: self._removal_done(task_id, done))
        log.info("download deleted", extra={"task_id": task_id})
        return removal

    def _removal_done(self, task_id: str, removal: asyncio.Future) -> None:
        if self._cleanups.get(task_id) is removal:
            del self._cleanups[task_id]
        if not removal.cancelled() and removal.exception() is not None:
            log.error("task removal failed",
                      extra={"task_id": task_id, "error": describe_exception(removal.exception())})

    async def _remove_task(self, task_id: str, job: asyncio.Task | None) -> None:
        if job is not None:
            # The job kills its process group on the way out; wait for that before deleting files.
            await asyncio.wait({job})
        task = self._db.get(task_id)
        if task is None:
            return
        await _remove_path_async(temp_dir(self._settings, task_id))
        await asyncio.to_thread(self._remove_task_leftovers, task)
        # Last: until here the task stays marked `deleting`, so an interrupted removal resumes.
        self._db.delete(task_id)

    def _remove_task_leftovers(self, task: TaskRecord) -> None:
        """Files and folders an unfinished task may have left in the library, and their metadata.

        A finished task removed with its file has that file recorded; it goes too, if it is
        inside the library. Only what nothing else uses goes: a file a finished task owns, a
        folder that is not empty and the metadata of a folder that still exists all stay.
        """
        media = self._settings.media_dir
        if task.final_path:
            # Checked by the path alone: a symlink in its place is unlinked, never followed, so
            # its target, wherever it is, stays.
            rel = os.path.normpath(task.final_path)
            if os.path.isabs(rel) or rel == os.pardir or rel.startswith(os.pardir + os.sep):
                log.warning("final file outside the library left in place", extra={"task_id": task.id})
            else:
                final = media / rel
                if (final.is_file() or final.is_symlink()) and not self._db.owns_file(task.final_path):
                    _remove_path(final)
        elif task.rel_dir and task.final_stem:
            # A file moved into the library just as the task was stopped, before it was marked done.
            # A finished task knows its file, so files under the same name are left alone.
            for ext in FINAL_EXTENSIONS:
                rel = f"{task.rel_dir}/{task.final_stem}.{ext}"
                if (media / rel).is_file() and not self._db.owns_file(rel):
                    _remove_path(media / rel)
        if task.rel_dir:
            _remove_empty_dirs(media, task.rel_dir)
        # Metadata keys and the library folder each one describes. The title folder's key is
        # its bare name; it sits right under the movies or shows folder.
        described: dict[str, str] = {name: name for name in task.meta_rel_dirs if name}
        if task.folder_name:
            top = Path(task.rel_dir).parts[:1] if task.rel_dir else ()
            described.setdefault(task.folder_name, "/".join([*top, task.folder_name]))
        for key_name, rel in described.items():
            if (media / rel).exists():
                continue
            key = lampac_meta.lampac_key(key_name)
            _remove_path(media / "tmdb" / f"{key}.json")
            _remove_path(media / "thumbs" / f"{key}.jpg")
        if (task.media_type == "tv" and task.tmdb_id and task.season and task.rel_dir
                and not (media / task.rel_dir).exists()):
            _remove_path(media / "tmdb" / f"{task.tmdb_id}_season-{task.season}.json")

    # Housekeeping

    def _purge_finished(self) -> None:
        """Remove failed and canceled tasks kept longer than KEEP_FINISHED_DAYS."""
        before = datetime.now(timezone.utc) - timedelta(days=self._settings.keep_finished_days)
        try:
            old = self._db.finished_before(before)
            for task in old:
                self._db.update(task.id, status=Status.deleting)
                if task.id not in self._cleanups:
                    self._start_removal(task.id, None)
        except Exception as exc:
            log.error("purge failed", extra={"error": describe_exception(exc)})
            return
        if old:
            log.info("old finished tasks purged", extra={"count": len(old)})

    def _make_meta_dirs(self) -> None:
        """Create the metadata folders up front, so they belong to the user this service runs as."""
        for name in META_SUBDIRS:
            try:
                (self._settings.media_dir / name).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                log.error("cannot create metadata folder",
                          extra={"folder": name, "error": describe_exception(exc)})

    async def _remove_orphan_temp_dirs(self) -> None:
        """Delete leftovers in the temp folder that no active task owns."""
        root = self._settings.media_dir / ".temp"
        try:
            active = {task.id for status in ACTIVE for task in self._db.list_status(status)}
            entries = list(root.iterdir()) if root.is_dir() else []
        except Exception as exc:
            log.error("temp cleanup failed", extra={"error": describe_exception(exc)})
            return
        for entry in entries:
            if entry.name in active:
                continue
            log.info("removing orphan temp entry", extra={"entry": entry.name})
            await _remove_path_async(entry)

    async def _housekeeping_loop(self) -> None:
        while True:
            await asyncio.sleep(PURGE_INTERVAL_SECONDS)
            self._purge_finished()

    # Dispatching

    async def _dispatch_loop(self) -> None:
        while not self._stopping:
            self._wake.clear()
            try:
                self._fill_slots()
            except Exception as exc:
                # A database hiccup must not stop the queue for good; try again later.
                log.error("dispatch failed", extra={"error": describe_exception(exc)})
                await asyncio.sleep(DISPATCH_INTERVAL_SECONDS)
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), DISPATCH_INTERVAL_SECONDS)

    def _fill_slots(self) -> None:
        while len(self._jobs) < max(self._settings.max_parallel, 1):
            task = self._next_leftover() or self._db.claim_next()
            if task is None:
                return
            self._spawn(task)

    def _next_leftover(self) -> TaskRecord | None:
        while self._leftovers:
            task = self._db.get(self._leftovers.popleft().id)
            # It may have been canceled while waiting for a slot.
            if task is not None and task.status is Status.processing:
                return task
        return None

    def _spawn(self, task: TaskRecord) -> None:
        job = asyncio.create_task(self._run(task), name=f"download-{task.id}")
        self._jobs[task.id] = job
        job.add_done_callback(lambda done, task_id=task.id: self._job_done(task_id, done))

    def _job_done(self, task_id: str, job: asyncio.Future) -> None:
        # A retried task may already run as a newer job under the same id: leave that one alone.
        if self._jobs.get(task_id) is job:
            del self._jobs[task_id]
        if not self._stopping:
            self.wake()

    # One task

    async def _run(self, task: TaskRecord) -> None:
        log.info("task started", extra={"task_id": task.id, "status": task.status.value})
        try:
            if task.status is Status.processing:
                final = await self._finalize_leftover(task)
            else:
                final = await self._download_with_retries(task)
            # A finalizer that put the file outside the media folder is a bug, not a success.
            final_path = final.relative_to(self._settings.media_dir).as_posix()
            size = final.stat().st_size
        except asyncio.CancelledError:
            log.info("download interrupted", extra={"task_id": task.id})
            raise
        except DownloadError as exc:
            await self._fail(task.id, exc.message)
            return
        except UrlRejected as exc:
            await self._fail(task.id, exc.message)
            return
        except postprocess.ProcessingError as exc:
            # Deterministic: a retry would hit the same broken or conflicting file.
            await self._fail(task.id, str(exc))
            return
        except Exception as exc:
            log.error("download crashed", extra={"task_id": task.id, "error": describe_exception(exc)})
            await self._fail(task.id, MSG_INTERNAL)
            return
        finally:
            self._final_urls.pop(task.id, None)
        self._db.update(
            task.id,
            status=Status.done,
            final_path=final_path,
            downloaded_bytes=size,
            progress=100.0,
            speed_bps=None,
            eta_seconds=0,
            error=None,
            finished_at=datetime.now(timezone.utc),
        )
        log.info("download finished", extra={"task_id": task.id})
        # The file is playable already; pictures and descriptions follow.
        await self._write_meta(task)

    async def _write_meta(self, task: TaskRecord) -> None:
        """Metadata is a bonus for Lampac: its failure must never fail a finished download."""
        assert self._http is not None
        try:
            await lampac_meta.write_meta(task, self._settings, self._http)
        except Exception as exc:
            log.warning("metadata write failed",
                        extra={"task_id": task.id, "error": redact_text(describe_exception(exc))})

    async def _fail(self, task_id: str, message: str) -> None:
        log.warning("download failed", extra={"task_id": task_id, "error": message})
        # Files go first: once the status says "failed", nothing of the task is left on disk.
        await _remove_path_async(temp_dir(self._settings, task_id))
        self._db.update(task_id, status=Status.failed, error=message,
                        speed_bps=None, eta_seconds=None, finished_at=datetime.now(timezone.utc))

    async def _download_with_retries(self, task: TaskRecord) -> Path:
        """Run attempts until one succeeds or the task runs out of them.

        Counters live in the database, so a restart continues the same count.
        Expired links and other failures are counted separately: an expired
        link fails the task after MAX_EXPIRED_HITS in a row (any progress breaks
        the run), anything else after MAX_ATTEMPTS failures in total.
        """
        retry = 0
        network_waited = 0.0
        network_pause = NETWORK_BACKOFF_INITIAL_SECONDS
        while True:
            try:
                return await self._attempt(task)
            except (httpx.TransportError, HostLookupFailed) as exc:
                # No connection to the server at all (network or DNS down, still booting,
                # link dropped): wait for it to come back without spending an attempt.
                reason = redact_text(f"{type(exc).__name__}: {exc}".strip())
                if network_waited >= NETWORK_WAIT_LIMIT_SECONDS:
                    raise DownloadError(ERR_FAILED.format(reason=reason)) from None
                log.warning("network unavailable, waiting", extra={
                    "task_id": task.id, "pause_seconds": network_pause,
                    "waited_seconds": network_waited, "error": reason,
                })
                await asyncio.sleep(network_pause)
                network_waited += network_pause
                network_pause = min(network_pause * 2, NETWORK_BACKOFF_MAX_SECONDS)
                continue
            except LinkExpired as exc:
                failure = AttemptFailed(FailureKind.EXPIRED, f"HTTP {exc.status}")
            except AttemptFailed as exc:
                failure = exc
            # The server answered, so any wait for the network is over.
            network_waited = 0.0
            network_pause = NETWORK_BACKOFF_INITIAL_SECONDS
            # Progress written during the attempt may have reset the expired counter.
            task = self._db.get(task.id) or task
            if failure.kind is FailureKind.EXPIRED:
                task = await self._on_expired(task)
            else:
                attempts = task.attempts + 1
                task = self._db.update(task.id, attempts=attempts)
                log.warning("download attempt failed", extra={
                    "task_id": task.id, "attempt": attempts, "kind": failure.kind.value,
                    "error": failure.reason,
                })
                if attempts >= MAX_ATTEMPTS:
                    raise DownloadError(ERR_FAILED.format(reason=failure.reason))
            await asyncio.sleep(RETRY_BACKOFF_SECONDS[min(retry, len(RETRY_BACKOFF_SECONDS) - 1)])
            retry += 1

    async def _on_expired(self, task: TaskRecord) -> TaskRecord:
        hits = task.expired_hits + 1
        request = dict(task.request or {})
        total = int(request.get(EXPIRED_TOTAL_KEY) or 0) + 1
        request[EXPIRED_TOTAL_KEY] = total
        switch = (hits == 1 and not request.get(USE_RESERVE_KEY)
                  and source_for(task).reserve_url is not None)
        if switch:
            request[USE_RESERVE_KEY] = True
        task = self._db.update(task.id, expired_hits=hits, request=request)
        log.warning("link expired", extra={
            "task_id": task.id, "expired_hits": hits, "expired_total": total,
            "switched_to_reserve": switch,
        })
        if hits >= MAX_EXPIRED_HITS or total >= MAX_EXPIRED_TOTAL:
            raise DownloadError(ERR_EXPIRED)
        if switch:
            # The reserve link may serve a different file, so partial data must not be mixed in.
            temp = temp_dir(self._settings, task.id)
            entries = list(temp.iterdir()) if temp.is_dir() else []
            for entry in entries:
                await _remove_path_async(entry)
        return task

    async def _attempt(self, task: TaskRecord) -> Path:
        """One try: preflight, space check, yt-dlp, finalize. Returns the final file path."""
        url = active_url(task)
        headers = dict((task.request or {}).get("headers") or {})
        assert self._http is not None
        probe = await preflight(url, headers, client=self._http,
                                allow_private=self._settings.allow_private_targets,
                                resolver=self._resolver)
        stream_type = detect_stream_type(probe.final_url, probe.content_type)
        self._final_urls[task.id] = probe.final_url
        # For HLS the probed size is the playlist's, not the video's.
        total = probe.content_length if stream_type is StreamType.DIRECT else None
        task = self._db.update(task.id, stream_type=stream_type.value, total_bytes=total)
        log.info("preflight done", extra={
            "task_id": task.id, "url": redact_url(probe.final_url),
            "stream_type": stream_type.value, "total_bytes": total,
        })
        temp = temp_dir(self._settings, task.id)
        self._check_free_space(stream_type, total, await asyncio.to_thread(present_bytes, temp))

        temp.mkdir(parents=True, exist_ok=True)
        expected = work_file(temp, stream_type)
        argv = build_ytdlp_argv(probe.final_url, stream_type, expected, headers, self._settings)
        await self._download(task, argv, expected, stream_type, total)
        out = resolve_output(temp, expected)
        if out is None:
            raise DownloadError(MSG_NO_OUTPUT if temp.is_dir() else ERR_TEMP_GONE)

        changes: dict = {"status": Status.processing, "speed_bps": None, "eta_seconds": None}
        if out != expected:
            log.info("download produced another file", extra={"task_id": task.id, "file": out.name})
            # Remembered so that finalizing after a restart finds the same file.
            changes["request"] = {**(task.request or {}), WORK_NAME_KEY: out.name}
        task = self._db.update(task.id, **changes)
        final = await self._finalize(task, out)
        await _remove_path_async(temp)
        return final

    async def _finalize_leftover(self, task: TaskRecord) -> Path:
        """Finalize a task whose download completed before the service was restarted."""
        temp = temp_dir(self._settings, task.id)
        expected = work_file(temp, StreamType(task.stream_type or StreamType.DIRECT))
        name = (task.request or {}).get(WORK_NAME_KEY)
        if isinstance(name, str) and name and "/" not in name:
            expected = temp / name
        out = resolve_output(temp, expected)
        if out is None:
            # The restart may have come right after the file was moved into place.
            existing = existing_final(self._settings.media_dir, task.rel_dir or "", task.final_stem or task.id)
            if existing is None:
                raise DownloadError(ERR_TEMP_GONE)
            log.info("leftover already finalized", extra={"task_id": task.id})
            await _remove_path_async(temp)
            return self._settings.media_dir / existing
        final = await self._finalize(task, out)
        await _remove_path_async(temp)
        return final

    def _check_free_space(self, stream_type: StreamType, total: int | None, present: int = 0) -> None:
        need = required_free_bytes(self._settings, stream_type, total, present)
        free = shutil.disk_usage(self._settings.media_dir).free
        if free < need:
            raise DownloadError(ERR_SPACE.format(free=free / 1e9, need=need / 1e9))

    async def _download(self, task: TaskRecord, argv: list[str], out: Path,
                        stream_type: StreamType, total: int | None) -> None:
        progress = _ProgressWriter(self._db, task.id, reset_expired=task.expired_hits > 0,
                                   reset_attempts=task.attempts > 0)
        stall = _StallWatch()
        stderr_tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        # Everything but progress readouts: yt-dlp reports retried fragments on stdout.
        output_tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        temp = out.parent

        def on_stderr(line: str) -> None:
            stderr_tail.append(line)
            output_tail.append(line)

        def on_stdout(line: str) -> None:
            if stream_type is StreamType.HLS:
                parsed = parse_progress_line(line)
                if parsed is None:
                    output_tail.append(line)
                    return
                stall.saw(parsed)
                progress.write(parsed)
                return
            # Direct files go through aria2c, whose console readout yt-dlp passes through.
            # The file size on disk is no use here: aria2c buffers writes and sizes the
            # file to the full length long before the data arrives.
            parsed = parse_aria2_line(line)
            if parsed is None:
                output_tail.append(line)
                return
            if parsed.total_bytes is None and total:
                parsed = dataclasses.replace(parsed, total_bytes=total)
            stall.saw(parsed)
            progress.write(parsed, store_total=total is None)

        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        readers = [
            asyncio.create_task(_read_lines(proc.stdout, on_stdout)),
            asyncio.create_task(_read_lines(proc.stderr, on_stderr)),
        ]
        exited = asyncio.ensure_future(proc.wait())
        try:
            while not exited.done():
                await asyncio.wait({exited}, timeout=TEMP_CHECK_INTERVAL_SECONDS)
                if exited.done():
                    break
                if not temp.is_dir():
                    log.warning("temp dir vanished during download", extra={"task_id": task.id})
                    # The finally block below kills the process group.
                    raise DownloadError(ERR_TEMP_GONE)
                if stall.idle_seconds() >= STALL_TIMEOUT_SECONDS:
                    raise _stalled(task.id, output_tail)
            code = exited.result()
            # A helper left behind in the group would hold the pipes open forever.
            _kill_group(proc, signal.SIGKILL)
            try:
                await asyncio.wait_for(asyncio.gather(*readers), READER_DRAIN_SECONDS)
            except TimeoutError:
                log.warning("output pipes did not close", extra={"task_id": task.id})
        finally:
            for reader in readers:
                reader.cancel()
            await _terminate(proc)
            exited.cancel()
        if code != 0:
            if not temp.is_dir():
                raise DownloadError(ERR_TEMP_GONE)
            raise AttemptFailed(failure_kind(stderr_tail), _failure_message(stderr_tail, code))


def _stalled(task_id: str, output_tail: deque[str]) -> AttemptFailed:
    """The failure for a download that stopped moving; the process group is killed by the caller.

    An HTTP 403/404/410 among the retried requests means the link has expired; anything else
    is treated as a network problem.
    """
    text = "\n".join(output_tail)
    kind = FailureKind.EXPIRED if _STALL_EXPIRED_RE.search(text) else FailureKind.NETWORK
    minutes = max(1, round(STALL_TIMEOUT_SECONDS / 60))
    log.warning("download stalled", extra={"task_id": task_id, "kind": kind.value,
                                           "stall_seconds": STALL_TIMEOUT_SECONDS})
    return AttemptFailed(kind, MSG_STALLED.format(minutes=minutes))


class _StallWatch:
    """Remembers when the download last moved forward: more bytes or a later fragment."""

    def __init__(self) -> None:
        self._last_move = time.monotonic()
        self._bytes = -1
        self._fragment = -1

    def saw(self, p: Progress) -> None:
        moved = False
        if p.downloaded_bytes is not None and p.downloaded_bytes > self._bytes:
            self._bytes = p.downloaded_bytes
            moved = True
        if p.fragment_index is not None and p.fragment_index > self._fragment:
            self._fragment = p.fragment_index
            moved = True
        if moved:
            self._last_move = time.monotonic()

    def idle_seconds(self) -> float:
        return time.monotonic() - self._last_move


class _ProgressWriter:
    """Writes download progress to the database at most once per second.

    The first sign of data arriving also clears the failure counters it was asked to:
    `reset_expired` the expired-link failures in a row, `reset_attempts` the failed
    attempts, so only failures without progress in between add up.
    """

    def __init__(self, db: Database, task_id: str, *, reset_expired: bool = False,
                 reset_attempts: bool = False) -> None:
        self._db = db
        self._task_id = task_id
        self._last_write = 0.0
        self._reset_expired = reset_expired
        self._reset_attempts = reset_attempts
        self._first_bytes: int | None = None

    def _due(self) -> bool:
        now = time.monotonic()
        if now - self._last_write < PROGRESS_INTERVAL_SECONDS:
            return False
        self._last_write = now
        return True

    def _saw_data(self, p: Progress) -> bool:
        if p.downloaded_bytes is None:
            return False
        if self._first_bytes is None:
            self._first_bytes = p.downloaded_bytes
        return p.downloaded_bytes > self._first_bytes

    def write(self, p: Progress, *, store_total: bool = False) -> None:
        """Record a progress sample; `store_total` also saves its total when one is reported."""
        progressed = self._saw_data(p)
        reset = progressed and (self._reset_expired or self._reset_attempts)
        if not reset and not self._due():
            return
        changes: dict = {"speed_bps": p.speed_bps, "eta_seconds": p.eta_seconds}
        percent = p.percent()
        if percent is not None:
            changes["progress"] = percent
        if p.downloaded_bytes is not None:
            changes["downloaded_bytes"] = p.downloaded_bytes
        if store_total and p.total_bytes:
            changes["total_bytes"] = p.total_bytes
        if reset:
            if self._reset_expired:
                changes["expired_hits"] = 0
            if self._reset_attempts:
                changes["attempts"] = 0
            self._reset_expired = self._reset_attempts = False
        self._db.update(self._task_id, **changes)


async def _read_lines(stream: asyncio.StreamReader | None, on_line: Callable[[str], None]) -> None:
    """Drain a pipe to the end, splitting on both \\n and \\r (aria2c redraws lines with \\r)."""
    if stream is None:
        return
    # Incremental decoding: a multi-byte character may be split between two chunks.
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    buffer = ""
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            buffer += decoder.decode(b"", final=True)
            break
        buffer += decoder.decode(chunk)
        *lines, buffer = _LINE_SPLIT_RE.split(buffer)
        for line in lines:
            if line.strip():
                on_line(line)
    if buffer.strip():
        on_line(buffer)


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    """Kill the whole process group: SIGTERM first, SIGKILL if it is still alive after a grace period."""
    try:
        if proc.returncode is None:
            _kill_group(proc, signal.SIGTERM)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), TERMINATE_GRACE_SECONDS)
    finally:
        # Runs even if we are cancelled during the grace period; also catches helpers
        # (aria2c, ffmpeg) that outlive yt-dlp in the same group.
        _kill_group(proc, signal.SIGKILL)
    if proc.returncode is None:
        await proc.wait()


def _remove_empty_dirs(root: Path, rel_dir: str) -> None:
    """Remove `rel_dir` under `root` and then its parents, as long as each one is empty.

    The top folder of the path (movies or shows) is always kept.
    """
    parts = Path(rel_dir).parts
    for depth in range(len(parts), 1, -1):
        try:
            (root.joinpath(*parts[:depth])).rmdir()
        except OSError:
            return


def _remove_path(path: Path) -> None:
    """Delete a file or a whole folder (a symlink itself, never its target); ignore errors."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            path.unlink()


async def _remove_path_async(path: Path) -> None:
    """`_remove_path` in a worker thread: deleting a large partial file can block for a while."""
    await asyncio.to_thread(_remove_path, path)


def _kill_group(proc: asyncio.subprocess.Process, sig: signal.Signals) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sig)


def _last_error_line(stderr_tail: deque[str]) -> str | None:
    for line in reversed(stderr_tail):
        if line.startswith("ERROR:"):
            return line.strip()
    return None


def failure_kind(stderr_tail: deque[str]) -> FailureKind:
    """Classify by yt-dlp's final ERROR line: earlier lines may be warnings about retried fragments."""
    return classify_failure(_last_error_line(stderr_tail) or "\n".join(stderr_tail))


def _failure_message(stderr_tail: deque[str], code: int) -> str:
    line = _last_error_line(stderr_tail)
    if line is not None:
        return redact_text(line)
    return MSG_EXIT_CODE.format(code=code)
