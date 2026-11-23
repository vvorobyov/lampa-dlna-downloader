from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _bool(env: Mapping[str, str], name: str) -> bool:
    return env.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    media_dir: Path
    state_dir: Path
    movies_subdir: str
    tv_subdir: str
    port: int
    public_url: str
    lampac_url: str
    max_parallel: int
    fragments: int
    connections: int
    api_token: str
    keep_finished_days: int
    min_free_bytes: int = 5 * 1024**3
    # Lets tests download from loopback servers; always off in production.
    allow_private_targets: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        return cls(
            media_dir=Path(env.get("MEDIA_DIR") or "/media"),
            state_dir=Path(env.get("STATE_DIR") or "/state"),
            movies_subdir=env.get("MOVIES_SUBDIR") or "Фильмы",
            tv_subdir=env.get("TV_SUBDIR") or "Сериалы",
            port=_int(env, "PORT", 8787),
            public_url=env.get("PUBLIC_URL", ""),
            lampac_url=env.get("LAMPAC_URL", ""),
            max_parallel=_int(env, "MAX_PARALLEL", 1),
            fragments=_int(env, "FRAGMENTS", 8),
            connections=_int(env, "CONNECTIONS", 8),
            api_token=env.get("API_TOKEN", ""),
            keep_finished_days=_int(env, "KEEP_FINISHED_DAYS", 14),
            allow_private_targets=_bool(env, "LND_ALLOW_PRIVATE_TARGETS"),
        )
