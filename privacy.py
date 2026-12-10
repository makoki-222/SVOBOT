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


if __name__ == "__main__":
    print(get_policy_text())
