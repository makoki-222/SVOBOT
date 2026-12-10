import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document

from appeal_generator import AppealGenerator, Field, ValidationError
from config import GENERATED_DIR, TEMPLATES_PATH
from tests.test_dialog import valid_value


class FieldValidationTests(unittest.TestCase):
    def test_phone_is_normalized(self):
        field = Field(name="phone", prompt="Телефон", type="phone")
        self.assertEqual(field.validate("8 900 123-45-67"), "+7 (900) 123-45-67")

    def test_future_date_is_rejected(self):
        field = Field(name="date", prompt="Дата", type="date")
        with self.assertRaises(ValidationError):
            field.validate("15.03.2999")

    def test_xml_control_characters_are_rejected(self):
        field = Field(name="address", prompt="Адрес")
        for character in ("\x00", "\x0b", "\x1f", "\ud800", "\uffff"):
            with self.subTest(character=repr(character)):
                with self.assertRaises(ValidationError):
                    field.validate(f"Адрес{character}")

    def test_multiline_numbers_allow_one_short_number_and_a_list(self):
        generator = AppealGenerator(TEMPLATES_PATH)
        field = generator.get("ip_termination").get_field("ip_numbers")
        for value in ("12345/25/22001-ИП", "12345/25/22001-ИП\n12346/25/22001-ИП"):
            self.assertEqual(field.validate(value), value)
        with self.assertRaises(ValidationError):
            field.validate(" ")
        with self.assertRaises(ValidationError):
            field.validate("1" * 4001)

    def test_unknown_field_type_fails_instead_of_disabling_validation(self):
        with self.assertRaisesRegex(ValueError, "Неизвестный тип"):
            Field(name="date", prompt="Дата", type="date_typo")

    def test_choice_rejects_values_outside_options(self):
        field = Field(name="status", prompt="Статус", type="choice", options=["Участник СВО"])
        with self.assertRaises(ValidationError):
            field.validate("Произвольное значение")

    def test_regular_multiline_text_keeps_newlines_and_tabs(self):
        field = Field(name="numbers", prompt="Номера", type="multiline_text")
        self.assertEqual(field.validate("Строка 1\nСтрока\t2"), "Строка 1\nСтрока\t2")


class DocumentGenerationTests(unittest.TestCase):
    def test_document_export_rejects_xml_characters_even_without_dialog(self):
        generator = AppealGenerator(TEMPLATES_PATH)
        template = generator.get("unpaid_allowance")
        data = {field.name: valid_value(field) for field in template.fields}
        data["address"] = "Адрес\x00"
        with self.assertRaises(ValidationError):
            generator.export_docx(template.id, data, BytesIO())

    def test_user_template_expression_is_literal_in_docx(self):
        generator = AppealGenerator(TEMPLATES_PATH)
        template = generator.get("unpaid_allowance")
        data = {field.name: valid_value(field) for field in template.fields}
        data["address"] = "Тестовый адрес: {{ 7*7 }} должно остаться текстом."
        output = BytesIO()
        generator.export_docx(template.id, data, output)
        output.seek(0)
        text = "\n".join(p.text for p in Document(output).paragraphs)
        self.assertIn("{{ 7*7 }}", text)

    def test_word_only_details_are_never_rendered_from_old_payloads(self):
        generator = AppealGenerator(TEMPLATES_PATH)
        sections = {
            "unpaid_allowance": ("issue_description", "[опишите обстоятельства в Word перед подачей]"),
            "ip_termination": ("passport_number", "[номер]"),
            "ip_suspension": ("passport_series", "[серия]"),
            "school_meals": ("child_info", "[заполните в Word]"),
        }
        for template_id, (field, placeholder) in sections.items():
            with self.subTest(template=template_id):
                template = generator.get(template_id)
                self.assertNotIn(field, template.field_names)
                data = {field.name: valid_value(field) for field in template.fields}
                data[field] = "LEGACY-PRIVATE-SAMPLE"
                preview = generator.preview(template_id, data)
                self.assertIn(placeholder, preview)
                self.assertNotIn(data[field], preview)

    def test_every_template_creates_readable_docx(self):
        generator = AppealGenerator(TEMPLATES_PATH)
        generated_dir = Path(GENERATED_DIR)
        generated_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=generated_dir) as directory:
            for template in generator.list_templates():
                with self.subTest(template=template.id):
                    data = {field.name: valid_value(field) for field in template.fields}
                    path = Path(directory) / f"{template.id}.docx"
                    generator.export_docx(template.id, data, str(path))
                    self.assertTrue(path.is_file())
                    document = Document(path)
                    text = "\n".join(p.text for p in document.paragraphs)
                    self.assertGreater(len(text), 100)


if __name__ == "__main__":
    unittest.main()
