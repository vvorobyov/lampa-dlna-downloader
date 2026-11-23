"""Helpers that drive a Worker against a test database."""

from __future__ import annotations

import asyncio
from typing import Any

from app.config import Settings
from app.db import Database, Status, TaskRecord
from app.worker import Worker


def task_fields(url: str, rel_dir: str = "Фильмы/Тест (2024)", final_stem: str = "Тест (2024)",
                **request: Any) -> dict:
    """Fields for `db.create`, as the API will fill them once it exists."""
    return {
        "request": {"url": url, **request},
        "media_type": "movie",
        "title": final_stem,
        "rel_dir": rel_dir,
        "final_stem": final_stem,
    }


async def wait_for_status(db: Database, task_id: str, statuses: set[Status],
                          timeout: float = 60) -> TaskRecord:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        record = db.get(task_id)
        assert record is not None, f"task {task_id} disappeared"
        if record.status in statuses:
            return record
        if loop.time() > deadline:
            raise AssertionError(
                f"task {task_id} stayed {record.status} (error={record.error!r}) for {timeout}s"
            )
        await asyncio.sleep(0.1)


async def run_until(db: Database, settings: Settings, task_id: str, statuses: set[Status],
                    timeout: float = 60, **worker_kwargs: Any) -> TaskRecord:
    """Run a Worker until the task reaches one of `statuses`, then stop it."""
    worker = Worker(db, settings, **worker_kwargs)
    await worker.start()
    try:
        return await wait_for_status(db, task_id, statuses, timeout)
    finally:
        await worker.stop()
