"""Small generated test videos: a synthetic picture with a tone, produced by ffmpeg."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

_SOURCES = [
    "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25",
    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
]
# One keyframe every 2 seconds, so HLS segments come out at the requested length.
_VIDEO = ["-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-keyint_min", "50", "-sc_threshold", "0"]
_AUDIO = ["-c:a", "aac", "-b:a", "64k"]


def _ffmpeg(args: list[str]) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def make_hls(dir: Path, seconds: int = 20) -> Path:
    """Write an HLS stream (index.m3u8 plus 2-second .ts segments) into `dir`."""
    dir.mkdir(parents=True, exist_ok=True)
    playlist = dir / "index.m3u8"
    _ffmpeg([
        *_SOURCES, "-t", str(seconds), *_VIDEO, *_AUDIO,
        "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
        "-hls_segment_filename", str(dir / "seg%03d.ts"),
        str(playlist),
    ])
    return playlist


def make_mp4(path: Path, seconds: int = 10, video_bitrate: str = "1M") -> Path:
    """Write an mp4 with the index at the front; the fixed bitrate makes its size predictable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg([
        *_SOURCES, "-t", str(seconds), *_VIDEO, "-b:v", video_bitrate, *_AUDIO,
        "-movflags", "+faststart", str(path),
    ])
    return path


def make_multi_audio_hls(dir: Path, seconds: int = 6) -> Path:
    """Write a master playlist whose video and audio are separate renditions (EXT-X-MEDIA).

    Players must fetch both and play them together; downloaders have to merge them.
    """
    video_dir, audio_dir = dir / "video", dir / "audio"
    video_dir.mkdir(parents=True, exist_ok=True)
    audio_dir.mkdir(parents=True, exist_ok=True)
    _ffmpeg([
        *_SOURCES[:4], "-t", str(seconds), *_VIDEO, "-an",
        "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
        "-hls_segment_filename", str(video_dir / "seg%03d.ts"),
        str(video_dir / "index.m3u8"),
    ])
    _ffmpeg([
        *_SOURCES[4:], "-t", str(seconds), *_AUDIO, "-vn",
        "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
        "-hls_segment_filename", str(audio_dir / "seg%03d.ts"),
        str(audio_dir / "index.m3u8"),
    ])
    master = dir / "master.m3u8"
    master.write_text(
        "#EXTM3U\n"
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",LANGUAGE="ru",NAME="Русский",DEFAULT=YES,'
        'AUTOSELECT=YES,URI="audio/index.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=320x180,CODECS="avc1.42c00d,mp4a.40.2",AUDIO="aud"\n'
        "video/index.m3u8\n"
    )
    return master
