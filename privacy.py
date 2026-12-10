import os
from pathlib import Path


POLICY_VERSION = "10.12.2026"
POLICY_PATH = Path(__file__).resolve().parent / "PRIVACY_POLICY.md"
CONSENT_PATH = POLICY_PATH.with_name("DATA_PROCESSING_CONSENT.md")
TERMS_PATH = POLICY_PATH.with_name("USER_AGREEMENT.md")


def operator_details() -> tuple[str, str]:
    name = os.environ.get("SVOBOT_OPERATOR_NAME", "").strip()
    contact = os.environ.get("SVOBOT_OPERATOR_CONTACT", "").strip()
    return name, contact


def placeholders_left() -> bool:
    return not all(operator_details())


def _read_document(path: Path) -> str:
    name, contact = operator_details()
    return (path.read_text(encoding="utf-8").strip()
            .replace("{{OPERATOR_NAME}}", name or "Оператор тестовой версии")
            .replace("{{OPERATOR_CONTACT}}", contact or "контакт оператора не настроен"))


def get_consent_text() -> str:
    return _read_document(CONSENT_PATH)


def get_terms_text() -> str:
    return _read_document(TERMS_PATH)


def get_policy_text() -> str:
    return _read_document(POLICY_PATH)


def get_demo_confirmation(mode: str) -> str:
    name, contact = operator_details()
    delivery = ("Ответы передаются серверу по HTTPS, Word выдаётся по секретной ссылке на 120 секунд. "
                "Данные запуска MAX проверяются для технического входа; сессия действует до часа."
                if mode == "max" else
                "Ответы передаются только локальному серверу на этом компьютере; Word создаётся в памяти.")
    return (
        f"ОТДЕЛЬНОЕ ПОДТВЕРЖДЕНИЕ ТЕСТИРОВАНИЯ\nРедакция от {POLICY_VERSION}\n\n"
        f"Оператор: {name or 'оператор тестовой версии'}. Контакт: {contact or 'не настроен'}.\n\n"
        "Я подтверждаю, что ввожу только вымышленные сведения для проверки подготовки черновика DOCX. "
        "Это подтверждение не является согласием за ребёнка, супруга или другого человека и не разрешает "
        "работу с их реальными данными или специальными категориями.\n\n"
        f"{delivery}\n\n"
        "Ответы очищаются при отмене, закрытии страницы, после начала скачивания или часа бездействия; "
        "спящий браузер может задержать таймер. Скачанный файл остаётся у пользователя. "
        "Можно отказаться, не начиная заполнение, или отменить текущую форму. "
        "Вопросы о данных и отзыв направляются оператору. Технический вход MAX и законные запросы "
        "обрабатываются на самостоятельных основаниях, указанных в политике.\n\n"
        "Условия использования принимаются отдельным флажком. Просмотр политики не считается согласием."
    )


if __name__ == "__main__":
    print(get_policy_text())
