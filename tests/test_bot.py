import unittest
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch

from docx import Document

import bot
from dialog import BotAction, DialogManager, CONSENT_PAYLOAD, TERMS_PAYLOAD, CONFIRM_PAYLOAD, SESSION_TTL_SECONDS
from tests.test_dialog import valid_value


class MessageCleanupTests(unittest.TestCase):
    def tearDown(self):
        bot.last_bot_msg.clear()
        bot.screen_messages.clear()

    def test_advance_deletes_only_previous_bot_message(self):
        chat_id = 5001
        bot.last_bot_msg[chat_id] = "old-bot-message"
        fake_client = Mock()
        fake_client.send_message.return_value = "new-bot-message"

        with patch.object(bot, "client", fake_client):
            bot.advance(chat_id, BotAction(type="send_text", text="Следующий вопрос"))

        fake_client.delete_message.assert_called_once_with("old-bot-message")
        fake_client.send_message.assert_called_once()
        self.assertEqual(bot.last_bot_msg[chat_id], "new-bot-message")

    def test_failed_send_preserves_old_screen(self):
        bot.last_bot_msg[5001] = "old-bot-message"
        fake_client = Mock()
        fake_client.send_message.side_effect = ConnectionError()
        with patch.object(bot, "client", fake_client):
            with self.assertRaises(ConnectionError):
                bot.advance(5001, BotAction(type="send_text", text="Следующий вопрос"))
        fake_client.delete_message.assert_not_called()
        self.assertEqual(bot.last_bot_msg[5001], "old-bot-message")

    def test_failed_delete_does_not_block_new_screen(self):
        bot.last_bot_msg[5001] = "old-bot-message"
        fake_client = Mock()
        fake_client.send_message.return_value = "new-bot-message"
        fake_client.delete_message.side_effect = ConnectionError()
        with patch.object(bot, "client", fake_client), patch.object(bot, "logger", Mock()):
            bot.advance(5001, BotAction(type="send_text", text="Следующий вопрос"))
        self.assertEqual(bot.last_bot_msg[5001], "new-bot-message")

    def test_long_screen_is_split_without_losing_text_or_buttons(self):
        text = "Описание\n" + "Я" * 9000
        fake_client = Mock()
        fake_client.send_message.side_effect = ["part-1", "part-2", "part-3", "next"]
        action = BotAction(type="send_buttons", text=text, buttons=[{"text": "Готово", "payload": "confirm"}])
        with patch.object(bot, "client", fake_client):
            bot.advance(5001, action)
            calls = fake_client.send_message.call_args_list[:]
            self.assertEqual("".join(c.args[1] for c in calls), text)
            self.assertTrue(all(len(c.args[1]) <= 4000 for c in calls))
            self.assertTrue(all(c.args[2] is None for c in calls[:-1]))
            self.assertEqual(calls[-1].args[2][0][0]["payload"], "confirm")
            bot.advance(5001, BotAction(type="send_text", text="Следующий вопрос"))
        self.assertEqual(
            [c.args[0] for c in fake_client.delete_message.call_args_list],
            ["part-1", "part-2", "part-3"],
        )

    def test_partial_send_failure_cleans_new_parts_and_preserves_old_screen(self):
        bot.last_bot_msg[5001] = "old-screen"
        fake_client = Mock()
        fake_client.send_message.side_effect = ["part-1", ConnectionError()]
        with patch.object(bot, "client", fake_client):
            with self.assertRaises(ConnectionError):
                bot.advance(5001, BotAction(type="send_text", text="Я" * 5000))
        fake_client.delete_message.assert_called_once_with("part-1")
        self.assertEqual(bot.last_bot_msg[5001], "old-screen")


class UpdateProcessingTests(unittest.TestCase):
    def setUp(self):
        self.chat_id = 6001
        self.dialog = DialogManager(bot.generator)
        self.client = Mock()
        self.client.send_message.return_value = "next-message"
        for name, value in (("dialog", self.dialog), ("client", self.client), ("logger", Mock())):
            patcher = patch.object(bot, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        bot.last_bot_msg.clear()
        bot.screen_messages.clear()
        self.addCleanup(bot.last_bot_msg.clear)
        self.addCleanup(bot.screen_messages.clear)

    def text_update(self, text):
        return {"update_type": "message_created", "message": {
            "recipient": {"chat_id": self.chat_id, "chat_type": "dialog"},
            "body": {"text": text},
        }}

    def callback_update(self, payload):
        return {"update_type": "message_callback", "message": {
            "recipient": {"chat_id": self.chat_id, "chat_type": "dialog"},
        }, "callback": {"payload": payload}}

    def start_template(self, template_id="unpaid_allowance"):
        self.dialog.start(self.chat_id)
        self.dialog.handle_callback(self.chat_id, TERMS_PAYLOAD)
        self.dialog.handle_callback(self.chat_id, CONSENT_PAYLOAD)
        template = bot.generator.get(template_id)
        self.dialog.handle_callback(self.chat_id, template.organization)
        self.dialog.handle_callback(self.chat_id, template.id)
        return template

    def fill_template(self, template_id="unpaid_allowance", long_value=None):
        template = self.start_template(template_id)
        for field in template.fields:
            value = long_value if field.type in ("long_text", "multiline_text") and long_value else valid_value(field)
            if field.type == "choice":
                self.dialog.handle_callback(self.chat_id, value)
            else:
                self.dialog.handle_text(self.chat_id, value)
        return template

    def test_revoke_and_cancel_do_not_restore_data_when_max_is_unavailable(self):
        for command in ("/revoke", "/cancel"):
            with self.subTest(command=command):
                self.start_template()
                self.dialog.handle_text(self.chat_id, "Иванов Иван Иванович")
                self.client.send_message.side_effect = ConnectionError()
                bot.process_update(self.text_update(command))
                self.assertNotIn(self.chat_id, self.dialog.sessions)
                self.assertNotIn(self.chat_id, self.dialog.consented)

    def test_regular_send_failure_restores_answers_and_old_screen(self):
        self.start_template()
        bot.last_bot_msg[self.chat_id] = "fio-question"
        self.client.send_message.side_effect = [ConnectionError(), "error-message"]
        bot.process_update(self.text_update("Иванов Иван Иванович"))
        session = self.dialog.sessions[self.chat_id]
        self.assertNotIn("full_name", session.data)
        self.assertEqual(session.remaining_fields[0], "full_name")
        self.assertEqual(bot.last_bot_msg[self.chat_id], "fio-question")
        self.client.delete_message.assert_not_called()

    def test_wrong_input_leaves_organization_buttons_available(self):
        self.dialog.start(self.chat_id)
        self.dialog.handle_callback(self.chat_id, TERMS_PAYLOAD)
        self.dialog.handle_callback(self.chat_id, CONSENT_PAYLOAD)
        bot.last_bot_msg[self.chat_id] = "organization-screen"
        bot.process_update(self.text_update("Здравствуйте"))
        rows = self.client.send_message.call_args.args[2]
        self.assertEqual(
            {b["payload"] for row in rows for b in row},
            {t.organization for t in bot.generator.list_templates()},
        )

    def test_long_confirmation_remains_editable_and_fits_max(self):
        numbers = "12345/25/22001-ИП\n" * 218
        self.fill_template("ip_termination", numbers)
        bot.process_update(self.text_update("Проверить ответы"))
        calls = self.client.send_message.call_args_list
        self.assertGreater(len(calls), 1)
        self.assertTrue(all(len(c.args[1]) <= 4000 for c in calls))
        self.assertIn(numbers.strip(), "".join(c.args[1] for c in calls))
        self.assertEqual(calls[-1].args[2][0][0]["payload"], CONFIRM_PAYLOAD)
        self.assertEqual(self.dialog.sessions[self.chat_id].state, "CONFIRMING")

    def test_expiration_is_enforced_even_if_polling_fails(self):
        self.start_template()
        self.dialog.sessions[self.chat_id].data["full_name"] = "Тестовые данные"
        now = time.time()
        self.dialog.sessions[self.chat_id].updated = now - SESSION_TTL_SECONDS + 1

        def get_updates(**kwargs):
            if self.chat_id in self.dialog.sessions:
                self.dialog.sessions[self.chat_id].updated = now - SESSION_TTL_SECONDS - 1
                raise ConnectionError()
            raise KeyboardInterrupt()

        self.client.get_updates.side_effect = get_updates
        with patch.object(bot, "cleanup_generated"), patch.object(bot, "validate_config"), patch.object(bot.time, "sleep"):
            bot.main()
        self.assertNotIn(self.chat_id, self.dialog.sessions)
        self.assertNotIn(self.chat_id, self.dialog.consented)

    def test_successful_document_clears_answers_even_if_final_text_fails(self):
        self.fill_template()
        self.client.send_message.side_effect = ConnectionError()
        with tempfile.TemporaryDirectory() as directory, patch.object(bot, "GENERATED_DIR", directory):
            bot.process_update(self.callback_update(CONFIRM_PAYLOAD))
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.client.send_document.assert_called_once()
        self.assertNotIn(self.chat_id, self.dialog.sessions)
        self.assertNotIn(self.chat_id, self.dialog.consented)

    def test_document_send_failure_preserves_answers_without_writing_a_file(self):
        self.fill_template()
        expected = dict(self.dialog.sessions[self.chat_id].data)
        self.client.send_document.side_effect = ConnectionError()
        with tempfile.TemporaryDirectory() as directory, patch.object(bot, "GENERATED_DIR", directory):
            bot.process_update(self.callback_update(CONFIRM_PAYLOAD))
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(self.dialog.sessions[self.chat_id].state, "CONFIRMING")
        self.assertEqual(self.dialog.sessions[self.chat_id].data, expected)
        rows = self.client.send_message.call_args.args[2]
        self.assertEqual(rows[0][0]["payload"], CONFIRM_PAYLOAD)

    def test_download_is_a_readable_word_file_sent_from_memory(self):
        self.fill_template("school_meals")

        def verify_document(chat_id, document, filename):
            self.assertEqual(chat_id, self.chat_id)
            self.assertEqual(document.tell(), 0)
            self.assertTrue(filename.endswith(".docx"))
            text = "\n".join(p.text for p in Document(document).paragraphs)
            self.assertIn("ФИО ребёнка, класс: [заполните в Word]", text)

        self.client.send_document.side_effect = verify_document
        bot.process_update(self.callback_update(CONFIRM_PAYLOAD))
        self.client.send_document.assert_called_once()
        self.assertTrue(self.client.send_document.call_args.args[1].closed)
        self.assertNotIn(self.chat_id, self.dialog.sessions)
        self.assertNotIn(self.chat_id, self.dialog.consented)


if __name__ == "__main__":
    unittest.main()
