from datetime import datetime, timedelta, timezone

import pytest

from app.db import ACTIVE, Status, new_id


def make(db, **over):
    fields = {"request": {"url": "https://h/x"}, "rel_dir": "Фильмы/A (2020)", "final_stem": "A (2020)"}
    fields.update(over)
    return db.create(fields)


def test_create_defaults_and_roundtrip(db):
    t = make(db, media_type="movie", tmdb_id=5, meta_rel_dirs=["Фильмы/A (2020)"], folder_name="A (2020)")
    assert len(t.id) == 26
    assert t.status is Status.queued
    assert t.created_at.tzinfo is not None
    assert (t.attempts, t.expired_hits, t.downloaded_bytes, t.progress) == (0, 0, 0, 0.0)
    got = db.get(t.id)
    assert got == t
    assert got.request == {"url": "https://h/x"}
    assert got.meta_rel_dirs == ["Фильмы/A (2020)"]
    assert make(db).meta_rel_dirs == []
    assert db.get("nope") is None


def test_create_unknown_key_raises(db):
    with pytest.raises(ValueError):
        db.create({"bogus": 1})


def test_update_and_delete(db):
    t = make(db)
    u = db.update(t.id, status=Status.done, progress=1.0, finished_at=datetime.now(timezone.utc))
    assert u.status is Status.done and u.finished_at is not None
    with pytest.raises(ValueError):
        db.update(t.id, bogus=1)
    db.delete(t.id)
    assert db.get(t.id) is None


def test_claim_is_fifo_and_atomic(db):
    ids = [make(db, final_stem=f"s{i}").id for i in range(3)]
    claimed = [db.claim_next() for _ in range(3)]
    assert [c.id for c in claimed] == ids
    assert all(c.status is Status.downloading for c in claimed)
    assert db.claim_next() is None
    assert db.get(ids[0]).status is Status.downloading


def test_find_active_ignores_finished(db):
    t = make(db)
    assert db.find_active("Фильмы/A (2020)", "A (2020)").id == t.id
    for st in (Status.failed, Status.canceled, Status.done):
        db.update(t.id, status=st)
        assert db.find_active("Фильмы/A (2020)", "A (2020)") is None
    assert {Status.queued, Status.downloading, Status.processing} == ACTIVE


def test_requeue_downloading(db):
    a = make(db, final_stem="a")
    b = make(db, final_stem="b")
    db.update(a.id, status=Status.downloading)
    db.update(b.id, status=Status.processing)
    assert db.requeue_downloading() == 1
    assert db.get(a.id).status is Status.queued
    assert db.get(b.id).status is Status.processing
    assert [t.id for t in db.list_status(Status.processing)] == [b.id]


def test_finished_before(db):
    now = datetime.now(timezone.utc)
    old = make(db, final_stem="old")
    old_canceled = make(db, final_stem="old_canceled")
    new = make(db, final_stem="new")
    old_done = make(db, final_stem="old_done")
    active = make(db, final_stem="active")
    db.update(old.id, status=Status.failed, finished_at=now - timedelta(days=15))
    db.update(old_canceled.id, status=Status.canceled, finished_at=now - timedelta(days=15))
    db.update(new.id, status=Status.failed, finished_at=now - timedelta(days=13))
    db.update(old_done.id, status=Status.done, finished_at=now - timedelta(days=400))
    # Done tasks are what the card button and the library are built from: never due.
    assert [t.id for t in db.finished_before(now - timedelta(days=14))] == [old.id, old_canceled.id]
    assert all(db.get(t.id) is not None for t in (old, old_canceled, new, old_done, active))


def test_owns_file(db):
    done = make(db, final_stem="done", status=Status.done)
    db.update(done.id, final_path="Фильмы/A (2020)/A (2020).mkv")
    failed = make(db, final_stem="failed", status=Status.failed)
    db.update(failed.id, final_path="Фильмы/B (2020)/B (2020).mkv")
    assert db.owns_file("Фильмы/A (2020)/A (2020).mkv") is True
    assert db.owns_file("Фильмы/B (2020)/B (2020).mkv") is False
    assert db.owns_file("Фильмы/C (2020)/C (2020).mkv") is False


def test_hidden_tasks_left_out_of_list_but_not_library(db):
    shown = make(db, final_stem="shown", tmdb_id=7, media_type="movie")
    hidden = make(db, final_stem="hidden", tmdb_id=7, media_type="movie", status=Status.done)
    assert hidden.hidden is False
    hidden = db.update(hidden.id, hidden=True)
    assert hidden.hidden is True and db.get(hidden.id).hidden is True
    assert [t.id for t in db.list_all()] == [shown.id]
    assert {t.id for t in db.library(7, "movie")} == {shown.id, hidden.id}
    assert {t.id for t in db.list_in_dir("Фильмы/A (2020)")} == {shown.id, hidden.id}


def test_init_adds_new_columns_to_an_old_database(tmp_path):
    import sqlite3

    from app.db import Database

    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, status TEXT NOT NULL, created_at TEXT NOT NULL, "
                 "finished_at TEXT, request TEXT NOT NULL DEFAULT '{}', media_type TEXT, title TEXT, "
                 "year INTEGER, tmdb_id INTEGER, season INTEGER, episode INTEGER, voice_name TEXT, "
                 "display_name TEXT, rel_dir TEXT, final_stem TEXT, final_path TEXT, stream_type TEXT, "
                 "folder_name TEXT, meta_rel_dirs TEXT NOT NULL DEFAULT '[]', "
                 "progress REAL NOT NULL DEFAULT 0, downloaded_bytes INTEGER NOT NULL DEFAULT 0, "
                 "total_bytes INTEGER, speed_bps REAL, eta_seconds INTEGER, error TEXT, "
                 "attempts INTEGER NOT NULL DEFAULT 0, expired_hits INTEGER NOT NULL DEFAULT 0)")
    conn.execute("INSERT INTO tasks (id, status, created_at) VALUES ('OLD', 'done', '2026-01-01T00:00:00+00:00')")
    conn.commit()
    conn.close()
    database = Database(path)
    database.init()
    database.init()
    try:
        old = database.get("OLD")
        assert old.hidden is False and old.original_title is None
        assert database.update("OLD", hidden=True, original_title="Dune").hidden is True
    finally:
        database.close()


def test_list_newest_first_and_ids_sortable(db):
    ts = [make(db, final_stem=f"s{i}") for i in range(3)]
    assert [t.id for t in db.list_all()] == [t.id for t in reversed(ts)]
    ids = [new_id() for _ in range(50)]
    assert all(len(i) == 26 for i in ids)
    assert ids == sorted(ids)


def test_library_excludes_failed_canceled_and_deleting(db):
    ok = make(db, tmdb_id=7, media_type="movie", final_stem="ok")
    bad = make(db, tmdb_id=7, media_type="movie", final_stem="bad")
    gone = make(db, tmdb_id=7, media_type="movie", final_stem="gone")
    leaving = make(db, tmdb_id=7, media_type="movie", final_stem="leaving", status=Status.deleting)
    make(db, tmdb_id=8, media_type="movie", final_stem="other")
    make(db, tmdb_id=7, media_type="tv", final_stem="tv")
    db.update(bad.id, status=Status.failed)
    db.update(gone.id, status=Status.canceled)
    assert [t.id for t in db.library(7, "movie")] == [ok.id]


def test_list_in_dir_skips_failed_and_canceled_and_other_dirs(db):
    kept = make(db, rel_dir="Сериалы/S/Season 01", final_stem="S S01E01", voice_name="A")
    done = make(db, rel_dir="Сериалы/S/Season 01", final_stem="S S01E01 [B]", status=Status.done)
    make(db, rel_dir="Сериалы/S/Season 01", final_stem="S S01E01 [C]", status=Status.failed)
    make(db, rel_dir="Сериалы/S/Season 01", final_stem="S S01E01 [D]", status=Status.canceled)
    make(db, rel_dir="Сериалы/S/Season 02", final_stem="S S02E01")
    assert {t.id for t in db.list_in_dir("Сериалы/S/Season 01")} == {kept.id, done.id}
