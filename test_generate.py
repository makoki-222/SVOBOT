from appeal_generator import AppealGenerator

gen = AppealGenerator("appeal_templates.yaml")

print("Доступные шаблоны:")
for t in gen.list_templates():
    print(f"  {t.id} — {t.title}")

data = {
    "full_name": "Иванов Иван Иванович",
    "region": "Алтайского края",
    "status": "военнослужащий по контракту",
    "address": "656000, г. Барнаул, ул. Примерная, д. 1, кв. 1",
    "issue_date": "15.03.2025",
    "issue_description": (
        "Денежное довольствие за февраль и март не поступило на банковский счёт. "
        "При устном обращении в часть внятного ответа получено не было."
    ),
}

print("\n--- Предпросмотр ---")
print(gen.preview("unpaid_allowance", data))

gen.export_docx("unpaid_allowance", data, "test_output.docx")
print("\nФайл сохранён: test_output.docx")
