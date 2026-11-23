from app.logs import redact_url


def test_redact_url_drops_query_and_fragment():
    assert redact_url("https://cdn.example/a/index.m3u8?token=s3cr3t#t=1") == "https://cdn.example/a/index.m3u8"


def test_redact_url_drops_credentials():
    assert redact_url("https://u:p@cdn.example/a?x=1") == "https://cdn.example/a"
