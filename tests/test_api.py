import asyncio
import contextlib
import dataclasses
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest

from app.db import Status
from app.main import create_app
from app.worker import temp_dir

MOVIE = {"url": "https://cdn.example/a/index.m3u8", "title": "Дюна: Часть вторая", "year": 2024}


@asynccontextmanager
async def running(settings):
    """The app with its background worker stopped, so tasks keep the status the test gave them."""
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        await app.state.worker.stop()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield app, c


@pytest.fixture
async def api(settings):
    async with running(settings) as pair:
        yield pair


@pytest.fixture
def client(api):
    return api[1]


@pytest.fixture
def db(api):
    return api[0].state.db


def episode(voice, **over):
    body = {"url": "https://cdn.example/e.m3u8", "title": "Шоу", "year": 2020, "media_type": "tv",
            "season": 1, "episode": 2, "voice_name": voice}
    body.update(over)
    return body


def finish(db, task_id, status=Status.done, **changes):
    return db.update(task_id, status=status, finished_at=datetime.now(timezone.utc), **changes)


# Creating tasks

async def test_post_creates_202_then_200_duplicate(client):
    r1 = await client.post("/api/downloads", json=MOVIE)
    r2 = await client.post("/api/downloads", json=MOVIE)
    assert r1.status_code == 202 and r2.status_code == 200 and r1.json()["id"] == r2.json()["id"]
    assert r1.json()["display_name"] == "Дюна: Часть вторая (2024)"
    assert r1.json()["current_path"] is None   # the stream type is only known once the worker probes the link
    assert r1.json()["status"] == "queued"


async def test_post_stores_request_and_target_and_wakes_worker(api, db, monkeypatch):
    app, client = api
    woken = []
    monkeypatch.setattr(app.state.worker, "wake", lambda: woken.append(True))
    body = {**MOVIE, "tmdb_id": 693134, "headers": {"Referer": "https://x/"}, "card": {"id": 693134},
            "season_data": {"n": 1}, "thumb_url": "https://img/x.jpg", "url_reserve": "https://r/x.m3u8",
            "qualities": {"1080p": "https://q/1080.m3u8"}, "selected_quality": "1080p"}
    r = await client.post("/api/downloads", json=body)
    assert r.status_code == 202 and woken == [True]
    task = db.get(r.json()["id"])
    assert task.request["headers"] == {"Referer": "https://x/"}
    assert task.request["card"] == {"id": 693134} and task.request["season_data"] == {"n": 1}
    assert task.request["thumb_url"] == "https://img/x.jpg"
    assert task.request["url_reserve"] == "https://r/x.m3u8"
    assert task.request["qualities"] == {"1080p": "https://q/1080.m3u8"}
    assert (task.media_type, task.title, task.year, task.tmdb_id) == ("movie", "Дюна: Часть вторая", 2024, 693134)
    assert task.rel_dir == "Фильмы/Дюна Часть вторая (2024)"
    assert task.final_stem == "Дюна Часть вторая (2024)"
    assert task.folder_name == "Дюна Часть вторая (2024)"
    assert task.meta_rel_dirs == ["Фильмы/Дюна Часть вторая (2024)"]


async def test_post_after_failed_creates_new_task(client, db):
    first = (await client.post("/api/downloads", json=MOVIE)).json()
    finish(db, first["id"], Status.failed, error="boom")
    r = await client.post("/api/downloads", json=MOVIE)
    assert r.status_code == 202 and r.json()["id"] != first["id"]


async def test_existing_file_409(client, settings):
    folder = settings.media_dir / "Фильмы" / "X (2024)"
    folder.mkdir(parents=True)
    (folder / "X (2024).mp4").write_bytes(b"x")
    r = await client.post("/api/downloads", json={"url": "https://cdn.example/x.mp4", "title": "X", "year": 2024})
    assert r.status_code == 409
    assert r.json()["detail"] == "Уже скачано: Фильмы/X (2024)/X (2024).mp4"


async def test_episode_in_other_voice_gets_voice_suffix(client, db, settings):
    first = (await client.post("/api/downloads", json=episode("LostFilm"))).json()
    assert db.get(first["id"]).final_stem == "Шоу S01E02"
    other = await client.post("/api/downloads", json=episode("Кубик в Кубе"))
    assert other.status_code == 202
    task = db.get(other.json()["id"])
    assert task.final_stem == "Шоу S01E02 [Кубик в Кубе]"
    assert (task.season, task.episode, task.voice_name) == (1, 2, "Кубик в Кубе")
    assert task.meta_rel_dirs == ["Сериалы/Шоу (2020)", "Сериалы/Шоу (2020)/Season 01"]
    # The same voice again is a duplicate, not a third copy.
    again = await client.post("/api/downloads", json=episode("Кубик в Кубе"))
    assert again.status_code == 200 and again.json()["id"] == task.id


async def test_finished_episode_in_same_voice_is_409_not_a_new_copy(client, db, settings):
    first = (await client.post("/api/downloads", json=episode("LostFilm"))).json()
    season = settings.media_dir / "Сериалы" / "Шоу (2020)" / "Season 01"
    season.mkdir(parents=True)
    (season / "Шоу S01E02.mkv").write_bytes(b"x")
    finish(db, first["id"], final_path="Сериалы/Шоу (2020)/Season 01/Шоу S01E02.mkv")
    r = await client.post("/api/downloads", json=episode("LostFilm"))
    assert r.status_code == 409
    assert r.json()["detail"] == "Уже скачано: Сериалы/Шоу (2020)/Season 01/Шоу S01E02.mkv"


async def test_file_on_disk_without_task_counts_as_taken_voice(client, db, settings):
    season = settings.media_dir / "Сериалы" / "Шоу (2020)" / "Season 01"
    season.mkdir(parents=True)
    (season / "Шоу S01E02.mp4").write_bytes(b"x")
    r = await client.post("/api/downloads", json=episode("LostFilm"))
    assert r.status_code == 202
    assert db.get(r.json()["id"]).final_stem == "Шоу S01E02 [LostFilm]"


async def test_voice_names_compared_after_sanitizing(client, db):
    first = (await client.post("/api/downloads", json=episode("LostFilm"))).json()
    again = await client.post("/api/downloads", json=episode(" Lost:Film? "))
    assert again.status_code == 200 and again.json()["id"] == first["id"]


async def test_failed_task_in_other_voice_does_not_take_the_name(client, db):
    first = (await client.post("/api/downloads", json=episode("LostFilm"))).json()
    finish(db, first["id"], Status.failed, error="boom")
    r = await client.post("/api/downloads", json=episode("Кубик в Кубе"))
    assert db.get(r.json()["id"]).final_stem == "Шоу S01E02"


# Validation

async def post_detail(client, body):
    r = await client.post("/api/downloads", json=body)
    assert r.status_code == 422, r.text
    return r.json()["detail"]


async def test_validation_russian(client):
    assert (await client.post("/api/downloads", json={"title": "x"})).json()["detail"] == "Не указана ссылка на видео"
    r = await client.post("/api/downloads", json={"url": "ftp://x/y", "title": "x"})
    assert r.status_code == 422 and r.json()["detail"] == "Поддерживаются только ссылки http и https"


@pytest.mark.parametrize("body, detail", [
    ({"url": "", "title": "x"}, "Не указана ссылка на видео"),
    ({"url": "   ", "title": "x"}, "Не указана ссылка на видео"),
    ({"url": None, "title": "x"}, "Не указана ссылка на видео"),
    ({"url": "https://h/x"}, "Не указано название"),
    ({"url": "https://h/x", "title": "  "}, "Не указано название"),
    ({}, "Не указана ссылка на видео"),
    ({"url": "https://h/x", "title": "x", "season": -1}, "Некорректное поле: season"),
    ({"url": "https://h/x", "title": "x", "year": "soon"}, "Некорректное поле: year"),
    ({"url": "https://h/x", "title": "x", "media_type": "anime"}, "Некорректное поле: media_type"),
    ({"url": "https://h/x", "title": "x", "headers": {"X-A": 1}}, "Некорректное поле: headers.X-A"),
    ({"url": "https://h/x", "title": "x", "headers": {f"H{i}": "v" for i in range(11)}}, "Некорректное поле: headers"),
    ({"url": "https://h/x", "title": "x", "qualities": {"720p": 5}}, "Некорректное поле: qualities.720p"),
    ({"url": "https://h/x", "title": "x", "url_reserve": "ftp://r/x"}, "Поддерживаются только ссылки http и https"),
    ({"url": "https://h/x", "title": "x", "qualities": {"720p": "https://q/x or file:///etc/passwd"}},
     "Поддерживаются только ссылки http и https"),
    ({"url": "https://h/x or gopher://r", "title": "x"}, "Поддерживаются только ссылки http и https"),
    ({"url": "http://", "title": "x"}, "Некорректная ссылка"),
])
async def test_validation_messages(client, body, detail):
    assert await post_detail(client, body) == detail


async def test_headers_with_ten_entries_are_accepted(client):
    r = await client.post("/api/downloads", json={**MOVIE, "headers": {f"H{i}": "v" for i in range(10)}})
    assert r.status_code == 202


async def test_malformed_json_and_non_object_body(client):
    for content in (b"{not json", b"[1, 2]", b""):
        r = await client.post("/api/downloads", content=content, headers={"Content-Type": "application/json"})
        assert r.status_code == 422
        assert r.json()["detail"] == "Некорректный запрос"


async def test_local_network_links_rejected(settings):
    async with running(dataclasses.replace(settings, allow_private_targets=False)) as (_, client):
        for url in ("http://127.0.0.1/x", "http://localhost:8080/x", "http://192.168.1.5/x.m3u8"):
            assert await post_detail(client, {"url": url, "title": "x"}) == \
                "Ссылка ведёт в локальную сеть, такие не скачиваются"


async def test_unknown_fields_ignored(client, db):
    r = await client.post("/api/downloads", json={**MOVIE, "foo": 1, "nested": {"a": [1]}})
    assert r.status_code == 202
    assert "foo" not in db.get(r.json()["id"]).request


# Reading tasks

async def test_list_newest_first_and_get_one(client):
    a = (await client.post("/api/downloads", json={**MOVIE, "title": "A"})).json()
    b = (await client.post("/api/downloads", json={**MOVIE, "title": "B"})).json()
    r = await client.get("/api/downloads")
    assert r.status_code == 200 and [t["id"] for t in r.json()] == [b["id"], a["id"]]
    one = await client.get(f"/api/downloads/{a['id']}")
    assert one.status_code == 200 and one.json() == a
    missing = await client.get("/api/downloads/nope")
    assert missing.status_code == 404 and missing.json()["detail"] == "Задача не найдена"


async def test_task_out_shape(client, db, settings):
    body = {**MOVIE, "headers": {"Cookie": "secret"}, "tmdb_id": 7}
    task = (await client.post("/api/downloads", json=body)).json()
    assert set(task) == {
        "id", "status", "display_name", "progress", "downloaded_bytes", "total_bytes", "speed_bps",
        "eta_seconds", "current_path", "final_path", "error", "created_at", "finished_at",
        "media_type", "tmdb_id", "season", "episode", "voice_name", "title", "original_title",
        "error_code", "error_params",
    }
    assert task["title"] == MOVIE["title"]
    assert "secret" not in str(task)
    assert task["created_at"].endswith("Z") and task["finished_at"] is None
    assert datetime.fromisoformat(task["created_at"]).tzinfo is not None
    assert (task["media_type"], task["tmdb_id"]) == ("movie", 7)

    db.update(task["id"], status=Status.downloading, stream_type="hls", progress=12.5)
    got = (await client.get(f"/api/downloads/{task['id']}")).json()
    assert got["current_path"] == f".temp/{task['id']}/video.ts"
    assert got["progress"] == 12.5
    db.update(task["id"], stream_type="direct")
    got = (await client.get(f"/api/downloads/{task['id']}")).json()
    assert got["current_path"] == f".temp/{task['id']}/video.bin"
    assert temp_dir(settings, task["id"]).relative_to(settings.media_dir).as_posix() == f".temp/{task['id']}"

    finish(db, task["id"], final_path="Фильмы/D/D.mp4")
    got = (await client.get(f"/api/downloads/{task['id']}")).json()
    assert got["current_path"] is None and got["final_path"] == "Фильмы/D/D.mp4"
    assert got["finished_at"].endswith("Z")


async def test_list_fast_with_200_tasks(client, db):
    for i in range(200):
        db.create({"request": {**MOVIE, "headers": {"A": "b"}, "card": {"overview": "x" * 500}},
                   "display_name": f"Фильм {i}", "rel_dir": f"Фильмы/{i}", "final_stem": str(i)})
    await client.get("/api/downloads")
    start = time.perf_counter()
    r = await client.get("/api/downloads")
    elapsed = time.perf_counter() - start
    assert r.status_code == 200 and len(r.json()) == 200
    assert elapsed < 0.2, elapsed


# Retry and delete

async def test_retry_and_delete_rules(client, db):
    task = (await client.post("/api/downloads", json=MOVIE)).json()
    r = await client.post(f"/api/downloads/{task['id']}/retry")
    assert r.status_code == 409
    assert r.json()["detail"] == "Повторить можно только задачу с ошибкой или отменённую"

    finish(db, task["id"])
    assert (await client.post(f"/api/downloads/{task['id']}/retry")).status_code == 409

    finish(db, task["id"], Status.failed, error="Ссылка устарела", attempts=3, expired_hits=2,
           stream_type="hls", total_bytes=500,
           progress=40.0, downloaded_bytes=100, speed_bps=5.0, eta_seconds=9,
           request={**db.get(task["id"]).request, "use_reserve": True, "expired_total": 4})
    r = await client.post(f"/api/downloads/{task['id']}/retry")
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert r.json()["error"] is None and r.json()["finished_at"] is None
    again = db.get(task["id"])
    assert (again.attempts, again.expired_hits, again.progress, again.downloaded_bytes) == (0, 0, 0.0, 0)
    assert (again.speed_bps, again.eta_seconds) == (None, None)
    assert "use_reserve" not in again.request and "expired_total" not in again.request
    assert (again.stream_type, again.total_bytes) == (None, None)
    assert again.request["url"] == MOVIE["url"]

    finish(db, task["id"], Status.failed, error="boom")
    assert (await client.delete(f"/api/downloads/{task['id']}")).status_code == 204
    await wait_until(lambda: db.get(task["id"]) is None)
    assert (await client.get(f"/api/downloads/{task['id']}")).status_code == 404
    assert (await client.delete(f"/api/downloads/{task['id']}")).status_code == 404
    assert (await client.post("/api/downloads/nope/retry")).status_code == 404


async def test_retry_canceled_wakes_worker(api, db, monkeypatch):
    app, client = api
    task = (await client.post("/api/downloads", json=MOVIE)).json()
    finish(db, task["id"], Status.canceled)
    woken = []
    monkeypatch.setattr(app.state.worker, "wake", lambda: woken.append(True))
    r = await client.post(f"/api/downloads/{task['id']}/retry")
    assert r.status_code == 202 and woken == [True]


async def test_retry_while_canceled_download_is_still_stopping_is_409(api, db, monkeypatch):
    app, client = api
    task = (await client.post("/api/downloads", json=MOVIE)).json()
    finish(db, task["id"], Status.canceled)
    monkeypatch.setattr(app.state.worker, "active_ids", lambda: {task["id"]})
    r = await client.post(f"/api/downloads/{task['id']}/retry")
    assert r.status_code == 409
    assert r.json()["detail"] == "Задача ещё останавливается, повторите через несколько секунд"
    assert db.get(task["id"]).status is Status.canceled


async def test_retry_when_file_appeared_is_409(client, db, settings):
    task = (await client.post("/api/downloads", json={**MOVIE, "title": "X"})).json()
    finish(db, task["id"], Status.failed, error="boom")
    folder = settings.media_dir / "Фильмы" / "X (2024)"
    folder.mkdir(parents=True)
    (folder / "X (2024).mkv").write_bytes(b"x")
    r = await client.post(f"/api/downloads/{task['id']}/retry")
    assert r.status_code == 409 and r.json()["detail"] == "Уже скачано: Фильмы/X (2024)/X (2024).mkv"


async def test_retry_when_same_download_is_active_returns_it(client, db):
    old = (await client.post("/api/downloads", json=MOVIE)).json()
    finish(db, old["id"], Status.failed, error="boom")
    new = (await client.post("/api/downloads", json=MOVIE)).json()
    r = await client.post(f"/api/downloads/{old['id']}/retry")
    assert r.status_code == 200 and r.json()["id"] == new["id"]
    assert db.get(old["id"]).status is Status.failed


async def wait_until(predicate, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        assert loop.time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.01)


async def test_delete_active_removes_files_then_record(client, db, settings):
    task = (await client.post("/api/downloads", json=MOVIE)).json()
    temp = temp_dir(settings, task["id"])
    temp.mkdir(parents=True)
    (temp / "video.ts").write_bytes(b"partial")
    seen = []
    real_delete = db.delete

    def delete(task_id):
        # The record goes last: by then the partial files are already gone.
        seen.append(temp.exists())
        real_delete(task_id)

    db.delete = delete
    r = await client.delete(f"/api/downloads/{task['id']}")
    assert r.status_code == 204 and r.content == b""
    await wait_until(lambda: db.get(task["id"]) is None)
    assert seen == [False]
    assert not temp.exists()
    assert (await client.get(f"/api/downloads/{task['id']}")).status_code == 404


async def test_delete_active_answers_before_the_download_is_stopped(api, db):
    app, client = api
    worker = app.state.worker
    task = (await client.post("/api/downloads", json=MOVIE)).json()
    release = asyncio.Event()

    async def slow_to_stop():
        # Stands in for a download job that takes a while to kill its processes.
        while not release.is_set():
            with contextlib.suppress(asyncio.CancelledError):
                await release.wait()

    job = asyncio.ensure_future(slow_to_stop())
    worker._jobs[task["id"]] = job
    job.add_done_callback(lambda _: worker._jobs.pop(task["id"], None))
    r = await asyncio.wait_for(client.delete(f"/api/downloads/{task['id']}"), 1)
    assert r.status_code == 204
    # Until the removal is over the task shows as being deleted and cannot be retried.
    got = (await client.get(f"/api/downloads/{task['id']}")).json()
    assert got["status"] == "deleting"
    assert (await client.post(f"/api/downloads/{task['id']}/retry")).status_code == 409
    assert (await client.delete(f"/api/downloads/{task['id']}")).status_code == 204
    release.set()
    await wait_until(lambda: db.get(task["id"]) is None)
    assert task["id"] not in worker.active_ids()


async def test_delete_done_hides_it_and_keeps_file_and_library(client, db, settings):
    body = {**MOVIE, "tmdb_id": 42}
    task = (await client.post("/api/downloads", json=body)).json()
    record = db.get(task["id"])
    rel = f"{record.rel_dir}/{record.final_stem}.mp4"
    final = settings.media_dir / rel
    final.parent.mkdir(parents=True)
    final.write_bytes(b"x")
    finish(db, task["id"], final_path=rel)
    assert (await client.delete(f"/api/downloads/{task['id']}")).status_code == 204
    assert final.exists()
    assert db.get(task["id"]).hidden is True
    assert [t["id"] for t in (await client.get("/api/downloads")).json()] == []
    assert (await client.get(f"/api/downloads/{task['id']}")).status_code == 404
    assert (await client.delete(f"/api/downloads/{task['id']}")).status_code == 404
    library = (await client.get("/api/library", params={"tmdb_id": 42, "media_type": "movie"})).json()
    assert [i["task_id"] for i in library] == [task["id"]]
    # The same film asked for again is still recognized as downloaded.
    again = await client.post("/api/downloads", json=body)
    assert again.status_code == 409 and again.json()["detail"] == f"Уже скачано: {rel}"


async def finished_movie(client, db, settings, body):
    task = (await client.post("/api/downloads", json=body)).json()
    record = db.get(task["id"])
    rel = f"{record.rel_dir}/{record.final_stem}.mp4"
    final = settings.media_dir / rel
    final.parent.mkdir(parents=True)
    final.write_bytes(b"x")
    finish(db, task["id"], final_path=rel)
    return task, final


async def test_delete_done_with_files_removes_file_record_and_library(client, db, settings):
    body = {**MOVIE, "tmdb_id": 42}
    task, final = await finished_movie(client, db, settings, body)
    r = await client.delete(f"/api/downloads/{task['id']}", params={"files": "true"})
    assert r.status_code == 204
    await wait_until(lambda: db.get(task["id"]) is None)
    assert not final.exists() and not final.parent.exists()
    assert (await client.get("/api/library", params={"tmdb_id": 42, "media_type": "movie"})).json() == []
    # Nothing is left on disk, so the same film can be downloaded again.
    assert (await client.post("/api/downloads", json=body)).status_code == 202


async def test_delete_with_files_twice(client, db, settings):
    task, final = await finished_movie(client, db, settings, MOVIE)
    first = await client.delete(f"/api/downloads/{task['id']}", params={"files": "true"})
    second = await client.delete(f"/api/downloads/{task['id']}", params={"files": "true"})
    assert first.status_code == 204 and second.status_code in (204, 404)
    await wait_until(lambda: db.get(task["id"]) is None)
    assert not final.exists()


async def test_delete_failed_with_files_same_as_plain(client, db):
    task = (await client.post("/api/downloads", json=MOVIE)).json()
    finish(db, task["id"], Status.failed, error="boom")
    assert (await client.delete(f"/api/downloads/{task['id']}", params={"files": "true"})).status_code == 204
    await wait_until(lambda: db.get(task["id"]) is None)


async def test_delete_failed_removes_record(client, db):
    task = (await client.post("/api/downloads", json=MOVIE)).json()
    finish(db, task["id"], Status.failed, error="boom")
    assert (await client.delete(f"/api/downloads/{task['id']}")).status_code == 204
    await wait_until(lambda: db.get(task["id"]) is None)


async def test_original_title_stored_from_card(client, db):
    movie = {**MOVIE, "original_title": "Dune: Part Two",
             "card": {"id": 1, "title": "Дюна", "original_title": "Dune: Part Two"}}
    task = (await client.post("/api/downloads", json=movie)).json()
    assert task["original_title"] == "Dune: Part Two"
    # A show card has no original_title; Lampa keys the watch position with an empty one.
    show = episode("A", original_title="The Show", card={"id": 2, "name": "Шоу", "original_name": "The Show"})
    task = (await client.post("/api/downloads", json=show)).json()
    assert task["original_title"] is None
    # Without a card, the request field is all there is.
    task = (await client.post("/api/downloads", json={**MOVIE, "title": "Z", "original_title": "Zed"})).json()
    assert task["original_title"] == "Zed"


# Token and body size

async def test_token_required_when_set(settings):
    async with running(dataclasses.replace(settings, api_token="s3cret")) as (_, client):
        r = await client.post("/api/downloads", json=MOVIE)
        assert r.status_code == 401 and r.json()["detail"] == "Неверный токен API"
        wrong = await client.get("/api/downloads", headers={"X-Api-Token": "nope"})
        assert wrong.status_code == 401
        ok = await client.post("/api/downloads", json=MOVIE, headers={"X-Api-Token": "s3cret"})
        assert ok.status_code == 202
        pre = await client.options("/api/downloads", headers={"Origin": "https://lampa.mx",
                                                              "Access-Control-Request-Method": "POST"})
        assert pre.status_code == 204
        assert (await client.get("/health")).status_code == 200
        # The token is checked before the body is even read.
        bad = await client.post("/api/downloads", content=b"{oops", headers={"Content-Type": "application/json"})
        assert bad.status_code == 401


async def test_non_ascii_token(settings):
    async with running(dataclasses.replace(settings, api_token="тайна")) as (_, client):
        ok = await client.get("/api/downloads", headers={"X-Api-Token": "тайна".encode()})
        assert ok.status_code == 200
        wrong = await client.get("/api/downloads", headers={"X-Api-Token": "тайнa".encode()})
        assert wrong.status_code == 401


async def test_no_token_needed_when_not_set(client):
    assert (await client.get("/api/downloads")).status_code == 200


TOO_BIG = b'{"url": "https://h/x", "title": "' + b"a" * (1024 * 1024) + b'"}'


async def test_body_over_limit_by_content_length(client, db):
    r = await client.post("/api/downloads", content=TOO_BIG, headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.json()["detail"] == "Слишком большой запрос"
    assert db.list_all() == []


async def test_body_over_limit_when_streamed_without_length(client, db):
    async def chunks():
        for start in range(0, len(TOO_BIG), 64 * 1024):
            yield TOO_BIG[start:start + 64 * 1024]

    r = await client.post("/api/downloads", content=chunks(), headers={"Content-Type": "application/json"})
    assert "content-length" not in r.request.headers
    assert r.status_code == 413 and r.json()["detail"] == "Слишком большой запрос"
    assert db.list_all() == []


async def test_streamed_body_within_limit_is_accepted(client):
    payload = httpx.Request("POST", "http://x", json=MOVIE).content

    async def chunks():
        yield payload[:10]
        yield payload[10:]

    r = await client.post("/api/downloads", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 202


# Message codes for the plugin's translations

async def test_errors_carry_their_code_and_values(client, db, settings):
    missing = (await client.get("/api/downloads/nope")).json()
    assert missing == {"detail": "Задача не найдена", "code": "not_found", "params": {}}
    folder = settings.media_dir / "Фильмы" / "X (2024)"
    folder.mkdir(parents=True)
    (folder / "X (2024).mp4").write_bytes(b"x")
    done = (await client.post("/api/downloads", json={**MOVIE, "title": "X"})).json()
    assert done == {"detail": "Уже скачано: Фильмы/X (2024)/X (2024).mp4", "code": "already_done",
                    "params": {"rel": "Фильмы/X (2024)/X (2024).mp4"}}


async def test_task_error_carries_its_code_and_values(client, db):
    task = (await client.post("/api/downloads", json=MOVIE)).json()
    assert (task["error_code"], task["error_params"]) == (None, {})
    finish(db, task["id"], Status.failed, error="Недостаточно места на диске: свободно 1.5 ГБ, нужно 4.0 ГБ")
    got = (await client.get(f"/api/downloads/{task['id']}")).json()
    assert got["error_code"] == "no_space" and got["error_params"] == {"free": "1.5", "need": "4.0"}
    # A raw downloader line is not a known message: it is shown as it is.
    finish(db, task["id"], Status.failed, error="ERROR: something odd")
    got = (await client.get(f"/api/downloads/{task['id']}")).json()
    assert (got["error_code"], got["error_params"]) == (None, {})
