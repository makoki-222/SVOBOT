import requests

from config import MAX_BOT_TOKEN, validate_config
from max_api import BASE_URL, REQUEST_TIMEOUT, MaxBotClient


def main():
    try:
        validate_config()
        client = MaxBotClient(MAX_BOT_TOKEN)
        response = client.session.get(f"{BASE_URL}/me", timeout=REQUEST_TIMEOUT)
        print(f"Статус: {response.status_code}")
        response.raise_for_status()
        print(f"Бот: {response.json().get('first_name', '')}")
    except (requests.RequestException, RuntimeError, ValueError) as error:
        print(f"Проверка не пройдена: {type(error).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
