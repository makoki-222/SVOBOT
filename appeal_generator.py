import re
from dataclasses import dataclass
from datetime import datetime
from typing import List, Dict, Optional
import yaml
from jinja2 import Template
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH

MAX_FIELD_LENGTH = 4000
INVALID_XML_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


class ValidationError(ValueError):
    """Ответ пользователя не прошёл проверку."""


def validate_xml_text(value: str):
    if INVALID_XML_CHARACTERS.search(value):
        raise ValidationError(
            "В ответе есть недопустимый символ. Удалите его или введите ответ вручную."
        )


@dataclass
class Field:
    name: str
    prompt: str
    type: str = "text"
    options: Optional[List[str]] = None

    def __post_init__(self):
        if not callable(getattr(self, f"_check_{self.type}", None)):
            raise ValueError(f"Неизвестный тип поля '{self.type}' в поле '{self.name}'")
        if self.type == "choice" and not self.options:
            raise ValueError(f"Для поля '{self.name}' не заданы варианты выбора")

    def validate(self, raw: str) -> str:
        validate_xml_text(raw)
        value = raw.strip()
        if not value:
            raise ValidationError("Поле не может быть пустым. Попробуйте ещё раз.")
        if len(value) > MAX_FIELD_LENGTH:
            raise ValidationError(f"Слишком длинный ответ, уложитесь в {MAX_FIELD_LENGTH} символов.")

        return getattr(self, f"_check_{self.type}")(value)

    def _check_choice(self, value: str) -> str:
        if value not in self.options:
            raise ValidationError("Выберите один из предложенных вариантов.")
        return value

    @staticmethod
    def _check_multiline_text(value: str) -> str:
        return value

    @staticmethod
    def _check_text(value: str) -> str:
        if len(value) > 300:
            raise ValidationError("Слишком длинный ответ, уложитесь в 300 символов.")
        return value

    @staticmethod
    def _check_long_text(value: str) -> str:
        if len(value) < 20:
            raise ValidationError(
                "Опишите ситуацию подробнее — минимум несколько предложений."
            )
        return value

    @staticmethod
    def _check_date(value: str) -> str:
        try:
            parsed = datetime.strptime(value, "%d.%m.%Y")
        except ValueError:
            raise ValidationError(
                "Дата должна быть в формате ДД.ММ.ГГГГ, например 15.03.2025."
            )
        if parsed > datetime.now():
            raise ValidationError("Дата не может быть в будущем.")
        if parsed.year < 1900:
            raise ValidationError("Проверьте год: он слишком ранний.")
        return parsed.strftime("%d.%m.%Y")

    @staticmethod
    def _check_fio(value: str) -> str:
        words = value.split()
        pattern = re.compile(r"[A-Za-zА-Яа-яЁё]+(-[A-Za-zА-Яа-яЁё]+)*")
        if not 2 <= len(words) <= 4 or not all(pattern.fullmatch(w) for w in words):
            raise ValidationError(
                "Укажите ФИО полностью и только буквами, например: Иванова Ивана Ивановича."
            )
        return " ".join(w.title() for w in words)

    @staticmethod
    def _check_phone(value: str) -> str:
        hint = "Введите телефон цифрами, например: +7 900 123-45-67."
        if not re.fullmatch(r"[\d\s()+\-]+", value):
            raise ValidationError(hint)
        digits = re.sub(r"\D", "", value)
        if value.startswith("+"):
            if len(digits) != 11 or digits[0] != "7":
                raise ValidationError(hint)
            digits = digits[1:]
        elif len(digits) == 11 and digits[0] in "78":
            digits = digits[1:]
        if len(digits) != 10:
            raise ValidationError(hint)
        return f"+7 ({digits[:3]}) {digits[3:6]}-{digits[6:8]}-{digits[8:]}"

    @staticmethod
    def _check_passport_series(value: str) -> str:
        digits = value.replace(" ", "")
        if not re.fullmatch(r"\d{4}", digits):
            raise ValidationError("Серия паспорта — 4 цифры, например: 1234.")
        return f"{digits[:2]} {digits[2:]}"

    @staticmethod
    def _check_passport_number(value: str) -> str:
        digits = value.replace(" ", "")
        if not re.fullmatch(r"\d{6}", digits):
            raise ValidationError("Номер паспорта — 6 цифр, например: 123456.")
        return digits


@dataclass
class AppealTemplate:
    id: str
    title: str
    organization: str
    recipient: str
    legal_basis: str
    fields: List[Field]
    body: str
    document_title: str = ""
    submission_info: str = ""
    subtitle: str = ""
    sender_block: str = ""
    signature_block: str = ""

    @property
    def field_names(self) -> List[str]:
        return [f.name for f in self.fields]

    def get_field(self, name: str) -> Optional[Field]:
        for f in self.fields:
            if f.name == name:
                return f
        return None


class AppealGenerator:
    def __init__(self, templates_path: str):
        with open(templates_path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        self.templates: Dict[str, AppealTemplate] = {}
        for item in raw["templates"]:
            fields = [Field(**f) for f in item.pop("fields")]
            self.templates[item["id"]] = AppealTemplate(fields=fields, **item)

    def list_templates(self) -> List[AppealTemplate]:
        return list(self.templates.values())

    def get(self, template_id: str) -> AppealTemplate:
        if template_id not in self.templates:
            raise KeyError(f"Шаблон '{template_id}' не найден")
        return self.templates[template_id]

    def _context(self, template_id: str, data: dict) -> dict:
        tmpl = self.get(template_id)
        missing = [name for name in tmpl.field_names if name not in data]
        if missing:
            raise ValidationError(f"Не заполнены поля: {', '.join(missing)}")
        for name in tmpl.field_names:
            validate_xml_text(data[name])

        context = dict(data)
        context["legal_basis"] = tmpl.legal_basis
        context["organization"] = tmpl.organization
        context["recipient"] = Template(tmpl.recipient).render(**context)
        return context

    def render_body(self, template_id: str, data: dict) -> str:
        tmpl = self.get(template_id)
        context = self._context(template_id, data)
        return Template(tmpl.body).render(**context).strip()

    def render_header_lines(self, template_id: str, data: dict) -> List[str]:
        tmpl = self.get(template_id)
        context = self._context(template_id, data)
        lines = [context["recipient"]]
        if tmpl.sender_block:
            rendered = Template(tmpl.sender_block).render(**context)
            lines.extend(line for line in rendered.strip("\n").split("\n") if line.strip())
        return lines

    def preview(self, template_id: str, data: dict) -> str:
        tmpl = self.get(template_id)
        context = self._context(template_id, data)
        parts = list(self.render_header_lines(template_id, data))
        parts.append("")
        if tmpl.document_title:
            parts.append(tmpl.document_title)
        if tmpl.subtitle:
            parts.append(Template(tmpl.subtitle).render(**context))
        parts.append("")
        parts.append(self.render_body(template_id, data))
        parts.append("")
        if tmpl.signature_block:
            parts.append(Template(tmpl.signature_block).render(**context))
        else:
            parts.append(f"Дата: {datetime.now().strftime('%d.%m.%Y')}")
            parts.append("Подпись: _______________")
        return "\n".join(p for p in parts if p is not None)

    def export_docx(self, template_id: str, data: dict, output_path: str) -> str:
        tmpl = self.get(template_id)
        context = self._context(template_id, data)

        doc = Document()
        self._setup_styles(doc)

        for line in self.render_header_lines(template_id, data):
            p = doc.add_paragraph(line)
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.left_indent = Cm(7.5)

        if tmpl.document_title:
            title_p = doc.add_paragraph(tmpl.document_title)
            title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            title_p.runs[0].bold = True
            title_p.paragraph_format.space_before = Pt(24)

        if tmpl.subtitle:
            subtitle_p = doc.add_paragraph(Template(tmpl.subtitle).render(**context))
            subtitle_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            subtitle_p.runs[0].bold = True
            if not tmpl.document_title:
                subtitle_p.paragraph_format.space_before = Pt(24)

        body_blocks = self.render_body(template_id, data).split("\n\n")
        for i, block in enumerate(body_blocks):
            p = doc.add_paragraph(block.replace("\n", " ").strip())
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.first_line_indent = Cm(1.25)
            p.paragraph_format.space_before = Pt(18) if i == 0 else Pt(6)

        if tmpl.signature_block:
            sig_lines = Template(tmpl.signature_block).render(**context).split("\n")
            for i, line in enumerate(sig_lines):
                p = doc.add_paragraph(line)
                if i == 0:
                    p.paragraph_format.space_before = Pt(18)
        else:
            date_p = doc.add_paragraph(
                f"Дата: {datetime.now().strftime('%d.%m.%Y')}"
                f"{' ' * 30}Подпись: _______________"
            )
            date_p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            date_p.paragraph_format.space_before = Pt(18)

        doc.save(output_path)
        return output_path

    @staticmethod
    def _setup_styles(doc: Document):
        style = doc.styles["Normal"]
        style.font.name = "Times New Roman"
        style.font.size = Pt(14)
        style.paragraph_format.space_after = Pt(0)
        style.paragraph_format.space_before = Pt(0)
        style.paragraph_format.line_spacing = 1.0
        for section in doc.sections:
            section.left_margin = Cm(3)
            section.right_margin = Cm(1.5)
            section.top_margin = Cm(2)
            section.bottom_margin = Cm(2)
