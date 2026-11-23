from pathlib import Path

import pytest

from app.config import Settings


def test_defaults():
    s = Settings.from_env({})
    assert s.media_dir == Path("/media") and s.state_dir == Path("/state")
    assert (s.movies_subdir, s.tv_subdir) == ("Фильмы", "Сериалы")
    assert (s.port, s.max_parallel, s.fragments, s.connections, s.keep_finished_days) == (8787, 1, 8, 8, 14)
    assert s.public_url == "" and s.lampac_url == "" and s.api_token == ""
    assert s.allow_private_targets is False


def test_overrides_and_bad_int():
    assert Settings.from_env({"MAX_PARALLEL": "2"}).max_parallel == 2
    with pytest.raises(ValueError, match="FRAGMENTS"):
        Settings.from_env({"FRAGMENTS": "x"})
