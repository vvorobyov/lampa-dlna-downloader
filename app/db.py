from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any


class Status(StrEnum):
    queued = "queued"
    downloading = "downloading"
    processing = "processing"
    done = "done"
    failed = "failed"
    canceled = "canceled"
    # Being removed: partial files, empty folders and metadata go first, the record last.
    # Persisted, so removal resumes after a restart.
    deleting = "deleting"


ACTIVE = {Status.queued, Status.downloading, Status.processing}
_PURGEABLE = (Status.failed, Status.canceled)

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_id_lock = threading.Lock()
_last_ms = -1
_last_rand = 0


def new_id() -> str:
    """ULID: 48-bit millisecond timestamp + 80 random bits, Crockford base32.

    Ids created within the same millisecond still increase, so sorting by id
    always matches creation order.
    """
    global _last_ms, _last_rand
    with _id_lock:
        ms = time.time_ns() // 1_000_000
        if ms <= _last_ms:
            ms = _last_ms
            _last_rand += 1
        else:
            _last_rand = int.from_bytes(os.urandom(10), "big")
        _last_ms = ms
        if _last_rand >= 1 << 80:
            _last_rand = 0
        value = (ms << 80) | _last_rand
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


@dataclass
class TaskRecord:
    id: str
    status: Status
    created_at: datetime
    finished_at: datetime | None = None
    request: dict = field(default_factory=dict)
    media_type: str | None = None
    title: str | None = None
    year: int | None = None
    tmdb_id: int | None = None
    season: int | None = None
    episode: int | None = None
    voice_name: str | None = None
    display_name: str | None = None
    rel_dir: str | None = None
    final_stem: str | None = None
    final_path: str | None = None
    stream_type: str | None = None
    # Folder of the movie/series whose thumbnail Lampac shows.
    folder_name: str | None = None
    # Relative directories for which TMDB metadata is written.
    meta_rel_dirs: list[str] = field(default_factory=list)
    progress: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    speed_bps: float | None = None
    eta_seconds: int | None = None
    error: str | None = None
    attempts: int = 0
    expired_hits: int = 0
    # Original title from the Lampa card: the key of the shared watch position.
    original_title: str | None = None
    # A finished download removed from the downloads list; its file stays playable from the card.
    hidden: bool = False


_COLUMNS = [f.name for f in fields(TaskRecord)]
_JSON = {"request", "meta_rel_dirs"}
_DATETIME = {"created_at", "finished_at"}
_BOOL = {"hidden"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    request TEXT NOT NULL DEFAULT '{}',
    media_type TEXT,
    title TEXT,
    year INTEGER,
    tmdb_id INTEGER,
    season INTEGER,
    episode INTEGER,
    voice_name TEXT,
    display_name TEXT,
    rel_dir TEXT,
    final_stem TEXT,
    final_path TEXT,
    stream_type TEXT,
    folder_name TEXT,
    meta_rel_dirs TEXT NOT NULL DEFAULT '[]',
    progress REAL NOT NULL DEFAULT 0,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    total_bytes INTEGER,
    speed_bps REAL,
    eta_seconds INTEGER,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    expired_hits INTEGER NOT NULL DEFAULT 0,
    original_title TEXT,
    hidden INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_created ON tasks (status, created_at, id);
CREATE INDEX IF NOT EXISTS idx_tasks_dir_stem ON tasks (rel_dir, final_stem);
CREATE INDEX IF NOT EXISTS idx_tasks_tmdb ON tasks (tmdb_id, media_type);
"""

# Columns added after the first release: databases created earlier get them on start.
_ADDED_COLUMNS = {
    "original_title": "TEXT",
    "hidden": "INTEGER NOT NULL DEFAULT 0",
}


def _encode(name: str, value: Any) -> Any:
    if name in _JSON:
        return json.dumps(value, ensure_ascii=False)
    if name in _DATETIME:
        return value.astimezone(timezone.utc).isoformat() if value is not None else None
    if name == "status":
        return Status(value).value
    if name in _BOOL:
        return int(bool(value))
    return value


def _decode(row: sqlite3.Row) -> TaskRecord:
    data: dict[str, Any] = {}
    for name in _COLUMNS:
        value = row[name]
        if name in _JSON:
            value = json.loads(value)
        elif name in _DATETIME:
            value = datetime.fromisoformat(value) if value is not None else None
        elif name == "status":
            value = Status(value)
        elif name in _BOOL:
            value = bool(value)
        data[name] = value
    return TaskRecord(**data)


def _check_keys(keys: Any) -> None:
    unknown = set(keys) - set(_COLUMNS)
    if unknown:
        raise ValueError(f"unknown task fields: {sorted(unknown)}")


class Database:
    """Synchronous SQLite task store: one connection guarded by a lock."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row

    def init(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(_SCHEMA)
            present = {row["name"] for row in self._conn.execute("PRAGMA table_info(tasks)")}
            for name, definition in _ADDED_COLUMNS.items():
                if name not in present:
                    self._conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _one(self, sql: str, params: tuple = ()) -> TaskRecord | None:
        row = self._conn.execute(sql, params).fetchone()
        return _decode(row) if row else None

    def _many(self, sql: str, params: tuple = ()) -> list[TaskRecord]:
        return [_decode(r) for r in self._conn.execute(sql, params).fetchall()]

    def create(self, data: dict) -> TaskRecord:
        _check_keys(data)
        values = {
            "id": new_id(),
            "status": Status.queued,
            "created_at": datetime.now(timezone.utc),
            "request": {},
            "meta_rel_dirs": [],
            **data,
        }
        names = list(values)
        sql = f"INSERT INTO tasks ({', '.join(names)}) VALUES ({', '.join('?' * len(names))}) RETURNING *"
        with self._lock:
            row = self._conn.execute(sql, [_encode(n, values[n]) for n in names]).fetchone()
            return _decode(row)

    def get(self, id: str) -> TaskRecord | None:
        with self._lock:
            return self._one("SELECT * FROM tasks WHERE id = ?", (id,))

    def list_all(self) -> list[TaskRecord]:
        """Tasks for the downloads list, newest first; finished downloads the user removed are left out."""
        with self._lock:
            return self._many("SELECT * FROM tasks WHERE hidden = 0 ORDER BY created_at DESC, id DESC")

    def list_status(self, status: Status) -> list[TaskRecord]:
        with self._lock:
            return self._many(
                "SELECT * FROM tasks WHERE status = ? ORDER BY created_at, id", (Status(status).value,)
            )

    def find_active(self, rel_dir: str, final_stem: str) -> TaskRecord | None:
        marks = ", ".join("?" * len(ACTIVE))
        with self._lock:
            return self._one(
                f"SELECT * FROM tasks WHERE rel_dir = ? AND final_stem = ? AND status IN ({marks}) "
                "ORDER BY created_at, id LIMIT 1",
                (rel_dir, final_stem, *(s.value for s in ACTIVE)),
            )

    def list_in_dir(self, rel_dir: str) -> list[TaskRecord]:
        """Tasks in a target directory that still own their file name (not failed or canceled)."""
        with self._lock:
            return self._many(
                "SELECT * FROM tasks WHERE rel_dir = ? AND status NOT IN (?, ?) ORDER BY created_at, id",
                (rel_dir, Status.failed.value, Status.canceled.value),
            )

    def claim_next(self) -> TaskRecord | None:
        with self._lock:
            return self._one(
                "UPDATE tasks SET status = ? WHERE id = ("
                "SELECT id FROM tasks WHERE status = ? ORDER BY created_at, id LIMIT 1"
                ") RETURNING *",
                (Status.downloading.value, Status.queued.value),
            )

    def update(self, id: str, **changes: Any) -> TaskRecord:
        _check_keys(changes)
        if "id" in changes:
            raise ValueError("task id cannot be changed")
        with self._lock:
            if changes:
                assignments = ", ".join(f"{n} = ?" for n in changes)
                self._conn.execute(
                    f"UPDATE tasks SET {assignments} WHERE id = ?",
                    [*(_encode(n, v) for n, v in changes.items()), id],
                )
            task = self._one("SELECT * FROM tasks WHERE id = ?", (id,))
        if task is None:
            raise KeyError(id)
        return task

    def requeue_downloading(self) -> int:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE tasks SET status = ? WHERE status = ?",
                (Status.queued.value, Status.downloading.value),
            )
            return cur.rowcount

    def finished_before(self, before: datetime) -> list[TaskRecord]:
        """Failed and canceled tasks that finished before `before`: due for removal.

        Done tasks are never listed: they tell the card which files are downloaded.
        """
        marks = ", ".join("?" * len(_PURGEABLE))
        with self._lock:
            return self._many(
                f"SELECT * FROM tasks WHERE status IN ({marks}) AND finished_at < ? ORDER BY created_at, id",
                (*(s.value for s in _PURGEABLE), _encode("finished_at", before)),
            )

    def owns_file(self, final_path: str) -> bool:
        """Whether a finished task records `final_path` as its file."""
        with self._lock:
            return self._one(
                "SELECT * FROM tasks WHERE final_path = ? AND status = ? LIMIT 1",
                (final_path, Status.done.value),
            ) is not None

    def delete(self, id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM tasks WHERE id = ?", (id,))

    def library(self, tmdb_id: int, media_type: str) -> list[TaskRecord]:
        with self._lock:
            return self._many(
                "SELECT * FROM tasks WHERE tmdb_id = ? AND media_type = ? AND status NOT IN (?, ?, ?) "
                "ORDER BY created_at, id",
                (tmdb_id, media_type, Status.failed.value, Status.canceled.value, Status.deleting.value),
            )
