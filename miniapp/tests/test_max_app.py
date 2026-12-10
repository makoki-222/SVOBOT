import contextlib
import hashlib
import hmac
import http.client
import io
import json
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from wsgiref.simple_server import make_server

from docx import Document

from miniapp.max_auth import LaunchDataError, validate_init_data
from miniapp.max_server import CONSENT_VERSION, DOWNLOAD_TTL, SESSION_TTL, MaxApplication, QuietHandler, Settings
from miniapp.tests.test_server import sample_value
from privacy import POLICY_VERSION


TOKEN = "test-only-max-token-never-a-real-credential"
NOW = 1_800_000_000


def signed_data(user_id=123456, auth_date=NOW, **extra):
    # Construct test fixtures separately from production validation.
    pairs = {"auth_date": str(auth_date), "query_id": "test-query",
             "user": json.dumps({"id": user_id, "first_name": "Тест & пример = +"}, ensure_ascii=False), **extra}
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    check = "\n".join(key + "=" + pairs[key] for key in sorted(pairs))
    pairs["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs)


class MaxLaunchTests(unittest.TestCase):
    def test_signed_utf8_values_special_characters_and_unordered_params(self):
        raw = signed_data(start_param="demo_1")
        identity = validate_init_data("&".join(reversed(raw.split("&"))), TOKEN, now=NOW)
        self.assertEqual(identity.user_id, 123456)
        self.assertEqual(identity.auth_date, NOW)

    def test_tampered_or_missing_hash_and_wrong_bot_token_are_rejected(self):
        for raw, token in ((signed_data().replace("auth_date=1800000000", "auth_date=1800000001"), TOKEN),
                           (signed_data().split("&hash=")[0], TOKEN), (signed_data(), "wrong-token")):
            with self.subTest(raw=raw[:30]), self.assertRaises(LaunchDataError):
                validate_init_data(raw, token, now=NOW)

    def test_duplicate_keys_and_ambiguous_encoded_keys_are_rejected(self):
        for tail in ("&hash=" + "0" * 64, "&user=%7B%7D", "&%75ser=%7B%7D", "&auth_date=1800000000"):
            with self.subTest(tail=tail), self.assertRaises(LaunchDataError):
                validate_init_data(signed_data() + tail, TOKEN, now=NOW)

    def test_expired_and_future_launches_are_rejected(self):
        for date in (NOW - 301, NOW + 31):
            with self.subTest(date=date), self.assertRaises(LaunchDataError):
                validate_init_data(signed_data(auth_date=date), TOKEN, now=NOW)
        self.assertEqual(validate_init_data(signed_data(auth_date=NOW - 300), TOKEN, now=NOW).user_id, 123456)

    def test_bad_encoding_empty_large_input_and_invalid_users_are_rejected(self):
        for raw in (None, "", "x" * 17000, "%broken", "a=%FF", "no-pairs", signed_data(user_id=True),
                    signed_data(user_id="123"), signed_data(user_id=-1), signed_data(auth_date="nan")):
            with self.subTest(raw=str(raw)[:35]), self.assertRaises(LaunchDataError):
                validate_init_data(raw, TOKEN, now=NOW)


class MaxApplicationTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.app = MaxApplication(Settings("https://miniapp.example.test", TOKEN), clock=lambda: self.now)
        self.origin = self.app.settings.origin

    def tearDown(self):
        self.app.close()

    def request(self, method, path, payload=None, session=None, origin=None, host=None, raw=None, extra=None):
        body = raw if raw is not None else json.dumps(payload).encode() if payload is not None else b""
        env = {"REQUEST_METHOD": method, "PATH_INFO": path, "HTTP_HOST": host or "miniapp.example.test",
               "HTTP_ORIGIN": origin or self.origin, "CONTENT_TYPE": "application/json",
               "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body)}
        if session:
            env["HTTP_AUTHORIZATION"] = f"Bearer {session}"
        env.update(extra or {})
        result = {}

        def respond(status, headers):
            result["status"] = int(status.split()[0])
            result["headers"] = dict(headers)

        result["body"] = b"".join(self.app(env, respond))
        return result

    def auth(self, user_id=123456):
        result = self.request("POST", "/api/auth", {"init_data": signed_data(user_id, self.now)})
        self.assertEqual(result["status"], 200)
        return json.loads(result["body"])["session_token"]

    def payload(self, template_id="unpaid_allowance"):
        template = self.app.core.generator.get(template_id)
        return {"template_id": template_id, "consent": True, "consent_version": CONSENT_VERSION,
                "terms_accepted": True, "terms_version": POLICY_VERSION,
                "data": {field.name: sample_value(field) for field in template.fields}}

    def prepare(self, session, template_id="unpaid_allowance"):
        result = self.request("POST", "/api/document", self.payload(template_id), session)
        self.assertEqual(result["status"], 200)
        document = json.loads(result["body"])
        self.assertEqual(document["expires_in"], DOWNLOAD_TTL)
        self.assertTrue(document["url"].startswith(self.origin + "/api/download/"))
        return urlsplit(document["url"]).path

    def test_config_has_no_bot_or_local_token_and_bridge_is_only_in_max_html(self):
        result = self.request("GET", "/api/config")
        self.assertEqual(result["status"], 200)
        config = json.loads(result["body"])
        self.assertEqual(config["mode"], "max")
        self.assertTrue(config["test_mode"])
        self.assertNotIn(TOKEN.encode(), result["body"])
        self.assertNotIn("request_token", config)
        result = self.request("GET", "/")
        self.assertIn(b"https://st.max.ru/js/max-web-app.js", result["body"])
        self.assertIn("https://*.max.ru", result["headers"]["Content-Security-Policy"])
        self.assertNotIn("X-Frame-Options", result["headers"])
        self.assertEqual(self.request("GET", "/platform.js")["status"], 200)

    def test_all_data_endpoints_require_signed_max_session(self):
        self.assertEqual(self.request("POST", "/api/auth", {"init_data": "fake"})["status"], 401)
        self.assertEqual(self.request("GET", "/api/templates")["status"], 401)
        for path in ("/api/validate", "/api/preview", "/api/document", "/api/cancel"):
            self.assertEqual(self.request("POST", path, self.payload())["status"], 401)
        session = self.auth()
        self.assertEqual(self.request("GET", "/api/templates", session=session)["status"], 200)

    def test_four_previews_and_downloads_are_real_word_documents(self):
        session = self.auth()
        for template in self.app.core.generator.list_templates():
            with self.subTest(template=template.id):
                result = self.request("POST", "/api/preview", self.payload(template.id), session)
                self.assertEqual(result["status"], 200)
                self.assertIn("Иванова Ивана Ивановича", json.loads(result["body"])["preview"])
                path = self.prepare(session, template.id)
                # MAX's native downloader cannot attach our session header.
                downloaded = self.request("GET", path)
                self.assertEqual(downloaded["status"], 200)
                self.assertIn("filename*=UTF-8''", downloaded["headers"]["Content-Disposition"])
                doc = Document(io.BytesIO(downloaded["body"]))
                self.assertIn("Иванова Ивана Ивановича", "\n".join(p.text for p in doc.paragraphs))
                self.assertEqual(self.request("HEAD", path)["body"], b"")
                self.assertEqual(self.request("GET", path)["status"], 200)  # Native retry.

    def test_tickets_expire_and_are_physically_removed(self):
        path = self.prepare(self.auth())
        self.now += DOWNLOAD_TTL
        self.assertEqual(self.request("GET", path)["status"], 410)
        self.assertEqual(self.app.documents, {})

    def test_cancel_revokes_only_the_current_users_document(self):
        a, b = self.auth(1), self.auth(2)
        path_a, path_b = self.prepare(a), self.prepare(b)
        self.assertEqual(self.request("POST", "/api/cancel", {}, a)["status"], 200)
        self.assertEqual(self.request("GET", path_a)["status"], 410)
        self.assertEqual(self.request("GET", path_b)["status"], 200)

    def test_new_document_replaces_old_one_and_new_launch_invalidates_old_session(self):
        session = self.auth()
        path = self.prepare(session)
        new_path = self.prepare(session)
        self.assertNotEqual(path, new_path)
        self.assertEqual(self.request("GET", path)["status"], 410)
        self.auth()
        self.assertEqual(self.request("GET", "/api/templates", session=session)["status"], 401)
        self.assertEqual(self.request("GET", new_path)["status"], 410)

    def test_session_expiry_requires_reopening_from_max(self):
        session = self.auth()
        self.now += SESSION_TTL
        self.assertEqual(self.request("GET", "/api/templates", session=session)["status"], 401)
        self.assertEqual(self.app.sessions, {})

    @patch.dict("os.environ", {"SVOBOT_OPERATOR_NAME": "Тестовый оператор"})
    def test_legal_documents_can_be_read_without_max_login(self):
        for path in ("/policy", "/terms", "/consent"):
            result = self.request("GET", path)
            self.assertEqual(result["status"], 200)
            self.assertIn("text/plain", result["headers"]["Content-Type"])
            self.assertIn("Тестовый оператор".encode(), result["body"])

    def test_max_form_requires_separate_terms_acceptance(self):
        session = self.auth()
        payload = self.payload()
        payload["terms_accepted"] = False
        self.assertEqual(self.request("POST", "/api/document", payload, session)["status"], 403)
        payload["terms_accepted"] = True
        payload["terms_version"] = "old"
        self.assertEqual(self.request("POST", "/api/document", payload, session)["status"], 403)

    def test_origin_host_and_bot_files_are_protected(self):
        session = self.auth()
        self.assertEqual(self.request("POST", "/api/preview", self.payload(), session, origin="https://evil.test")["status"], 403)
        self.assertEqual(self.request("POST", "/api/auth", {}, origin="null")["status"], 403)
        self.assertEqual(self.request("GET", "/", host="evil.test")["status"], 403)
        for path in ("/token.env", "/miniapp/.env", "/bot.py", "/../token.env", "/%2e%2e/token.env"):
            self.assertEqual(self.request("GET", path)["status"], 404)

    def test_consent_and_validation_cannot_be_bypassed(self):
        session = self.auth()
        payload = self.payload()
        payload["consent"] = False
        self.assertEqual(self.request("POST", "/api/document", payload, session)["status"], 403)
        payload["consent"] = True
        payload["consent_version"] = "local-2026-11-05"
        self.assertEqual(self.request("POST", "/api/document", payload, session)["status"], 409)
        payload["consent_version"] = CONSENT_VERSION
        payload["data"]["full_name"] = "123"
        self.assertEqual(self.request("POST", "/api/document", payload, session)["status"], 422)
        self.assertEqual(self.app.documents, {})

    def test_bad_body_limits_and_methods(self):
        session = self.auth()
        for raw in (b"[]", b"{invalid", b""):
            self.assertIn(self.request("POST", "/api/preview", session=session, raw=raw)["status"], (400, 413))
        self.assertEqual(self.request("POST", "/api/preview", session=session, raw=b"{}", extra={"CONTENT_LENGTH": "65537"})["status"], 413)
        self.assertEqual(self.request("PUT", "/api/auth")["status"], 405)
        self.assertEqual(self.request("GET", "/api/download/unknown")["status"], 410)

    def test_rate_limit_and_recovery(self):
        session = self.auth()
        for _ in range(60):
            self.assertEqual(self.request("GET", "/api/templates", session=session)["status"], 200)
        self.assertEqual(self.request("GET", "/api/templates", session=session)["status"], 429)
        self.now += 60
        self.assertEqual(self.request("GET", "/api/templates", session=session)["status"], 200)

    def test_late_document_generation_does_not_restore_cancelled_document(self):
        session = self.auth()
        original = self.app.core.generator.export_docx
        generation_started, release = threading.Event(), threading.Event()
        results = []

        def slow_export(*args):
            generation_started.set()
            release.wait(timeout=5)
            return original(*args)

        with patch.object(self.app.core.generator, "export_docx", side_effect=slow_export):
            worker = threading.Thread(target=lambda: results.append(self.request("POST", "/api/document", self.payload(), session)))
            worker.start()
            try:
                self.assertTrue(generation_started.wait(timeout=5))
                self.assertEqual(self.request("POST", "/api/cancel", {}, session)["status"], 200)
            finally:
                release.set()
                worker.join(timeout=5)
        self.assertEqual(results[0]["status"], 409)
        self.assertEqual(self.app.documents, {})

    def test_no_answers_or_credentials_are_written_to_console(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            session = self.auth()
            self.prepare(session)
        self.assertEqual(output.getvalue(), "")

    def test_real_http_wsgi_login_and_document_download(self):
        server = make_server("127.0.0.1", 0, self.app, handler_class=QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def http_request(method, path, payload=None, session=None):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            headers = {"Host": "miniapp.example.test", "Origin": self.origin, "Content-Type": "application/json"}
            if session:
                headers["Authorization"] = f"Bearer {session}"
            body = json.dumps(payload).encode() if payload is not None else None
            try:
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                return response.status, response.read()
            finally:
                connection.close()

        try:
            status, body = http_request("POST", "/api/auth", {"init_data": signed_data()})
            self.assertEqual(status, 200)
            session = json.loads(body)["session_token"]
            status, body = http_request("POST", "/api/document", self.payload(), session)
            self.assertEqual(status, 200)
            status, body = http_request("GET", urlsplit(json.loads(body)["url"]).path)
            self.assertEqual(status, 200)
            self.assertTrue(Document(io.BytesIO(body)).paragraphs)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_settings_reject_http_paths_credentials_and_missing_token(self):
        for url, token in (("http://app.test", TOKEN), ("https://app.test/mini", TOKEN),
                           ("https://user:pass@app.test", TOKEN), ("https://app.test#x", TOKEN),
                           ("https://app.test", "")):
            with self.subTest(url=url), self.assertRaises(ValueError):
                Settings(url, token)


if __name__ == "__main__":
    unittest.main()
