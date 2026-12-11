"""Листи BRAIN-клієнти і BRAIN-контакти в Google-таблиці: структура для синхронізації з ERPNext.

Структура колонок (CLIENT_COLUMNS, CONTACT_COLUMNS) погоджена з власником бази і є спільною
для вивантаження і імпорту: порядок і назви колонок не змінювати без узгодження.

Поточне джерело даних: CSV-експорт Brain (build_brain / run_brain). Листи перезаписуються повністю,
інші листи таблиці не чіпаються.

Запуск (dry-run за замовчуванням: читає CSV і рахує рядки, в таблицю не пише):
    bench --site frontend execute sas_sales_access.sheets_export.run_brain \
        --kwargs "{'sheet_id': '1Xdi7...', 'path': '/home/frappe/frappe-bench/sites/base_export.csv', 'limit': 1000, 'dry_run': True}"

Ключ сервісного акаунта береться з SpreadSheet Settings (той самий файл, що використовує sheets_sync).
"""

import csv
from datetime import datetime

import frappe  # noqa: F401  (потрібен для _get_client: frappe.get_cached_doc)
import gspread as gs

from sheets_sync import SHEETS_CREDENTIAL_FIELD, SHEETS_SETTINGS

from .brain_import import EMAIL_RE
from .contacts_import import phone_entries
from .name_parser import _drop_noise, customer_group_for, parse_name

# Колонки листа клієнтів: (поле Customer, заголовок у таблиці).
CLIENT_COLUMNS = [
    ("name", "ID"),
    ("customer_name", "ПІБ / назва"),
    ("tax_id", "ЄДРПОУ / ІПН"),
    ("customer_group", "Група"),
    ("territory", "Територія"),
    # Призначення менеджерів: таблиця Customer.managers (рядки Customer Manager), не account_manager.
    ("managers", "Менеджер"),
    # День народження — на рівні контакту (CONTACT_COLUMNS), тут його немає (рішення 2026-12-10).
    ("acquired_date", "Дата знайомства"),
    ("sphere", "Сфера діяльності"),
    # Дата останньої синхронізації картки з ERP: пишеться і при експорті в лист, і при імпорті в ERP.
    ("synced", "Синхронізовано з ERP"),
]

# Колонки листа контактів: (поле Contact, заголовок у таблиці).
# "customer" — ID клієнта (Customer), до якого прив'язаний контакт; це і є зв'язок контакт → клієнт.
# "contact" — ID контакту (Contact), формат: <ID клієнта>-<порядковий номер>.
CONTACT_COLUMNS = [
    ("customer", "ID клієнта"),
    ("contact", "ID контакту"),
    ("first_name", "Ім'я"),
    ("last_name", "Прізвище"),
    ("middle_name", "По батькові"),
    ("note", "Примітка"),
    ("phone", "Телефон"),
    ("email_id", "Email"),
    ("is_primary", "Основний номер"),
    # День народження контакту (Contact.birthday), формат дд.мм.рррр.
    ("birthday", "День народження"),
]

BRAIN_CLIENTS_SHEET = "BRAIN-клієнти"
BRAIN_CONTACTS_SHEET = "BRAIN-контакти"


def _get_client():
    file = frappe.get_cached_doc(
        "File",
        {
            "attached_to_doctype": SHEETS_SETTINGS,
            "attached_to_name": SHEETS_SETTINGS,
            "attached_to_field": SHEETS_CREDENTIAL_FIELD,
        },
    )
    return gs.service_account(file.get_full_path())


def _write_sheet(sheet, title, values):
    try:
        ws = sheet.worksheet(title)
        ws.clear()
    except gs.exceptions.WorksheetNotFound:
        ws = sheet.add_worksheet(title=title, rows=max(len(values) + 10, 100), cols=len(values[0]))
    if ws.row_count < len(values):
        ws.resize(rows=len(values) + 10)
    ws.update(values=values, range_name="A1")


def sync_stamp():
    """Дата і час синхронізації для колонки «Синхронізовано з ERP» (дд.мм.рррр гг:хх)."""
    from datetime import datetime

    return datetime.now().strftime("%d.%m.%Y %H:%M")


def _sheet_date(s):
    """Дата для листа у форматі дд.мм.рррр (01.01.2017). Некоректне значення — порожньо."""
    try:
        return datetime.strptime((s or "").strip(), "%d.%m.%Y").strftime("%d.%m.%Y")
    except ValueError:
        return ""


# Сфера з CSV → значення для листа. «деревообробка: 1+2» розбивається на два напрямки.
SPHERE_SPLIT = {
    "деревообробка: 1+2": ["деревообробка: первинна", "деревообробка: вторинна"],
}


def _sheet_spheres(raw):
    s = (raw or "").strip()
    if not s:
        return ""
    return "\n".join(SPHERE_SPLIT.get(s, [s]))


def _emails(*sources):
    """Усі унікальні email з полів CSV (email і телефон), у порядку появи."""
    out = []
    for src in sources:
        for m in EMAIL_RE.finditer(src or ""):
            e = m.group(0).lower()
            if e not in out:
                out.append(e)
    return out


def build_brain(path, limit=1000):
    """Будує рядки листів з CSV Brain.

    Ім'я (Ім'я / Прізвище / По батькові) — тільки розібране ім'я без дужок.
    Колонка «Примітка»: підпис номера, порядковий номер для 2-го і далі, локація з імені.
    Email: усі з CSV, у primary-контакті через перенос рядка.
    """
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))[:limit]

    client_idx = {f: i for i, (f, _) in enumerate(CLIENT_COLUMNS)}
    clients = [[t for _, t in CLIENT_COLUMNS]]
    contacts = [[t for _, t in CONTACT_COLUMNS]]
    no_phone = 0
    multi_email = 0
    skipped_placeholder = 0
    to_check = []

    for row in rows:
        cid = (row.get("ID") or "").strip()
        name = (row.get("ПІБ") or "").strip()
        # «Пропущений лід» — не клієнт, у базу не потрапляє (рішення з Migration Octools.md).
        if name.lower().startswith("пропущений"):
            skipped_placeholder += 1
            continue
        parsed = parse_name(name)

        client = [""] * len(CLIENT_COLUMNS)
        client[client_idx["name"]] = cid
        client[client_idx["customer_name"]] = name
        client[client_idx["acquired_date"]] = _sheet_date(row.get("Дата створення"))
        client[client_idx["sphere"]] = _sheet_spheres(row.get("сфера"))
        client[client_idx["synced"]] = sync_stamp()
        client[client_idx["customer_group"]] = customer_group_for(name)
        clients.append(client)
        if parsed["kind"] == "check":
            to_check.append((cid, name))

        emails = _emails(row.get("email"), row.get("Телефон"))
        if len(emails) > 1:
            multi_email += 1

        entries = phone_entries(row.get("Телефон") or "")
        if not entries:
            no_phone += 1
            entries = [(None, None)]
        for i, (phone, label) in enumerate(entries, 1):
            # Примітка: підпис номера (після тире) або порядковий номер для 2-го і далі,
            # плюс локація з імені. Імена в колонках Ім'я/Прізвище/По батькові — без дужок.
            note_parts = []
            if label:
                note_parts.append(_drop_noise(label))
            elif i > 1:
                note_parts.append(str(i))
            if parsed["locality"]:
                note_parts.append(parsed["locality"])
            contact = {
                "customer": cid,
                "contact": f"{cid}-{i}",
                "first_name": parsed["first"],
                "last_name": parsed["last"],
                "middle_name": parsed["middle"],
                "note": "; ".join(p for p in note_parts if p),
                "phone": phone or "",
                # Кілька email — у одній комірці, з переносом рядка (CHAR(10)).
                "email_id": "\n".join(emails) if i == 1 else "",
                "is_primary": "так" if i == 1 else "",
            }
            contacts.append([contact[f] for f, _ in CONTACT_COLUMNS])

    stats = {
        "clients": len(clients) - 1,
        "contacts": len(contacts) - 1,
        "no_phone": no_phone,
        "multi_email": multi_email,
        "skipped_placeholder": skipped_placeholder,
        "check": len(to_check),
    }
    return clients, contacts, stats, to_check


def run_brain(sheet_id, path, limit=1000, dry_run=True, review_path=None):
    """Заповнює BRAIN-клієнти і BRAIN-контакти (перезаписує обидва листи).

    review_path: якщо задано, сюди пишемо імена, які треба перевірити вручну (ID, ПІБ).
    """
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"
    clients, contacts, stats, to_check = build_brain(path, int(limit))
    print(stats)
    for r in contacts[1:8]:
        print("Контакт:", r)
    if review_path:
        with open(review_path, "w", encoding="utf-8") as f:
            for cid, name in to_check:
                f.write(f"{cid}\t{name}\n")
    if dry_run:
        print("DRY RUN: в таблицю нічого не записано.")
        return {"dry_run": True, **stats}
    gc = _get_client()
    sheet = gc.open_by_key(sheet_id)
    _write_sheet(sheet, BRAIN_CLIENTS_SHEET, clients)
    _write_sheet(sheet, BRAIN_CONTACTS_SHEET, contacts)
    print(f"Записано: «{BRAIN_CLIENTS_SHEET}», «{BRAIN_CONTACTS_SHEET}»")
    return {"dry_run": False, **stats}
