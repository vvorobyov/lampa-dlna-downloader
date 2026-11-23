"""Checks a downloaded file with ffprobe, remuxes HLS output and moves the result into the library."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from app.db import TaskRecord
from app.logs import get_logger, redact_text
from app.messages import TEXTS
from app.streams import StreamType

log = get_logger("app.postprocess")

PROBE_TIMEOUT_SECONDS = 60.0
STDERR_TAIL_LINES = 20

MP4_VIDEO_CODECS = {"h264", "hevc", "av1", "mpeg4"}
MP4_AUDIO_CODECS = {"aac", "mp3", "ac3", "eac3", "alac", "flac", "opus"}
WEBM_CODECS = {"vp8", "vp9", "av1", "opus", "vorbis"}

ERR_NO_VIDEO = TEXTS["no_video"]
ERR_ZERO_DURATION = TEXTS["zero_duration"]
ERR_UNREADABLE = TEXTS["unreadable"]
ERR_REMUX = TEXTS["remux_failed"]
ERR_EXISTS = TEXTS["file_exists"]


class ProcessingError(Exception):
    """The downloaded file cannot be put into the library; the message is shown to the user."""


@dataclass
class ProbeInfo:
    format_name: str
    has_video: bool
    duration: float
    video_codec: str | None
    audio_codecs: list[str]


async def _run(argv: list[str], timeout: float | None = None) -> tuple[int, bytes, str]:
    """Run a tool without a shell; returns exit code, stdout and a redacted stderr tail."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout)
    except BaseException:
        # Timeout or cancellation: do not leave the tool running.
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        raise
    tail = deque(stderr.decode("utf-8", errors="replace").splitlines(), maxlen=STDERR_TAIL_LINES)
    return proc.returncode or 0, stdout, redact_text("\n".join(tail))


async def probe(path: Path) -> ProbeInfo:
    argv = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        code, stdout, err = await _run(argv, PROBE_TIMEOUT_SECONDS)
    except TimeoutError:
        raise ProcessingError(ERR_UNREADABLE) from None
    if code != 0:
        log.warning("ffprobe failed", extra={"code": code, "stderr": err})
        raise ProcessingError(ERR_UNREADABLE)
    try:
        data = json.loads(stdout)
    except ValueError:
        raise ProcessingError(ERR_UNREADABLE) from None
    streams = data.get("streams") or []
    # Cover art in audio files is a "video" stream flagged as an attached picture.
    videos = [s for s in streams
              if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    fmt = data.get("format") or {}
    try:
        duration = float(fmt.get("duration") or 0)
    except ValueError:
        duration = 0.0
    return ProbeInfo(
        format_name=fmt.get("format_name") or "",
        has_video=bool(videos),
        duration=duration,
        video_codec=videos[0].get("codec_name") if videos else None,
        audio_codecs=[s.get("codec_name") or "" for s in audios],
    )


def container_ext(format_name: str, codecs: list[str] | None = None) -> str | None:
    """File extension for an ffprobe container name; `codecs` tells WebM from general Matroska.

    None for a container the library does not keep as it is (FLV and the like): such a file
    is repackaged into mkv. ffprobe reports MOV and MP4 as one family, kept as mp4.
    """
    names = set(format_name.split(","))
    if "mp4" in names:
        return "mp4"
    if "matroska" in names:
        return "webm" if codecs and set(codecs) <= WEBM_CODECS else "mkv"
    if "mpegts" in names:
        return "ts"
    if "avi" in names:
        return "avi"
    return None


def mp4_compatible(info: ProbeInfo) -> bool:
    return info.video_codec in MP4_VIDEO_CODECS and all(c in MP4_AUDIO_CODECS for c in info.audio_codecs)


def _codecs(info: ProbeInfo) -> list[str]:
    return [*([info.video_codec] if info.video_codec else []), *info.audio_codecs]


def _target(media_dir: Path, task: TaskRecord, ext: str) -> Path:
    return media_dir / (task.rel_dir or "") / f"{task.final_stem or task.id}.{ext}"


def _exists_error(media_dir: Path, target: Path) -> ProcessingError:
    return ProcessingError(ERR_EXISTS.format(rel=target.relative_to(media_dir).as_posix()))


def _ensure_free(media_dir: Path, target: Path) -> None:
    # lexists: a dangling symlink also occupies the name.
    if os.path.lexists(target):
        raise _exists_error(media_dir, target)


def _move(media_dir: Path, source: Path, target: Path) -> Path:
    """Rename `source` to `target` unless something is already there; nothing is ever overwritten."""
    target.parent.mkdir(parents=True, exist_ok=True)
    # A hard link fails atomically if the name is taken, unlike rename, which would replace it.
    try:
        os.link(source, target)
    except FileExistsError:
        raise _exists_error(media_dir, target) from None
    os.unlink(source)
    return target


async def _remux(work: Path, out: Path, ext: str, info: ProbeInfo) -> bool:
    """Copy the streams of `work` into a new container without re-encoding; True on success."""
    argv = ["ffmpeg", "-nostdin", "-nostats", "-loglevel", "error", "-y", "-i", str(work)]
    # mp4 cannot hold every stream kind (data, some subtitles), so only picture and sound go in.
    argv += ["-map", "0:v", "-map", "0:a?"] if ext == "mp4" else ["-map", "0"]
    argv += ["-c", "copy"]
    if ext == "mp4":
        argv += ["-movflags", "+faststart"]
        if info.video_codec == "hevc":
            argv += ["-tag:v", "hvc1"]
    argv.append(str(out))
    code, _, err = await _run(argv)
    if code != 0:
        log.warning("ffmpeg remux failed", extra={"ext": ext, "code": code, "stderr": err})
        out.unlink(missing_ok=True)
    return code == 0


async def _remux_into_library(media_dir: Path, task: TaskRecord, work: Path, info: ProbeInfo,
                              exts: list[str]) -> Path:
    """Remux `work` into the first of `exts` that works and move the result into the library."""
    # Fail early for the common case, before spending time on the remux.
    _ensure_free(media_dir, _target(media_dir, task, exts[0]))
    for ext in dict.fromkeys(exts):
        out = work.parent / f"out.{ext}"
        if await _remux(work, out, ext, info):
            try:
                return _move(media_dir, out, _target(media_dir, task, ext))
            except BaseException:
                out.unlink(missing_ok=True)
                raise
    raise ProcessingError(ERR_REMUX)


async def finalize(task: TaskRecord, work: Path, *, media_dir: Path) -> Path:
    """Verify the downloaded file and put it at `<media_dir>/<rel_dir>/<final_stem>.<ext>`."""
    info = await probe(work)
    if not info.has_video:
        raise ProcessingError(ERR_NO_VIDEO)
    if info.duration <= 0:
        raise ProcessingError(ERR_ZERO_DURATION)

    if task.stream_type != StreamType.HLS:
        ext = container_ext(info.format_name, _codecs(info))
        if ext is not None:
            return _move(media_dir, work, _target(media_dir, task, ext))
        # A container players may not handle: same streams, repackaged into mkv.
        return await _remux_into_library(media_dir, task, work, info, ["mkv"])

    preferred = "mp4" if mp4_compatible(info) else "mkv"
    return await _remux_into_library(media_dir, task, work, info, [preferred, "mkv"])
