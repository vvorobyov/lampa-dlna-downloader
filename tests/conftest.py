from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.main import create_app


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    media = tmp_path / "media"
    state = tmp_path / "state"
    media.mkdir()
    state.mkdir()
    return Settings.from_env({
        "MEDIA_DIR": str(media),
        "STATE_DIR": str(state),
        "LND_ALLOW_PRIVATE_TARGETS": "1",
    })


@pytest.fixture
async def client(settings: Settings):
    app = create_app(settings)
    # ASGITransport does not run the lifespan itself, so enter it explicitly.
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


@pytest.fixture
def db(tmp_path: Path):
    from app.db import Database

    database = Database(tmp_path / "tasks.sqlite")
    database.init()
    yield database
    database.close()
