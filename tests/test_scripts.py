import unittest

import console_test
from appeal_generator import AppealGenerator
from config import TEMPLATES_PATH
from dialog import CONSENT_PAYLOAD, TERMS_PAYLOAD, CONFIRM_PAYLOAD, DialogManager
from tests.test_dialog import valid_value


class ConsoleFlowTests(unittest.TestCase):
    def test_console_routes_all_templates_including_consent_and_choices(self):
        generator = AppealGenerator(TEMPLATES_PATH)
        for template in generator.list_templates():
            with self.subTest(template=template.id):
                dialog = DialogManager(generator)
                action = dialog.start(console_test.CHAT_ID)
                for payload in (TERMS_PAYLOAD, CONSENT_PAYLOAD, template.organization, template.id):
                    action = console_test.route_input(dialog, action, payload)
                for field in template.fields:
                    action = console_test.route_input(dialog, action, valid_value(field))
                action = console_test.route_input(dialog, action, CONFIRM_PAYLOAD)
                self.assertEqual(action.type, "send_document")
                self.assertEqual(action.template_id, template.id)


if __name__ == "__main__":
    unittest.main()
