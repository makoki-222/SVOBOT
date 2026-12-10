import os
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from config import TEMPLATES_PATH, validate_config
from max_api import MaxBotClient


class ConfigurationTests(unittest.TestCase):
    def test_configuration_is_valid(self):
        with patch("config.MAX_BOT_TOKEN", "test-token"), patch.dict(os.environ, {"MAX_API_BASE_URL": "https://api.example.test"}):
            validate_config()
        self.assertTrue(TEMPLATES_PATH.endswith("appeal_templates.yaml"))

    def test_https_api_address_is_required(self):
        with patch("config.MAX_BOT_TOKEN", "test-token"), patch.dict(os.environ, {"MAX_API_BASE_URL": ""}):
            with self.assertRaises(RuntimeError):
                validate_config()

    def test_long_polling_reads_one_update_at_a_time(self):
        client = MaxBotClient("test-token")
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"updates": [], "marker": 10}
        response.raise_for_status.return_value = None
        client.session.get = Mock(return_value=response)

        result = client.get_updates(marker=9, timeout=1)

        self.assertEqual(result["marker"], 10)
        params = client.session.get.call_args.kwargs["params"]
        self.assertEqual(params["limit"], 1)
        self.assertEqual(params["marker"], 9)

    def test_document_upload_accepts_a_stream_or_an_existing_path(self):
        client = MaxBotClient("test-token")
        client._request = Mock()
        client._request.return_value.json.return_value = {"url": "https://upload.example.test/"}

        def verify_upload(url, *, headers, files, timeout):
            self.assertEqual(url, "https://upload.example.test/")
            self.assertEqual(files["data"][0], "Черновик.docx")
            self.assertEqual(files["data"][1].read(), b"document")
            response = Mock(status_code=200)
            response.json.return_value = {"token": "test-upload"}
            return response

        with TemporaryDirectory() as folder, patch("max_api.requests.post", side_effect=verify_upload):
            path = Path(folder) / "test.docx"
            path.write_bytes(b"document")
            with BytesIO(b"document") as stream:
                client.send_document(123, stream, "Черновик.docx")
                self.assertFalse(stream.closed)
            client.send_document(123, file_path=path, filename="Черновик.docx")
        self.assertEqual(client._request.call_count, 4)
        self.assertEqual(client._request.call_args.kwargs["json"]["attachments"][0]["payload"],
                         {"token": "test-upload"})


if __name__ == "__main__":
    unittest.main()
