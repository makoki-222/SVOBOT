import unittest

from appeal_generator import AppealGenerator
from config import TEMPLATES_PATH
from dialog import CONFIRM_PAYLOAD, CONSENT_PAYLOAD, TERMS_PAYLOAD, EDIT_PREFIX, DialogManager


def valid_value(field):
    values = {
        "date": "15.03.2025",
        "fio": "Иванов Иван Иванович",
        "phone": "+7 900 123-45-67",
        "passport_series": "1234",
        "passport_number": "123456",
        "long_text": "Подробное описание ситуации для автоматической проверки работы диалога.",
        "multiline_text": "12345/25/22001-ИП",
        "text": "Тестовое значение",
    }
    if field.type == "choice":
        return field.options[0]
    return values[field.type]


class DialogFlowTests(unittest.TestCase):
    def setUp(self):
        self.generator = AppealGenerator(TEMPLATES_PATH)
        self.dialog = DialogManager(self.generator)
        self.chat_id = 1001

    def consent(self):
        action = self.dialog.start(self.chat_id)
        self.assertEqual(action.type, "send_buttons")
        self.dialog.handle_callback(self.chat_id, TERMS_PAYLOAD)
        return self.dialog.handle_callback(self.chat_id, CONSENT_PAYLOAD)

    def test_all_templates_reach_document_generation(self):
        for template in self.generator.list_templates():
            with self.subTest(template=template.id):
                self.dialog = DialogManager(self.generator)
                action = self.consent()
                self.assertEqual(action.type, "send_buttons")

                action = self.dialog.handle_callback(self.chat_id, template.organization)
                action = self.dialog.handle_callback(self.chat_id, template.id)

                while self.dialog.sessions[self.chat_id].state == "COLLECTING":
                    session = self.dialog.sessions[self.chat_id]
                    field = template.get_field(session.remaining_fields[0])
                    value = valid_value(field)
                    if field.type == "choice":
                        action = self.dialog.handle_callback(self.chat_id, value)
                    else:
                        action = self.dialog.handle_text(self.chat_id, value)

                self.assertEqual(action.type, "send_buttons")
                action = self.dialog.handle_callback(self.chat_id, CONFIRM_PAYLOAD)
                self.assertEqual(action.type, "send_document")
                self.assertEqual(action.template_id, template.id)
                self.assertTrue(self.generator.preview(action.template_id, action.data))

    def test_back_restores_previous_answer(self):
        self.consent()
        template = self.generator.list_templates()[0]
        self.dialog.handle_callback(self.chat_id, template.organization)
        self.dialog.handle_callback(self.chat_id, template.id)

        session = self.dialog.sessions[self.chat_id]
        first_field = template.get_field(session.remaining_fields[0])
        self.dialog.handle_text(self.chat_id, valid_value(first_field))
        self.assertIn(first_field.name, session.data)

        self.dialog.handle_back(self.chat_id)
        self.assertNotIn(first_field.name, session.data)
        self.assertEqual(session.remaining_fields[0], first_field.name)

    def test_checkpoint_rolls_back_failed_step(self):
        self.consent()
        checkpoint = self.dialog.checkpoint(self.chat_id)
        self.dialog.handle_callback(self.chat_id, "Несуществующая организация")
        self.dialog.restore_checkpoint(self.chat_id, checkpoint)

        session = self.dialog.sessions[self.chat_id]
        self.assertEqual(session.state, "CHOOSING_ORGANIZATION")
        self.assertIsNone(session.organization)

    def test_revoke_removes_session_and_consent(self):
        self.consent()
        self.dialog.revoke(self.chat_id)
        self.assertNotIn(self.chat_id, self.dialog.sessions)
        self.assertNotIn(self.chat_id, self.dialog.consented)

    def test_specific_answer_can_be_edited_from_confirmation(self):
        self.consent()
        template = self.generator.list_templates()[0]
        self.dialog.handle_callback(self.chat_id, template.organization)
        self.dialog.handle_callback(self.chat_id, template.id)

        while self.dialog.sessions[self.chat_id].state == "COLLECTING":
            session = self.dialog.sessions[self.chat_id]
            field = template.get_field(session.remaining_fields[0])
            if field.type == "choice":
                self.dialog.handle_callback(self.chat_id, valid_value(field))
            else:
                self.dialog.handle_text(self.chat_id, valid_value(field))

        field = next(f for f in template.fields if f.type == "text")
        action = self.dialog.handle_callback(self.chat_id, f"{EDIT_PREFIX}{field.name}")
        self.assertEqual(action.type, "send_text")
        self.assertEqual(self.dialog.sessions[self.chat_id].remaining_fields, [field.name])

        self.dialog.handle_text(self.chat_id, "Исправленное значение")
        session = self.dialog.sessions[self.chat_id]
        self.assertEqual(session.state, "CONFIRMING")
        self.assertEqual(session.data[field.name], "Исправленное значение")

    def test_cancel_removes_answers_and_consent(self):
        self.consent()
        self.dialog.cancel(self.chat_id)
        self.assertNotIn(self.chat_id, self.dialog.sessions)
        self.assertNotIn(self.chat_id, self.dialog.consented)

    def test_wrong_text_repeats_consent_and_organization_buttons(self):
        self.dialog.start(self.chat_id)
        action = self.dialog.handle_text(self.chat_id, "Здравствуйте")
        self.assertIn(TERMS_PAYLOAD, [b["payload"] for b in action.buttons])
        self.consent()
        action = self.dialog.handle_text(self.chat_id, "Здравствуйте")
        self.assertEqual(action.type, "send_buttons")
        self.assertEqual(
            {b["payload"] for b in action.buttons},
            {t.organization for t in self.generator.list_templates()},
        )

    def test_wrong_text_repeats_template_and_choice_buttons(self):
        self.consent()
        template = self.generator.get("unpaid_allowance")
        self.dialog.handle_callback(self.chat_id, template.organization)
        action = self.dialog.handle_text(self.chat_id, "Не кнопка")
        self.assertIn(template.id, [b["payload"] for b in action.buttons])
        self.dialog.handle_callback(self.chat_id, template.id)
        self.dialog.handle_text(self.chat_id, valid_value(template.fields[0]))
        self.dialog.handle_text(self.chat_id, valid_value(template.fields[1]))
        action = self.dialog.handle_text(self.chat_id, "Не кнопка")
        self.assertEqual(
            [b["payload"] for b in action.buttons], template.get_field("status").options
        )
        self.assertNotIn("status", self.dialog.sessions[self.chat_id].data)

    def test_invalid_answer_repeats_current_question(self):
        self.consent()
        template = self.generator.get("unpaid_allowance")
        self.dialog.handle_callback(self.chat_id, template.organization)
        self.dialog.handle_callback(self.chat_id, template.id)
        action = self.dialog.handle_text(self.chat_id, "12345")
        self.assertIn(template.fields[0].prompt, action.text)
        self.assertEqual(self.dialog.sessions[self.chat_id].remaining_fields[0], "full_name")

    def test_template_from_another_organization_is_rejected(self):
        self.consent()
        self.dialog.handle_callback(self.chat_id, "Школа")
        action = self.dialog.handle_callback(self.chat_id, "unpaid_allowance")
        self.assertEqual(self.dialog.sessions[self.chat_id].state, "CHOOSING_TEMPLATE")
        self.assertIsNone(self.dialog.sessions[self.chat_id].template_id)
        self.assertEqual([b["payload"] for b in action.buttons], ["school_meals"])

    def test_expired_session_cannot_be_revived_by_user_action(self):
        from unittest.mock import patch
        from dialog import SESSION_TTL_SECONDS

        for operation in ("start", "handle_text", "handle_callback", "handle_back"):
            with self.subTest(operation=operation):
                self.dialog = DialogManager(self.generator)
                self.consent()
                self.dialog.sessions[self.chat_id].data["full_name"] = "Тестовые данные"
                self.dialog.sessions[self.chat_id].updated = 1000
                with patch("dialog.time.time", return_value=1000 + SESSION_TTL_SECONDS):
                    method = getattr(self.dialog, operation)
                    action = method(self.chat_id, "Тест") if operation in ("handle_text", "handle_callback") else method(self.chat_id)
                self.assertNotIn(self.chat_id, self.dialog.consented)
                self.assertEqual(self.dialog.sessions[self.chat_id].data, {})
                self.assertIn(TERMS_PAYLOAD, [b["payload"] for b in action.buttons])

    def test_expired_checkpoint_does_not_restore_personal_data(self):
        from unittest.mock import patch
        from dialog import SESSION_TTL_SECONDS

        self.consent()
        self.dialog.sessions[self.chat_id].data["full_name"] = "Тестовые данные"
        self.dialog.sessions[self.chat_id].updated = 1000
        with patch("dialog.time.time", return_value=1001):
            checkpoint = self.dialog.checkpoint(self.chat_id)
        with patch("dialog.time.time", return_value=1000 + SESSION_TTL_SECONDS):
            self.dialog.restore_checkpoint(self.chat_id, checkpoint)
        self.assertNotIn(self.chat_id, self.dialog.sessions)
        self.assertNotIn(self.chat_id, self.dialog.consented)


if __name__ == "__main__":
    unittest.main()
