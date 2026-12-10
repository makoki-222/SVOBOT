import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(dotenv_path=BASE_DIR / "token.env")

MAX_BOT_TOKEN = os.environ.get("MAX_BOT_TOKEN", "").strip()
TEMPLATES_PATH = str(BASE_DIR / "appeal_templates.yaml")
GENERATED_DIR = str(BASE_DIR / "generated")
LOG_PATH = str(BASE_DIR / "bot.log")


def validate_config():
    if not MAX_BOT_TOKEN:
        raise RuntimeError(
            "Не задан MAX_BOT_TOKEN. Добавьте его в token.env и перезапустите бота."
        )
    parsed = urlsplit(os.environ.get("MAX_API_BASE_URL", "").strip())
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment):
        raise RuntimeError("Укажите HTTPS-адрес API MAX в MAX_API_BASE_URL в token.env.")
    if not Path(TEMPLATES_PATH).is_file():
        raise RuntimeError(f"Не найден файл шаблонов: {TEMPLATES_PATH}")
