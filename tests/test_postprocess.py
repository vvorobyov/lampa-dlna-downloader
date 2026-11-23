import re
import subprocess

import pytest

from app.db import Status
from app.postprocess import (
    ProbeInfo,
    ProcessingError,
    container_ext,
    finalize,
    mp4_compatible,
    probe,
)
from app.worker import temp_dir
from tests.support.fixtures import make_hls, make_mp4
from tests.support.http_server import FaultyServer
from tests.support.runner import run_until, task_fields

REL_DIR = "Фильмы/Тест (2024)"
STEM = "Тест (2024)"


def _task(db, stream_type, tmp_path):
    """A task whose work file sits in a temp folder, as the worker leaves it."""
    record = db.create(task_fields(url="http://cdn/x", rel_dir=REL_DIR, final_stem=STEM))
    record = db.update(record.id, stream_type=stream_type)
    work_dir = tmp_path / "media" / ".temp" / record.id
    work_dir.mkdir(parents=True)
    return record, work_dir


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def test_container_ext_mapping():
    assert container_ext("mov,mp4,m4a,3gp,3g2,mj2") == "mp4"
    assert container_ext("mpegts") == "ts"
    assert container_ext("avi") == "avi"
    assert container_ext("flv") is None
    assert container_ext("matroska,webm") == "mkv"
    assert container_ext("matroska,webm", ["vp9", "opus"]) == "webm"
    assert container_ext("matroska,webm", ["vp9", "aac"]) == "mkv"


def test_mp4_compatible():
    assert mp4_compatible(ProbeInfo("mpegts", True, 10.0, "h264", ["aac"]))
    assert mp4_compatible(ProbeInfo("mpegts", True, 10.0, "hevc", []))
    assert not mp4_compatible(ProbeInfo("mpegts", True, 10.0, "vp9", ["aac"]))
    assert not mp4_compatible(ProbeInfo("mpegts", True, 10.0, "h264", ["dts"]))


@pytest.mark.integration
async def test_probe_reads_streams(tmp_path):
    info = await probe(make_mp4(tmp_path / "v.mp4", seconds=3))
    assert info.has_video and info.video_codec == "h264" and info.audio_codecs == ["aac"]
    assert info.duration == pytest.approx(3, abs=1)
    assert container_ext(info.format_name) == "mp4"


@pytest.mark.integration
async def test_hls_ts_remuxed_to_mp4(db, tmp_path):
    record, work_dir = _task(db, "hls", tmp_path)
    playlist = make_hls(tmp_path / "hls", seconds=6)
    work = work_dir / "video.ts"
    _ffmpeg("-i", str(playlist), "-c", "copy", "-f", "mpegts", str(work))
    media = tmp_path / "media"
    final = await finalize(record, work, media_dir=media)
    assert final == media / REL_DIR / f"{STEM}.mp4"
    info = await probe(final)
    assert info.duration == pytest.approx(6, abs=1)
    assert container_ext(info.format_name) == "mp4"
    assert not (work_dir / "out.mp4").exists()


@pytest.mark.integration
async def test_hls_incompatible_for_mp4_ends_as_mkv(db, tmp_path):
    record, work_dir = _task(db, "hls", tmp_path)
    work = work_dir / "video.ts"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25", "-f", "lavfi", "-i", "sine",
            "-t", "2", "-c:v", "mpeg2video", "-c:a", "mp2", "-f", "mpegts", str(work))
    final = await finalize(record, work, media_dir=tmp_path / "media")
    assert final.name == f"{STEM}.mkv"
    assert (await probe(final)).has_video


@pytest.mark.integration
async def test_direct_mp4_is_renamed(db, tmp_path):
    record, work_dir = _task(db, "direct", tmp_path)
    src = make_mp4(tmp_path / "src.mp4", seconds=3)
    work = work_dir / "video.bin"
    work.write_bytes(src.read_bytes())
    final = await finalize(record, work, media_dir=tmp_path / "media")
    assert final == tmp_path / "media" / REL_DIR / f"{STEM}.mp4"
    assert final.read_bytes() == src.read_bytes() and not work.exists()


@pytest.mark.integration
async def test_direct_mkv_keeps_container(db, tmp_path):
    record, work_dir = _task(db, "direct", tmp_path)
    work = work_dir / "video.bin"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25", "-t", "2",
            "-c:v", "libx264", "-preset", "ultrafast", "-f", "matroska", str(work))
    final = await finalize(record, work, media_dir=tmp_path / "media")
    assert final == tmp_path / "media" / REL_DIR / f"{STEM}.mkv"


@pytest.mark.integration
async def test_direct_unusual_container_is_remuxed_to_mkv(db, tmp_path):
    record, work_dir = _task(db, "direct", tmp_path)
    work = work_dir / "video.bin"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25", "-t", "2",
            "-c:v", "libx264", "-preset", "ultrafast", "-f", "flv", str(work))
    assert (await probe(work)).format_name == "flv"
    final = await finalize(record, work, media_dir=tmp_path / "media")
    assert final == tmp_path / "media" / REL_DIR / f"{STEM}.mkv"
    info = await probe(final)
    assert "matroska" in info.format_name and info.video_codec == "h264"
    assert not (work_dir / "out.mkv").exists()


@pytest.mark.integration
async def test_no_video_fails(db, tmp_path):
    record, work_dir = _task(db, "direct", tmp_path)
    work = work_dir / "video.bin"
    _ffmpeg("-f", "lavfi", "-i", "sine", "-t", "2", "-c:a", "aac", "-f", "mp4", str(work))
    with pytest.raises(ProcessingError, match="Файл повреждён: нет видеодорожки"):
        await finalize(record, work, media_dir=tmp_path / "media")


@pytest.mark.integration
async def test_garbage_file_fails(db, tmp_path):
    record, work_dir = _task(db, "direct", tmp_path)
    work = work_dir / "video.bin"
    work.write_bytes(b"not a video at all" * 100)
    with pytest.raises(ProcessingError):
        await finalize(record, work, media_dir=tmp_path / "media")


@pytest.mark.integration
@pytest.mark.parametrize("stream_type", ["direct", "hls"])
async def test_never_overwrites(db, tmp_path, stream_type):
    record, work_dir = _task(db, stream_type, tmp_path)
    work = work_dir / "video.bin"
    work.write_bytes(make_mp4(tmp_path / "src.mp4", seconds=2).read_bytes())
    existing = tmp_path / "media" / REL_DIR / f"{STEM}.mp4"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"precious")
    with pytest.raises(ProcessingError, match=re.escape(f"Файл уже существует: {REL_DIR}/{STEM}.mp4")):
        await finalize(record, work, media_dir=tmp_path / "media")
    assert existing.read_bytes() == b"precious" and work.exists()


@pytest.mark.integration
async def test_hls_task_ends_as_mp4_in_movies(settings, db, tmp_path):
    make_hls(tmp_path / "srv", seconds=6)
    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/index.m3u8", rel_dir=REL_DIR, final_stem=STEM))
        done = await run_until(db, settings, t.id, {Status.done, Status.failed})
    assert done.status == Status.done, done.error
    assert done.final_path == f"{REL_DIR}/{STEM}.mp4"
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_processing_error_fails_task_without_retries(settings, db, tmp_path):
    make_mp4(tmp_path / "srv" / "video.mp4", seconds=2)
    with FaultyServer(tmp_path / "srv") as srv:
        target = settings.media_dir / REL_DIR / f"{STEM}.mp4"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"precious")
        t = db.create(task_fields(url=f"{srv.base_url}/video.mp4", rel_dir=REL_DIR, final_stem=STEM))
        done = await run_until(db, settings, t.id, {Status.done, Status.failed})
    assert done.status == Status.failed
    assert done.error == f"Файл уже существует: {REL_DIR}/{STEM}.mp4"
    assert target.read_bytes() == b"precious"
    assert not temp_dir(settings, t.id).exists()


async def test_failed_mp4_remux_falls_back_to_mkv(db, tmp_path, monkeypatch):
    from app import postprocess

    record, work_dir = _task(db, "hls", tmp_path)
    work = work_dir / "video.ts"
    work.write_bytes(b"ts")
    info = ProbeInfo("mpegts", True, 5.0, "h264", ["aac"])
    attempts = []

    async def fake_probe(path):
        return info

    async def fake_run(argv, timeout=None):
        out = argv[-1]
        attempts.append(out)
        if out.endswith(".mp4"):
            return 1, b"", "boom"
        open(out, "wb").write(b"mkv")
        return 0, b"", ""

    monkeypatch.setattr(postprocess, "probe", fake_probe)
    monkeypatch.setattr(postprocess, "_run", fake_run)
    final = await finalize(record, work, media_dir=tmp_path / "media")
    assert final == tmp_path / "media" / REL_DIR / f"{STEM}.mkv"
    assert [a.rsplit(".", 1)[1] for a in attempts] == ["mp4", "mkv"]
    assert final.read_bytes() == b"mkv"
