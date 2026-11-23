import re

from app.messages import TEXTS, describe, error_body


def test_every_message_is_recognized_with_its_values():
    for code, text in TEXTS.items():
        names = re.findall(r"\{(\w+)", text)
        values = {name: f"<{name} {i}: значение>" for i, name in enumerate(names)}
        filled = re.sub(r"\{(\w+)(?::[^}]*)?\}", lambda m: values[m.group(1)], text)
        assert describe(filled) == (code, values), code


def test_numbers_in_formatted_messages():
    text = TEXTS["no_space"].format(free=1.25, need=12.0)
    assert describe(text) == ("no_space", {"free": "1.2", "need": "12.0"})


def test_reason_with_its_own_colons_and_lines():
    reason = "ERROR: [generic] Unable to download: HTTP Error 500\\nmore"
    assert describe(TEXTS["failed_attempts"].format(reason=reason)) == ("failed_attempts", {"reason": reason})


def test_unknown_or_empty_text_has_no_code():
    assert describe("Что-то другое") == (None, {})
    assert describe("") == (None, {})
    assert describe(None) == (None, {})


def test_error_body():
    assert error_body("Некорректная ссылка") == {"detail": "Некорректная ссылка", "code": "bad_link", "params": {}}
