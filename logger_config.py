import logging
import hashlib
import secrets
from logging.handlers import RotatingFileHandler

from config import LOG_PATH

_CHAT_LOG_KEY = secrets.token_bytes(16)


def chat_ref(chat_id: int) -> str:
    """Возвращает непостоянный псевдоним вместо реального ID чата."""
    value = str(chat_id).encode("utf-8")
    return hashlib.blake2s(value, key=_CHAT_LOG_KEY, digest_size=6).hexdigest()


def setup_logging():
    logger = logging.getLogger("svobot")
    logger.setLevel(logging.INFO)

    if logger.handlers:
        return logger

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    file_handler = RotatingFileHandler(
        LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger
