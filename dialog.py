import copy
import time
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
from appeal_generator import AppealGenerator, ValidationError, AppealTemplate, Field
from privacy import get_consent_text, get_policy_text, get_terms_text

CONFIRM_PAYLOAD = "__confirm_generate__"
CONSENT_PAYLOAD = "__consent_yes__"
DECLINE_PAYLOAD = "__consent_no__"
POLICY_PAYLOAD = "__show_policy__"
TERMS_PAYLOAD = "__accept_terms__"
CONSENT_VIEW_PAYLOAD = "__show_consent__"
EDIT_PREFIX = "__edit_field__:"
SESSION_TTL_SECONDS = 3600
MAX_INPUT_LENGTH = 4000


@dataclass
class Session:
    state: str = "CHOOSING_ORGANIZATION"
    organization: Optional[str] = None
    template_id: Optional[str] = None
    data: Dict[str, str] = field(default_factory=dict)
    remaining_fields: List[str] = field(default_factory=list)
    history: List[Dict[str, Any]] = field(default_factory=list)
    updated: float = field(default_factory=time.time)
    terms_accepted: bool = False


@dataclass
class BotAction:
    type: str
    text: Optional[str] = None
    buttons: Optional[List[dict]] = None
    template_id: Optional[str] = None
    data: Optional[dict] = None
    show_restart: bool = True
    show_back: bool = True


class DialogManager:
    def __init__(self, generator: AppealGenerator):
        self.generator = generator
        self.sessions: Dict[int, Session] = {}
        self.consented: set = set()

    def start(self, chat_id: int) -> BotAction:
        previous = self._active_session(chat_id)
        terms_accepted = previous is not None and previous.terms_accepted
        if not terms_accepted:
            self.sessions[chat_id] = Session(state="TERMS")
            return self._terms_screen()
        if chat_id not in self.consented:
            self.sessions[chat_id] = Session(state="CONSENT", terms_accepted=True)
            return self._consent_screen()
        self.sessions[chat_id] = Session(state="CHOOSING_ORGANIZATION", terms_accepted=True)
        return self._organization_screen()

    def revoke(self, chat_id: int) -> BotAction:
        self.sessions.pop(chat_id, None)
        self.consented.discard(chat_id)
        return BotAction(
            type="send_text",
            text=("Согласие отозвано, текущая сессия бота очищена. "
                  "Переписка в MAX и скачанные файлы этим не удаляются.\n"
                  "Чтобы начать заново, нажмите кнопку ниже или отправьте /start."),
            show_back=False,
        )

    def cancel(self, chat_id: int) -> BotAction:
        self.sessions.pop(chat_id, None)
        self.consented.discard(chat_id)
        return BotAction(
            type="send_text",
            text=("Заполнение отменено, текущая сессия бота очищена. "
                  "Переписка в MAX и скачанные файлы этим не удаляются.\n"
                  "Чтобы составить новый документ, отправьте /start."),
            show_back=False,
        )

    def handle_callback(self, chat_id: int, payload: str) -> BotAction:
        session = self._active_session(chat_id)
        if session is None:
            return self.start(chat_id)
        session.updated = time.time()

        if session.state == "TERMS":
            if payload == TERMS_PAYLOAD:
                session.terms_accepted = True
                session.state = "CONSENT"
                return self._consent_screen()
            if payload == POLICY_PAYLOAD:
                return BotAction(type="send_buttons", text=get_policy_text(), buttons=[
                    {"text": "К условиям использования", "payload": "__show_terms__"}
                ], show_restart=False, show_back=False)
            if payload == DECLINE_PAYLOAD:
                self.clear(chat_id, forget_consent=True)
                return BotAction(type="send_text", text="Использование отменено. Документы доступны по /policy, /consent и /terms.", show_back=False)
            return self._terms_screen()

        if session.state == "CONSENT":
            if payload == CONSENT_PAYLOAD:
                self.consented.add(chat_id)
                session.state = "CHOOSING_ORGANIZATION"
                return self._organization_screen()
            if payload == DECLINE_PAYLOAD:
                self.clear(chat_id, forget_consent=True)
                return BotAction(
                    type="send_text",
                    text=("Согласие не дано, заполнение остановлено, текущая сессия очищена. "
                          "Переписка в MAX этим не удаляется.\n"
                          "Если передумаете, нажмите «Начать заново»."),
                    show_back=False,
                )
            if payload == POLICY_PAYLOAD:
                return self._consent_screen(show_policy=True)
            return self._consent_screen()

        if chat_id not in self.consented:
            return self.start(chat_id)

        if session.state == "CHOOSING_ORGANIZATION":
            matching = [t for t in self.generator.list_templates() if t.organization == payload]
            if not matching:
                return self._retry_step(session, "Выберите организацию одной из кнопок ниже.")
            session.history.append(self._snapshot(session))
            session.organization = payload
            session.state = "CHOOSING_TEMPLATE"
            return self._template_screen(session)

        if session.state == "CHOOSING_TEMPLATE":
            try:
                tmpl = self.generator.get(payload)
            except KeyError:
                return self._retry_step(session, "Выберите ситуацию одной из кнопок ниже.")
            if tmpl.organization != session.organization:
                return self._retry_step(session, "Выберите ситуацию для выбранной организации.")
            session.history.append(self._snapshot(session))
            session.template_id = payload
            session.state = "COLLECTING"
            session.remaining_fields = list(tmpl.field_names)
            action = self._ask_next_field(session, tmpl)
            if tmpl.submission_info:
                action.text = f"{tmpl.submission_info.strip()}\n\n{action.text}"
            return action

        if session.state == "COLLECTING":
            tmpl = self.generator.get(session.template_id)
            current_field = tmpl.get_field(session.remaining_fields[0])
            if current_field.type != "choice":
                return self._retry_step(session, "Пожалуйста, ответьте текстом на вопрос ниже.")
            if payload not in (current_field.options or []):
                return self._ask_next_field(session, tmpl)
            return self._advance(session, tmpl, current_field, payload)

        if session.state == "CONFIRMING":
            if payload == CONFIRM_PAYLOAD:
                session.history.append(self._snapshot(session))
                session.state = "DONE"
                return BotAction(
                    type="send_document",
                    template_id=session.template_id,
                    data=dict(session.data),
                    text=("Черновик готов. Перед подачей проверьте его и заполните места "
                          "в квадратных скобках прямо в скачанном Word."),
                    show_back=False,
                )
            if payload.startswith(EDIT_PREFIX):
                field_name = payload[len(EDIT_PREFIX):]
                tmpl = self.generator.get(session.template_id)
                if field_name not in tmpl.field_names:
                    return self._confirmation_screen(session)
                session.history.append(self._snapshot(session))
                session.state = "COLLECTING"
                session.remaining_fields = [field_name]
                return self._ask_next_field(session, tmpl, editing=True)
            return self._confirmation_screen(session)

        return self.start(chat_id)

    def handle_text(self, chat_id: int, text: str) -> BotAction:
        session = self._active_session(chat_id)
        if session is None:
            return self.start(chat_id)
        session.updated = time.time()

        if len(text) > MAX_INPUT_LENGTH:
            return self._retry_step(session, "Сообщение слишком длинное. Сократите ответ и отправьте снова.")

        if session.state in ("TERMS", "CONSENT", "CHOOSING_ORGANIZATION", "CHOOSING_TEMPLATE"):
            if session.state not in ("TERMS", "CONSENT") and chat_id not in self.consented:
                return self.start(chat_id)
            return self._retry_step(session, "Пожалуйста, выберите один из вариантов кнопкой ниже.")

        if chat_id not in self.consented:
            return self.start(chat_id)

        if session.state == "CONFIRMING":
            return self._retry_step(session, "Проверьте ответы и выберите действие кнопкой ниже.")

        if session.state != "COLLECTING":
            return self.start(chat_id)

        tmpl = self.generator.get(session.template_id)
        current_field = tmpl.get_field(session.remaining_fields[0])

        if current_field.type == "choice":
            return self._retry_step(session, "Пожалуйста, выберите один из вариантов кнопкой ниже.")

        try:
            value = current_field.validate(text)
        except ValidationError as e:
            return self._retry_step(session, str(e))

        return self._advance(session, tmpl, current_field, value)

    def handle_back(self, chat_id: int) -> BotAction:
        session = self._active_session(chat_id)
        if session is None or not session.history:
            return self.start(chat_id)

        session.updated = time.time()
        snap = session.history.pop()
        self._restore(session, snap)
        return self._render_current_step(session)

    def clear(self, chat_id: int, forget_consent: bool = False):
        self.sessions.pop(chat_id, None)
        if forget_consent:
            self.consented.discard(chat_id)

    def checkpoint(self, chat_id: int):
        """Создаёт только оперативную копию состояния для отката после сбоя."""
        return copy.deepcopy(self._active_session(chat_id)), chat_id in self.consented

    def restore_checkpoint(self, chat_id: int, checkpoint):
        session, was_consented = checkpoint
        if session is not None and time.time() - session.updated >= SESSION_TTL_SECONDS:
            self.clear(chat_id, forget_consent=True)
            return
        if session is None:
            self.sessions.pop(chat_id, None)
        else:
            self.sessions[chat_id] = session
        if was_consented:
            self.consented.add(chat_id)
        else:
            self.consented.discard(chat_id)

    def purge_expired(self, max_age: float = SESSION_TTL_SECONDS) -> List[int]:
        now = time.time()
        expired = [cid for cid, s in self.sessions.items() if now - s.updated >= max_age]
        for cid in expired:
            del self.sessions[cid]
            self.consented.discard(cid)
        return expired

    def _active_session(self, chat_id: int) -> Optional[Session]:
        session = self.sessions.get(chat_id)
        if session is not None and time.time() - session.updated >= SESSION_TTL_SECONDS:
            self.clear(chat_id, forget_consent=True)
            return None
        return session

    def _retry_step(self, session: Session, message: str) -> BotAction:
        action = self._render_current_step(session)
        action.text = f"{message}\n\n{action.text}"
        return action

    def _advance(self, session: Session, tmpl: AppealTemplate, f: Field, value: str) -> BotAction:
        session.history.append(self._snapshot(session))
        session.data[f.name] = value
        session.remaining_fields.pop(0)

        if session.remaining_fields:
            return self._ask_next_field(session, tmpl)

        session.state = "CONFIRMING"
        return self._confirmation_screen(session)

    def _render_current_step(self, session: Session) -> BotAction:
        if session.state == "TERMS":
            return self._terms_screen()
        if session.state == "CONSENT":
            return self._consent_screen()
        if session.state == "CHOOSING_ORGANIZATION":
            return self._organization_screen()
        if session.state == "CHOOSING_TEMPLATE":
            return self._template_screen(session)
        if session.state == "COLLECTING":
            tmpl = self.generator.get(session.template_id)
            return self._ask_next_field(session, tmpl)
        if session.state == "CONFIRMING":
            return self._confirmation_screen(session)
        return self._organization_screen()

    def _consent_screen(self, show_policy: bool = False) -> BotAction:
        if show_policy:
            return BotAction(type="send_buttons", text=get_policy_text(), buttons=[
                {"text": "К отдельному согласию", "payload": CONSENT_VIEW_PAYLOAD}
            ], show_restart=False, show_back=False)
        else:
            text = get_consent_text()
            buttons = [{"text": "📄 Политика обработки данных", "payload": POLICY_PAYLOAD}]
        buttons += [
            {"text": "✅ Согласен на обработку", "payload": CONSENT_PAYLOAD},
            {"text": "❌ Не согласен", "payload": DECLINE_PAYLOAD},
        ]
        return BotAction(type="send_buttons", text=text, buttons=buttons,
                         show_restart=False, show_back=False)

    def _terms_screen(self) -> BotAction:
        return BotAction(type="send_buttons", text=get_terms_text(), buttons=[
            {"text": "Принять условия использования", "payload": TERMS_PAYLOAD},
            {"text": "Политика обработки данных", "payload": POLICY_PAYLOAD},
            {"text": "Отказаться", "payload": DECLINE_PAYLOAD},
        ], show_restart=False, show_back=False)

    def _organization_screen(self) -> BotAction:
        organizations = sorted({t.organization for t in self.generator.list_templates()})
        buttons = [{"text": org, "payload": org} for org in organizations]
        return BotAction(
            type="send_buttons",
            text=("Этот бот помогает составить черновик официального обращения.\n"
                  "Ответы не сохраняются в базе данных и удаляются после создания документа."
                  "\n\nКуда вы хотите обратиться?"),
            buttons=buttons,
            show_restart=False,
            show_back=False,
        )

    def _template_screen(self, session: Session) -> BotAction:
        matching = [t for t in self.generator.list_templates() if t.organization == session.organization]
        buttons = [{"text": t.title, "payload": t.id} for t in matching]
        return BotAction(type="send_buttons", text="С какой ситуацией вам нужна помощь?", buttons=buttons)

    def _confirmation_screen(self, session: Session) -> BotAction:
        tmpl = self.generator.get(session.template_id)
        lines = ["Проверьте, всё ли верно:\n"]
        for f in tmpl.fields:
            label = f.prompt.split("(")[0].rstrip(": ").strip()
            lines.append(f"• {label}: {session.data.get(f.name, '')}")
        lines.append("\nОставшиеся сведения внесите в Word после скачивания.")

        edit_buttons = []
        for f in tmpl.fields:
            label = f.prompt.split("(")[0].rstrip(": ").strip()
            edit_buttons.append({
                "text": f"✏️ {label[:70]}",
                "payload": f"{EDIT_PREFIX}{f.name}",
            })

        return BotAction(
            type="send_buttons",
            text="\n".join(lines),
            buttons=(
                [{"text": "✅ Всё верно, сформировать документ", "payload": CONFIRM_PAYLOAD}]
                + edit_buttons
            ),
        )

    @staticmethod
    def _ask_next_field(
        session: Session, tmpl: AppealTemplate, editing: bool = False
    ) -> BotAction:
        f = tmpl.get_field(session.remaining_fields[0])
        if editing or f.name in session.data:
            prefix = "Изменение ответа"
        else:
            step = len(tmpl.fields) - len(session.remaining_fields) + 1
            prefix = f"Шаг {step} из {len(tmpl.fields)}"
        text = f"{prefix}\n\n{f.prompt}"
        if f.type == "choice":
            buttons = [{"text": opt, "payload": opt} for opt in f.options]
            return BotAction(type="send_buttons", text=text, buttons=buttons)
        return BotAction(type="send_text", text=text)

    @staticmethod
    def _snapshot(session: Session) -> Dict[str, Any]:
        return {
            "state": session.state,
            "organization": session.organization,
            "template_id": session.template_id,
            "data": dict(session.data),
            "remaining_fields": list(session.remaining_fields),
        }

    @staticmethod
    def _restore(session: Session, snap: Dict[str, Any]):
        session.state = snap["state"]
        session.organization = snap["organization"]
        session.template_id = snap["template_id"]
        session.data = snap["data"]
        session.remaining_fields = snap["remaining_fields"]
