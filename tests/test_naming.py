import pytest

from app.naming import (
    PathEscapeError,
    build_target,
    escape_se,
    existing_final,
    parse_episode,
    resolve_inside,
    sanitize_component,
    unhide_for_lampac,
)


def never(rel_dir, base_stem):
    return False


def test_movie(settings):
    t = build_target({"title": "Дюна: Часть вторая", "year": 2024, "media_type": "movie"}, settings, never)
    assert (t.rel_dir, t.final_stem, t.display_name, t.folder_name) == (
        "Фильмы/Дюна Часть вторая (2024)", "Дюна Часть вторая (2024)", "Дюна: Часть вторая (2024)", "Дюна Часть вторая (2024)")
    assert t.meta_rel_dirs == [t.rel_dir]
    assert (t.season, t.episode) == (None, None)


def test_movie_without_year(settings):
    assert build_target({"title": "Брат", "media_type": "movie"}, settings, never).final_stem == "Брат"


def test_missing_media_type_is_movie(settings):
    assert build_target({"title": "Брат"}, settings, never).rel_dir == "Фильмы/Брат"


def test_episode_explicit(settings):
    t = build_target({"title": "Одни из нас", "year": 2023, "media_type": "tv", "season": 1, "episode": 2}, settings, never)
    assert (t.rel_dir, t.final_stem) == ("Сериалы/Одни из нас (2023)/Season 01", "Одни из нас S01E02")
    assert t.meta_rel_dirs == ["Сериалы/Одни из нас (2023)", "Сериалы/Одни из нас (2023)/Season 01"]
    assert t.folder_name == "Одни из нас (2023)"
    assert (t.season, t.episode) == (1, 2)


@pytest.mark.parametrize("ft,exp", [("Episode S02E05 1080p", (2, 5)), ("2x07", (2, 7)), ("1 сезон 3 серия", (1, 3)), ("4 серия", (None, 4)), ("Трейлер", (None, None))])
def test_parse_episode(ft, exp):
    assert parse_episode(ft) == exp


def test_voice_suffix_only_when_taken(settings):
    req = {"title": "Одни из нас", "year": 2023, "media_type": "tv", "season": 1, "episode": 2, "voice_name": "LostFilm"}
    assert build_target(req, settings, lambda d, s: True).final_stem == "Одни из нас S01E02 [LostFilm]"
    assert build_target(req, settings, never).final_stem == "Одни из нас S01E02"


def test_voice_taken_arguments_and_sanitized_voice(settings):
    calls = []

    def taken(rel_dir, base_stem):
        calls.append((rel_dir, base_stem))
        return True

    req = {"title": "Show", "year": 2020, "media_type": "tv", "season": 2, "episode": 3, "voice_name": "A/B: Studio"}
    t = build_target(req, settings, taken)
    assert calls == [("Сериалы/Show (2020)/Season 02", "Show S02E03")]
    assert t.final_stem == "Show S02E03 [AB Studio]"


def test_voice_not_consulted_without_voice_or_episode(settings):
    def boom(rel_dir, base_stem):
        raise AssertionError("must not be called")

    build_target({"title": "Show", "media_type": "tv", "season": 1, "episode": 1}, settings, boom)
    build_target({"title": "Show", "media_type": "tv", "file_title": "Трейлер", "voice_name": "X"}, settings, boom)
    build_target({"title": "Show", "media_type": "movie", "voice_name": "X"}, settings, boom)


def test_episode_from_file_title(settings):
    t = build_target({"title": "Show", "year": 2020, "media_type": "tv", "file_title": "2 сезон 5 серия"}, settings, never)
    assert (t.season, t.episode, t.final_stem) == (2, 5, "Show S02E05")
    t = build_target({"title": "Show", "year": 2020, "media_type": "tv", "file_title": "4 серия"}, settings, never)
    assert (t.season, t.episode, t.rel_dir) == (1, 4, "Сериалы/Show (2020)/Season 01")


def test_series_without_episode(settings):
    t = build_target({"title": "Show", "year": 2020, "media_type": "tv", "file_title": "Трейлер"}, settings, never)
    assert t.rel_dir == "Сериалы/Show (2020)"
    assert t.meta_rel_dirs == [t.rel_dir]
    assert t.folder_name == "Show (2020)"
    assert t.final_stem == "Трейлер"
    assert (t.season, t.episode) == (None, None)


def test_series_escapes_episode_like_titles(settings):
    t = build_target({"title": "Se7en", "media_type": "tv", "season": 1, "episode": 1}, settings, never)
    assert t.final_stem == "Se 7en S01E01"


def test_series_folder_is_unhidden(settings):
    t = build_target({"title": "Contemporary", "year": 2020, "media_type": "tv", "season": 1, "episode": 1}, settings, never)
    assert t.folder_name == "Cont\u200bemporary (2020)"
    assert t.rel_dir == "Сериалы/Cont\u200bemporary (2020)/Season 01"
    assert t.meta_rel_dirs[0] == "Сериалы/Cont\u200bemporary (2020)"


def test_movie_folder_is_unhidden_but_stem_is_not(settings):
    t = build_target({"title": "Tmdb", "media_type": "movie"}, settings, never)
    assert t.folder_name == "Tmdb"  # case-sensitive: "Tmdb" does not contain "tmdb"
    t = build_target({"title": "my tmdb", "media_type": "movie"}, settings, never)
    assert t.folder_name == "my t\u200bmdb"
    assert t.rel_dir == "Фильмы/my t\u200bmdb"
    assert t.final_stem == "my tmdb"


def test_empty_title_falls_back(settings):
    t = build_target({"title": "???", "media_type": "movie"}, settings, never)
    assert t.final_stem == "Без названия"
    t = build_target({"title": "???", "media_type": "tv", "season": 1, "episode": 1}, settings, never)
    assert t.folder_name == "Без названия"
    assert t.final_stem == "Без названия S01E01"


def test_sanitize_and_length():
    assert sanitize_component(' ..a\\b/c:d*e?f"g<h>i|j\x07 .') == "abcdefghij"
    long = sanitize_component("я" * 200)
    assert len(long.encode()) <= 180 and long == "я" * 90


def test_sanitize_collapses_spaces_and_trims_after_cut():
    assert sanitize_component("a   b \t c") == "a b c"
    assert sanitize_component("ab" + " " * 5 + "c", max_bytes=3) == "ab"


def test_escape_se_and_unhide():
    assert escape_se("Se7en") == "Se 7en"
    assert escape_se("S1 Agent") == "S 1 Agent"
    assert escape_se("Ep3 Title") == "Ep 3 Title"
    assert escape_se("Одни из нас") == "Одни из нас"
    assert unhide_for_lampac("Contemporary") == "Cont\u200bemporary"


def test_unhide_all_occurrences_case_sensitive():
    assert unhide_for_lampac("temp thumbs tmdb temp") == "t\u200bemp t\u200bhumbs t\u200bmdb t\u200bemp"
    assert unhide_for_lampac("TEMP Thumbs") == "TEMP Thumbs"
    assert unhide_for_lampac("Брат") == "Брат"


def test_path_escape(settings, tmp_path):
    with pytest.raises(PathEscapeError):
        resolve_inside(tmp_path, "../etc")
    assert build_target({"title": "../../etc", "media_type": "movie"}, settings, never).rel_dir == "Фильмы/etc"


def test_resolve_inside_ok(tmp_path):
    assert resolve_inside(tmp_path, "a/b") == tmp_path.resolve() / "a" / "b"


def test_existing_final(tmp_path):
    d = tmp_path / "Фильмы" / "X"
    d.mkdir(parents=True)
    assert existing_final(tmp_path, "Фильмы/X", "X") is None
    (d / "X.mkv").write_bytes(b"")
    assert existing_final(tmp_path, "Фильмы/X", "X") == "Фильмы/X/X.mkv"
    (d / "X.mp4").write_bytes(b"")
    assert existing_final(tmp_path, "Фильмы/X", "X") == "Фильмы/X/X.mp4"


def test_long_title_keeps_year(settings):
    t = build_target({"title": "я" * 200, "year": 2024, "media_type": "movie"}, settings, never)
    assert t.final_stem.endswith(" (2024)")
    assert len(t.final_stem.encode()) <= 157
    t = build_target({"title": "я" * 200, "year": 2024, "media_type": "tv", "season": 1, "episode": 1}, settings, never)
    assert t.folder_name.endswith(" (2024)")


def test_long_voice_is_cut_and_stem_bounded(settings):
    req = {"title": "я" * 200, "year": 2024, "media_type": "tv", "season": 1, "episode": 1, "voice_name": "в" * 100}
    t = build_target(req, settings, lambda d, s: True)
    assert t.final_stem.endswith("[" + "в" * 20 + "]")
    assert len(t.final_stem.encode()) <= 200


def test_unhide_does_not_exceed_folder_limit(settings):
    t = build_target({"title": "temp" * 60, "year": 2024, "media_type": "movie"}, settings, never)
    assert len(t.folder_name.encode()) <= 190


def test_series_without_episode_escapes_stem(settings):
    t = build_target({"title": "Show", "media_type": "tv", "file_title": "Se7en trailer"}, settings, never)
    assert t.final_stem == "Se 7en trailer"
