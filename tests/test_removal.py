"""Removing unfinished tasks: what goes, in which order, and resuming after a restart."""

import asyncio
from datetime import datetime, timezone

from app.db import Status
from app.lampac_meta import lampac_key
from app.worker import Worker, temp_dir
from tests.support.runner import task_fields

SHOW_DIR = "Сериалы/Шоу (2020)/Season 01"


def show_task(db, stem="Шоу S01E02", **over):
    fields = task_fields(url="http://127.0.0.1:9/e.mp4", rel_dir=SHOW_DIR, final_stem=stem)
    fields.update({"media_type": "tv", "tmdb_id": 77, "season": 1, "folder_name": "Шоу (2020)",
                   "meta_rel_dirs": ["Сериалы/Шоу (2020)", SHOW_DIR]})
    fields.update(over)
    return db.create(fields)


def write_meta(media, task):
    paths = []
    for name in [task.folder_name, *task.meta_rel_dirs]:
        paths.append(media / "tmdb" / f"{lampac_key(name)}.json")
    paths.append(media / "thumbs" / f"{lampac_key(task.folder_name)}.jpg")
    paths.append(media / "tmdb" / f"{task.tmdb_id}_season-{task.season}.json")
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    return paths


async def test_unfinished_task_leaves_nothing_behind(settings, db):
    media = settings.media_dir
    task = show_task(db)
    temp = temp_dir(settings, task.id)
    temp.mkdir(parents=True)
    (temp / "video.ts").write_bytes(b"partial")
    # An empty season folder and metadata, as a stop in the middle of the final move leaves them.
    (media / SHOW_DIR).mkdir(parents=True)
    meta = write_meta(media, task)

    await Worker(db, settings).delete(task.id)

    assert db.get(task.id) is None
    assert not temp.exists()
    assert not (media / "Сериалы" / "Шоу (2020)").exists()
    assert (media / "Сериалы").is_dir()
    assert [p for p in meta if p.exists()] == []


async def test_file_moved_in_just_before_the_stop_is_removed(settings, db):
    media = settings.media_dir
    task = show_task(db, status=Status.processing)
    (media / SHOW_DIR).mkdir(parents=True)
    moved = media / SHOW_DIR / "Шоу S01E02.mkv"
    moved.write_bytes(b"video")

    await Worker(db, settings).delete(task.id)

    assert not moved.exists()
    assert not (media / "Сериалы" / "Шоу (2020)").exists()


async def test_what_others_use_is_kept(settings, db):
    media = settings.media_dir
    done = show_task(db, stem="Шоу S01E01", status=Status.done)
    db.update(done.id, final_path=f"{SHOW_DIR}/Шоу S01E01.mkv")
    (media / SHOW_DIR).mkdir(parents=True)
    (media / SHOW_DIR / "Шоу S01E01.mkv").write_bytes(b"done")
    # A file with this task's name that a finished task owns stays as well.
    task = show_task(db, stem="Шоу S01E02")
    owned = media / SHOW_DIR / "Шоу S01E02.mp4"
    owned.write_bytes(b"owned")
    other = show_task(db, stem="Шоу S01E03", status=Status.done)
    db.update(other.id, final_path=f"{SHOW_DIR}/Шоу S01E02.mp4")
    meta = write_meta(media, task)

    await Worker(db, settings).delete(task.id)

    assert db.get(task.id) is None
    assert (media / SHOW_DIR / "Шоу S01E01.mkv").exists()
    assert owned.exists()
    assert all(p.exists() for p in meta)


async def test_finished_task_is_not_deleted(settings, db):
    task = show_task(db, status=Status.done)
    got = await Worker(db, settings).delete(task.id)
    assert got.status is Status.done and db.get(task.id) is not None


async def test_interrupted_removal_resumes_on_start(settings, db):
    task = show_task(db)
    temp = temp_dir(settings, task.id)
    temp.mkdir(parents=True)
    (temp / "video.ts").write_bytes(b"partial")
    # A previous run marked the task and stopped before finishing the removal.
    db.update(task.id, status=Status.deleting, finished_at=datetime.now(timezone.utc))
    (temp / "video.ts").write_bytes(b"partial")
    (settings.media_dir / SHOW_DIR).mkdir(parents=True)

    worker = Worker(db, settings)
    await worker.start()
    try:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5
        while db.get(task.id) is not None:
            assert loop.time() < deadline, "removal did not resume"
            await asyncio.sleep(0.01)
    finally:
        await worker.stop()
    assert not temp.exists()
    assert not (settings.media_dir / "Сериалы" / "Шоу (2020)").exists()


async def test_a_crash_before_the_record_goes_keeps_it_marked(settings, db):
    task = show_task(db)
    temp_dir(settings, task.id).mkdir(parents=True)

    def crash(task_id):
        raise OSError("disk gone")

    db.delete = crash
    worker = Worker(db, settings)
    await asyncio.gather(worker.delete(task.id), return_exceptions=True)
    # Files are gone; the record is still there, marked, for the next start to finish.
    assert not temp_dir(settings, task.id).exists()
    assert db.get(task.id).status is Status.deleting


def done_episode(db, media, stem, ext="mkv"):
    task = show_task(db, stem=stem, status=Status.done)
    rel = f"{SHOW_DIR}/{stem}.{ext}"
    (media / SHOW_DIR).mkdir(parents=True, exist_ok=True)
    (media / rel).write_bytes(b"video")
    return db.update(task.id, final_path=rel)


async def test_done_task_with_files_leaves_nothing_behind(settings, db):
    media = settings.media_dir
    task = done_episode(db, media, "Шоу S01E02")
    meta = write_meta(media, task)

    await Worker(db, settings).delete(task.id, files=True)

    assert db.get(task.id) is None
    assert not (media / "Сериалы" / "Шоу (2020)").exists()
    assert (media / "Сериалы").is_dir()
    assert [p for p in meta if p.exists()] == []


async def test_done_episode_with_files_keeps_sibling(settings, db):
    media = settings.media_dir
    keep = done_episode(db, media, "Шоу S01E01")
    task = done_episode(db, media, "Шоу S01E02")
    meta = write_meta(media, task)

    await Worker(db, settings).delete(task.id, files=True)

    assert not (media / SHOW_DIR / "Шоу S01E02.mkv").exists()
    assert (media / SHOW_DIR / "Шоу S01E01.mkv").exists()
    assert db.get(keep.id).status is Status.done
    assert all(p.exists() for p in meta)


async def test_done_with_files_when_file_already_gone(settings, db):
    task = done_episode(db, settings.media_dir, "Шоу S01E02")
    (settings.media_dir / task.final_path).unlink()

    await Worker(db, settings).delete(task.id, files=True)

    assert db.get(task.id) is None


async def test_done_with_escaping_final_path_touches_nothing_outside(settings, db):
    outside = settings.media_dir.parent / "outside.mkv"
    outside.write_bytes(b"keep")
    task = show_task(db, status=Status.done)
    db.update(task.id, final_path="../outside.mkv")

    await Worker(db, settings).delete(task.id, files=True)

    assert outside.exists()
    assert db.get(task.id) is None


async def test_interrupted_removal_of_done_task_deletes_file(settings, db):
    media = settings.media_dir
    task = done_episode(db, media, "Шоу S01E02")
    # A previous run started removing this finished download with its file and stopped midway.
    db.update(task.id, status=Status.deleting)

    worker = Worker(db, settings)
    await worker.start()
    try:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5
        while db.get(task.id) is not None:
            assert loop.time() < deadline, "removal did not resume"
            await asyncio.sleep(0.01)
    finally:
        await worker.stop()
    assert not (media / task.final_path).exists()
    assert not (media / "Сериалы" / "Шоу (2020)").exists()


async def test_done_with_files_unlinks_a_symlink_and_keeps_its_target(settings, db):
    media = settings.media_dir
    target = media / "Фильмы" / "Другое (2020)" / "Другое (2020).mkv"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"original")
    task = show_task(db, status=Status.done)
    rel = f"{SHOW_DIR}/Шоу S01E02.mkv"
    (media / SHOW_DIR).mkdir(parents=True)
    (media / rel).symlink_to(target)
    db.update(task.id, final_path=rel)

    await Worker(db, settings).delete(task.id, files=True)

    assert not (media / rel).is_symlink()
    assert target.read_bytes() == b"original"
    assert db.get(task.id) is None


async def test_done_with_files_keeps_a_same_named_file_of_another_type(settings, db):
    media = settings.media_dir
    task = done_episode(db, media, "Шоу S01E02")
    # The viewer's own copy under the same name.
    mine = media / SHOW_DIR / "Шоу S01E02.mp4"
    mine.write_bytes(b"mine")

    await Worker(db, settings).delete(task.id, files=True)

    assert not (media / task.final_path).exists()
    assert mine.exists()
