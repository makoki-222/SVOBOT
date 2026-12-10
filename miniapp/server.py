"""Local-only development server. Does not import bot, config or MAX API."""

import argparse
import hmac
import io
import json
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlsplit

from appeal_generator import AppealGenerator, ValidationError
from privacy import POLICY_VERSION, get_policy_text, get_terms_text, get_demo_confirmation


ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_PORT = 8765
MAX_BODY_BYTES = 65_536
CONSENT_VERSION = "local-2026-12-10-legal"
LOCAL_PRIVACY = (
    "Это локальный прототип «Ветеран.Помощник» для помощи ветеранам СВО и их семьям. "
    "Для проверки используйте вымышленные данные.\n\n"
    "Цель обработки — проверить ответы и сформировать выбранное обращение Word. "
    "Состав сведений зависит от шаблона и может включать ФИО, адрес, телефон, "
    "реквизиты документов и сведения о ребёнке.\n\n"
    "Ответы хранятся в памяти открытой страницы. При проверке и создании документа "
    "они передаются локальному серверу на этом компьютере. Сервер не сохраняет "
    "ответы в базу данных, журнал или временные файлы. MAX и внешние сервисы "
    "в этой версии не используются.\n\n"
    "При отмене, успешном формировании документа, перезагрузке страницы или "
    "после часа бездействия ответы очищаются из интерфейса. Скачанный Word "
    "остаётся на вашем компьютере, пока вы самостоятельно его не удалите.\n\n"
    "Приложение формирует черновик. Перед подачей проверьте данные, формулировки "
    "и применимость правовых оснований."
)


class ApiError(Exception):
    def __init__(self, status, message, fields=None):
        self.status = status
        self.message = message
        self.fields = fields or {}


class MiniApp:
    def __init__(self, templates_path=None):
        self.generator = AppealGenerator(str(templates_path or ROOT / "appeal_templates.yaml"))
        self.request_token = secrets.token_urlsafe(32)

    def templates(self):
        return [
            {
                "id": template.id,
                "title": template.title,
                "organization": template.organization,
                "submission_info": template.submission_info,
                "fields": [
                    {
                        "name": field.name,
                        "prompt": field.prompt,
                        "type": field.type,
                        "options": field.options or [],
                        "max_length": 300 if field.type == "text" else 4000,
                    }
                    for field in template.fields
                ],
            }
            for template in self.generator.list_templates()
        ]

    def validate(self, payload, require_all=False):
        if payload.get("terms_accepted") is not True or payload.get("terms_version") != POLICY_VERSION:
            raise ApiError(403, "Отдельно примите действующие условия использования.")
        if payload.get("consent") is not True:
            raise ApiError(403, "Для заполнения нужно согласиться с условиями локальной обработки.")
        if payload.get("consent_version") != CONSENT_VERSION:
            raise ApiError(409, "Условия изменились. Обновите страницу и начните заново.")
        template_id = payload.get("template_id")
        if not isinstance(template_id, str):
            raise ApiError(400, "Выберите тип обращения.")
        try:
            template = self.generator.get(template_id)
        except KeyError:
            raise ApiError(404, "Такой шаблон обращения не найден.") from None
        data = payload.get("data")
        if not isinstance(data, dict) or any(key not in template.field_names for key in data):
            raise ApiError(400, "Форма содержит неизвестные поля или неверный формат данных.")
        normalized, errors = {}, {}
        for field in template.fields:
            if field.name not in data and not require_all:
                continue
            raw = data.get(field.name, "")
            if not isinstance(raw, str):
                errors[field.name] = "Введите ответ текстом."
                continue
            try:
                normalized[field.name] = field.validate(raw)
            except ValidationError as error:
                errors[field.name] = str(error)
        if errors:
            raise ApiError(422, "Проверьте выделенные поля.", errors)
        return template, normalized


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port=DEFAULT_PORT, app=None):
        self.app = app or MiniApp()
        super().__init__(("127.0.0.1", port), LocalHandler)
        actual_port = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{actual_port}", f"localhost:{actual_port}"}
        self.allowed_origins = {f"http://{host}" for host in self.allowed_hosts}


class LocalHandler(BaseHTTPRequestHandler):
    server_version = "VeteranHelperLocal"
    sys_version = ""

    def log_message(self, format, *args):
        # Request bodies, query strings and user answers are never logged.
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def _send(self, status, data, content_type="application/json; charset=utf-8", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        if self.close_connection:
            self.send_header("Connection", "close")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload, ensure_ascii=True).encode("utf-8"))

    def _check_host(self):
        if self.headers.get("Host") not in self.server.allowed_hosts:
            raise ApiError(403, "Сервер доступен только по локальному адресу.")

    def do_GET(self):
        try:
            self._check_host()
            path = urlsplit(self.path).path
            if path == "/api/config":
                self._json(200, {
                    "mode": "local",
                    "request_token": self.server.app.request_token,
                    "consent_version": CONSENT_VERSION,
                    "privacy": LOCAL_PRIVACY,
                    "policy": get_policy_text(),
                    "terms": get_terms_text(),
                    "terms_version": POLICY_VERSION,
                    "consent": get_demo_confirmation("local"),
                })
            elif path in ("/policy", "/terms", "/consent"):
                text = {"/policy": get_policy_text, "/terms": get_terms_text,
                        "/consent": lambda: get_demo_confirmation("local")}[path]()
                self._send(200, text.encode("utf-8"), "text/plain; charset=utf-8")
            elif path == "/api/templates":
                self._json(200, {"templates": self.server.app.templates()})
            elif path == "/api/health":
                self._json(200, {"status": "ok", "mode": "local"})
            else:
                assets = {
                    "/": ("index.html", "text/html; charset=utf-8"),
                    "/index.html": ("index.html", "text/html; charset=utf-8"),
                    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                    "/platform.js": ("platform.js", "text/javascript; charset=utf-8"),
                    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
                    "/logo.png": ("logo.png", "image/png"),
                    "/favicon.ico": ("logo.png", "image/png"),
                }
                if path not in assets:
                    raise ApiError(404, "Страница не найдена.")
                name, content_type = assets[path]
                self._send(200, (STATIC_DIR / name).read_bytes(), content_type)
        except ApiError as error:
            self._json(error.status, {"error": error.message})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        self.close_connection = True
        try:
            self._check_host()
            if self.headers.get("Origin") not in self.server.allowed_origins:
                raise ApiError(403, "Откройте приложение по его локальному адресу.")
            supplied_token = self.headers.get("X-Local-Token", "")
            if not hmac.compare_digest(supplied_token, self.server.app.request_token):
                raise ApiError(403, "Сервер перезапущен. Обновите страницу.")
            if self.headers.get_content_type() != "application/json":
                raise ApiError(415, "Ожидается JSON.")
            if self.headers.get("Transfer-Encoding"):
                raise ApiError(400, "Неверный формат запроса.")
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ApiError(400, "Неверный размер запроса.") from None
            if not 0 < length <= MAX_BODY_BYTES:
                raise ApiError(413, "Слишком большой или пустой запрос.")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ApiError(400, "Запрос получен не полностью.")
            try:
                payload = json.loads(raw)
            except (UnicodeError, ValueError):
                raise ApiError(400, "Некорректный JSON.") from None
            if not isinstance(payload, dict):
                raise ApiError(400, "Ожидается объект JSON.")
            path = urlsplit(self.path).path
            if path not in ("/api/validate", "/api/preview", "/api/document"):
                raise ApiError(404, "Такой метод не найден.")
            template, data = self.server.app.validate(payload, require_all=path != "/api/validate")
            if path == "/api/validate":
                self._json(200, {"data": data})
            elif path == "/api/preview":
                preview = self.server.app.generator.preview(template.id, data)
                self._json(200, {"data": data, "preview": preview})
            else:
                output = io.BytesIO()
                self.server.app.generator.export_docx(template.id, data, output)
                filename = quote(f"{template.title[:80]}.docx", safe="")
                self._send(200, output.getvalue(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    {"Content-Disposition": f"attachment; filename=appeal.docx; filename*=UTF-8''{filename}"},
                )
        except ApiError as error:
            self._json(error.status, {"error": error.message, "fields": error.fields})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self._json(500, {"error": "Не удалось сформировать ответ. Проверьте данные и повторите попытку."})


def main():
    parser = argparse.ArgumentParser(description="Local Veteran.Pomoshnik mini-app")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--open-browser", action="store_true")
    args = parser.parse_args()
    try:
        server = LocalServer(args.port)
    except OSError as error:
        print(f"Cannot start local server: {type(error).__name__}. Try --port 8766.")
        return 1
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Veteran.Pomoshnik local mini-app: {url}", flush=True)
    print("Press Ctrl+C to stop. The MAX bot runs separately.", flush=True)
    if args.open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
