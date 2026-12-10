import os
import time
from contextlib import nullcontext
from typing import BinaryIO, Optional, Union

import requests

from logger_config import setup_logging

logger = setup_logging()

BASE_URL = os.environ.get("MAX_API_BASE_URL", "").strip().rstrip("/")
REQUEST_TIMEOUT = (5, 20)
UPLOAD_TIMEOUT = (5, 60)
RETRY_DELAYS = (1, 2, 4)
UPDATE_TYPES = "message_created,message_callback,bot_started"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
UPLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
}


class MaxBotClient:
    def __init__(self, token: str):
        self.session = requests.Session()
        self.session.headers["Authorization"] = token

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", REQUEST_TIMEOUT)
        for attempt in range(len(RETRY_DELAYS) + 1):
            r = self.session.request(method, f"{BASE_URL}{path}", **kwargs)
            should_retry = r.status_code in (429, 503) or (
                r.status_code == 400 and "not.ready" in r.text
            )
            if not should_retry or attempt == len(RETRY_DELAYS):
                return r
            logger.warning(f"{method} {path}: HTTP {r.status_code}, повтор через {RETRY_DELAYS[attempt]} сек.")
            time.sleep(RETRY_DELAYS[attempt])
        return r

    def get_updates(self, marker: int = None, timeout: int = 25) -> dict:
        # Один апдейт за запрос упрощает безопасное восстановление диалога
        # после ошибки. Для высокой нагрузки следует перейти на Webhook.
        params = {"timeout": timeout, "limit": 1, "types": UPDATE_TYPES}
        if marker is not None:
            params["marker"] = marker
        r = self.session.get(f"{BASE_URL}/updates", params=params, timeout=(5, timeout + 15))
        if r.status_code == 429:
            logger.warning("get_updates: HTTP 429, слишком частые запросы")
        r.raise_for_status()
        return r.json()

    def send_message(self, chat_id: int, text: str, buttons: list = None) -> Optional[str]:
        payload = {"text": text}
        if buttons:
            payload["attachments"] = [{"type": "inline_keyboard", "payload": {"buttons": buttons}}]
        r = self._request("POST", "/messages", params={"chat_id": chat_id}, json=payload)
        r.raise_for_status()
        mid = r.json().get("message", {}).get("body", {}).get("mid")
        if not mid:
            logger.warning(f"Не удалось получить mid из ответа send_message (HTTP {r.status_code})")
        return mid

    def delete_message(self, message_id: Optional[str]) -> bool:
        if not message_id:
            return False
        r = self._request("DELETE", "/messages", params={"message_id": message_id})
        if r.status_code >= 400:
            logger.warning(f"Не удалось удалить предыдущее сообщение бота: HTTP {r.status_code}")
            return False
        return r.json().get("success", False)

    def send_document(self, chat_id: int, file_path: Union[str, os.PathLike, BinaryIO], filename: str = "appeal.docx"):
        upload_resp = self._request("POST", "/uploads", params={"type": "file"})
        upload_resp.raise_for_status()
        upload_url = upload_resp.json()["url"]
        if not upload_url.startswith("https://"):
            raise RuntimeError("Адрес загрузки файла не использует HTTPS")

        source = open(file_path, "rb") if isinstance(file_path, (str, os.PathLike)) else nullcontext(file_path)
        with source as f:
            result = requests.post(
                upload_url,
                headers=UPLOAD_HEADERS,
                files={"data": (filename, f, DOCX_MIME)},
                timeout=UPLOAD_TIMEOUT,
            )
        if result.status_code >= 400:
            logger.warning(f"Загрузка файла не удалась: HTTP {result.status_code}")
        result.raise_for_status()

        payload = {
            "text": "Готовый документ:",
            "attachments": [{"type": "file", "payload": result.json()}],
        }
        r = self._request("POST", "/messages", params={"chat_id": chat_id}, json=payload)
        r.raise_for_status()
        return r.json()
