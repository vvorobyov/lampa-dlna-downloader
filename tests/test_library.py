import dataclasses
import urllib.parse
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from app.db import Status
from app.main import create_app

REL = "Сериалы/Одни из нас (2023)/Season 01/Одни из нас S01E02 [LostFilm].mp4"


@asynccontextmanager
async def running(settings) -> AsyncIterator[tuple[httpx.AsyncClient, object]]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c, app.state.db


def add(db, settings, *, status=Status.done, final_path=None, content=b"x", **fields):
    data = {"media_type": "tv", "tmdb_id": 100088, "title": "t", "season": 1, "episode": 2, **fields}
    task = db.create(data)
    changes = {"status": status}
    if final_path:
        path = settings.media_dir / final_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        changes["final_path"] = final_path
    return db.update(task.id, **changes)


async def get(c, **params):
    params = {"tmdb_id": 100088, "media_type": "tv", **params}
    return await c.get("/api/library", params=params, headers={"Host": "192.168.1.10:8787"})


async def test_library_stream_url_encodes_cyrillic_brackets(settings):
    async with running(settings) as (c, db):
        add(db, settings, final_path=REL, voice_name="LostFilm")
        items = (await get(c)).json()
    assert items[0]["stream_url"] == (
        "http://192.168.1.10:9118/dlna/stream?path=" + urllib.parse.quote(REL, safe="")
    )
    assert items[0]["relative_path"] == REL
    assert items[0]["voice_name"] == "LostFilm"
    assert set(items[0]) == {"task_id", "status", "progress", "season", "episode", "voice_name",
                             "relative_path", "stream_url"}


async def test_library_uses_configured_lampac_url(settings):
    async with running(dataclasses.replace(settings, lampac_url="http://lampac.lan:9118/")) as (c, db):
        add(db, settings, final_path="a/b.mp4")
        items = (await get(c)).json()
    assert items[0]["stream_url"] == "http://lampac.lan:9118/dlna/stream?path=a%2Fb.mp4"


async def test_library_skips_missing_and_empty_files(settings):
    async with running(settings) as (c, db):
        add(db, settings, episode=1, final_path="a/missing.mp4")
        (settings.media_dir / "a/missing.mp4").unlink()
        add(db, settings, episode=2, final_path="a/empty.mp4", content=b"")
        add(db, settings, episode=3, final_path="a/ok.mp4")
        items = (await get(c)).json()
    assert [i["episode"] for i in items] == [3]


async def test_library_active_has_no_stream_url(settings):
    async with running(settings) as (c, db):
        add(db, settings, status=Status.downloading, progress=0.4)
        add(db, settings, status=Status.failed, episode=5)
        items = (await get(c)).json()
    assert len(items) == 1
    assert items[0]["relative_path"] is None and items[0]["stream_url"] is None
    assert items[0]["status"] == "downloading" and items[0]["progress"] == 0.4


async def test_library_sorted_by_season_episode_and_filtered(settings):
    async with running(settings) as (c, db):
        add(db, settings, season=1, episode=3, final_path="a/3.mp4")
        add(db, settings, season=2, episode=1, final_path="a/21.mp4")
        add(db, settings, season=1, episode=1, final_path="a/1.mp4")
        add(db, settings, season=1, episode=2, tmdb_id=999, final_path="a/other.mp4")
        items = (await get(c)).json()
    assert [(i["season"], i["episode"]) for i in items] == [(1, 1), (1, 3), (2, 1)]


async def test_library_validation(settings):
    async with running(settings) as (c, db):
        bad_type = await get(c, media_type="anime")
        no_id = await c.get("/api/library", params={"media_type": "tv"})
        bad_id = await get(c, tmdb_id="abc")
    for r in (bad_type, no_id, bad_id):
        assert r.status_code == 422 and r.json()["detail"].startswith("Некорректное поле")


async def test_library_requires_token(settings):
    async with running(dataclasses.replace(settings, api_token="secret")) as (c, db):
        assert (await get(c)).status_code == 401
        ok = await c.get("/api/library", params={"tmdb_id": 1, "media_type": "tv"},
                         headers={"X-Api-Token": "secret"})
    assert ok.status_code == 200 and ok.json() == []
