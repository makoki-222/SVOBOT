"""Validate MAX launch data. Never trust initDataUnsafe or log initData."""

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl


class LaunchDataError(ValueError):
    pass


@dataclass(frozen=True)
class MaxIdentity:
    user_id: int
    auth_date: int


def validate_init_data(raw, bot_token, *, now=None, max_age=300):
    """MAX HMAC-SHA256 protocol; accept a fresh, unambiguous signed user."""
    if not isinstance(raw, str) or not raw or len(raw.encode("utf-8")) > 16_384:
        raise LaunchDataError("Некорректные данные запуска MAX.")
    if not bot_token:
        raise LaunchDataError("Проверка MAX не настроена.")
    if re.search(r"%(?![0-9a-fA-F]{2})", raw):
        raise LaunchDataError("Некорректное кодирование данных MAX.")
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=32)
    except (ValueError, UnicodeError):
        raise LaunchDataError("Некорректные данные запуска MAX.") from None
    params = dict(pairs)
    if len(params) != len(pairs) or any(not re.fullmatch(r"[a-z_]+", key) for key in params):
        raise LaunchDataError("Неоднозначные параметры запуска MAX.")
    signature = params.pop("hash", "")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", signature):
        raise LaunchDataError("Нет подписи MAX.")
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(params.items()))
    secret = hmac.digest(b"WebAppData", bot_token.encode("utf-8"), "sha256")
    expected = hmac.new(secret, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise LaunchDataError("Подпись MAX не прошла проверку.")
    now = time.time() if now is None else now
    try:
        date_value = params["auth_date"]
        if not re.fullmatch(r"[0-9]{1,12}", date_value):
            raise ValueError()
        auth_date = int(date_value)
        user = json.loads(params["user"])
        user_id = user["id"]
        if type(user_id) is not int or user_id <= 0:
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        raise LaunchDataError("В данных MAX нет корректного пользователя или времени.") from None
    if auth_date > now + 30 or now - auth_date > max_age:
        raise LaunchDataError("Данные запуска устарели. Закройте приложение и откройте его из MAX заново.")
    return MaxIdentity(user_id=user_id, auth_date=auth_date)
