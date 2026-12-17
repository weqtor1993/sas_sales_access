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
# Окремий лист лише з ID клієнтів (одна колонка «ID»); решту даних власник
# підтягує в Google-таблиці формулами (VLOOKUP/IMPORTRANGE по BRAIN-клієнти).
BRAIN_IDS_SHEET = "BRAIN-ID"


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


# ---- TZ-02 §5: експорт ERP → Google-таблиці (кнопка «Експорт з ERP в Google-таблиці») ----


def _to_sheet_date(value):
    """Дата ISO (YYYY-MM-DD) → дд.мм.рррр для листа. Порожнє — порожньо."""
    if not value:
        return ""
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return ""


def _client_sheet_row(doc, stamp=None):
    """Рядок клієнта для листа з поточних значень ERP (тільки колонки обміну, §5.1).

    Персональні поля (рк, CJ, воронка тощо) сюди не потрапляють — їх немає в CLIENT_COLUMNS.
    """
    row = {
        "ID": doc.name,
        "ПІБ / назва": (doc.customer_name or "").strip(),
        "ЄДРПОУ / ІПН": (doc.tax_id or "").strip(),
        "Група": (doc.customer_group or "").strip(),
        "Територія": (doc.territory or "").strip(),
        # Менеджери: email через перенос рядка (той самий формат, що й для імпорту).
        "Менеджер": "\n".join(r.user for r in doc.get("managers") or []),
        "Дата знайомства": _to_sheet_date(doc.get("acquired_date")),
        "Сфера діяльності": "\n".join(r.sphere for r in doc.get("sphere") or []),
        "Синхронізовано з ERP": stamp or "",
    }
    return row


def _contact_sheet_rows(customer_id):
    """Рядки контактів клієнта для листа контактів (Contact → рядок = один номер телефону).

    Контакти прив'язані до клієнта через Dynamic Link (links), як при імпорті.
    """
    ids = frappe.db.sql(
        "select parent from `tabDynamic Link` where parenttype='Contact' and link_doctype='Customer' and link_name=%s",
        (customer_id,),
        pluck=True,
    )
    rows = []
    for cid in sorted(ids):
        doc = frappe.get_doc("Contact", cid)
        phones = [p.phone for p in doc.get("phone_nos") or []] or [""]
        emails = [e.email_id for e in doc.get("email_ids") or []]
        primary = bool(doc.is_primary_contact)
        for i, phone in enumerate(phones, 1):
            rows.append(
                {
                    "ID клієнта": customer_id,
                    "ID контакту": doc.name,
                    "Ім'я": (doc.first_name or "").strip(),
                    "Прізвище": (doc.last_name or "").strip(),
                    "По батькові": (doc.middle_name or "").strip(),
                    "Примітка": (doc.get("note") or "").strip(),
                    "Телефон": phone or "",
                    # Кілька email — у комірці primary-рядка через перенос рядка (формат імпорту).
                    "Email": "\n".join(emails) if i == 1 else "",
                    "Основний номер": "так" if primary and i == 1 else "",
                    "День народження": _to_sheet_date(doc.get("birthday")),
                }
            )
    return rows


def _diff_cells(old, new, titles):
    """Кількість відмінних комірок між рядками листа (за колонками обміну)."""
    return sum(1 for t in titles if (old.get(t) or "") != (new.get(t) or ""))


def export_sheets(sheet_id, dry_run=True, limit=None, offset=None, customer_ids=None):
    """Експорт спільних полів з ERP у листи BRAIN-клієнти / BRAIN-контакти (TZ-02 §5).

    Правила (§5.1): оновлення за ID (тільки колонки обміну); клієнти, яких немає в листі,
    додаються в кінець; персональні колонки не експортуються; «Синхронізовано з ERP» =
    сьогодні для оновлених і доданих рядків; dry_run=True — звіт §5.2 без запису в лист.
    """
    # Локальний імпорт: brain_sheets_import імпортує цей модуль, тому тут — тільки всередині функції.
    from .brain_sheets_import import _read_sheet

    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"

    report = {
        "rows_in_sheet": 0,
        "rows_updated": 0,
        "rows_added": 0,
        "cells_changed": 0,
        "contacts_updated": 0,
        "contacts_added": 0,
        "errors": [],
        "dry_run": dry_run,
    }

    sheet = _get_client().open_by_key(sheet_id)
    sheet_clients = _read_sheet(sheet, BRAIN_CLIENTS_SHEET, CLIENT_COLUMNS)
    sheet_contacts = _read_sheet(sheet, BRAIN_CONTACTS_SHEET, CONTACT_COLUMNS)
    report["rows_in_sheet"] = len(sheet_clients)

    client_titles = [t for _, t in CLIENT_COLUMNS]
    contact_titles = [t for _, t in CONTACT_COLUMNS]

    def _to_titles(row, columns):
        """Рядок з ключами-полями (_read_sheet) → словник з ключами-заголовками."""
        return {t: (row.get(f) or "") for f, t in columns}

    sheet_clients = [_to_titles(r, CLIENT_COLUMNS) for r in sheet_clients]
    sheet_contacts = [_to_titles(r, CONTACT_COLUMNS) for r in sheet_contacts]
    existing = {r["ID"].strip(): r for r in sheet_clients}

    # Рядки клієнтів з ERP: усі Customer; customer_ids — вибірка (напр. для тестів),
    # limit/offset — порція (як в імпорті).
    if customer_ids:
        ids = [str(c).strip() for c in customer_ids]
    else:
        conditions = []
        values = {}
        if limit:
            conditions.append("limit")
            values["limit"] = int(limit)
        if offset:
            conditions.append("offset")
            values["offset"] = int(offset)
        where = (" order by name " + " ".join(conditions)) if conditions else " order by name"
        ids = frappe.db.sql(f"select name from `tabCustomer`{where}", values, pluck=True)

    stamp = sync_stamp()
    updates = []  # {"range": ..., "values": [[...]]} для batch_update
    added_rows = []
    updated_ids = []

    for cid in ids:
        try:
            doc = frappe.get_doc("Customer", cid)
            new = _client_sheet_row(doc, stamp)
        except Exception as e:
            report["errors"].append({"customer": cid, "error": str(e)[:300]})
            continue
        old = existing.get(cid)
        if old is None:
            added_rows.append([new[t] for t in client_titles])
            report["rows_added"] += 1
            updated_ids.append(cid)
            continue
        # Мітку не порівнюємо; оновлюємо рядок (разом з міткою), якщо є відмінні значення (§5.1).
        changed = _diff_cells(old, new, [t for t in client_titles if t != "Синхронізовано з ERP"])
        if changed:
            updates.append({"row": old, "values": [new[t] for t in client_titles]})
            report["rows_updated"] += 1
            report["cells_changed"] += changed
            updated_ids.append(cid)

    # Контакти: оновлення за ID контакту, нові — в кінець листа.
    contact_existing = {r["ID контакту"].strip(): r for r in sheet_contacts}
    contact_updates = []
    contact_added = []
    for cid in ids:
        try:
            rows = _contact_sheet_rows(cid)
        except Exception as e:
            report["errors"].append({"customer": cid, "error": str(e)[:300]})
            continue
        for row in rows:
            old = contact_existing.get(row["ID контакту"])
            if old is None:
                contact_added.append([row[t] for t in contact_titles])
                report["contacts_added"] += 1
                continue
            changed = _diff_cells(old, row, contact_titles)
            if changed:
                contact_updates.append({"row": old, "values": [row[t] for t in contact_titles]})
                report["contacts_updated"] += 1
                report["cells_changed"] += changed

    if dry_run:
        print({k: v for k, v in report.items() if k != "errors"})
        print("DRY RUN: лист не змінювався.")
        return report

    # Запис у лист: оновлення за ID + нові рядки в кінець (batch_update, батчі по 500).
    from gspread.utils import rowcol_to_a1

    ws_clients = sheet.worksheet(BRAIN_CLIENTS_SHEET)
    ws_contacts = sheet.worksheet(BRAIN_CONTACTS_SHEET)

    def _row_map(ws, id_col=0):
        """ID → номер рядка в листі. id_col: 0 — «ID» (клієнти), 1 — «ID контакту» (контакти)."""
        return {
            r[id_col].strip(): n
            for n, r in enumerate(ws.get_all_values()[1:], start=2)
            if len(r) > id_col and r[id_col].strip()
        }

    def _batch(ws, row_map, items):
        batch = []
        for item in items:
            n = row_map.get((item["row"].get("ID") or item["row"].get("ID контакту") or "").strip())
            if n is None:
                continue
            for col, value in enumerate(item["values"], start=1):
                batch.append({"range": rowcol_to_a1(n, col), "values": [[value]]})
        for i in range(0, len(batch), 500):
            ws.batch_update(batch[i : i + 500], value_input_option="USER_ENTERED")

    _batch(ws_clients, _row_map(ws_clients, 0), updates)
    _batch(ws_contacts, _row_map(ws_contacts, 1), contact_updates)

    # Нові рядки — в кінець обох листів.
    if added_rows:
        ws_clients.update(values=added_rows, range_name=f"A{ws_clients.row_count + 1}")
    if contact_added:
        ws_contacts.update(values=contact_added, range_name=f"A{ws_contacts.row_count + 1}")

    report["error_count"] = len(report["errors"])
    report["errors"] = report["errors"][:50]
    print({k: v for k, v in report.items() if k != "errors"})
    return report


def export_ids(sheet_id, dry_run=True, sheet_title=BRAIN_IDS_SHEET, manager_email=None):
    """Експорт лише ID клієнтів з ERP в окремий лист Google-таблиці (одна колонка «ID»).

    Лист перезаписується повністю: заголовок «ID» + відсортовані за ID зростаючі.
    Порівняння зі старим вмістом не потрібне — це лише список ключів, а решту
    даних у таблиці власник підтягує формулами.

    manager_email: якщо задано — лише клієнти, призначені цьому менеджеру
    (рядки `Customer Manager` з user = email; порядок за ID зростаючі, як A-02).
    Без manager_email — всі Customer.
    dry_run=True (за замовчуванням) — звіт без запису в лист.
    """
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"

    if manager_email:
        ids = frappe.get_all(
            "Customer Manager",
            filters={"user": manager_email.strip().lower()},
            fields=["parent"],
            order_by="parent asc",
            pluck="parent",
        )
    else:
        ids = frappe.db.sql("select name from `tabCustomer` order by name", pluck=True)
    values = [["ID"]] + [[cid] for cid in ids]
    report = {
        "rows": len(ids),
        "sheet": sheet_title,
        "manager_email": (manager_email or "").strip().lower(),
        "dry_run": dry_run,
    }

    if dry_run:
        print(report)
        print("DRY RUN: лист не змінювався.")
        return report

    sheet = _get_client().open_by_key(sheet_id)
    _write_sheet(sheet, sheet_title, values)
    print(f"Записано {len(ids)} ID у лист «{sheet_title}»")
    return report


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
