from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings

FALLBACK_NAME = "Без названия"
# The title part is cut before " (year)" is appended so the year is never lost.
TITLE_MAX_BYTES = 150
# Title + " SxxEyy" + " [voice]" stays within 200 bytes.
VOICE_MAX_BYTES = 40
FOLDER_MAX_BYTES = 190
FINAL_EXTENSIONS = ("mp4", "mkv", "ts", "webm", "avi", "mov")

_FORBIDDEN = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
_SPACES = re.compile(r"\s+")
_EDGE = " ."
_SE_LOOKALIKE = re.compile(r"([se])(p?)(\d)", re.IGNORECASE | re.ASCII)
# Lampac hides directories whose name contains one of these substrings.
_HIDDEN_BY_LAMPAC = ("temp", "thumbs", "tmdb")
_ZERO_WIDTH_SPACE = "\u200b"

_EPISODE_PATTERNS = (
    (re.compile(r"S(\d{1,2})E(\d{1,3})", re.IGNORECASE), True),
    (re.compile(r"(\d{1,2})x(\d{1,3})", re.IGNORECASE), True),
    (re.compile(r"(\d{1,2})\s*сезон\D{0,5}(\d{1,3})\s*серия", re.IGNORECASE), True),
    (re.compile(r"(\d{1,3})\s*серия", re.IGNORECASE), False),
)


class PathEscapeError(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    rel_dir: str
    final_stem: str
    display_name: str
    # On-disk name of the movie or series folder; Lampac keys thumbnails by it.
    folder_name: str
    # Relative directories that receive TMDB metadata JSON.
    meta_rel_dirs: list[str]
    season: int | None
    episode: int | None


def sanitize_component(s: str, max_bytes: int = 180) -> str:
    s = _FORBIDDEN.sub("", s)
    s = _SPACES.sub(" ", s).strip(_EDGE)
    encoded = s.encode("utf-8")
    if len(encoded) > max_bytes:
        s = encoded[:max_bytes].decode("utf-8", errors="ignore").strip(_EDGE)
    return s


def unhide_for_lampac(name: str) -> str:
    for word in _HIDDEN_BY_LAMPAC:
        name = name.replace(word, word[0] + _ZERO_WIDTH_SPACE + word[1:])
    return name


def escape_se(title: str) -> str:
    """Keep Lampac's S(\\d+) and EP?(\\d+) episode regexps from matching inside a title."""
    return _SE_LOOKALIKE.sub(r"\1\2 \3", title)


def parse_episode(file_title: str) -> tuple[int | None, int | None]:
    for pattern, has_season in _EPISODE_PATTERNS:
        m = pattern.search(file_title)
        if m:
            if has_season:
                return int(m.group(1)), int(m.group(2))
            return None, int(m.group(1))
    return None, None


def _clean(s: str, max_bytes: int = TITLE_MAX_BYTES) -> str:
    return sanitize_component(s, max_bytes) or FALLBACK_NAME


def _unhidden_folder(name: str) -> str:
    # Each inserted zero-width space costs 3 bytes, so re-cap the folder name.
    return sanitize_component(unhide_for_lampac(name), FOLDER_MAX_BYTES)


def _with_year(title: str, year: object) -> str:
    return f"{title} ({year})" if year else title


def build_target(req: dict, settings: Settings, voice_taken: Callable[[str, str], bool]) -> Target:
    title = str(req.get("title") or "")
    year = req.get("year")
    clean_title = _clean(title)
    full_name = sanitize_component(_with_year(clean_title, year))
    display_name = _with_year(title, year)

    if (req.get("media_type") or "movie") != "tv":
        folder = _unhidden_folder(full_name)
        rel_dir = f"{settings.movies_subdir}/{folder}"
        return Target(rel_dir, full_name, display_name, folder, [rel_dir], None, None)

    show = _unhidden_folder(full_name)
    show_dir = f"{settings.tv_subdir}/{show}"
    file_title = str(req.get("file_title") or "")
    parsed_season, parsed_episode = parse_episode(file_title)
    episode = req.get("episode")
    if episode is None:
        episode = parsed_episode
    if episode is None:
        stem = escape_se(_clean(file_title or title))
        return Target(show_dir, stem, display_name, show, [show_dir], None, None)

    season = req.get("season")
    if season is None:
        season = parsed_season if parsed_season is not None else 1
    rel_dir = f"{show_dir}/Season {season:02d}"
    stem = f"{sanitize_component(escape_se(clean_title), TITLE_MAX_BYTES)} S{season:02d}E{episode:02d}"
    voice = sanitize_component(str(req.get("voice_name") or ""), VOICE_MAX_BYTES)
    if voice and voice_taken(rel_dir, stem):
        stem = f"{stem} [{voice}]"
    return Target(
        rel_dir, stem, f"{display_name} S{season:02d}E{episode:02d}", show,
        [show_dir, rel_dir], season, episode,
    )


def resolve_inside(media_dir: Path, rel: str) -> Path:
    root = media_dir.resolve()
    path = (root / rel).resolve()
    if not path.is_relative_to(root):
        raise PathEscapeError(rel)
    return path


def existing_final(media_dir: Path, rel_dir: str, stem: str) -> str | None:
    for ext in FINAL_EXTENSIONS:
        rel = f"{rel_dir}/{stem}.{ext}"
        if resolve_inside(media_dir, rel).is_file():
            return rel
    return None
