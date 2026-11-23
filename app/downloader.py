from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from app.config import Settings
from app.streams import StreamType

PROGRESS_PREFIX = "LNDPROG"

_PROGRESS_FIELDS = (
    "downloaded_bytes",
    "total_bytes",
    "total_bytes_estimate",
    "speed",
    "eta",
    "fragment_index",
    "fragment_count",
)
_PROGRESS_TEMPLATE = "download:" + PROGRESS_PREFIX + " " + " ".join(
    f"%(progress.{name})s" for name in _PROGRESS_FIELDS
)

# HTTP header field-name token grammar.
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")


def _header_args(headers: dict[str, str] | None) -> list[str]:
    args: list[str] = []
    for name, value in (headers or {}).items():
        if not _HEADER_NAME_RE.match(name) or any(c in value for c in "\r\n\0"):
            continue
        args += ["--add-header", f"{name}:{value}"]
    return args


def build_ytdlp_argv(
    url: str,
    stream_type: StreamType,
    out_path: Path,
    headers: dict[str, str] | None,
    settings: Settings,
) -> list[str]:
    """Build the yt-dlp command line. The url goes after `--` so it can never be read as an option."""
    argv = [
        "yt-dlp", "--ignore-config", "--no-playlist", "--newline", "--no-mtime", "--continue",
        "--retries", "infinite", "--fragment-retries", "infinite",
        "--retry-sleep", "exp=1:60", "--retry-sleep", "fragment:exp=1:60",
        "--socket-timeout", "20",
        "--progress-template", _PROGRESS_TEMPLATE,
        "-o", str(out_path),
    ]
    if stream_type is StreamType.HLS:
        argv += ["-f", "bv*+ba/b", "-N", str(settings.fragments), "--hls-use-mpegts"]
    else:
        c = settings.connections
        # aria2c gives up after 5 failed tries by default; like yt-dlp for HLS, it keeps
        # trying here (pausing between tries), and the worker's stall watchdog decides when
        # a download is stuck.
        argv += [
            "--downloader", "aria2c",
            "--downloader-args",
            f"aria2c:-x {c} -s {c} -k 1M -c --file-allocation=none --console-log-level=warn"
            " --max-tries=0 --retry-wait=10"
            # Into a pipe aria2c's live readout comes out in bursts about every 20 s; the
            # periodic summary prints the same "[#id done/total ...]" line every second.
            " --summary-interval=1 --show-console-readout=false",
        ]
    argv += _header_args(headers)
    argv += ["--", url]
    return argv


@dataclass(frozen=True)
class Progress:
    downloaded_bytes: int | None
    total_bytes: int | None
    speed_bps: float | None
    eta_seconds: int | None
    fragment_index: int | None
    fragment_count: int | None

    def percent(self) -> float | None:
        """Percent by bytes when the total is known, otherwise by fragments; clamped to 0..100."""
        if self.downloaded_bytes is not None and self.total_bytes:
            ratio = self.downloaded_bytes / self.total_bytes
        elif self.fragment_index is not None and self.fragment_count:
            ratio = self.fragment_index / self.fragment_count
        else:
            return None
        return round(min(max(ratio * 100, 0.0), 100.0), 1)


def _number(token: str) -> float | None:
    if token in ("", "NA", "None"):
        return None
    try:
        return float(token)
    except ValueError:
        return None


def _integer(token: str) -> int | None:
    value = _number(token)
    return None if value is None else int(value)


def parse_progress_line(line: str) -> Progress | None:
    """Parse a line printed by the progress template; return None for any other line."""
    parts = line.strip().split()
    if len(parts) != len(_PROGRESS_FIELDS) + 1 or parts[0] != PROGRESS_PREFIX:
        return None
    downloaded, total, estimate, speed, eta, frag_index, frag_count = parts[1:]
    total_value = _integer(total)
    if total_value is None:
        total_value = _integer(estimate)
    return Progress(
        downloaded_bytes=_integer(downloaded),
        total_bytes=total_value,
        speed_bps=_number(speed),
        eta_seconds=_integer(eta),
        fragment_index=_integer(frag_index),
        fragment_count=_integer(frag_count),
    )


_ARIA2_UNITS = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}
_ARIA2_SIZE = r"\d+(?:\.\d+)?(?:B|KiB|MiB|GiB|TiB)"
# aria2c console readout, e.g. "[#5a6de6 384KiB/1.3MiB(28%) CN:2 DL:380KiB ETA:2s]".
_ARIA2_RE = re.compile(
    rf"^\[#\w+ (?P<done>{_ARIA2_SIZE})/(?P<total>{_ARIA2_SIZE})(?:\(\d+%\))?(?P<rest>(?: \w+:\S+)*)\]$"
)
_ARIA2_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)(B|KiB|MiB|GiB|TiB)$")
_ARIA2_ETA_RE = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


def _aria2_size(token: str) -> int | None:
    match = _ARIA2_SIZE_RE.match(token)
    if not match:
        return None
    return int(float(match.group(1)) * _ARIA2_UNITS[match.group(2)])


def _aria2_eta(token: str) -> int | None:
    match = _ARIA2_ETA_RE.match(token)
    if not match or not any(match.groups()):
        return None
    hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def parse_aria2_line(line: str) -> Progress | None:
    """Parse an aria2c console readout line; return None for any other line.

    Sizes are 1024-based. A total of 0B means aria2c does not know it yet.
    """
    match = _ARIA2_RE.match(line.strip())
    if not match:
        return None
    fields = dict(token.split(":", 1) for token in match.group("rest").split())
    speed = _aria2_size(fields["DL"]) if "DL" in fields else None
    eta = _aria2_eta(fields["ETA"]) if "ETA" in fields else None
    return Progress(
        downloaded_bytes=_aria2_size(match.group("done")),
        total_bytes=_aria2_size(match.group("total")) or None,
        speed_bps=float(speed) if speed is not None else None,
        eta_seconds=eta,
        fragment_index=None,
        fragment_count=None,
    )


class FailureKind(StrEnum):
    EXPIRED = "expired"
    NETWORK = "network"
    OTHER = "other"


_EXPIRED_RE = re.compile(r"HTTP Error (403|404|410)")
_NETWORK_RE = re.compile(
    r"timed out|Connection reset|Temporary failure|Network is unreachable|Connection refused"
)


def classify_failure(stderr_tail: str) -> FailureKind:
    if _EXPIRED_RE.search(stderr_tail):
        return FailureKind.EXPIRED
    if _NETWORK_RE.search(stderr_tail):
        return FailureKind.NETWORK
    return FailureKind.OTHER
