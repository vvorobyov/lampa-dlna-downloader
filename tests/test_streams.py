from app.streams import Source, StreamType, choose_source, detect_stream_type, split_reserve


def test_split_reserve():
    assert split_reserve("https://a/1.m3u8 or https://b/1.m3u8") == Source("https://a/1.m3u8", "https://b/1.m3u8")
    assert split_reserve("https://a/1.mp4") == Source("https://a/1.mp4", None)
    assert split_reserve("  https://a/1  or   https://b/1 ") == Source("https://a/1", "https://b/1")


def test_choose_selected_then_max():
    q = {"720p": "https://h/720.m3u8", "1080p": "https://h/1080.m3u8 or https://r/1080.m3u8", "480p": "https://h/480.m3u8"}
    assert choose_source("https://h/x", q, "720p", None) == Source("https://h/720.m3u8", None)
    assert choose_source("https://h/x", q, None, None) == Source("https://h/1080.m3u8", "https://r/1080.m3u8")
    assert choose_source("https://h/x", {"4K": "https://h/4k", "1080p": "https://h/1080"}, None, None).url == "https://h/4k"
    assert choose_source("https://h/x", None, None, "https://r/x") == Source("https://h/x", "https://r/x")


def test_choose_edge_cases():
    # Unknown selected quality falls back to the best one; no-digit keys rank lowest.
    q = {"auto": "https://h/auto", "480p": "https://h/480"}
    assert choose_source("https://h/x", q, "999p", None).url == "https://h/480"
    # Empty qualities use the plain url; reserve ignored when the value already has " or ".
    assert choose_source("https://h/x", {}, None, None) == Source("https://h/x", None)
    assert choose_source("https://h/x or https://y/x", None, None, "https://r/x") == Source("https://h/x", "https://y/x")


def test_detect_hls_by_query_and_content_type():
    assert detect_stream_type("https://cdn/x?file=index.m3u8", None) is StreamType.HLS
    assert detect_stream_type("https://cdn/hls/master", "application/vnd.apple.mpegURL") is StreamType.HLS
    assert detect_stream_type("https://cdn/a.m3u8", None) is StreamType.HLS
    assert detect_stream_type("https://cdn/movie.mp4", "video/mp4") is StreamType.DIRECT
