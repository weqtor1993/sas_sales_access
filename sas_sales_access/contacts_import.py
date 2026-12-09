"""Створення стандартних Contact в ERPNext під імпортованих клієнтів (Customer).

Правило (погоджено з власником бази):
- Кожен номер телефону з рядка таблиці Brain — це окремий Contact, прив'язаний до Customer.
- Ім'я Contact береться з рядка таблиці. Якщо до номера є мітка («- Олександр»), вона стає
  у дужках: «ПІБ (Олександр)». Без мітки другий і наступний номер рядка отримують порядковий
  номер: «ПІБ (2)», «ПІБ (3)». Перший номер без мітки має просте ім'я «ПІБ».
- Якщо в клієнта один номер і жодного пояснення, Contact має таке саме ім'я, як клієнт.
- Основний номер картки (mobile_no) позначається як основний у першому Contact.
- Після створення контактів телефони з текстового поля extra_phones прибираються, щоб не дублювати.
  Рядки без коректного телефону (extra_phones з сирим текстом) не чіпаються.

Ідемпотентно: пара (ім'я контакту, номер) для клієнта створюється один раз.

Запуск (dry-run за замовчуванням):
    bench --site frontend execute sas_sales_access.contacts_import.run \
        --kwargs "{'csv_path': '/home/frappe/frappe-bench/sites/brain/clients.csv', 'dry_run': True}"
"""

import json
import re
from collections import defaultdict

import frappe

from .brain_import import clean_name, load_rows, parse_row, to_phones

# Без \n у дозволених символах: інакше два номери в сусідніх рядках злипаються в один.
PHONE_CHUNK = re.compile(r"\d[\d \-()+]*\d")
LABEL_STRIP = " -–—:,;()\t\n"


def _digits(s):
    return re.sub(r"\D", "", s or "")


def phone_entries(cell):
    """Список (номер у форматі +380..., мітка або None) у порядку появи в комірці.

    Мітка — текст між одним номером і наступним («380674807399 - Олександр» → «Олександр»).
    Два номери, склеєні без роздільника, розбиваються, мітки в них немає.
    """
    matches = list(PHONE_CHUNK.finditer(cell or ""))
    out = []
    for i, m in enumerate(matches):
        end = m.end()
        nxt = matches[i + 1].start() if i + 1 < len(matches) else len(cell)
        label = re.sub(r"\d+", " ", cell[end:nxt]).strip(LABEL_STRIP + " ")
        label = label if re.search(r"[^\W\d_]", label) else None
        for phone in to_phones(_digits(m.group(0))) or []:
            out.append((phone, label))
            label = None  # мітка стосується лише першого з склеєних номерів
    # нормалізація: прибираємо повтори номерів у межах рядка, зберігаючи перший
    seen, uniq = set(), []
    for phone, label in out:
        if phone not in seen:
            seen.add(phone)
            uniq.append((phone, label))
    return uniq


def display_name(base, label, index):
    if label:
        return f"{base} ({label})"
    if index >= 2:
        return f"{base} ({index})"
    return base


def build_card_index():
    """Номер (цифри) → назва картки, і Brain ID → назва картки."""
    by_phone, by_id = {}, {}
    for c in frappe.get_all("Customer", fields=["name", "mobile_no", "extra_phones", "brain_ids"]):
        for p in [c.mobile_no] + (c.extra_phones or "").replace("|", ";").split(";"):
            d = _digits(p)
            if len(d) == 12:
                by_phone.setdefault(d, c.name)
        for b in (c.brain_ids or "").split(";"):
            if b.strip():
                by_id.setdefault(b.strip(), c.name)
    return by_phone, by_id


def existing_contact_keys():
    """Пари (клієнт, номер), для яких Contact уже є, щоб не створювати дубль."""
    keys = set()
    links = frappe.get_all(
        "Dynamic Link",
        filters={"parenttype": "Contact", "link_doctype": "Customer"},
        fields=["parent", "link_name"],
    )
    cust_by_contact = defaultdict(set)
    for l in links:
        cust_by_contact[l.parent].add(l.link_name)
    phones = frappe.get_all("Contact Phone", fields=["parent", "phone"])
    for p in phones:
        for cust in cust_by_contact.get(p.parent, ()):
            keys.add((cust, _digits(p.phone)))
    return keys


def run(csv_path, dry_run=True, report_path=None):
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"
    report_path = report_path or "/home/frappe/frappe-bench/sites/contacts_import_report.json"

    by_phone, by_id = build_card_index()
    done = existing_contact_keys()
    rows = load_rows(csv_path)

    # Для кожного клієнта збираємо (ім'я контакту, номер, email) у порядку CSV.
    plan = defaultdict(list)  # картка → [(display, phone, email, mobile_flag)]
    skipped_no_card = 0
    for r in rows:
        p = parse_row(r)
        if p["placeholder"]:
            continue
        base = clean_name(r["ПІБ"])
        entries = phone_entries(r["Телефон"])
        if not entries:
            continue
        card = None
        for phone, _ in entries:
            card = by_phone.get(_digits(phone))
            if card:
                break
        card = card or by_id.get(p["id"])
        if not card:
            skipped_no_card += 1
            continue
        for idx, (phone, label) in enumerate(entries, start=1):
            disp = display_name(base, label, idx)
            if (card, _digits(phone)) in done:
                continue
            done.add((card, _digits(phone)))
            plan[card].append((disp, phone, p["email"] if idx == 1 else None))

    total_contacts = sum(len(v) for v in plan.values())
    report = {
        "dry_run": dry_run,
        "customers_with_contacts": len(plan),
        "contacts_to_create": total_contacts,
        "skipped_no_card": skipped_no_card,
        "errors": [],
        "examples": {k: v for k, v in list(plan.items())[:5]},
    }

    created = 0
    if not dry_run:
        done_cards = 0
        for card, items in plan.items():
            done_cards += 1
            savepoint = "contact_" + re.sub(r"\W", "_", card)[:40]
            try:
                frappe.db.savepoint(savepoint)
                # ERPNext називає Contact як «ПІБ-назва клієнта»: обрізаємо, щоб вкластися в 140 символів.
                max_first = max(20, 140 - len(card) - 1 - 6)
                for n, (disp, phone, email) in enumerate(items):
                    c = frappe.get_doc({
                        "doctype": "Contact",
                        "first_name": disp[:max_first],
                        "is_primary_contact": 1 if n == 0 else 0,
                    })
                    # Кожен контакт має один номер, тож він основний. Без цього картка клієнта його не показує.
                    c.add_phone(phone, is_primary_phone=True, is_primary_mobile_no=True)
                    if email:
                        c.add_email(email, is_primary=True)
                    c.append("links", {"link_doctype": "Customer", "link_name": card})
                    c.insert(ignore_permissions=True, ignore_links=True)
                    created += 1
                frappe.db.set_value("Customer", card, "extra_phones", None, update_modified=False)
                if done_cards % 300 == 0:
                    frappe.db.commit()
                    print(f"contacts created: {created}", flush=True)
            except Exception as e:
                frappe.db.rollback(save_point=savepoint)
                report["errors"].append({"card": card, "error": str(e)[:300]})
        frappe.db.commit()  # фінальний коміт: без нього останні картки (менше 300) губляться

    report["created"] = created
    report["errors_count"] = len(report["errors"])
    report["examples"] = {k: v[:3] for k, v in report["examples"].items()}
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1, default=str)
    summary = {k: v for k, v in report.items() if not isinstance(v, (dict, list))}
    print(summary)
    print("report:", report_path)
    return summary
