"""Separate WSGI service for a MAX test deployment; does not run the bot."""

import argparse
import io
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit
from wsgiref.simple_server import WSGIRequestHandler, make_server

from dotenv import load_dotenv

from miniapp.max_auth import LaunchDataError, validate_init_data
from miniapp.server import ApiError, MAX_BODY_BYTES, MiniApp, ROOT, STATIC_DIR
from privacy import POLICY_VERSION, get_policy_text, get_terms_text, get_demo_confirmation


CONSENT_VERSION = "max-test-2026-12-10-legal"
SESSION_TTL = 3600
DOWNLOAD_TTL = 120
MAX_PRIVACY = (
    "Тестовая версия «Ветеран.Помощник» в MAX для ветеранов СВО и их семей. "
    "Используйте только вымышленные сведения: версия предназначена для проверки интеграции.\n\n"
    "MAX передаёт подписанные данные запуска. Сервер проверяет подпись и время, "
    "а затем хранит идентификатор пользователя и ключ сессии в памяти не более часа. "
    "Имя, фотография и остальные сведения профиля не сохраняются.\n\n"
    "Ответы формы передаются по HTTPS серверу приложения для проверки и создания Word. "
    "Они не записываются приложением в базу, журнал или файлы на диске. "
    "Оператор сервера должен отдельно отключить запись тел запросов и ссылок скачивания "
    "в инфраструктурных журналах.\n\n"
    "Документ временно хранится в оперативной памяти сервера. Секретная ссылка "
    "доступна не более двух минут; любой, у кого есть эта ссылка, может скачать файл "
    "до её истечения. Не передавайте ссылку другим людям. При отмене приложение "
    "запрашивает удаление подготовленного документа. Просроченные записи удаляются "
    "при обращении и фоново с интервалом до 15 секунд.\n\n"
    "Ответы очищаются из формы после начала скачивания, отмены, закрытия страницы "
    "или часа бездействия. Скачанный Word остаётся на устройстве пользователя. "
    "Приложение не отправляет обращения в ведомства и не публикует документы в чат.\n\n"
    "Это черновик. Перед подачей проверьте сведения, формулировки и применимость "
    "правовых оснований. Для работы с реальными персональными данными необходим "
    "отдельный порядок обработки и документы оператора."
)


@dataclass(frozen=True)
class Settings:
    public_url: str
    bot_token: str = field(repr=False)

    def __post_init__(self):
        url = urlsplit(self.public_url)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.path not in ("", "/") or url.query or url.fragment
                or not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]+)?", url.netloc)):
            raise ValueError("MAX_MINIAPP_PUBLIC_URL must be an HTTPS origin, e.g. https://app.example.ru")
        try:
            url.port
        except ValueError:
            raise ValueError("Invalid HTTPS port") from None
        if not self.bot_token.strip():
            raise ValueError("Set MAX_MINIAPP_BOT_TOKEN for the bot used to open this app")

    @property
    def origin(self):
        return self.public_url.rstrip("/")

    @classmethod
    def from_env(cls):
        # This dedicated file is optional; the working bot's token.env is never loaded.
        load_dotenv(ROOT / "miniapp" / ".env", override=False)
        return cls(os.environ.get("MAX_MINIAPP_PUBLIC_URL", "").strip(),
                   os.environ.get("MAX_MINIAPP_BOT_TOKEN", "").strip())


class MaxApplication:
    def __init__(self, settings, *, clock=time.time):
        self.settings = settings
        self.clock = clock
        self.core = MiniApp()
        self.lock = threading.RLock()
        self.sessions = {}
        self.documents = {}
        self._stopped = threading.Event()
        self._janitor = threading.Thread(target=self._cleanup, daemon=True)
        self._janitor.start()

    def close(self):
        self._stopped.set()
        self._janitor.join(timeout=2)
        with self.lock:
            self.sessions.clear()
            self.documents.clear()

    def _cleanup(self):
        while not self._stopped.wait(15):
            with self.lock:
                self._purge()

    def _purge(self):
        now = self.clock()
        self.sessions = {key: value for key, value in self.sessions.items() if value["expires"] > now}
        self.documents = {key: value for key, value in self.documents.items()
                          if value["expires"] > now and value["session"] in self.sessions}

    def _session(self, environ):
        authorization = environ.get("HTTP_AUTHORIZATION", "")
        token = authorization[7:] if authorization.startswith("Bearer ") else ""
        with self.lock:
            self._purge()
            session = self.sessions.get(token)
            if not session:
                raise ApiError(401, "Сессия завершена. Закройте приложение и откройте его из MAX заново.")
            now = self.clock()
            if now - session["window"] >= 60:
                session["window"], session["requests"] = now, 0
            session["requests"] += 1
            if session["requests"] > 60:
                raise ApiError(429, "Слишком много запросов. Подождите минуту.")
            return token, session["user_id"], session["revision"]

    def _read_json(self, environ):
        if environ.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/json":
            raise ApiError(415, "Ожидается JSON.")
        try:
            length = int(environ.get("CONTENT_LENGTH", "0"))
        except ValueError:
            raise ApiError(400, "Неверный размер запроса.") from None
        if not 0 < length <= MAX_BODY_BYTES:
            raise ApiError(413, "Слишком большой или пустой запрос.")
        raw = environ["wsgi.input"].read(length)
        if len(raw) != length:
            raise ApiError(400, "Запрос получен не полностью.")
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise ApiError(400, "Некорректный JSON.") from None
        if not isinstance(payload, dict):
            raise ApiError(400, "Ожидается объект JSON.")
        return payload

    def _json(self, payload):
        return json.dumps(payload, ensure_ascii=True).encode("utf-8"), "application/json; charset=utf-8", []

    def _validate(self, payload, require_all):
        if payload.get("consent") is not True:
            raise ApiError(403, "Подтвердите условия тестирования перед заполнением.")
        if payload.get("consent_version") != CONSENT_VERSION:
            raise ApiError(409, "Условия изменились. Обновите страницу и начните заново.")
        # Share field validation and document text with the unchanged bot/local app.
        from miniapp.server import CONSENT_VERSION as LOCAL_VERSION
        return self.core.validate({**payload, "consent_version": LOCAL_VERSION}, require_all)

    def _route(self, environ):
        method, path = environ["REQUEST_METHOD"], environ.get("PATH_INFO", "/")
        with self.lock:
            self._purge()
        if method in ("GET", "HEAD"):
            if path == "/api/config":
                return self._json({"mode": "max", "test_mode": True,
                                   "consent_version": CONSENT_VERSION, "privacy": MAX_PRIVACY,
                                   "download_ttl": DOWNLOAD_TTL,
                                   "policy": get_policy_text(), "terms": get_terms_text(),
                                   "terms_version": POLICY_VERSION, "consent": get_demo_confirmation("max")})
            if path in ("/policy", "/terms", "/consent"):
                text = {"/policy": get_policy_text, "/terms": get_terms_text,
                        "/consent": lambda: get_demo_confirmation("max")}[path]()
                return text.encode("utf-8"), "text/plain; charset=utf-8", []
            if path == "/api/health":
                return self._json({"status": "ok", "mode": "max"})
            if path.startswith("/api/download/"):
                ticket = path.removeprefix("/api/download/")
                with self.lock:
                    document = self.documents.get(ticket)
                    if not document:
                        raise ApiError(410, "Срок ссылки истёк. Подготовьте документ ещё раз.")
                    return document["body"], "application/vnd.openxmlformats-officedocument.wordprocessingml.document", [
                        ("Content-Disposition", "attachment; filename=appeal.docx; filename*=UTF-8''" + quote(document["name"], safe=""))]
            if path == "/api/templates":
                self._session(environ)
                return self._json({"templates": self.core.templates()})
            assets = {"/": ("index.html", "text/html; charset=utf-8"),
                      "/index.html": ("index.html", "text/html; charset=utf-8"),
                      "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                      "/platform.js": ("platform.js", "text/javascript; charset=utf-8"),
                      "/styles.css": ("styles.css", "text/css; charset=utf-8"),
                      "/logo.png": ("logo.png", "image/png"), "/favicon.ico": ("logo.png", "image/png")}
            if path not in assets:
                raise ApiError(404, "Страница не найдена.")
            name, content_type = assets[path]
            body = (STATIC_DIR / name).read_bytes()
            if name == "index.html":
                body = body.replace(b'  <script src="/platform.js"',
                                    b'  <script src="https://st.max.ru/js/max-web-app.js" defer></script>\n  <script src="/platform.js"')
            return body, content_type, []
        if method != "POST":
            raise ApiError(405, "Метод не поддерживается.")
        if environ.get("HTTP_ORIGIN") != self.settings.origin:
            raise ApiError(403, "Откройте приложение из MAX по настроенному HTTPS-адресу.")
        if path == "/api/auth":
            payload = self._read_json(environ)
            try:
                identity = validate_init_data(payload.get("init_data"), self.settings.bot_token, now=self.clock())
            except LaunchDataError as error:
                raise ApiError(401, str(error)) from None
            token = secrets.token_urlsafe(32)
            with self.lock:
                # Repeated launches do not create unbounded per-user sessions.
                old = [key for key, value in self.sessions.items() if value["user_id"] == identity.user_id]
                for key in old:
                    del self.sessions[key]
                self._purge()
                if len(self.sessions) >= 512:
                    raise ApiError(503, "Приложение занято. Попробуйте позднее.")
                self.sessions[token] = {"user_id": identity.user_id, "expires": self.clock() + SESSION_TTL,
                                        "window": self.clock(), "requests": 0, "revision": 0}
            return self._json({"session_token": token, "expires_in": SESSION_TTL})
        token, user_id, revision = self._session(environ)
        payload = self._read_json(environ)
        if path == "/api/cancel":
            with self.lock:
                if token in self.sessions:
                    self.sessions[token]["revision"] += 1
                self.documents = {key: value for key, value in self.documents.items() if value["session"] != token}
            return self._json({"status": "cleared"})
        if path not in ("/api/validate", "/api/preview", "/api/document"):
            raise ApiError(404, "Такой метод не найден.")
        template, data = self._validate(payload, path != "/api/validate")
        if path == "/api/validate":
            return self._json({"data": data})
        if path == "/api/preview":
            return self._json({"data": data, "preview": self.core.generator.preview(template.id, data)})
        output = io.BytesIO()
        self.core.generator.export_docx(template.id, data, output)
        ticket, name = secrets.token_urlsafe(32), f"{template.title[:80]}.docx"
        with self.lock:
            self._purge()
            if token not in self.sessions:
                raise ApiError(401, "Сессия завершена. Откройте приложение заново.")
            if self.sessions[token]["revision"] != revision:
                raise ApiError(409, "Подготовка документа отменена.")
            self.documents = {key: value for key, value in self.documents.items() if value["user_id"] != user_id}
            body = output.getvalue()
            if len(self.documents) >= 128 or sum(len(doc["body"]) for doc in self.documents.values()) + len(body) > 16_777_216:
                raise ApiError(503, "Приложение занято. Попробуйте позднее.")
            self.documents[ticket] = {"body": body, "name": name, "expires": self.clock() + DOWNLOAD_TTL,
                                      "session": token, "user_id": user_id}
        return self._json({"url": f"{self.settings.origin}/api/download/{ticket}", "filename": name,
                           "expires_in": DOWNLOAD_TTL})

    def __call__(self, environ, start_response):
        status = 200
        try:
            if environ.get("HTTP_HOST") != urlsplit(self.settings.origin).netloc:
                raise ApiError(403, "Неверный адрес приложения.")
            body, content_type, extra = self._route(environ)
        except ApiError as error:
            status = error.status
            body, content_type, extra = self._json({"error": error.message, "fields": error.fields})
        except Exception:
            status = 500
            body, content_type, extra = self._json({"error": "Не удалось обработать запрос. Повторите попытку."})
        from http import HTTPStatus
        headers = [("Content-Type", content_type), ("Content-Length", str(len(body))),
                   ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                   ("Referrer-Policy", "no-referrer"), ("Strict-Transport-Security", "max-age=31536000"),
                   ("Content-Security-Policy", "default-src 'self'; script-src 'self' https://st.max.ru; "
                    "style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                    "base-uri 'none'; frame-ancestors https://max.ru https://*.max.ru; form-action 'self'")]
        start_response(f"{status} {HTTPStatus(status).phrase}", headers + extra)
        return [b"" if environ.get("REQUEST_METHOD") == "HEAD" else body]


def create_app():
    return MaxApplication(Settings.from_env())


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description="MAX test mini-app (separate from the chatbot)")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    try:
        app = create_app()
    except ValueError as error:
        print(f"Configuration error: {error}")
        print("See miniapp/MAX_SETUP.md. The working bot was not started or changed.")
        return 1
    try:
        with make_server("127.0.0.1", args.port, app, handler_class=QuietHandler) as server:
            print(f"MAX test backend: http://127.0.0.1:{args.port}/ (loopback only)", flush=True)
            print(f"Configure HTTPS reverse proxy for {app.settings.origin}", flush=True)
            print("Press Ctrl+C to stop. The chatbot runs separately.", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
