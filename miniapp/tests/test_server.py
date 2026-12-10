import contextlib
import http.client
import io
import json
import threading
import unittest
from unittest.mock import patch

from docx import Document

from miniapp.server import CONSENT_VERSION, MAX_BODY_BYTES, LocalServer
from privacy import POLICY_VERSION


def sample_value(field):
    values = {
        "text": "Тестовое значение",
        "fio": "Иванова Ивана Ивановича",
        "date": "15.03.2025",
        "phone": "8 900 123-45-67",
        "passport_series": "1234",
        "passport_number": "123456",
        "long_text": "Вымышленное описание ситуации для проверки локального приложения.",
        "multiline_text": "12345/25/22001-ИП",
    }
    return field.options[0] if field.type == "choice" else values[field.type]


class MiniAppServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer(0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def request(self, method, path, payload=None, headers=None, raw=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        request_headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
            "X-Local-Token": self.server.app.request_token,
        }
        request_headers.update(headers or {})
        body = raw if raw is not None else json.dumps(payload).encode("utf-8") if payload is not None else None
        try:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def payload(self, template_id="unpaid_allowance", data=None):
        template = self.server.app.generator.get(template_id)
        return {
            "template_id": template_id,
            "data": data if data is not None else {field.name: sample_value(field) for field in template.fields},
            "consent": True,
            "consent_version": CONSENT_VERSION,
            "terms_accepted": True, "terms_version": POLICY_VERSION,
        }

    def test_binds_only_to_loopback(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_static_page_assets_and_all_templates_are_available(self):
        for path in ("/", "/styles.css", "/app.js", "/logo.png", "/api/health"):
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertTrue(body)
                self.assertEqual(headers["Cache-Control"], "no-store")
        status, _, body = self.request("GET", "/api/templates")
        self.assertEqual(status, 200)
        templates = json.loads(body)["templates"]
        self.assertEqual(len(templates), 4)
        self.assertEqual({item["id"] for item in templates}, set(self.server.app.generator.templates))

    def test_config_contains_only_local_mode_and_local_consent(self):
        status, _, body = self.request("GET", "/api/config")
        self.assertEqual(status, 200)
        config = json.loads(body)
        self.assertEqual(config["mode"], "local")
        self.assertEqual(config["consent_version"], CONSENT_VERSION)
        self.assertNotIn("bot_token", config)

    def test_validate_normalizes_using_existing_bot_rules(self):
        status, _, body = self.request("POST", "/api/validate", self.payload("ip_termination", {"phone": "8 900 123-45-67"}))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["data"], {"phone": "+7 (900) 123-45-67"})

    def test_document_only_fields_are_rejected_by_the_form_api(self):
        for template, field in (("ip_termination", "passport_series"), ("school_meals", "child_info"),
                                ("unpaid_allowance", "issue_description")):
            with self.subTest(template=template):
                payload = self.payload(template, {field: "Синтетическое значение"})
                self.assertEqual(self.request("POST", "/api/validate", payload)[0], 400)

    def test_preview_reports_missing_fields_and_validation_errors(self):
        status, _, body = self.request("POST", "/api/preview", self.payload(data={"full_name": "1234", "issue_date": "31.02.2025"}))
        self.assertEqual(status, 422)
        errors = json.loads(body)["fields"]
        self.assertIn("full_name", errors)
        self.assertIn("issue_date", errors)
        self.assertIn("region", errors)

    def test_consent_is_required_for_validation_preview_and_download(self):
        for path in ("/api/validate", "/api/preview", "/api/document"):
            with self.subTest(path=path):
                payload = self.payload()
                payload["consent"] = False
                self.assertEqual(self.request("POST", path, payload)[0], 403)
                payload["consent"] = "true"
                self.assertEqual(self.request("POST", path, payload)[0], 403)

    def test_outdated_consent_requires_refresh(self):
        payload = self.payload()
        payload["consent_version"] = "old-version"
        self.assertEqual(self.request("POST", "/api/document", payload)[0], 409)

    def test_terms_are_required_separately_from_demo_confirmation(self):
        for value in (False, "true", None):
            payload = self.payload()
            payload["terms_accepted"] = value
            self.assertEqual(self.request("POST", "/api/document", payload)[0], 403)
        payload = self.payload()
        payload["terms_version"] = "old"
        self.assertEqual(self.request("POST", "/api/document", payload)[0], 403)

    def test_legal_documents_are_public_and_separate(self):
        bodies = []
        for path in ("/policy", "/terms", "/consent"):
            status, headers, body = self.request("GET", path, headers={"X-Local-Token": ""})
            self.assertEqual(status, 200)
            self.assertIn("text/plain", headers["Content-Type"])
            bodies.append(body)
        self.assertEqual(len(set(bodies)), 3)

    def test_unknown_fields_and_non_string_values_are_rejected(self):
        self.assertEqual(self.request("POST", "/api/validate", self.payload(data={"not_a_field": "test"}))[0], 400)
        status, _, body = self.request("POST", "/api/validate", self.payload(data={"full_name": {"value": "test"}}))
        self.assertEqual(status, 422)
        self.assertIn("full_name", json.loads(body)["fields"])

    def test_invalid_characters_and_arbitrary_choices_are_rejected(self):
        for data in ({"address": "Адрес\x00"}, {"status": "Произвольный статус"}):
            with self.subTest(data=data):
                self.assertEqual(self.request("POST", "/api/validate", self.payload(data=data))[0], 422)

    def test_all_four_templates_preview_and_generate_readable_docx(self):
        for template in self.server.app.generator.list_templates():
            with self.subTest(template=template.id):
                payload = self.payload(template.id)
                status, _, body = self.request("POST", "/api/preview", payload)
                self.assertEqual(status, 200)
                preview = json.loads(body)["preview"]
                self.assertIn("Иванова Ивана Ивановича", preview)
                status, headers, body = self.request("POST", "/api/document", payload)
                self.assertEqual(status, 200)
                self.assertIn("wordprocessingml.document", headers["Content-Type"])
                self.assertIn("filename*=UTF-8''", headers["Content-Disposition"])
                doc = Document(io.BytesIO(body))
                self.assertIn("Иванова Ивана Ивановича", "\n".join(p.text for p in doc.paragraphs))

    def test_document_is_generated_in_memory_without_a_file_path(self):
        generator = self.server.app.generator
        original = generator.export_docx
        destinations = []

        def export(template_id, data, destination):
            destinations.append(destination)
            return original(template_id, data, destination)

        with patch.object(generator, "export_docx", side_effect=export):
            self.assertEqual(self.request("POST", "/api/document", self.payload())[0], 200)
        self.assertEqual(len(destinations), 1)
        self.assertIsInstance(destinations[0], io.BytesIO)

    def test_short_ip_number_is_accepted(self):
        status, _, body = self.request("POST", "/api/validate", self.payload("ip_termination", {"ip_numbers": "12345/25/22001-ИП"}))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["data"]["ip_numbers"], "12345/25/22001-ИП")

    def test_external_origin_missing_local_token_and_unknown_host_are_denied(self):
        self.assertEqual(self.request("POST", "/api/preview", self.payload(), {"Origin": "https://example.com"})[0], 403)
        self.assertEqual(self.request("POST", "/api/preview", self.payload(), {"X-Local-Token": ""})[0], 403)
        self.assertEqual(self.request("GET", "/api/config", headers={"Host": "example.com"})[0], 403)

    def test_project_files_and_traversal_are_not_served(self):
        for path in ("/token.env", "/bot.py", "/../token.env", "/%2e%2e/token.env", "/api/unknown"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path)[0], 404)

    def test_invalid_json_oversized_requests_and_unknown_templates_are_rejected(self):
        self.assertEqual(self.request("POST", "/api/validate", raw=b"{bad-json")[0], 400)
        self.assertEqual(self.request("POST", "/api/validate", raw=b"[]")[0], 400)
        self.assertEqual(self.request("POST", "/api/validate", raw=b"{}", headers={"Content-Length": str(MAX_BODY_BYTES + 1)})[0], 413)
        payload = self.payload()
        payload["template_id"] = "unknown"
        self.assertEqual(self.request("POST", "/api/preview", payload)[0], 404)

    def test_request_bodies_are_not_written_to_console(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.request("POST", "/api/preview", self.payload())
        self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
