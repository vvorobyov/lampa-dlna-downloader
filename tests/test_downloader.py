import shutil
import subprocess
from pathlib import Path

import pytest

from app.downloader import (
    FailureKind,
    Progress,
    build_ytdlp_argv,
    classify_failure,
    parse_aria2_line,
    parse_progress_line,
)
from app.streams import StreamType


def test_argv_hls(settings):
    a = build_ytdlp_argv("https://cdn/x/index.m3u8", StreamType.HLS, Path("/media/.temp/01J/video.ts"),
                         {"Referer": "https://site/", "X-Bad": "a\r\nb"}, settings)
    assert a[0] == "yt-dlp" and a[-2:] == ["--", "https://cdn/x/index.m3u8"]
    assert ["-N", "8"] == a[a.index("-N"):a.index("-N") + 2] and "--hls-use-mpegts" in a and "--no-part" not in a
    assert ["--add-header", "Referer:https://site/"] == a[a.index("--add-header"):a.index("--add-header") + 2]
    assert not any("X-Bad" in x for x in a)
    assert ["-o", "/media/.temp/01J/video.ts"] == a[a.index("-o"):a.index("-o") + 2]
    assert ["-f", "bv*+ba/b"] == a[a.index("-f"):a.index("-f") + 2]
    assert "--downloader" not in a


def test_argv_common_flags(settings):
    a = build_ytdlp_argv("https://x/y", StreamType.DIRECT, Path("/m/.temp/1/video.bin"), None, settings)
    for flag in ("--ignore-config", "--no-playlist", "--newline", "--no-mtime", "--continue"):
        assert flag in a
    assert ["--retries", "infinite"] == a[a.index("--retries"):a.index("--retries") + 2]
    assert ["--fragment-retries", "infinite"] == a[a.index("--fragment-retries"):a.index("--fragment-retries") + 2]
    assert ["--socket-timeout", "20"] == a[a.index("--socket-timeout"):a.index("--socket-timeout") + 2]
    assert "--retry-sleep" in a and "exp=1:60" in a and "fragment:exp=1:60" in a
    template = a[a.index("--progress-template") + 1]
    assert template.startswith("download:LNDPROG ") and "%(progress.fragment_count)s" in template


def test_argv_drops_invalid_headers(settings):
    a = build_ytdlp_argv("https://x/y", StreamType.DIRECT, Path("/m/video.bin"),
                         {"Bad Name": "v", "X:Y": "v", "Nul": "a\0b", "Cr": "a\rb", "Ok-1": "v"}, settings)
    values = [a[i + 1] for i, x in enumerate(a) if x == "--add-header"]
    assert values == ["Ok-1:v"]


def test_argv_direct_aria2c(settings):
    a = build_ytdlp_argv("-https://weird", StreamType.DIRECT, Path("/media/.temp/01J/video.bin"), None, settings)
    assert a[-2:] == ["--", "-https://weird"]
    assert ("aria2c:-x 8 -s 8 -k 1M -c --file-allocation=none --console-log-level=warn"
            " --max-tries=0 --retry-wait=10 --summary-interval=1 --show-console-readout=false") in a
    assert ["--downloader", "aria2c"] == a[a.index("--downloader"):a.index("--downloader") + 2]
    assert "-N" not in a and "--hls-use-mpegts" not in a


def test_parse_progress():
    p = parse_progress_line("LNDPROG 3221225472 7580000000 NA 5242880.0 830 NA NA")
    assert p == Progress(3221225472, 7580000000, 5242880.0, 830, None, None) and p.percent() == 42.5
    q = parse_progress_line("LNDPROG 1000 NA NA NA NA 12 48")
    assert q.percent() == 25.0
    assert parse_progress_line("[download] Destination: x") is None


def test_parse_progress_tolerant():
    p = parse_progress_line("  LNDPROG 500 None 1000.7 12.5 830.0 NA NA  ")
    assert p == Progress(500, 1000, 12.5, 830, None, None)
    assert p.percent() == 50.0
    assert parse_progress_line("LNDPROG 1 2") is None
    assert parse_progress_line("LNDPROG x NA NA NA NA NA NA").downloaded_bytes is None


def test_percent_clamped_and_none():
    assert parse_progress_line("LNDPROG 200 100 NA NA NA NA NA").percent() == 100.0
    assert parse_progress_line("LNDPROG NA NA NA NA NA NA NA").percent() is None
    assert parse_progress_line("LNDPROG 1 NA NA NA NA 0 0").percent() is None


def test_classify_failure():
    assert classify_failure("ERROR: unable to download video data: HTTP Error 403: Forbidden") is FailureKind.EXPIRED
    assert classify_failure("ERROR: ... Read timed out.") is FailureKind.NETWORK
    assert classify_failure("HTTP Error 404: Not Found") is FailureKind.EXPIRED
    assert classify_failure("HTTP Error 410") is FailureKind.EXPIRED
    assert classify_failure("Connection reset by peer") is FailureKind.NETWORK
    assert classify_failure("HTTP Error 500") is FailureKind.OTHER
    assert classify_failure("") is FailureKind.OTHER


@pytest.mark.integration
def test_ytdlp_binary_present(settings):
    if shutil.which("yt-dlp") is None:
        pytest.skip("yt-dlp is not installed")
    argv = build_ytdlp_argv("https://x/y", StreamType.HLS, Path("/m/video.ts"), None, settings)
    result = subprocess.run([argv[0], "--version"], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0 and result.stdout.strip()


def test_parse_aria2_line_full():
    p = parse_aria2_line("[#5a6de6 384KiB/1.3MiB(28%) CN:2 DL:380KiB ETA:2s]")
    assert p == Progress(downloaded_bytes=384 * 1024, total_bytes=int(1.3 * 1024**2),
                         speed_bps=380 * 1024.0, eta_seconds=2, fragment_index=None, fragment_count=None)


@pytest.mark.parametrize("eta,seconds", [("2s", 2), ("1m5s", 65), ("1h2m3s", 3723), ("10m", 600)])
def test_parse_aria2_line_eta(eta, seconds):
    p = parse_aria2_line(f"[#1 1.0GiB/2.0GiB(50%) CN:8 DL:12MiB ETA:{eta}]")
    assert p.eta_seconds == seconds
    assert p.downloaded_bytes == 1024**3 and p.total_bytes == 2 * 1024**3
    assert p.speed_bps == 12 * 1024**2


def test_parse_aria2_line_without_eta_or_total():
    p = parse_aria2_line("[#5a6de6 1.2MiB/1.3MiB(95%) CN:1 DL:251KiB]")
    assert p.eta_seconds is None and p.percent() == pytest.approx(92.3, abs=0.1)
    p = parse_aria2_line("[#ab 384KiB/0B CN:1 DL:0B]")
    assert p.downloaded_bytes == 384 * 1024 and p.total_bytes is None and p.speed_bps == 0
    p = parse_aria2_line("[#ab 0B/0B CN:1 DL:0B]")
    assert p.downloaded_bytes == 0 and p.total_bytes is None and p.percent() is None


@pytest.mark.parametrize("line", [
    "", "[download] Destination: /x/video.bin", "LNDPROG 1 2 NA NA NA NA NA",
    "[#ab garbage]", "[#ab 1XB/2MiB CN:1 DL:0B]", "12/22 09:00:00 [NOTICE] Download complete: /x",
])
def test_parse_aria2_line_ignores_other_lines(line):
    assert parse_aria2_line(line) is None


def test_parse_aria2_line_tib():
    p = parse_aria2_line("[#ab 512B/1TiB(0%) DL:0B]")
    assert p.downloaded_bytes == 512 and p.total_bytes == 1024**4
