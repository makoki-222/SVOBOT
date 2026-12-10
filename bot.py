import os
import re
import time
import traceback
from io import BytesIO
from typing import Dict, List, Optional

from config import MAX_BOT_TOKEN, TEMPLATES_PATH, GENERATED_DIR, validate_config
from max_api import MaxBotClient
from appeal_generator import AppealGenerator
from dialog import DialogManager, CONSENT_PAYLOAD
from logger_config import chat_ref, setup_logging
from privacy import POLICY_VERSION, placeholders_left, get_policy_text, get_consent_text, get_terms_text

logger = setup_logging()

client = MaxBotClient(MAX_BOT_TOKEN)
generator = AppealGenerator(TEMPLATES_PATH)
dialog = DialogManager(generator)

last_bot_msg: Dict[int, str] = {}
screen_messages: Dict[int, List[str]] = {}
MAX_MESSAGE_LENGTH = 4000

RESTART_PAYLOAD = "__restart__"
RESTART_BUTTON_ROW = [{"type": "callback", "text": "🔄 Начать заново", "payload": RESTART_PAYLOAD}]

BACK_PAYLOAD = "__back__"
BACK_BUTTON_ROW = [{"type": "callback", "text": "⬅ Назад", "payload": BACK_PAYLOAD}]

HELP_TEXT = (
    "Бот помогает составить черновик официального обращения: вы выбираете адресата и "
    "ситуацию, отвечаете на вопросы, проверяете ответы и получаете готовый файл Word.\n\n"
    "Команды:\n"
    "/start — начать заново\n"
    "/help — эта справка\n"
    "/policy — политика обработки персональных данных\n"
    "/consent — отдельный текст согласия\n"
    "/terms — условия использования\n"
    "/revoke — отозвать согласие и удалить данные диалога\n\n"
    "/cancel — отменить заполнение и удалить ответы\n\n"
    "Под вопросами есть кнопки «Назад» и «Начать заново».\n\n"
    "Перед подачей проверьте черновик и заполните места в квадратных скобках в Word. "
    "За консультацией можно обратиться в Госюрбюро Алтайского края: https://gub.alregn.ru/"
)

DOCUMENT_ERROR_TEXT = (
    "Не удалось сформировать документ. Ваши ответы сохранены — "
    "нажмите кнопку ещё раз."
)

UPDATE_ERROR_TEXT = (
    "Произошла временная ошибка. Ваш последний ответ не применён — "
    "пожалуйста, отправьте его ещё раз."
)

DELETION_ERROR_TEXT = (
    "Текущая сессия очищена. Переписка в MAX и скачанные файлы этим не удаляются. "
    "Для нового документа отправьте /start."
)


def is_command(text: str, command: str) -> bool:
    parts = text.strip().lower().split()
    return bool(parts) and parts[0] == command


def is_private_chat(recipient: dict) -> bool:
    return recipient.get("chat_type", "dialog") == "dialog"


def safe_traceback(exc: BaseException) -> str:
    return "".join(traceback.format_tb(exc.__traceback__))


def error_summary(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status is not None:
        return f"{type(exc).__name__}, HTTP {status}"
    return type(exc).__name__


def update_chat_id(update: dict) -> Optional[int]:
    if update.get("update_type") == "bot_started":
        return update.get("chat_id")
    return update.get("message", {}).get("recipient", {}).get("chat_id")


def cleanup_generated():
    if not os.path.isdir(GENERATED_DIR):
        return
    for name in os.listdir(GENERATED_DIR):
        if name.endswith(".docx"):
            try:
                os.remove(os.path.join(GENERATED_DIR, name))
            except OSError:
                pass


def make_filename(template_id: str) -> str:
    try:
        title = generator.get(template_id).title
    except Exception:
        title = ""
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", title)
    name = re.sub(r"\s+", " ", name).strip(" .")[:80].strip(" .")
    return f"{name or 'Обращение'}.docx"


def send_generated_document(chat_id: int, action) -> bool:
    try:
        with BytesIO() as document:
            generator.export_docx(action.template_id, action.data, document)
            document.seek(0)
            client.send_document(chat_id, document, make_filename(action.template_id))
        return True
    except Exception as e:
        logger.error(
            f"Чат {chat_ref(chat_id)}: не удалось сформировать или отправить документ: "
            f"{type(e).__name__}"
        )
        logger.error(safe_traceback(e))
        return False


def split_message(text: str) -> List[str]:
    """Сохраняет весь текст, ограничивая длину каждого сообщения MAX."""
    return [text[i:i + MAX_MESSAGE_LENGTH] for i in range(0, len(text), MAX_MESSAGE_LENGTH)] or [text]


def send_text(chat_id: int, text: str, buttons=None, sent_messages=None) -> Optional[str]:
    parts = split_message(text)
    mid = None
    for index, part in enumerate(parts):
        if index:
            time.sleep(0.5)
        mid = client.send_message(chat_id, part, buttons if index == len(parts) - 1 else None)
        if mid and sent_messages is not None:
            sent_messages.append(mid)
    return mid


def delete_bot_message(chat_id: int, message_id: str):
    try:
        client.delete_message(message_id)
    except Exception as e:
        logger.warning(
            f"Чат {chat_ref(chat_id)}: не удалось удалить предыдущее сообщение бота: "
            f"{error_summary(e)}"
        )


def execute(chat_id: int, action, sent_messages=None) -> Optional[str]:
    nav_rows = []
    if action.show_restart:
        nav_rows.append(RESTART_BUTTON_ROW)
    if action.show_back:
        nav_rows.append(BACK_BUTTON_ROW)

    if action.type == "send_buttons":
        rows = [[{"type": "callback", "text": b["text"], "payload": b["payload"]}] for b in action.buttons]
        rows.extend(nav_rows)
        return send_text(chat_id, action.text, rows, sent_messages)

    if action.type == "send_text":
        return send_text(chat_id, action.text, nav_rows or None, sent_messages)

    if action.type == "send_document":
        if not send_generated_document(chat_id, action):
            send_text(chat_id, DOCUMENT_ERROR_TEXT, sent_messages=sent_messages)
            return execute(chat_id, dialog.handle_back(chat_id), sent_messages)
        try:
            send_text(chat_id, action.text, nav_rows or None, sent_messages)
        except Exception as e:
            # Документ уже доставлен: не повторяем отправку только из-за сбоя
            # завершающего текстового сообщения.
            logger.error(
                f"Чат {chat_ref(chat_id)}: документ отправлен, но итоговое сообщение не доставлено: "
                f"{error_summary(e)}"
            )
        dialog.clear(chat_id, forget_consent=True)
        logger.info(
            f"Чат {chat_ref(chat_id)}: документ '{action.template_id}' сформирован и отправлен"
        )
        return None

    return None


def advance(chat_id: int, action):
    old_messages = screen_messages.get(chat_id, [])
    if not old_messages and last_bot_msg.get(chat_id):
        old_messages = [last_bot_msg[chat_id]]
    new_messages = []
    try:
        new_mid = execute(chat_id, action, new_messages)
    except Exception:
        # Старый экран остаётся доступным, если новый не удалось доставить.
        for mid in new_messages:
            delete_bot_message(chat_id, mid)
        raise
    if new_mid:
        last_bot_msg[chat_id] = new_mid
        screen_messages[chat_id] = new_messages
    else:
        last_bot_msg.pop(chat_id, None)
        screen_messages.pop(chat_id, None)
    for mid in old_messages:
        if mid not in new_messages:
            delete_bot_message(chat_id, mid)


def handle_update(update: dict):
    update_type = update.get("update_type")

    if update_type == "bot_started":
        chat_id = update["chat_id"]
        logger.info(f"Чат {chat_ref(chat_id)}: новый пользователь запустил бота")
        advance(chat_id, dialog.start(chat_id))
        return

    if update_type == "message_callback":
        recipient = update["message"]["recipient"]
        if not is_private_chat(recipient):
            return
        chat_id = recipient["chat_id"]
        payload = update["callback"]["payload"]

        if payload == RESTART_PAYLOAD:
            logger.info(f"Чат {chat_ref(chat_id)}: нажата кнопка 'Начать заново'")
            advance(chat_id, dialog.start(chat_id))
            return

        if payload == BACK_PAYLOAD:
            logger.info(f"Чат {chat_ref(chat_id)}: нажата кнопка 'Назад'")
            advance(chat_id, dialog.handle_back(chat_id))
            return

        session = dialog.sessions.get(chat_id)
        consent_is_pending = session is not None and session.state == "CONSENT"
        action = dialog.handle_callback(chat_id, payload)
        if payload == CONSENT_PAYLOAD and consent_is_pending and chat_id in dialog.consented:
            logger.info(
                f"Чат {chat_ref(chat_id)}: получено согласие на обработку персональных данных, "
                f"версия {POLICY_VERSION}"
            )

        advance(chat_id, action)
        return

    if update_type == "message_created":
        recipient = update["message"]["recipient"]
        if not is_private_chat(recipient):
            return
        chat_id = recipient["chat_id"]
        body = update["message"].get("body", {})
        text = body.get("text", "")
        if not text:
            return

        if is_command(text, "/start"):
            logger.info(f"Чат {chat_ref(chat_id)}: команда /start, сброс диалога")
            advance(chat_id, dialog.start(chat_id))
            return

        if is_command(text, "/revoke"):
            logger.info(
                f"Чат {chat_ref(chat_id)}: согласие отозвано, данные диалога удалены"
            )
            advance(chat_id, dialog.revoke(chat_id))
            return

        if is_command(text, "/cancel"):
            logger.info(f"Чат {chat_ref(chat_id)}: заполнение отменено")
            advance(chat_id, dialog.cancel(chat_id))
            return

        if is_command(text, "/help"):
            send_text(chat_id, HELP_TEXT)
            return

        if is_command(text, "/policy"):
            send_text(chat_id, get_policy_text())
            return

        if is_command(text, "/consent"):
            send_text(chat_id, get_consent_text())
            return

        if is_command(text, "/terms"):
            send_text(chat_id, get_terms_text())
            return

        advance(chat_id, dialog.handle_text(chat_id, text))


def purge_expired_sessions():
    for expired_chat in dialog.purge_expired():
        last_bot_msg.pop(expired_chat, None)
        screen_messages.pop(expired_chat, None)
        logger.info(
            f"Чат {chat_ref(expired_chat)}: данные диалога удалены по таймауту бездействия"
        )


def process_update(update: dict):
    purge_expired_sessions()
    chat_id = update_chat_id(update)
    message = update.get("message", {})
    text = message.get("body", {}).get("text", "") or ""
    deletion_requested = (
        update.get("update_type") == "message_created"
        and is_private_chat(message.get("recipient", {}))
        and any(is_command(text, command) for command in ("/revoke", "/cancel"))
    )
    # Не копируем ответы, которые пользователь просит удалить.
    checkpoint = (
        dialog.checkpoint(chat_id)
        if chat_id is not None and not deletion_requested else None
    )
    try:
        handle_update(update)
    except Exception as e:
        if chat_id is not None:
            if deletion_requested:
                dialog.clear(chat_id, forget_consent=True)
            elif checkpoint is not None:
                dialog.restore_checkpoint(chat_id, checkpoint)
        logger.error(
            f"Ошибка обработки апдейта ({update.get('update_type')}): {error_summary(e)}"
        )
        logger.error(safe_traceback(e))
        if chat_id is not None:
            try:
                send_text(chat_id, DELETION_ERROR_TEXT if deletion_requested else UPDATE_ERROR_TEXT)
            except Exception as notify_error:
                logger.error(
                    f"Чат {chat_ref(chat_id)}: не удалось сообщить пользователю об ошибке: "
                    f"{error_summary(notify_error)}"
                )


def main():
    validate_config()
    if placeholders_left():
        logger.warning(
            "В privacy.py не заполнены данные оператора (OPERATOR_NAME, OPERATOR_CONTACT). "
            "Заполните их, прежде чем открывать бота другим людям."
        )
    cleanup_generated()
    logger.info("Бот запущен, ожидание сообщений...")
    marker = None
    consecutive_errors = 0

    while True:
        purge_expired_sessions()
        try:
            updates = client.get_updates(marker=marker)
            consecutive_errors = 0
        except KeyboardInterrupt:
            logger.info("Бот остановлен пользователем (Ctrl+C)")
            break
        except Exception as e:
            purge_expired_sessions()
            consecutive_errors += 1
            wait = min(5 * consecutive_errors, 60)
            logger.error(f"Сбой при получении обновлений: {type(e).__name__}. Повтор через {wait} сек.")
            time.sleep(wait)
            continue

        for update in updates.get("updates", []):
            process_update(update)

        marker = updates.get("marker", marker)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем (Ctrl+C)")
