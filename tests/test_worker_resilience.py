import asyncio
import dataclasses
import socket
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import app.worker as worker_module
from app.db import Status
from app.worker import ERR_EXPIRED, ERR_FAILED, ERR_TEMP_GONE, Worker, temp_dir, work_file
from app.streams import StreamType
from tests.support.fixtures import make_hls, make_mp4
from tests.support.http_server import FaultyServer
from tests.support.runner import run_until, task_fields, wait_for_status

FINISHED = {Status.done, Status.failed, Status.canceled}


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(worker_module, "RETRY_BACKOFF_SECONDS", (0.0,))


def ffprobe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    )
    return float(out.stdout.strip())


def processes_mentioning(text: str) -> list[str]:
    """Command lines of live processes that contain `text` (e.g. a task's temp folder)."""
    found = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmdline = (proc / "cmdline").read_bytes()
        except OSError:
            continue
        if text.encode() in cmdline:
            found.append(cmdline.replace(b"\0", b" ").decode(errors="replace"))
    return found


def media_files_outside_temp(media: Path) -> list[Path]:
    return [p for p in media.rglob("*") if p.is_file() and ".temp" not in p.relative_to(media).parts]


# A process group gets SIGKILL as soon as yt-dlp exits, but the kernel finishes killing
# helpers such as aria2c a moment later, so checks for leftover processes wait briefly.
async def wait_until(predicate, timeout: float = 60, step: float = 0.1) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(step)


def downloading_with_progress(db, task_id: str):
    def check() -> bool:
        record = db.get(task_id)
        assert record.status not in FINISHED, (record.status, record.error)
        return record.status == Status.downloading and record.downloaded_bytes > 0
    return check


@pytest.mark.integration
async def test_drop_midway_resumes(settings, db, tmp_path):
    src = make_mp4(tmp_path / "srv" / "movie.mp4", seconds=10)
    assert src.stat().st_size > 1_000_000
    with FaultyServer(tmp_path / "srv") as srv:
        srv.drop_after["/movie.mp4"] = 1_000_000
        t = db.create(task_fields(url=f"{srv.base_url}/movie.mp4"))
        done = await run_until(db, settings, t.id, FINISHED)
        assert "/movie.mp4" not in srv.drop_after, "the connection was never cut"
        assert srv.hits["/movie.mp4"] >= 2
    assert done.status == Status.done, done.error
    assert (settings.media_dir / done.final_path).read_bytes() == src.read_bytes()


@pytest.mark.integration
async def test_403_three_times_fails_expired(settings, db, tmp_path):
    make_hls(tmp_path / "srv", seconds=4)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.status_for["/index.m3u8"] = 403
        t = db.create(task_fields(url=f"{srv.base_url}/index.m3u8"))
        failed = await run_until(db, settings, t.id, FINISHED)
        assert srv.hits["/index.m3u8"] == 3
    assert failed.status == Status.failed
    assert failed.error == ERR_EXPIRED
    assert failed.expired_hits == 3
    assert failed.finished_at is not None
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_reserve_url_used_after_403(settings, db, tmp_path):
    make_hls(tmp_path / "srv" / "main", seconds=4)
    make_hls(tmp_path / "srv" / "reserve", seconds=4)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.status_for["/main/index.m3u8"] = 403
        t = db.create(task_fields(url=f"{srv.base_url}/main/index.m3u8",
                                  url_reserve=f"{srv.base_url}/reserve/index.m3u8"))
        done = await run_until(db, settings, t.id, FINISHED)
        assert srv.hits["/main/index.m3u8"] == 1
    assert done.status == Status.done, done.error
    # Data flowed from the reserve link, so the run of expired answers is over.
    assert done.expired_hits == 0
    assert (settings.media_dir / done.final_path).stat().st_size > 0


@pytest.mark.integration
async def test_other_failures_fail_after_three_attempts(settings, db, tmp_path):
    page = tmp_path / "srv" / "page.html"
    page.parent.mkdir()
    page.write_text("<html><body>no video here</body></html>")
    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/page.html?token=secret"))
        failed = await run_until(db, settings, t.id, FINISHED)
    assert failed.status == Status.failed
    assert failed.attempts == 3
    prefix = ERR_FAILED.format(reason="")
    assert failed.error.startswith(prefix + "ERROR:"), failed.error
    assert "secret" not in failed.error
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_url_rejected_fails_without_retry(settings, db):
    t = db.create(task_fields(url="ftp://example.com/movie.mp4"))
    failed = await run_until(db, settings, t.id, FINISHED)
    assert failed.status == Status.failed
    assert failed.error == "Поддерживаются только ссылки http и https"
    assert failed.attempts == 0 and failed.expired_hits == 0


@pytest.mark.integration
async def test_delete_removes_partial_files_and_record(settings, db, tmp_path):
    make_mp4(tmp_path / "srv" / "movie.mp4", seconds=10)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.rate_bps = 50_000
        t = db.create(task_fields(url=f"{srv.base_url}/movie.mp4"))
        worker = Worker(db, settings)
        await worker.start()
        try:
            await wait_until(downloading_with_progress(db, t.id))
            assert temp_dir(settings, t.id).is_dir()
            deleting = await worker.delete(t.id)
            assert deleting.status == Status.deleting
            await wait_until(lambda: processes_mentioning(t.id) == [], timeout=5)
            # The dispatcher must not pick the deleted task up again.
            await asyncio.sleep(0.5)
            assert worker.active_ids() == set()
        finally:
            await worker.stop()
    assert db.get(t.id) is None
    assert not temp_dir(settings, t.id).exists()
    assert not (settings.media_dir / "Фильмы").exists()


@pytest.mark.integration
async def test_delete_queued_task(settings, db, tmp_path):
    t = db.create(task_fields(url="http://127.0.0.1:9/movie.mp4"))
    temp_dir(settings, t.id).mkdir(parents=True)
    worker = Worker(db, settings)
    await worker.delete(t.id)
    assert db.get(t.id) is None
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["hls", "direct"])
async def test_restart_resumes_download(settings, db, tmp_path, kind):
    seconds = 20
    if kind == "hls":
        make_hls(tmp_path / "srv", seconds=seconds)
        url_path, rate = "/index.m3u8", 40_000
    else:
        make_mp4(tmp_path / "srv" / "movie.mp4", seconds=seconds)
        url_path, rate = "/movie.mp4", 100_000
    with FaultyServer(tmp_path / "srv") as srv:
        srv.rate_bps = rate
        t = db.create(task_fields(url=f"{srv.base_url}{url_path}"))
        temp = temp_dir(settings, t.id)
        first = Worker(db, settings)
        await first.start()
        try:
            await wait_until(downloading_with_progress(db, t.id))
            if kind == "hls":
                # yt-dlp appends finished fragments to video.ts.part; wait for the first ones.
                await wait_until(lambda: (temp / "video.ts.part").is_file()
                                 and (temp / "video.ts.part").stat().st_size > 0)
            else:
                await asyncio.sleep(2)
        finally:
            # Like a container stop: the whole yt-dlp process group is killed mid-download.
            await first.stop()
        stopped = db.get(t.id)
        assert stopped.status == Status.downloading
        await wait_until(lambda: processes_mentioning(t.id) == [], timeout=5)
        assert sum(p.stat().st_size for p in temp.rglob("*") if p.is_file()) > 0
        first_hits = dict(srv.hits)
        srv.hits.clear()

        srv.rate_bps = None
        done = await run_until(db, settings, t.id, FINISHED)
        second_hits = dict(srv.hits)
    assert done.status == Status.done, done.error
    assert done.attempts == 0
    assert abs(ffprobe_duration(settings.media_dir / done.final_path) - seconds) <= 1
    if kind == "hls":
        # Fragments already appended before the stop are not fetched again.
        assert first_hits.get("/seg000.ts") == 1
        assert "/seg000.ts" not in second_hits, second_hits


@pytest.mark.integration
async def test_not_enough_space_fails(settings, db, tmp_path):
    settings = dataclasses.replace(settings, min_free_bytes=10**18)
    make_mp4(tmp_path / "srv" / "movie.mp4", seconds=2)
    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/movie.mp4"))
        failed = await run_until(db, settings, t.id, FINISHED)
        assert srv.hits["/movie.mp4"] == 1
    assert failed.status == Status.failed
    assert failed.error.startswith("Недостаточно места на диске: свободно ")
    assert failed.error.endswith("нужно 1000000000.0 ГБ")
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_temp_dir_deleted_midway_fails_cleanly(settings, db, tmp_path):
    make_mp4(tmp_path / "srv" / "movie.mp4", seconds=10)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.rate_bps = 50_000
        t = db.create(task_fields(url=f"{srv.base_url}/movie.mp4"))
        worker = Worker(db, settings)
        await worker.start()
        try:
            await wait_until(downloading_with_progress(db, t.id))
            subprocess.run(["rm", "-rf", str(temp_dir(settings, t.id))], check=True)
            failed = await wait_for_status(db, t.id, FINISHED, timeout=20)
            await wait_until(lambda: processes_mentioning(t.id) == [], timeout=5)
        finally:
            await worker.stop()
    assert failed.status == Status.failed
    assert failed.error == ERR_TEMP_GONE
    assert not (settings.media_dir / "Фильмы").exists()


@pytest.mark.integration
async def test_nothing_visible_until_done(settings, db, tmp_path):
    src = make_mp4(tmp_path / "srv" / "movie.mp4", seconds=10)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.rate_bps = 150_000
        t = db.create(task_fields(url=f"{srv.base_url}/movie.mp4"))
        worker = Worker(db, settings)
        await worker.start()
        samples = 0
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 60
            while (record := db.get(t.id)).status not in FINISHED and loop.time() < deadline:
                if record.status == Status.downloading:
                    assert media_files_outside_temp(settings.media_dir) == []
                    samples += 1
                await asyncio.sleep(0.1)
        finally:
            await worker.stop()
    assert samples > 5
    done = db.get(t.id)
    assert done.status == Status.done, done.error
    assert media_files_outside_temp(settings.media_dir) == [settings.media_dir / done.final_path]
    assert (settings.media_dir / done.final_path).read_bytes() == src.read_bytes()


@pytest.mark.integration
async def test_orphan_temp_cleaned_on_start(settings, db, tmp_path):
    make_mp4(tmp_path / "srv" / "movie.mp4", seconds=10)
    orphan = temp_dir(settings, "01ORPHANORPHANORPHANORPHAN")
    orphan.mkdir(parents=True)
    (orphan / "video.bin").write_bytes(b"x" * 1000)
    finished = db.create(task_fields(url="http://127.0.0.1:9/x.mp4", final_stem="Старый (2000)"))
    db.update(finished.id, status=Status.done, finished_at=datetime.now(timezone.utc))
    temp_dir(settings, finished.id).mkdir(parents=True)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.rate_bps = 50_000
        live = db.create(task_fields(url=f"{srv.base_url}/movie.mp4"))
        live_temp = temp_dir(settings, live.id)
        live_temp.mkdir(parents=True)
        (live_temp / "video.bin").write_bytes(b"")
        worker = Worker(db, settings)
        await worker.start()
        try:
            assert not orphan.exists()
            assert not temp_dir(settings, finished.id).exists()
            assert live_temp.is_dir()
        finally:
            await worker.stop()


@pytest.mark.integration
async def test_purge_old_finished(settings, db):
    now = datetime.now(timezone.utc)
    long_ago = now - timedelta(days=settings.keep_finished_days + 1)
    old = db.create(task_fields(url="http://127.0.0.1:9/a.mp4", final_stem="Старый (2000)"))
    db.update(old.id, status=Status.failed, finished_at=long_ago)
    old_done = db.create(task_fields(url="http://127.0.0.1:9/c.mp4", final_stem="Готовый (2000)"))
    db.update(old_done.id, status=Status.done, finished_at=long_ago)
    recent = db.create(task_fields(url="http://127.0.0.1:9/b.mp4", final_stem="Новый (2000)"))
    db.update(recent.id, status=Status.failed, finished_at=now - timedelta(days=1))
    temp_dir(settings, old.id).mkdir(parents=True)
    worker = Worker(db, settings)
    await worker.start()
    await worker.stop()
    assert db.get(old.id) is None
    assert not temp_dir(settings, old.id).exists()
    assert db.get(recent.id) is not None
    # Finished downloads stay: the card button finds the files through them.
    assert db.get(old_done.id) is not None


@pytest.mark.integration
async def test_purge_runs_periodically(settings, db, monkeypatch):
    monkeypatch.setattr(worker_module, "PURGE_INTERVAL_SECONDS", 0.2)
    worker = Worker(db, settings)
    await worker.start()
    try:
        old = db.create(task_fields(url="http://127.0.0.1:9/a.mp4"))
        db.update(old.id, status=Status.canceled,
                  finished_at=datetime.now(timezone.utc) - timedelta(days=settings.keep_finished_days + 1))
        await wait_until(lambda: db.get(old.id) is None, timeout=5)
    finally:
        await worker.stop()


@pytest.mark.integration
async def test_processing_task_is_finalized_on_start(settings, db, tmp_path):
    t = db.create(task_fields(url="http://127.0.0.1:9/movie.mp4"))
    work = work_file(temp_dir(settings, t.id), StreamType.DIRECT)
    work.parent.mkdir(parents=True)
    work.write_bytes(make_mp4(tmp_path / "src.mp4", seconds=2).read_bytes())
    db.update(t.id, status=Status.processing, stream_type="direct")
    done = await run_until(db, settings, t.id, FINISHED)
    assert done.status == Status.done, done.error
    assert done.final_path == "Фильмы/Тест (2024)/Тест (2024).mp4"
    assert (settings.media_dir / done.final_path).stat().st_size > 0
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_processing_task_already_moved_into_place_is_done(settings, db):
    t = db.create(task_fields(url="http://127.0.0.1:9/movie.mp4"))
    temp_dir(settings, t.id).mkdir(parents=True)
    final = settings.media_dir / "Фильмы/Тест (2024)/Тест (2024).mkv"
    final.parent.mkdir(parents=True)
    final.write_bytes(b"video")
    db.update(t.id, status=Status.processing, stream_type="hls")
    done = await run_until(db, settings, t.id, FINISHED)
    assert done.status == Status.done, done.error
    assert done.final_path == "Фильмы/Тест (2024)/Тест (2024).mkv"
    assert done.error is None and done.downloaded_bytes == 5
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_processing_task_finds_merged_file_by_stored_name(settings, db, tmp_path):
    t = db.create(task_fields(url="http://127.0.0.1:9/master.m3u8", work_name="video.ts.mkv"))
    temp = temp_dir(settings, t.id)
    temp.mkdir(parents=True)
    (temp / "video.ts.mkv").write_bytes(make_mp4(tmp_path / "src.mp4", seconds=2).read_bytes())
    (temp / "video.ts.f1.mp4.part").write_bytes(b"junk")
    db.update(t.id, status=Status.processing, stream_type="hls")
    done = await run_until(db, settings, t.id, FINISHED)
    assert done.status == Status.done, done.error
    assert done.final_path == "Фильмы/Тест (2024)/Тест (2024).mp4"


@pytest.mark.integration
async def test_processing_task_without_work_file_fails(settings, db):
    t = db.create(task_fields(url="http://127.0.0.1:9/movie.mp4"))
    db.update(t.id, status=Status.processing, stream_type="hls")
    failed = await run_until(db, settings, t.id, FINISHED)
    assert failed.status == Status.failed
    assert failed.error == ERR_TEMP_GONE


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def short_network_wait(monkeypatch):
    monkeypatch.setattr(worker_module, "NETWORK_BACKOFF_INITIAL_SECONDS", 0.05)
    monkeypatch.setattr(worker_module, "NETWORK_BACKOFF_MAX_SECONDS", 0.2)
    monkeypatch.setattr(worker_module, "NETWORK_WAIT_LIMIT_SECONDS", 1.5)


@pytest.mark.integration
async def test_unreachable_server_waits_then_fails(settings, db, short_network_wait):
    t = db.create(task_fields(url=f"http://127.0.0.1:{free_port()}/movie.mp4?token=secret"))
    temp = temp_dir(settings, t.id)
    temp.mkdir(parents=True)
    (temp / "video.bin").write_bytes(b"partial")
    worker = Worker(db, settings)
    await worker.start()
    try:
        await asyncio.sleep(0.5)
        waiting = db.get(t.id)
        assert waiting.status == Status.downloading, waiting.error
        assert waiting.attempts == 0
        # Partial data survives while waiting for the network.
        assert (temp / "video.bin").read_bytes() == b"partial"
        failed = await wait_for_status(db, t.id, FINISHED, timeout=20)
    finally:
        await worker.stop()
    assert failed.status == Status.failed
    assert failed.error.startswith(ERR_FAILED.format(reason="")), failed.error
    assert "secret" not in failed.error
    assert failed.attempts == 0
    assert not temp.exists()


@pytest.mark.integration
async def test_server_coming_up_later_is_waited_for(settings, db, tmp_path, monkeypatch):
    monkeypatch.setattr(worker_module, "NETWORK_BACKOFF_INITIAL_SECONDS", 0.2)
    src = make_mp4(tmp_path / "srv" / "movie.mp4", seconds=2)
    port = free_port()
    t = db.create(task_fields(url=f"http://127.0.0.1:{port}/movie.mp4"))
    worker = Worker(db, settings)
    await worker.start()
    try:
        # A couple of refused connections first (at 0, 0.2 and 0.6 s).
        await asyncio.sleep(0.9)
        assert db.get(t.id).status == Status.downloading
        with FaultyServer(tmp_path / "srv", port=port):
            done = await wait_for_status(db, t.id, FINISHED, timeout=60)
    finally:
        await worker.stop()
    assert done.status == Status.done, done.error
    assert done.attempts == 0
    assert (settings.media_dir / done.final_path).read_bytes() == src.read_bytes()


@pytest.mark.integration
async def test_expired_total_is_capped(settings, db, tmp_path):
    make_hls(tmp_path / "srv", seconds=4)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.status_for["/index.m3u8"] = 403
        # Nine earlier expired failures, each run of them broken by progress.
        t = db.create(task_fields(url=f"{srv.base_url}/index.m3u8",
                                  expired_total=worker_module.MAX_EXPIRED_TOTAL - 1))
        failed = await run_until(db, settings, t.id, FINISHED)
        assert srv.hits["/index.m3u8"] == 1
    assert failed.status == Status.failed
    assert failed.error == ERR_EXPIRED
    assert failed.request["expired_total"] == worker_module.MAX_EXPIRED_TOTAL


@pytest.mark.integration
async def test_leftover_finalizing_respects_max_parallel(settings, db):
    assert settings.max_parallel == 1
    ids = []
    for n in range(3):
        t = db.create(task_fields(url="http://127.0.0.1:9/movie.mp4", final_stem=f"Фильм {n} (2000)"))
        work = work_file(temp_dir(settings, t.id), StreamType.DIRECT)
        work.parent.mkdir(parents=True)
        work.write_bytes(b"video")
        db.update(t.id, status=Status.processing, stream_type="direct")
        ids.append(t.id)
    running = 0
    peak = 0

    async def finalize(task, work):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.2)
        running -= 1
        target = settings.media_dir / f"{task.id}.mp4"
        work.rename(target)
        return target

    worker = Worker(db, settings, finalize=finalize)
    await worker.start()
    try:
        for task_id in ids:
            done = await wait_for_status(db, task_id, FINISHED, timeout=20)
            assert done.status == Status.done, done.error
    finally:
        await worker.stop()
    assert peak == 1


@pytest.mark.integration
async def test_delete_completes_even_if_caller_is_cancelled(settings, db, tmp_path):
    make_mp4(tmp_path / "srv" / "movie.mp4", seconds=10)
    with FaultyServer(tmp_path / "srv") as srv:
        srv.rate_bps = 50_000
        t = db.create(task_fields(url=f"{srv.base_url}/movie.mp4"))
        worker = Worker(db, settings)
        await worker.start()
        try:
            await wait_until(downloading_with_progress(db, t.id))
            caller = asyncio.create_task(worker.delete(t.id))
            await asyncio.sleep(0)
            caller.cancel()
            with pytest.raises(asyncio.CancelledError):
                await caller
            await wait_until(lambda: db.get(t.id) is None, timeout=10)
            await wait_until(lambda: processes_mentioning(t.id) == [], timeout=10)
            assert worker.active_ids() == set()
        finally:
            await worker.stop()
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_dns_failure_is_waited_for(settings, db, tmp_path, monkeypatch):
    monkeypatch.setattr(worker_module, "NETWORK_BACKOFF_INITIAL_SECONDS", 0.05)
    # Real host checks are on, as in production. The URL uses the machine's own name, which
    # the system resolves to a local address; the vetting resolver below stands in for DNS.
    settings = dataclasses.replace(settings, allow_private_targets=False)
    calls = []

    async def resolver(host: str) -> list[str]:
        calls.append(host)
        if len(calls) <= 2:
            raise OSError("Temporary failure in name resolution")
        return ["93.184.216.34"]

    src = make_mp4(tmp_path / "srv" / "movie.mp4", seconds=2)
    hostname = socket.gethostname()
    with FaultyServer(tmp_path / "srv", host="0.0.0.0") as srv:
        port = srv.base_url.rsplit(":", 1)[1]
        t = db.create(task_fields(url=f"http://{hostname}:{port}/movie.mp4"))
        done = await run_until(db, settings, t.id, FINISHED, resolver=resolver)
    assert done.status == Status.done, done.error
    assert done.attempts == 0
    assert len(calls) >= 3
    assert (settings.media_dir / done.final_path).read_bytes() == src.read_bytes()


@pytest.fixture
def short_stall(monkeypatch):
    monkeypatch.setattr(worker_module, "STALL_TIMEOUT_SECONDS", 3.0)
    monkeypatch.setattr(worker_module, "TEMP_CHECK_INTERVAL_SECONDS", 0.2)


@pytest.mark.integration
async def test_stalled_hls_with_forbidden_segment_ends_expired(settings, db, tmp_path, short_stall):
    make_hls(tmp_path / "srv", seconds=4)
    with FaultyServer(tmp_path / "srv") as srv:
        # The playlist still answers, one segment does not: yt-dlp would retry it forever.
        srv.status_for["/seg001.ts"] = 403
        t = db.create(task_fields(url=f"{srv.base_url}/index.m3u8"))
        failed = await run_until(db, settings, t.id, FINISHED, timeout=120)
        await wait_until(lambda: processes_mentioning(t.id) == [], timeout=10)
        assert srv.hits["/seg001.ts"] >= 3
    assert failed.status == Status.failed
    assert failed.error == ERR_EXPIRED
    assert not temp_dir(settings, t.id).exists()


@pytest.mark.integration
async def test_stalled_download_without_http_errors_counts_as_failed_attempt(settings, db, tmp_path,
                                                                             short_stall):
    make_mp4(tmp_path / "srv" / "movie.mp4", seconds=10)
    with FaultyServer(tmp_path / "srv") as srv:
        # Answers with headers, then sends nothing: the download is stuck without any error.
        srv.hang_after["/movie.mp4"] = 0
        t = db.create(task_fields(url=f"{srv.base_url}/movie.mp4"))
        failed = await run_until(db, settings, t.id, FINISHED, timeout=120)
    assert failed.status == Status.failed
    assert failed.attempts == worker_module.MAX_ATTEMPTS
    assert failed.error.startswith(ERR_FAILED.format(reason="Загрузка зависла"))


@pytest.mark.integration
async def test_multi_audio_hls_is_merged(settings, db, tmp_path):
    from tests.support.fixtures import make_multi_audio_hls

    make_multi_audio_hls(tmp_path / "srv", seconds=6)
    with FaultyServer(tmp_path / "srv") as srv:
        t = db.create(task_fields(url=f"{srv.base_url}/master.m3u8"))
        done = await run_until(db, settings, t.id, FINISHED, timeout=120)
    assert done.status == Status.done, done.error
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
         str(settings.media_dir / done.final_path)],
        check=True, capture_output=True, text=True,
    )
    kinds = out.stdout.split()
    assert "video" in kinds and "audio" in kinds, kinds
    assert abs(ffprobe_duration(settings.media_dir / done.final_path) - 6) <= 1
    assert not temp_dir(settings, t.id).exists()
