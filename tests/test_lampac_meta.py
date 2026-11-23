import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.db import Status, TaskRecord
from app.lampac_meta import lampac_key, save_thumb, write_card_meta, write_meta, write_season_meta

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 100
SERIES_DIRS = ["Сериалы/Одни из нас (2023)", "Сериалы/Одни из нас (2023)/Season 01"]


def _tmdb(root: Path, key: str) -> Path:
    return root / "tmdb" / f"{lampac_key(key)}.json"


def _client(content_type: str = "image/jpeg", body: bytes = JPEG, status: int = 200,
            seen: list | None = None) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        if status in (301, 302):
            return httpx.Response(status, headers={"location": "http://example.com/other.jpg"})
        return httpx.Response(status, headers={"content-type": content_type}, content=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_reference_md5():
    assert lampac_key("Дюна Часть вторая (2024)") == "852136769bb3ff16f930f470fa462abb"


def test_series_meta_files(tmp_path):
    write_card_meta(tmp_path, folder_name="Одни из нас (2023)", meta_rel_dirs=SERIES_DIRS,
                    card={"id": 100088, "name": "Одни из нас"}, media_type="tv", season=1)
    for k in ["Одни из нас (2023)", *SERIES_DIRS]:
        raw = _tmdb(tmp_path, k).read_text(encoding="utf-8")
        data = json.loads(raw)
        assert data["id"] == 100088 and data["number_of_seasons"] == 1
        assert "Одни из нас" in raw  # not ascii-escaped
    assert not _tmdb(tmp_path, "Season 01").exists()


def test_existing_number_of_seasons_kept_and_movie_untouched(tmp_path):
    write_card_meta(tmp_path, folder_name="A (2020)", meta_rel_dirs=[], card={"id": 1, "number_of_seasons": 4},
                    media_type="tv", season=2)
    assert json.loads(_tmdb(tmp_path, "A (2020)").read_text())["number_of_seasons"] == 4
    write_card_meta(tmp_path, folder_name="M (2020)", meta_rel_dirs=["Фильмы/M (2020)"], card={"id": 2},
                    media_type="movie", season=None)
    assert "number_of_seasons" not in json.loads(_tmdb(tmp_path, "Фильмы/M (2020)").read_text())


def test_no_overwrite_card_but_season_grows(tmp_path):
    write_card_meta(tmp_path, folder_name="X (2020)", meta_rel_dirs=[], card={"id": 1, "v": "old"},
                    media_type="movie", season=None)
    write_card_meta(tmp_path, folder_name="X (2020)", meta_rel_dirs=[], card={"id": 1, "v": "new"},
                    media_type="movie", season=None)
    assert json.loads(_tmdb(tmp_path, "X (2020)").read_text())["v"] == "old"

    path = tmp_path / "tmdb" / "7_season-1.json"
    write_season_meta(tmp_path, 7, 1, {"episodes": [{"n": 1}]})
    write_season_meta(tmp_path, 7, 1, {"episodes": [{"n": 1}, {"n": 2}]})
    assert len(json.loads(path.read_text())["episodes"]) == 2
    write_season_meta(tmp_path, 7, 1, {"episodes": [{"n": 9}]})
    assert len(json.loads(path.read_text())["episodes"]) == 2
    assert not list((tmp_path / "tmdb").glob("*.tmp*"))


def test_season_meta_replaces_corrupt_existing(tmp_path):
    (tmp_path / "tmdb").mkdir()
    (tmp_path / "tmdb" / "7_season-1.json").write_text("{broken")
    write_season_meta(tmp_path, 7, 1, {"episodes": [{"n": 1}]})
    assert len(json.loads((tmp_path / "tmdb" / "7_season-1.json").read_text())["episodes"]) == 1


async def test_thumb_saved(tmp_path):
    async with _client() as c:
        await save_thumb(tmp_path, "Фильм (2024)", "https://img.example.com/a.jpg?x=1", client=c,
                         allow_private=True)
    assert (tmp_path / "thumbs" / f"{lampac_key('Фильм (2024)')}.jpg").read_bytes() == JPEG


async def test_thumb_existing_not_downloaded_again(tmp_path):
    seen: list = []
    async with _client(seen=seen) as c:
        await save_thumb(tmp_path, "F", "https://img.example.com/a.jpg", client=c, allow_private=True)
        await save_thumb(tmp_path, "F", "https://img.example.com/a.jpg", client=c, allow_private=True)
    assert len(seen) == 1


async def test_thumb_rejects_non_image_and_private(tmp_path):
    thumb = tmp_path / "thumbs" / f"{lampac_key('F')}.jpg"
    async with _client(content_type="text/html") as c:
        await save_thumb(tmp_path, "F", "https://img.example.com/a.jpg", client=c, allow_private=True)
    assert not thumb.exists()
    seen: list = []
    async with _client(seen=seen) as c:
        await save_thumb(tmp_path, "F", "http://10.0.0.1/a.jpg", client=c, allow_private=False)
        await save_thumb(tmp_path, "F", "ftp://img.example.com/a.jpg", client=c, allow_private=True)
    assert not thumb.exists() and seen == []


async def test_thumb_skips_redirect_error_status_and_oversize(tmp_path):
    thumb = tmp_path / "thumbs" / f"{lampac_key('F')}.jpg"
    for kwargs in ({"status": 302}, {"status": 404}, {"body": b"x" * (5 * 1024 * 1024 + 1)}):
        async with _client(**kwargs) as c:
            await save_thumb(tmp_path, "F", "https://img.example.com/a.jpg", client=c, allow_private=True)
        assert not thumb.exists()
    assert not list((tmp_path / "thumbs").glob("*"))


def _task(**kw) -> TaskRecord:
    from datetime import datetime, timezone
    base = dict(id="t1", status=Status.processing, created_at=datetime.now(timezone.utc),
                media_type="tv", tmdb_id=100088, season=1, folder_name="Одни из нас (2023)",
                meta_rel_dirs=SERIES_DIRS,
                request={"card": {"id": 100088, "name": "Одни из нас"},
                         "season_data": {"episodes": [{"episode_number": 1}]},
                         "thumb_url": "https://img.example.com/b.jpg"})
    base.update(kw)
    return TaskRecord(**base)


async def test_write_meta_writes_everything(tmp_path, settings):
    async with _client() as c:
        await write_meta(_task(), settings.__class__.from_env(
            {"MEDIA_DIR": str(tmp_path), "STATE_DIR": str(tmp_path), "LND_ALLOW_PRIVATE_TARGETS": "1"}), c)
    assert _tmdb(tmp_path, "Одни из нас (2023)").exists()
    assert (tmp_path / "tmdb" / "100088_season-1.json").exists()
    assert (tmp_path / "thumbs" / f"{lampac_key('Одни из нас (2023)')}.jpg").exists()


async def test_write_meta_parts_are_independent(tmp_path, settings, monkeypatch):
    from app import lampac_meta

    s = settings.__class__.from_env(
        {"MEDIA_DIR": str(tmp_path), "STATE_DIR": str(tmp_path), "LND_ALLOW_PRIVATE_TARGETS": "1"})

    def broken(*args, **kwargs):
        raise PermissionError("tmdb folder is not writable")

    monkeypatch.setattr(lampac_meta, "write_card_meta", broken)
    async with _client() as c:
        await write_meta(_task(), s, c)
    assert not _tmdb(tmp_path, "Одни из нас (2023)").exists()
    assert (tmp_path / "tmdb" / "100088_season-1.json").exists()
    assert (tmp_path / "thumbs" / f"{lampac_key('Одни из нас (2023)')}.jpg").exists()

    monkeypatch.undo()
    monkeypatch.setattr(lampac_meta, "write_season_meta", broken)
    other = tmp_path / "other"
    s = settings.__class__.from_env({"MEDIA_DIR": str(other), "STATE_DIR": str(tmp_path),
                                     "LND_ALLOW_PRIVATE_TARGETS": "1"})
    async with _client() as c:
        await write_meta(_task(), s, c)
    assert _tmdb(other, "Одни из нас (2023)").exists()
    assert (other / "thumbs" / f"{lampac_key('Одни из нас (2023)')}.jpg").exists()


async def test_thumb_download_has_a_total_deadline(tmp_path, monkeypatch):
    import asyncio

    from app import lampac_meta

    monkeypatch.setattr(lampac_meta, "THUMB_TOTAL_TIMEOUT_SECONDS", 0.2)

    async def trickle():
        # A server that keeps sending a byte now and then never trips a per-read timeout.
        yield b"\xff"
        await asyncio.sleep(5)
        yield b"\xd8"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=trickle())

    loop = asyncio.get_running_loop()
    start = loop.time()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        await save_thumb(tmp_path, "F", "https://img.example.com/a.jpg", client=c, allow_private=True)
    assert loop.time() - start < 2
    assert not (tmp_path / "thumbs" / f"{lampac_key('F')}.jpg").exists()


async def test_write_meta_without_folder_or_card_does_nothing(tmp_path, settings):
    s = settings.__class__.from_env({"MEDIA_DIR": str(tmp_path), "STATE_DIR": str(tmp_path)})
    async with _client() as c:
        await write_meta(_task(folder_name=None, request={"card": {"id": 1}, "thumb_url": "https://i.example.com/a.jpg"}), s, c)
        await write_meta(_task(request={}), s, c)
    assert not (tmp_path / "tmdb").exists() and not (tmp_path / "thumbs").exists()


def _leftover_task(db, settings):
    from app.streams import StreamType
    from app.worker import temp_dir, work_file
    from tests.support.runner import task_fields

    t = db.create({**task_fields(url="http://127.0.0.1:9/movie.mp4", card={"id": 5, "title": "Тест"}),
                   "folder_name": "Тест (2024)", "meta_rel_dirs": ["Фильмы/Тест (2024)"]})
    work = work_file(temp_dir(settings, t.id), StreamType.DIRECT)
    work.parent.mkdir(parents=True)
    work.write_bytes(b"video")
    db.update(t.id, status=Status.processing, stream_type="direct")
    return t


async def _finalize_stub(settings):
    async def finalize(task, work):
        target = settings.media_dir / "Фильмы" / "Тест (2024)" / "Тест (2024).mp4"
        target.parent.mkdir(parents=True)
        work.rename(target)
        return target
    return finalize


async def test_worker_writes_meta_after_done(settings, db):
    import asyncio

    from app.worker import Worker
    from tests.support.runner import wait_for_status

    t = _leftover_task(db, settings)
    worker = Worker(db, settings, finalize=await _finalize_stub(settings))
    await worker.start()
    try:
        done = await wait_for_status(db, t.id, {Status.done, Status.failed})
        assert done.status == Status.done, done.error
        for _ in range(100):
            if _tmdb(settings.media_dir, "Фильмы/Тест (2024)").exists():
                break
            await asyncio.sleep(0.05)
    finally:
        await worker.stop()
    assert _tmdb(settings.media_dir, "Фильмы/Тест (2024)").exists()


async def test_worker_ignores_meta_failure(settings, db, monkeypatch):
    from app import lampac_meta
    from tests.support.runner import run_until

    async def boom(*args, **kwargs):
        raise RuntimeError("boom https://x.example.com/a?token=secret")

    monkeypatch.setattr(lampac_meta, "write_meta", boom)
    t = _leftover_task(db, settings)
    done = await run_until(db, settings, t.id, {Status.done, Status.failed},
                           finalize=await _finalize_stub(settings))
    assert done.status == Status.done, done.error
