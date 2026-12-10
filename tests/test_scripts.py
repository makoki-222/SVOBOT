import contextlib
import io
import unittest
from unittest.mock import Mock, patch

import requests

import console_test
import test_me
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


class ConnectionScriptTests(unittest.TestCase):
    def test_connection_check_uses_configured_client_and_timeout(self):
        fake_client = Mock()
        fake_response = fake_client.session.get.return_value
        fake_response.status_code = 200
        fake_response.json.return_value = {"first_name": "Тестовый бот"}
        with patch.object(test_me, "validate_config"), patch.object(test_me, "MaxBotClient", return_value=fake_client), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(test_me.main(), 0)
        fake_client.session.get.assert_called_once_with(
            f"{test_me.BASE_URL}/me", timeout=test_me.REQUEST_TIMEOUT
        )

    def test_connection_failure_has_nonzero_exit_status(self):
        fake_client = Mock()
        fake_client.session.get.side_effect = requests.ConnectionError()
        with patch.object(test_me, "validate_config"), patch.object(test_me, "MaxBotClient", return_value=fake_client), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(test_me.main(), 1)


if __name__ == "__main__":
    unittest.main()
