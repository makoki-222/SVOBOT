import os
import unittest
from unittest.mock import Mock, patch

import bot
from appeal_generator import AppealGenerator
from config import TEMPLATES_PATH
from dialog import CONSENT_PAYLOAD, DECLINE_PAYLOAD, POLICY_PAYLOAD, TERMS_PAYLOAD, DialogManager
from privacy import POLICY_VERSION, get_consent_text, get_policy_text, get_terms_text


class LegalFlowTests(unittest.TestCase):
    def setUp(self):
        self.dialog = DialogManager(AppealGenerator(TEMPLATES_PATH))
        self.chat_id = 8123

    def test_terms_and_consent_are_independent_actions_before_any_form(self):
        action = self.dialog.start(self.chat_id)
        self.assertEqual(action.text, get_terms_text())
        self.assertNotIn(CONSENT_PAYLOAD, [button["payload"] for button in action.buttons])
        self.dialog.handle_callback(self.chat_id, CONSENT_PAYLOAD)  # Forged/out-of-order click.
        self.assertNotIn(self.chat_id, self.dialog.consented)
        self.assertEqual(self.dialog.sessions[self.chat_id].state, "TERMS")
        action = self.dialog.handle_callback(self.chat_id, TERMS_PAYLOAD)
        self.assertEqual(action.text, get_consent_text())
        self.assertNotIn(self.chat_id, self.dialog.consented)
        self.dialog.handle_callback(self.chat_id, CONSENT_PAYLOAD)
        self.assertIn(self.chat_id, self.dialog.consented)
        self.assertEqual(self.dialog.sessions[self.chat_id].state, "CHOOSING_ORGANIZATION")

    def test_reading_policy_does_not_accept_terms_or_consent(self):
        self.dialog.start(self.chat_id)
        action = self.dialog.handle_callback(self.chat_id, POLICY_PAYLOAD)
        self.assertEqual(action.text, get_policy_text())
        self.assertFalse(self.dialog.sessions[self.chat_id].terms_accepted)
        self.dialog.handle_callback(self.chat_id, TERMS_PAYLOAD)
        action = self.dialog.handle_callback(self.chat_id, POLICY_PAYLOAD)
        self.assertNotIn(CONSENT_PAYLOAD, [button["payload"] for button in action.buttons])
        self.assertNotIn(self.chat_id, self.dialog.consented)

    def test_declining_either_step_clears_the_session(self):
        for accept_terms in (False, True):
            self.dialog.start(self.chat_id)
            if accept_terms:
                self.dialog.handle_callback(self.chat_id, TERMS_PAYLOAD)
            self.dialog.handle_callback(self.chat_id, DECLINE_PAYLOAD)
            self.assertNotIn(self.chat_id, self.dialog.sessions)
            self.assertNotIn(self.chat_id, self.dialog.consented)

    def test_all_documents_have_the_same_revision_and_identity(self):
        details = {"SVOBOT_OPERATOR_NAME": "Тестовый оператор", "SVOBOT_OPERATOR_CONTACT": "support@example.test"}
        with patch.dict(os.environ, details):
            for text in (get_policy_text(), get_terms_text(), get_consent_text()):
                self.assertIn(POLICY_VERSION, text)
                self.assertIn(details["SVOBOT_OPERATOR_NAME"], text)
                self.assertIn(details["SVOBOT_OPERATOR_CONTACT"], text)

    def test_documents_are_available_without_start_or_consent(self):
        for command, expected in (("/policy", get_policy_text()), ("/terms", get_terms_text()),
                                  ("/consent", get_consent_text())):
            with self.subTest(command=command), patch.object(bot, "dialog", self.dialog), patch.object(bot, "send_text") as send:
                bot.handle_update({"update_type": "message_created", "message": {
                    "recipient": {"chat_id": self.chat_id, "chat_type": "dialog"}, "body": {"text": command}}})
                send.assert_called_once_with(self.chat_id, expected)
                self.assertNotIn(self.chat_id, self.dialog.sessions)

    def test_out_of_order_callback_does_not_create_false_consent_log(self):
        self.dialog.start(self.chat_id)
        update = {"update_type": "message_callback", "message": {
            "recipient": {"chat_id": self.chat_id, "chat_type": "dialog"}}, "callback": {"payload": CONSENT_PAYLOAD}}
        logger = Mock()
        with patch.object(bot, "dialog", self.dialog), patch.object(bot, "advance"), patch.object(bot, "logger", logger):
            bot.handle_update(update)
            logger.info.assert_not_called()
            self.dialog.handle_callback(self.chat_id, TERMS_PAYLOAD)
            bot.handle_update(update)
            logger.info.assert_called_once()
