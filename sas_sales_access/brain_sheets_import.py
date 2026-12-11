"""Імпорт листів BRAIN-клієнти і BRAIN-контакти з Google-таблиці в ERPNext.

- Customer: name = ID з листа клієнтів (той самий ID, що в колонці «ID клієнта» листа контактів).
- Contact: name = ID контакту (наприклад 1-1). Один рядок контакту = один номер телефону.
  Контакти з однаковим ID клієнта прив'язуються до клієнта через Dynamic Link (links).
- Примітка контакту додається в дужках до імені: «Володимир (Абрамівка)», «Володимир (2)».
- Кілька email у комірці (через перенос рядка) — окремими рядками в Contact Email.

Два режими роботи:
- `import_sheets()` (TZ-02 §4) — оновлювальний імпорт для кнопки «Імпорт з Google-таблиць в ERP»:
  нові клієнти НЕ створюються (ID немає в ERP → not_found), порожні комірки не очищають,
  пишеться лише відмінне, невідомий email менеджера пропускається (skipped_values).
  dry_run=True (за замовчуванням) — повертає звіт §4.2, нічого не пише ні в ERP, ні в лист.
- `run()` — первинне наповнення (створює клієнтів і контакти з листа). Лише для CLI/міграції,
  з кнопки не викликається; `wipe` з кнопки недоступний (§4.3).

Запуск (у контейнері):
    bench --site frontend execute sas_sales_access.brain_sheets_import.import_sheets \
        --kwargs "{'sheet_id': '1Xdi...', 'dry_run': True}"
"""

import frappe
import gspread as gs

from .customer_assignment import set_managers
from .name_parser import CUSTOMER_GROUPS, GROUP_FO, GROUP_FOP, GROUP_TOV, customer_group_for
from .sheets_export import (
    BRAIN_CLIENTS_SHEET,
    BRAIN_CONTACTS_SHEET,
    CLIENT_COLUMNS,
    CONTACT_COLUMNS,
    _get_client,
)

TERRITORY = "Ukraine"
# Тип клієнта ERPNext (customer_type): Company / Individual / Partnership.
# Підписи в картці клієнта (переклади з контекстом Customer): Company → «ФОП», Partnership → «ТОВ», Individual → «ФО».
# Значення не змінюємо: ERPNext і CRM (конвертація ліда) використовують їх.
CUSTOMER_TYPE_BY_GROUP = {
    GROUP_TOV: "Partnership",
    GROUP_FOP: "Company",
    GROUP_FO: "Individual",
}
COMMIT_EVERY = 300


def _read_sheet(sheet, title, columns):
    ws = sheet.worksheet(title)
    values = ws.get_all_values()
    header, body = values[0], values[1:]
    keys = [f for f, _ in columns]
    titles = [t for _, t in columns]
    if header != titles:
        raise frappe.ValidationError(f"Заголовки листа «{title}» не збігаються зі структурою: {header}")
    return [dict(zip(keys, row)) for row in body if any(c.strip() for c in row)]


def _mark_synced(sheet, ids):
    """Пише поточну дату в колонку «Синхронізовано з ERP» для клієнтів ids (лист BRAIN-клієнти)."""
    from gspread.utils import rowcol_to_a1

    from .sheets_export import sync_stamp

    if not ids:
        return 0
    ws = sheet.worksheet(BRAIN_CLIENTS_SHEET)
    col = [f for f, _ in CLIENT_COLUMNS].index("synced") + 1
    wanted = set(ids)
    stamp = sync_stamp()
    updates = []
    for row_no, row in enumerate(ws.get_all_values()[1:], start=2):
        if row and row[0].strip() in wanted:
            updates.append({"range": rowcol_to_a1(row_no, col), "values": [[stamp]]})
    for i in range(0, len(updates), 500):
        ws.batch_update(updates[i : i + 500], value_input_option="USER_ENTERED")
    return len(updates)


def _split_emails(cell):
    return [e.strip() for e in (cell or "").split("\n") if e.strip()]


def _wipe():
    """Видаляє Contact, прив'язані до клієнтів, і всіх Customer (разом із рядками Customer Manager)."""
    contacts = frappe.db.sql(
        "select distinct parent from `tabDynamic Link` where parenttype = 'Contact' and link_doctype = 'Customer'",
        pluck=True,
    )
    for c in contacts:
        frappe.delete_doc("Contact", c, force=1, ignore_permissions=True)
    customers = frappe.get_all("Customer", pluck="name")
    for i, cust in enumerate(customers, 1):
        frappe.delete_doc("Customer", cust, force=1, ignore_permissions=True)
        if i % COMMIT_EVERY == 0:
            frappe.db.commit()
    frappe.db.commit()
    return {"deleted_contacts": len(contacts), "deleted_customers": len(customers)}


def _lines(cell):
    """Значення з комірки з переносами рядка (без порожніх і дублів)."""
    return list(dict.fromkeys(x.strip() for x in (cell or "").split("\n") if x.strip()))


def _to_iso(s):
    """Дата дд.мм.рррр з листа -> ISO для ERP. Порожнє або некоректне — None."""
    from datetime import datetime

    try:
        return datetime.strptime((s or "").strip(), "%d.%m.%Y").date().isoformat()
    except ValueError:
        return None


def _managers(cell):
    """Менеджери клієнта з комірки: email через перенос рядка (або ; та кому)."""
    raw = (cell or "").replace(";", "\n").replace(",", "\n")
    return list(dict.fromkeys(m.strip().lower() for m in raw.split("\n") if m.strip()))


def _known_managers():
    """Email користувачів з роллю SAS Sales Manager (нижній регістр)."""
    from .customer_assignment import RESTRICTED_ROLE

    emails = frappe.db.sql(
        "select distinct parent from `tabHas Role` where role = %s",
        (RESTRICTED_ROLE,),
        pluck=True,
    )
    return {e.lower() for e in emails}


def _filter_managers(cell, known, skipped):
    """Менеджери з комірки; невідамий email — у skipped_values, решта лишається (§4.3, §4.5)."""
    out = []
    for email in _managers(cell):
        if email in known:
            out.append(email)
        else:
            skipped.append(email)
    return out


CUSTOMER_NAME_MAX = 140  # ліміт поля «Назва клієнта» в ERPNext


def _create_customer(c):
    name = c["name"].strip()
    full_name = (c["customer_name"] or "").strip() or name
    # Довша назва скорочується до 140 символів; повний текст зберігаємо коментарем у картці.
    customer_name = full_name[:CUSTOMER_NAME_MAX].rstrip()
    # Група з листа (ТОВ / ФОП / ФО); якщо порожня — визначаємо за назвою.
    group = (c.get("customer_group") or "").strip() or customer_group_for(customer_name)
    if group not in CUSTOMER_GROUPS:
        raise frappe.ValidationError(f"Невідома група «{group}» для клієнта {name}")
    # Колонка «Менеджер» листа — email менеджерів; пишемо в таблицю Customer.managers (рішення 2026-12-10).
    managers = _managers(c.get("managers"))
    doc = frappe.get_doc(
        {
            "doctype": "Customer",
            "customer_name": customer_name,
            # Тип клієнта (ТОВ/ФОП/ФО) — у полі customer_type; групу клієнта поки не заповнюємо.
            "customer_type": CUSTOMER_TYPE_BY_GROUP[group],
            "territory": TERRITORY,
            "tax_id": (c.get("tax_id") or "").strip() or None,
            "acquired_date": _to_iso(c.get("acquired_date")),
            "sphere": [{"sphere": v} for v in _lines(c.get("sphere"))],
        }
    )
    # Менеджери клієнта (таблиця managers; account_manager ставиться першим для сумісності) — до insert.
    set_managers(doc, managers)
    doc.insert(ignore_permissions=True, set_name=name)
    if full_name != customer_name:
        frappe.get_doc(
            {
                "doctype": "Comment",
                "comment_type": "Comment",
                "reference_doctype": "Customer",
                "reference_name": doc.name,
                "content": f"Повна назва з листа (скорочено в полі «Назва клієнта» до {CUSTOMER_NAME_MAX} символів):\n{full_name}",
            }
        ).insert(ignore_permissions=True)
    return doc


def _contact_name(c):
    first = (c.get("first_name") or "").strip()
    note = (c.get("note") or "").strip()
    if note:
        first = f"{first} ({note})" if first else f"({note})"
    return first


def _create_contact(c, customer_name):
    emails = _split_emails(c.get("email_id"))
    phone = (c.get("phone") or "").strip()
    primary = (c.get("is_primary") or "").strip().lower() == "так"
    full_first = _contact_name(c) or customer_name
    first = full_first[:CUSTOMER_NAME_MAX].rstrip()  # ліміт поля «Ім'я» в Contact — як у Customer
    doc = frappe.get_doc(
        {
            "doctype": "Contact",
            "first_name": first,
            "last_name": (c.get("last_name") or "").strip() or None,
            "middle_name": (c.get("middle_name") or "").strip() or None,
            "is_primary_contact": 1 if primary else 0,
            # День народження контакту з листа (дд.мм.рррр -> ISO); порожнє — None.
            "birthday": _to_iso(c.get("birthday")),
            "links": [{"link_doctype": "Customer", "link_name": customer_name}],
            "phone_nos": [{"phone": phone, "is_primary_phone": 1, "is_primary_mobile_no": 1}] if phone else [],
            "email_ids": [{"email_id": e, "is_primary": 1 if i == 0 else 0} for i, e in enumerate(emails)],
        }
    )
    doc.insert(ignore_permissions=True, set_name=c["contact"].strip())
    if full_first != first:
        frappe.get_doc(
            {
                "doctype": "Comment",
                "comment_type": "Comment",
                "reference_doctype": "Contact",
                "reference_name": doc.name,
                "content": f"Повне ім'я з листа (скорочено до {CUSTOMER_NAME_MAX} символів):\n{full_first}",
            }
        ).insert(ignore_permissions=True)
    return doc


def run(sheet_id, dry_run=True, wipe=False, wipe_only=False, report_path=None, limit=None, offset=None):
    """limit=N, offset=K — порція: N клієнтів, починаючи з K-го, і їхні контакти. Перевірка всього листа — завжди."""
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"
    if isinstance(wipe, str):
        wipe = wipe.lower() != "false"
    if isinstance(wipe_only, str):
        wipe_only = wipe_only.lower() != "false"

    if wipe_only:
        # Тільки видалення клієнтів і контактів з ERP; лист не читаємо, імпорт не запускаємо.
        result = _wipe()
        print(result)
        return result

    sheet = _get_client().open_by_key(sheet_id)
    clients = _read_sheet(sheet, BRAIN_CLIENTS_SHEET, CLIENT_COLUMNS)
    contacts = _read_sheet(sheet, BRAIN_CONTACTS_SHEET, CONTACT_COLUMNS)

    client_ids = [c["name"].strip() for c in clients]
    contact_ids = [c["contact"].strip() for c in contacts]
    dup_clients = len(client_ids) - len(set(client_ids))
    dup_contacts = len(contact_ids) - len(set(contact_ids))
    known = set(client_ids)
    missing_owner = [c["contact"] for c in contacts if c["customer"].strip() not in known]
    report = {
        "clients": len(clients),
        "contacts": len(contacts),
        "duplicate_client_ids": dup_clients,
        "duplicate_contact_ids": dup_contacts,
        "contacts_without_client": len(missing_owner),
        "dry_run": dry_run,
        "wipe": wipe,
        "errors": [],
    }
    if dup_clients or dup_contacts or missing_owner:
        report["stop"] = "Дублікати ID або контакти без клієнта. Виправте лист і запустіть знову."
        print(report)
        return report

    if limit or offset:
        # Вибірка для порційного імпорту: пропустити перші offset клієнтів, взяти limit.
        start = int(offset or 0)
        end = start + int(limit) if limit else None
        clients = clients[start:end]
        keep = {c["name"].strip() for c in clients}
        contacts = [c for c in contacts if c["customer"].strip() in keep]
        report["offset"] = start
        report["limit"] = int(limit) if limit else None
        report["clients_to_write"] = len(clients)
        report["contacts_to_write"] = len(contacts)

    if dry_run:
        print({k: v for k, v in report.items() if k != "errors"})
        print("DRY RUN: ERP не змінювався.")
        return report

    if wipe:
        report["wipe_result"] = _wipe()

    by_customer = {}
    for c in contacts:
        by_customer.setdefault(c["customer"].strip(), []).append(c)

    created_c = created_k = 0
    created_ids = []
    for i, c in enumerate(clients, 1):
        cid = c["name"].strip()
        sp = f"cust_{i}"
        try:
            frappe.db.savepoint(sp)
            doc = _create_customer(c)
            # mobile_no / email_id пишемо після insert: інакше ERPNext створює окремий Contact.
            rows = by_customer.get(cid, [])
            first_phone = next((r["phone"].strip() for r in rows if r.get("phone")), None)
            first_email = next((e for r in rows for e in _split_emails(r.get("email_id"))), None)
            doc.db_set("mobile_no", first_phone, update_modified=False)
            doc.db_set("email_id", first_email, update_modified=False)
            created_c += 1
            created_ids.append(cid)
        except Exception as e:
            frappe.db.rollback(save_point=sp)
            report["errors"].append({"customer": cid, "error": str(e)[:300]})
            continue
        if i % COMMIT_EVERY == 0:
            frappe.db.commit()

    for i, c in enumerate(contacts, 1):
        sp = f"contact_{i}"
        try:
            frappe.db.savepoint(sp)
            cust = frappe.get_doc("Customer", c["customer"].strip())
            _create_contact(c, cust.name)
            created_k += 1
        except Exception as e:
            frappe.db.rollback(save_point=sp)
            report["errors"].append({"contact": c["contact"], "error": str(e)[:300]})
            continue
        if i % COMMIT_EVERY == 0:
            frappe.db.commit()

    frappe.db.commit()
    # Дата синхронізації в листі — тільки для клієнтів, які реально записані в ERP.
    report["synced_in_sheet"] = _mark_synced(sheet, created_ids)
    # Менеджери клієнта записуються разом з карткою (_create_customer), окремого кроку немає.
    report["assigned_customers"] = sum(1 for c in clients if _managers(c.get("managers")))
    report["created_customers"] = created_c
    report["created_contacts"] = created_k
    report["error_count"] = len(report["errors"])
    report["errors"] = report["errors"][:50]
    if report_path:
        import json

        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    print({k: v for k, v in report.items() if k != "errors"})
    return report


# ---- TZ-02 §4: оновлювальний імпорт (кнопка «Імпорт з Google-таблиць в ERP») ----

# Поля клієнта, що оновлюються з листа: (поле ERP, геттер з рядка листа).
# Персональні поля (рк, CJ, воронка тощо) сюди не входять — їх немає в обміні (columns.md).
# «Менеджер» і «Синхронізовано з ERP» обробляються окремо (призначення і мітка).
CLIENT_UPDATE_FIELDS = [
    ("customer_name", lambda c: (c.get("customer_name") or "").strip()[:CUSTOMER_NAME_MAX]),
    ("tax_id", lambda c: (c.get("tax_id") or "").strip()),
    ("territory", lambda c: (c.get("territory") or "").strip()),
    ("acquired_date", lambda c: _to_iso(c.get("acquired_date"))),
]


def _sphere_values(cell):
    """Сфери з комірки (перенос рядка) → існуючі значення довідника. Невідома — skipped."""
    known = set(frappe.db.sql("select name from `tabSphere Of Activity`", pluck=True))
    out, missing = [], []
    for value in _lines(cell):
        if value in known:
            out.append(value)
        else:
            missing.append(value)
    return out, missing


def _contact_fields(row):
    """Поля контакту з рядка листа: (значення для порівняння/запису)."""
    first = _contact_name(row) or ""
    return {
        "first_name": first[:CUSTOMER_NAME_MAX].rstrip(),
        "last_name": (row.get("last_name") or "").strip(),
        "middle_name": (row.get("middle_name") or "").strip(),
        "note": (row.get("note") or "").strip(),
        "birthday": _to_iso(row.get("birthday")),
        "phone": (row.get("phone") or "").strip(),
        "emails": _split_emails(row.get("email_id")),
        "is_primary": (row.get("is_primary") or "").strip().lower() == "так",
    }


def _contact_current(contact_id):
    """Поточні значення контакту з ERP або None, якщо контакту немає."""
    if not frappe.db.exists("Contact", contact_id):
        return None
    doc = frappe.get_doc("Contact", contact_id)
    phones = [p.phone for p in doc.get("phone_nos") or []]
    emails = [e.email_id for e in doc.get("email_ids") or []]
    return {
        "first_name": (doc.first_name or "").strip(),
        "last_name": (doc.last_name or "").strip(),
        "middle_name": (doc.middle_name or "").strip(),
        "note": (doc.get("note") or "").strip(),
        "birthday": doc.birthday.isoformat() if doc.birthday else None,
        "phone": phones[0] if phones else "",
        "emails": emails,
        "is_primary": bool(doc.is_primary_contact),
    }


def import_sheets(sheet_id, dry_run=True, report_path=None, limit=None, offset=None):
    """Оновлювальний імпорт листів BRAIN-клієнти / BRAIN-контакти в ERP (TZ-02 §4).

    Правила (§4.3): нові клієнти не створюються (not_found); порожня комірка не очищає;
    пишемо лише відмінне; невідомий email менеджера пропускаємо (skipped_values);
    контакти не створюємо, оновлюємо лише відмінне; wipe з кнопки недоступний.
    dry_run=True — звіт §4.2 без запису в ERP і без запису в лист.
    """
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"

    report = {
        "rows": 0,
        "updated": 0,
        "unchanged": 0,
        "not_found": [],
        "skipped_values": [],
        "contacts_created": 0,  # завжди 0: нові контакти не створюємо (§4.3)
        "contacts_updated": 0,
        "assignments_changed": 0,
        "errors": [],
        "by_field": {},
        "dry_run": dry_run,
    }

    sheet = _get_client().open_by_key(sheet_id)
    clients = _read_sheet(sheet, BRAIN_CLIENTS_SHEET, CLIENT_COLUMNS)
    contacts = _read_sheet(sheet, BRAIN_CONTACTS_SHEET, CONTACT_COLUMNS)
    report["rows"] = len(clients) + len(contacts)

    # Перевірка цілісності листа: дублікати ID і контакти без клієнта — зупинка (§4.1).
    client_ids = [c["name"].strip() for c in clients]
    contact_ids = [c["contact"].strip() for c in contacts]
    dup_clients = len(client_ids) - len(set(client_ids))
    dup_contacts = len(contact_ids) - len(set(contact_ids))
    known_ids = set(client_ids)
    missing_owner = [c["contact"] for c in contacts if c["customer"].strip() not in known_ids]
    if dup_clients or dup_contacts or missing_owner:
        report["stop"] = "Дублікати ID або контакти без клієнта. Виправте лист і запустіть знову."
        report["duplicate_ids"] = dup_clients + dup_contacts
        report["contacts_without_client"] = missing_owner[:50]
        return report

    if limit or offset:
        start = int(offset or 0)
        end = start + int(limit) if limit else None
        clients = clients[start:end]
        keep = {c["name"].strip() for c in clients}
        contacts = [c for c in contacts if c["customer"].strip() in keep]

    known_managers = _known_managers()
    by_customer = {}
    for c in contacts:
        by_customer.setdefault(c["customer"].strip(), []).append(c)

    updated_ids = []
    for i, c in enumerate(clients, 1):
        cid = c["name"].strip()
        if not frappe.db.exists("Customer", cid):
            report["not_found"].append(cid)  # §4.3: не створюємо
            continue
        try:
            changed = _update_customer(cid, c, known_managers, report)
        except Exception as e:
            report["errors"].append({"customer": cid, "error": str(e)[:300]})
            continue
        if changed:
            report["updated"] += 1
            updated_ids.append(cid)
        else:
            report["unchanged"] += 1
        if i % COMMIT_EVERY == 0 and not dry_run:
            frappe.db.commit()

    for i, c in enumerate(contacts, 1):
        contact_id = c["contact"].strip()
        if not frappe.db.exists("Contact", contact_id):
            # §4.3: контакт, якого немає в ERP, не створюємо — лише фіксуємо у звіті.
            report["skipped_values"].append({"contact": contact_id, "reason": "немає в ERP"})
            continue
        try:
            if _update_contact(contact_id, c, report):
                report["contacts_updated"] += 1
        except Exception as e:
            report["errors"].append({"contact": contact_id, "error": str(e)[:300]})
        if i % COMMIT_EVERY == 0 and not dry_run:
            frappe.db.commit()

    if not dry_run:
        frappe.db.commit()
        # Мітка «Синхронізовано з ERP» — тільки для реально оновлених клієнтів (§4.3).
        report["synced_in_sheet"] = _mark_synced(sheet, updated_ids)

    report["error_count"] = len(report["errors"])
    report["errors"] = report["errors"][:50]
    if report_path:
        import json

        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    print({k: v for k, v in report.items() if k not in ("errors", "not_found")})
    return report


def _bump(report, field):
    report["by_field"][field] = report["by_field"].get(field, 0) + 1


def _update_customer(cid, row, known_managers, report):
    """Оновлює клієнта лише відмінними значеннями. Повертає True, якщо щось змінено."""
    doc = frappe.get_doc("Customer", cid)
    changed = False

    for field, getter in CLIENT_UPDATE_FIELDS:
        new = getter(row)
        if not new:  # порожня комірка не очищає (§4.3)
            continue
        cur = doc.get(field)
        cur = cur.isoformat() if hasattr(cur, "isoformat") else (cur or "")
        if cur != new:
            doc.set(field, new)
            changed = True
            _bump(report, field)

    # Сфера діяльності: Table MultiSelect; порожня комірка не очищає, невідома — skipped.
    spheres, missing = _sphere_values(row.get("sphere"))
    for value in missing:
        report["skipped_values"].append({"customer": cid, "field": "sphere", "value": value})
    if spheres:
        current = sorted(r.sphere for r in doc.get("sphere") or [])
        if sorted(spheres) != current:
            doc.set("sphere", [{"sphere": v} for v in spheres])
            changed = True
            _bump(report, "sphere")

    # Призначення менеджерів (§4.5): порожня комірка не знімає призначення;
    # невідомий email — skipped, решту оновлюємо.
    cell = (row.get("managers") or "").strip()
    if cell:
        wanted = _filter_managers(cell, known_managers, report["skipped_values"])
        current = [r.user for r in doc.get("managers") or []]
        if wanted and sorted(wanted) != sorted(current):
            result = set_managers(doc, wanted)
            if result:
                changed = True
                report["assignments_changed"] += 1
                _bump(report, "managers")

    if changed and not report["dry_run"]:
        doc.save(ignore_permissions=True)
    return changed


def _update_contact(contact_id, row, report):
    """Оновлює існуючий контакт лише відмінними значеннями. Повертає True, якщо змінено."""
    current = _contact_current(contact_id)
    new = _contact_fields(row)
    changed = False
    doc = frappe.get_doc("Contact", contact_id)

    for field in ("first_name", "last_name", "middle_name", "note"):
        if new[field] and new[field] != current[field]:
            doc.set(field, new[field])
            changed = True
            _bump(report, f"contact.{field}")
    if new["birthday"] and new["birthday"] != current["birthday"]:
        doc.set("birthday", new["birthday"])
        changed = True
        _bump(report, "contact.birthday")

    # Телефон: порожня комірка не очищає; новий номер замінює перший (рядок = один номер).
    if new["phone"] and new["phone"] != current["phone"]:
        doc.set("phone_nos", [{"phone": new["phone"], "is_primary_phone": 1, "is_primary_mobile_no": 1}])
        changed = True
        _bump(report, "contact.phone")

    # Email: порожня комірка не очищає; перший email — основний.
    if new["emails"] and new["emails"] != current["emails"]:
        doc.set(
            "email_ids",
            [{"email_id": e, "is_primary": 1 if i == 0 else 0} for i, e in enumerate(new["emails"])],
        )
        changed = True
        _bump(report, "contact.email")

    if new["is_primary"] != current["is_primary"]:
        doc.set("is_primary_contact", 1 if new["is_primary"] else 0)
        changed = True
        _bump(report, "contact.is_primary")

    if changed and not report["dry_run"]:
        doc.save(ignore_permissions=True)
    return changed


CHUNK = 2000


def _chunks(seq, n=CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


def _wipe_fast():
    """Швидке видалення клієнтів і контактів (без hooks і каскадів ORM).

    Видаляє дочірні рядки і зв'язки SQL-ом, потім головні записи. Одна транзакція:
    при помилці — відкат, нічого не лишається наполовину.
    """
    cust_children = [f.options for f in frappe.get_meta("Customer").get_table_fields()]
    contact_children = [f.options for f in frappe.get_meta("Contact").get_table_fields()]
    contacts = frappe.db.sql(
        "select distinct parent from `tabDynamic Link` where parenttype='Contact' and link_doctype='Customer'",
        pluck=True,
    )
    stats = {"contacts": len(contacts)}

    for dt in cust_children:
        frappe.db.delete(dt, {"parenttype": "Customer"})
    for chunk in _chunks(contacts):
        for dt in contact_children:
            frappe.db.delete(dt, {"parenttype": "Contact", "parent": ["in", chunk]})
        frappe.db.delete("Contact", {"name": ["in", chunk]})

    customers = frappe.db.sql("select count(*) from `tabCustomer`")[0][0]
    stats["customers"] = customers

    # Залишки: теги, коментарі, версії, спільні доступи, обмеження користувачів на клієнтів.
    frappe.db.delete("Tag Link", {"document_type": ["in", ["Customer", "Contact"]]})
    frappe.db.delete("Comment", {"reference_doctype": ["in", ["Customer", "Contact"]]})
    frappe.db.delete("Version", {"ref_doctype": ["in", ["Customer", "Contact"]]})
    frappe.db.delete("DocShare", {"share_doctype": ["in", ["Customer", "Contact"]]})
    frappe.db.delete("User Permission", {"allow": ["in", ["Customer"]]})

    frappe.db.sql("delete from `tabCustomer`")
    frappe.db.commit()
    frappe.clear_cache()
    return stats
