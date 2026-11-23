import asyncio
from collections import deque

import pytest

from app.db import Database, Status
from app.downloader import FailureKind
from app.worker import MSG_INTERNAL, Worker, failure_kind, temp_dir
from tests.support.fixtures import make_hls, make_mp4
from tests.support.http_server import FaultyServer
from tests.support.runner import run_until, task_fields


async def test_lifespan_exposes_db_and_running_worker(client, settings):
    app = client._transport.app
    assert isinstance(app.state.db, Database)
    assert isinstance(app.state.worker, Worker)
    assert (settings.state_dir / "tasks.sqlite3").exists()


@pytest.mark.integration
async def test_hls_download_completes(settings, db, tmp_path):
    make_hls(tmp_path / "srv", seconds=20)
    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/index.m3u8?token=secret",
                                  rel_dir="Фильмы/Тест (2024)", final_stem="Тест (2024)"))
        await run_until(db, settings, t.id, {Status.done, Status.failed})
    done = db.get(t.id)
    assert done.status == Status.done, done.error
    assert done.progress == 100 and done.finished_at is not None
    assert done.stream_type == "hls"
    assert done.final_path == "Фильмы/Тест (2024)/Тест (2024).mp4"
    assert (settings.media_dir / done.final_path).stat().st_size > 0
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_direct_download_completes_with_progress(settings, db, tmp_path):
    src = make_mp4(tmp_path / "srv" / "video.mp4", seconds=10)
    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/video.mp4", rel_dir="Фильмы/Прямой (2023)",
                                  final_stem="Прямой (2023)"))
        await run_until(db, settings, t.id, {Status.done, Status.failed})
    done = db.get(t.id)
    assert done.status == Status.done, done.error
    assert done.stream_type == "direct"
    assert done.total_bytes == src.stat().st_size
    assert done.progress == 100
    assert done.final_path == "Фильмы/Прямой (2023)/Прямой (2023).mp4"
    assert (settings.media_dir / done.final_path).read_bytes() == src.read_bytes()
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_progress_written_while_downloading(settings, db, tmp_path):
    src = make_mp4(tmp_path / "srv" / "video.mp4", seconds=10)
    assert src.stat().st_size > 1_000_000
    with FaultyServer(tmp_path / "srv") as srv:
        srv.rate_bps = 200_000
        t = db.create(task_fields(url=f"{srv.base_url}/video.mp4"))
        worker = Worker(db, settings)
        await worker.start()
        seen: list[float] = []
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 60
            while loop.time() < deadline:
                record = db.get(t.id)
                if record.status == Status.downloading:
                    seen.append(record.progress)
                if record.status in (Status.done, Status.failed):
                    break
                await asyncio.sleep(0.1)
        finally:
            await worker.stop()
    assert db.get(t.id).status == Status.done, db.get(t.id).error
    assert any(0 < p < 100 for p in seen), seen


@pytest.mark.integration
async def test_max_parallel_one(settings, db, tmp_path):
    assert settings.max_parallel == 1
    make_mp4(tmp_path / "srv" / "video.mp4", seconds=10)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.rate_bps = 400_000
        first = db.create(task_fields(url=f"{srv.base_url}/video.mp4", final_stem="Первый (2020)",
                                      rel_dir="Фильмы/Первый (2020)"))
        second = db.create(task_fields(url=f"{srv.base_url}/video.mp4", final_stem="Второй (2021)",
                                       rel_dir="Фильмы/Второй (2021)"))
        worker = Worker(db, settings)
        await worker.start()
        saw_waiting = False
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 90
            while loop.time() < deadline:
                a, b = db.get(first.id), db.get(second.id)
                busy = [r for r in (a, b) if r.status in (Status.downloading, Status.processing)]
                assert len(busy) <= 1, (a.status, b.status)
                assert len(worker.active_ids()) <= 1
                if a.status == Status.downloading and b.status == Status.queued:
                    saw_waiting = True
                if a.status == b.status == Status.done:
                    break
                await asyncio.sleep(0.05)
        finally:
            await worker.stop()
    assert saw_waiting
    assert db.get(first.id).status == db.get(second.id).status == Status.done


@pytest.mark.integration
async def test_custom_finalize_receives_work_file(settings, db, tmp_path):
    src = make_mp4(tmp_path / "srv" / "video.mp4", seconds=2)
    calls = []

    async def finalize(task, work):
        calls.append((task.id, work.name, work.stat().st_size))
        target = settings.media_dir / "custom.mp4"
        work.rename(target)
        return target

    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/video.mp4"))
        done = await run_until(db, settings, t.id, {Status.done, Status.failed}, finalize=finalize)
    assert done.status == Status.done, done.error
    assert calls == [(t.id, "video.bin", src.stat().st_size)]
    assert done.final_path == "custom.mp4"


@pytest.mark.integration
async def test_finalize_outside_media_dir_fails_task(settings, db, tmp_path):
    make_mp4(tmp_path / "srv" / "video.mp4", seconds=2)

    async def finalize(task, work):
        target = tmp_path / "elsewhere.mp4"
        work.rename(target)
        return target

    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/video.mp4"))
        record = await run_until(db, settings, t.id, {Status.done, Status.failed}, finalize=finalize)
    assert record.status == Status.failed
    assert record.error == MSG_INTERNAL and record.finished_at is not None


@pytest.mark.integration
async def test_dispatcher_survives_claim_error(settings, db, tmp_path, monkeypatch):
    make_mp4(tmp_path / "srv" / "video.mp4", seconds=2)
    real_claim = db.claim_next
    calls = []

    def flaky_claim():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real_claim()

    monkeypatch.setattr(db, "claim_next", flaky_claim)
    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/video.mp4"))
        record = await run_until(db, settings, t.id, {Status.done, Status.failed})
    assert len(calls) >= 2
    assert record.status == Status.done, record.error


@pytest.mark.parametrize("lines,kind", [
    (["WARNING: HTTP Error 403: Forbidden, retrying fragment", "ERROR: Unsupported URL: http://x"],
     FailureKind.OTHER),
    (["ERROR: unable to download video data: HTTP Error 410: Gone"], FailureKind.EXPIRED),
    (["[download] Connection reset by peer"], FailureKind.NETWORK),
])
def test_failure_kind_uses_last_error_line(lines, kind):
    assert failure_kind(deque(lines)) == kind


async def test_finished_job_does_not_drop_a_newer_job_for_the_same_task(tmp_path):
    from app.config import Settings

    settings = Settings.from_env({"MEDIA_DIR": str(tmp_path), "STATE_DIR": str(tmp_path)})
    database = Database(tmp_path / "t.sqlite")
    database.init()
    worker = Worker(database, settings)
    old = asyncio.get_running_loop().create_future()
    new = asyncio.get_running_loop().create_future()
    worker._jobs["T"] = new
    worker._job_done("T", old)
    assert worker._jobs["T"] is new
    worker._job_done("T", new)
    assert "T" not in worker._jobs
    database.close()


def test_progress_resets_failure_counters_once_data_flows(db):
    from app.downloader import Progress
    from app.worker import _ProgressWriter

    t = db.create(task_fields(url="http://x/a.mp4"))
    db.update(t.id, attempts=2, expired_hits=1)
    writer = _ProgressWriter(db, t.id, reset_expired=True, reset_attempts=True)
    writer.write(Progress(1000, 5000, None, None, None, None))
    assert (db.get(t.id).attempts, db.get(t.id).expired_hits) == (2, 1)
    writer.write(Progress(2000, 5000, None, None, None, None))
    assert (db.get(t.id).attempts, db.get(t.id).expired_hits) == (0, 0)


def test_stall_watch_tracks_bytes_and_fragments(monkeypatch):
    import app.worker as worker_module
    from app.downloader import Progress
    from app.worker import _StallWatch

    now = [100.0]
    monkeypatch.setattr(worker_module.time, "monotonic", lambda: now[0])
    watch = _StallWatch()
    now[0] = 110.0
    assert watch.idle_seconds() == 10.0
    watch.saw(Progress(500, None, None, None, 3, 10))
    assert watch.idle_seconds() == 0.0
    now[0] = 120.0
    watch.saw(Progress(500, None, None, None, 3, 10))
    assert watch.idle_seconds() == 10.0
    watch.saw(Progress(500, None, None, None, 4, 10))
    assert watch.idle_seconds() == 0.0


@pytest.mark.parametrize("lines,kind", [
    (["[download] Got error: HTTP Error 403: Forbidden. Retrying fragment 2 (3/inf)..."], FailureKind.EXPIRED),
    (["[WARN] CUID#7 - Restarting the download. URI=http://x/a status=410"], FailureKind.EXPIRED),
    (["[download] Got error: Read timed out. Retrying fragment 2 (1/inf)..."], FailureKind.NETWORK),
    ([], FailureKind.NETWORK),
])
def test_stalled_download_classification(lines, kind):
    from app.worker import AttemptFailed, _stalled

    failure = _stalled("T", deque(lines))
    assert isinstance(failure, AttemptFailed) and failure.kind is kind
    assert failure.reason.startswith("Загрузка зависла")


def test_resolve_output(tmp_path):
    from app.worker import resolve_output

    expected = tmp_path / "video.ts"
    assert resolve_output(tmp_path, expected) is None
    for name in ("video.ts.part", "video.ts.ytdl", "video.bin.aria2", "video.ts.f1.mp4",
                 "video.ts.fhls-audio-ru.ts.part-Frag3", "video.temp.mkv", "out.mp4"):
        (tmp_path / name).write_bytes(b"x")
    assert resolve_output(tmp_path, expected) is None
    merged = tmp_path / "video.ts.mkv"
    merged.write_bytes(b"x")
    assert resolve_output(tmp_path, expected) == merged
    (tmp_path / "video.ts.mp4").write_bytes(b"x")
    # Two candidates: there is no telling which one is the download.
    assert resolve_output(tmp_path, expected) is None
    expected.write_bytes(b"x")
    assert resolve_output(tmp_path, expected) == expected


def test_free_space_counts_data_already_downloaded(settings, tmp_path):
    from app.streams import StreamType
    from app.worker import present_bytes, required_free_bytes

    gb = 1024**3
    assert required_free_bytes(settings, StreamType.DIRECT, 20 * gb) == 20 * gb
    assert required_free_bytes(settings, StreamType.DIRECT, 20 * gb, 12 * gb) == 8 * gb
    assert required_free_bytes(settings, StreamType.DIRECT, 20 * gb, 19 * gb) == settings.min_free_bytes
    assert required_free_bytes(settings, StreamType.HLS, 10 * gb, 2 * gb) == 18 * gb
    assert required_free_bytes(settings, StreamType.HLS, None, 2 * gb) == settings.min_free_bytes

    assert present_bytes(tmp_path / "missing") == 0
    (tmp_path / "video.bin").write_bytes(b"x" * 100_000)
    sparse = tmp_path / "sparse.bin"
    with sparse.open("wb") as fh:
        # Preallocated by size only, like a download that has not received its data yet.
        fh.truncate(10 * 1024 * 1024)
    assert 100_000 <= present_bytes(tmp_path) < 1024 * 1024


async def test_start_creates_metadata_folders(client, settings):
    assert (settings.media_dir / "tmdb").is_dir()
    assert (settings.media_dir / "thumbs").is_dir()
