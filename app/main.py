from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import api
from app.config import Settings
from app.cors import CorsPnaMiddleware
from app.db import Database
from app.health import router as health_router
from app.health import tool_versions
from app.plugin_route import router as plugin_router
from app.worker import Worker


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env(os.environ)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Tool versions do not change while running, so probe them once.
        app.state.versions = await tool_versions()
        settings.state_dir.mkdir(parents=True, exist_ok=True)
        db = Database(settings.state_dir / "tasks.sqlite3")
        db.init()
        worker = Worker(db, settings)
        app.state.db = db
        app.state.worker = worker
        await worker.start()
        try:
            yield
        finally:
            await worker.stop()
            db.close()

    app = FastAPI(title="Lampa DLNA Downloader", lifespan=lifespan)
    app.state.settings = settings
    app.include_router(health_router)
    app.include_router(plugin_router)
    api.install(app, settings)
    # Added last so it wraps everything else: errors from the API guard get CORS headers too.
    app.add_middleware(CorsPnaMiddleware)
    return app
