"""The service's user-facing messages, each under a stable code.

The texts are Russian. Errors sent to the plugin also carry the code and the values filled
into the text, so the plugin can show them in the viewer's Lampa language instead.
"""

from __future__ import annotations

import re
from typing import Any

TEXTS: dict[str, str] = {
    # Requests and tasks
    "internal_service": "Внутренняя ошибка сервиса",
    "no_url": "Не указана ссылка на видео",
    "no_title": "Не указано название",
    "bad_field": "Некорректное поле: {loc}",
    "bad_request": "Некорректный запрос",
    "not_found": "Задача не найдена",
    "already_done": "Уже скачано: {rel}",
    "retry_not_allowed": "Повторить можно только задачу с ошибкой или отменённую",
    "bad_token": "Неверный токен API",
    "too_large": "Слишком большой запрос",
    "still_stopping": "Задача ещё останавливается, повторите через несколько секунд",
    # Links
    "host_not_found": "Не удалось найти сервер по ссылке",
    "bad_link": "Некорректная ссылка",
    "only_http": "Поддерживаются только ссылки http и https",
    "local_network": "Ссылка ведёт в локальную сеть, такие не скачиваются",
    "too_many_redirects": "Слишком много перенаправлений",
    # Checking and moving the finished file
    "no_video": "Файл повреждён: нет видеодорожки",
    "zero_duration": "Файл повреждён: нулевая длительность",
    "unreadable": "Файл повреждён: не удалось прочитать",
    "remux_failed": "Не удалось перепаковать файл",
    "file_exists": "Файл уже существует: {rel}",
    # Downloading
    "internal_download": "Внутренняя ошибка загрузки",
    "no_output": "Загрузка завершилась, но файл не найден",
    "expired": "Ссылка устарела, отправьте заново из Lampa",
    "failed_attempts": "Загрузка не удалась после 3 попыток: {reason}",
    "no_space": "Недостаточно места на диске: свободно {free:.1f} ГБ, нужно {need:.1f} ГБ",
    "temp_gone": "Временная папка загрузки удалена во время скачивания",
    "stalled": "Загрузка зависла: нет новых данных {minutes} мин",
    "exit_code": "Загрузка завершилась с ошибкой (код {code})",
}

_FIELD_RE = re.compile(r"\{(\w+)(?::[^}]*)?\}")


def _pattern(text: str) -> re.Pattern[str]:
    parts = []
    last = 0
    for match in _FIELD_RE.finditer(text):
        parts.append(re.escape(text[last:match.start()]))
        parts.append(f"(?P<{match.group(1)}>.*)")
        last = match.end()
    parts.append(re.escape(text[last:]))
    return re.compile("".join(parts), re.DOTALL)


_PATTERNS = [(code, _pattern(text)) for code, text in TEXTS.items()]


def describe(text: str | None) -> tuple[str | None, dict[str, str]]:
    """The code of a message made from TEXTS and the values filled into it; (None, {}) otherwise."""
    if not text:
        return None, {}
    for code, pattern in _PATTERNS:
        match = pattern.fullmatch(text)
        if match:
            return code, match.groupdict()
    return None, {}


def error_body(text: str) -> dict[str, Any]:
    """JSON body of an error answer: the Russian text plus its code and values."""
    code, params = describe(text)
    return {"detail": text, "code": code, "params": params}
