from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit


class StreamType(StrEnum):
    HLS = "hls"
    DIRECT = "direct"


@dataclass(frozen=True)
class Source:
    url: str
    reserve_url: str | None


_SEPARATOR = " or "


def split_reserve(value: str) -> Source:
    """Split a Lampac value of the form "primary or reserve" into its two links."""
    primary, sep, reserve = value.partition(_SEPARATOR)
    primary = primary.strip()
    reserve = reserve.strip()
    return Source(primary, reserve if sep and reserve else None)


def _resolution(label: str) -> int:
    if label.strip().upper() == "4K":
        return 2160
    match = re.match(r"\s*(\d+)", label)
    return int(match.group(1)) if match else 0


def choose_source(
    url: str,
    qualities: dict[str, str] | None,
    selected_quality: str | None,
    url_reserve: str | None,
) -> Source:
    """Pick the link to download: the selected quality, else the highest one, else `url`."""
    if qualities:
        if selected_quality is not None and selected_quality in qualities:
            value = qualities[selected_quality]
        else:
            value = qualities[max(qualities, key=_resolution)]
    else:
        value = url
    source = split_reserve(value)
    if source.reserve_url is None and url_reserve:
        return Source(source.url, url_reserve.strip() or None)
    return source


def detect_stream_type(url: str, content_type: str | None) -> StreamType:
    parts = urlsplit(url)
    if ".m3u8" in parts.path.lower() or ".m3u8" in parts.query.lower():
        return StreamType.HLS
    if content_type and "mpegurl" in content_type.lower():
        return StreamType.HLS
    return StreamType.DIRECT
