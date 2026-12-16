"""Персональна синхронізація: база клієнтів менеджера (ERP ↔ Google-таблиця), TZ-06.

Параметри синхронізації (spreadsheet_id + sheet_name на менеджера) зберігаються
в Single DocType `SAS Personal Sync Settings` (рішення T01, 2026-12-16):
другий менеджер підключається додаванням рядка в налаштуваннях, без змін коду.

Фаза 1 (T02–T05): експорт ERP → персональний лист менеджера.
Правила (§4.2, §4.3, §5.1 ТЗ-06):
- лише клієнти, призначені менеджеру (рядки `Customer Manager` з `user` = email);
- колонка «ID клієнта» — єдиний ключ (рішення A-01), ПІБ/телефон не дублюємо;
- склад і порядок колонок зафіксовано власником 2026-12-16 (17 колонок;
  «Знайомство (текст)» вилучено з ERP і синхронізації):
- перші N клієнтів — за ID зростаючі (рішення A-02), параметр `limit`;
- «Резюме» — історія `SAS Call Log Entry` в одній комірці: записи
  «дд.мм.рррр — текст», найновіші зверху, обрізка старіших з поміткою (§4.3);
- dry-run за замовчуванням: звіт у консоль, без запису в лист;
- порожній лист — пишемо заголовки самі (ризик §10 п.2); заголовки є і не
  збігаються — `frappe.ValidationError` (строга перевірка, §5.1);
- `wipe` недоступний (заборонене правило AGENTS.md).

Запуск (dry-run за замовчуванням):
    bench --site frontend execute sas_sales_access.personal_sync.export_personal \
        --kwargs "{'manager_email': 'okt1ua.manager@gmail.com', 'limit': 10, 'dry_run': True}"
"""

import frappe
import gspread as gs

from .sheets_export import _get_client, _to_sheet_date, sync_stamp

# Колонки персонального листа менеджера: (поле/ключ джерела, заголовок у листі).
# Склад і порядок — §4.2 ТЗ-06, зафіксовано власником 2026-12-16 (T07).
# "resume" — обчислювана колонка з SAS Call Log Entry (§4.3), не поле рядка менеджера.
PERSONAL_COLUMNS = [
    ("name", "ID клієнта"),
    ("ad_channel", "Рекламний канал"),
    ("acquired_date", "Дата знайомства"),
    ("last_purchase_date", "Остання покупка"),
    ("client_type", "Тип клієнта"),
    ("abc", "ABC"),
    ("ltv", "LTV"),
    ("retention", "Retention (покупок)"),
    ("cluster", "Кластер"),
    ("customer_journey", "Customer Journey"),
    ("funnel_stage", "Воронка"),
    ("competitor", "Конкурент"),
    ("last_contact_date", "Останній контакт"),
    ("next_call_date", "Завдання (дата дзвінка)"),
    ("resume", "Резюме"),
    ("removal_reason", "Причина зняття"),
    ("synced", "Синхронізовано з ERP"),
]

PERSONAL_TITLES = [t for _, t in PERSONAL_COLUMNS]

# Межі комірки «Резюме» (§4.3): ліміт Google Sheets — 50 000 символів, беремо запас.
RESUME_MAX_ENTRIES = 200
RESUME_MAX_CHARS = 40_000


def get_personal_sync_config(manager_email):
    """Повертає {manager_email, spreadsheet_id, sheet_name} для менеджера або None.

>Email у налаштуваннях зберігається в нижньому регістрі (validate DocType).
    """
    if not manager_email:
        return None
    row = frappe.db.get_value(
        "SAS Personal Sync Manager",
        {"manager_email": manager_email.strip().lower()},
        ["manager_email", "spreadsheet_id", "sheet_name"],
        as_dict=True,
    )
    return row


# Поля рядка `Customer Manager`, що експортуються (крім «ID клієнта» і «Резюме»).
_MANAGER_FIELDS = [f for f, _ in PERSONAL_COLUMNS if f not in ("name", "resume", "synced")]


def get_manager_customers(manager_email, limit=None):
    """Клієнти, призначені менеджеру: рядки `Customer Manager` з user = email (§4.2а).

    Порядок — за ID клієнта зростаючі (рішення A-02); `limit` — перші N (Фаза 1).
    Повертає список словників {parent + персональні поля}.
    """
    if not manager_email:
        return []
    rows = frappe.get_all(
        "Customer Manager",
        filters={"user": manager_email.strip().lower()},
        fields=["parent"] + _MANAGER_FIELDS,
        order_by="parent asc",
        limit=limit or None,
    )
    return [dict(r) for r in rows]


def resume_text(customer, manager_email):
    """Історія резюме по клієнту для менеджера в одну комірку (§4.3, рішення A-06).

    Формат: «дд.мм.рррр — текст», один запис = один рядок, найновіші зверху.
    Обрізка: максимум RESUME_MAX_ENTRIES записів або RESUME_MAX_CHARS символів;
    старіші відкидаються з поміткою «…і ще N старих записів (див. ERP)».
    """
    entries = frappe.get_all(
        "SAS Call Log Entry",
        filters={"customer": customer, "manager": manager_email.strip().lower()},
        fields=["entry_date", "created_at", "text"],
        order_by="created_at desc",
    )
    entries = [e for e in entries if (e.get("text") or "").strip()]
    lines = []
    total = len(entries)
    chars = 0
    for e in entries:
        date = e.get("entry_date") or (e.get("created_at") or "")[:10]
        try:
            stamp = _to_sheet_date(date)
        except Exception:
            stamp = ""
        text = " ".join((e.get("text") or "").split())
        line = f"{stamp} — {text}" if stamp else text
        if len(lines) >= RESUME_MAX_ENTRIES or chars + len(line) + 1 > RESUME_MAX_CHARS:
            break
        lines.append(line)
        chars += len(line) + 1
    if len(lines) < total:
        lines.append(f"…і ще {total - len(lines)} старих записів (див. ERP)")
    return "\n".join(lines)


def _personal_sheet_row(row, stamp=""):
    """Рядок персонального листа з даних рядка `Customer Manager` (+ резюме)."""
    out = {}
    for field, title in PERSONAL_COLUMNS:
        if field == "name":
            value = row.get("parent") or ""
        elif field == "resume":
            # Резюме готує export_personal (уникає повторних запитів на клієнта).
            value = row.get("_resume", "")
        elif field == "synced":
            value = stamp
        else:
            value = row.get(field)
            if field in ("acquired_date", "last_purchase_date", "last_contact_date", "next_call_date"):
                value = _to_sheet_date(value)
            elif value is None:
                value = ""
        out[title] = value
    return out


def _read_personal_sheet(ws):
    """Сирі значення листа без strict-перевірки (строга — в export_personal, §5.1).

    Повертає (header, body): header — перший непорожній рядок або [].
    """
    values = ws.get_all_values()
    if not values:
        return [], []
    header = values[0]
    if not any((c or "").strip() for c in header):
        return [], [r for r in values[1:] if any((c or "").strip() for c in r)]
    body = [r for r in values[1:] if any((c or "").strip() for c in r)]
    return header, body


def export_personal(manager_email=None, sheet_id=None, sheet_name=None, dry_run=True, limit=None):
    """Експорт персональної бази клієнтів ERP у Google-таблицю менеджера (TZ-06 §5.1).

    `manager_email` — обов'язково наразі (пошук налаштувань і відбір рядків);
    `sheet_id`/`sheet_name` — якщо не задано, беруться з `SAS Personal Sync Settings`.
    `dry_run=True` (за замовчуванням) — звіт і примери рядків у консоль, без запису.
    """
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"

    manager_email = (manager_email or "").strip().lower()
    config = get_personal_sync_config(manager_email)
    sheet_id = sheet_id or (config.spreadsheet_id if config else None)
    sheet_name = sheet_name or (config.sheet_name if config else None)
    if not manager_email:
        raise frappe.ValidationError("Вкажіть manager_email (або збережіть налаштування T01).")
    if not sheet_id or not sheet_name:
        raise frappe.ValidationError(
            f"Немає налаштувань персональної синхронізації для {manager_email} "
            "(SAS Personal Sync Settings) і не передано sheet_id/sheet_name."
        )

    report = {
        "manager_email": manager_email,
        "sheet_id": sheet_id,
        "sheet_name": sheet_name,
        "rows_in_sheet": 0,
        "rows_updated": 0,
        "rows_added": 0,
        "cells_changed": 0,
        "errors": [],
        "dry_run": dry_run,
    }

    customers = get_manager_customers(manager_email, limit=limit)
    stamp = sync_stamp()
    new_rows = []
    for row in customers:
        try:
            row["_resume"] = resume_text(row["parent"], manager_email)
            new_rows.append(_personal_sheet_row(row, stamp))
        except Exception as e:
            report["errors"].append({"customer": row.get("parent"), "error": str(e)[:300]})

    sheet = _get_client().open_by_key(sheet_id)
    try:
        ws = sheet.worksheet(sheet_name)
    except gs.exceptions.WorksheetNotFound:
        if dry_run:
            print(f"DRY RUN: лист «{sheet_name}» не знайдено — буде створено з заголовками.")
            report["rows_added"] = len(new_rows)
            _print_dry_run(report, new_rows)
            return report
        ws = sheet.add_worksheet(title=sheet_name, rows=len(new_rows) + 10, cols=len(PERSONAL_TITLES))

    header, body = _read_personal_sheet(ws)
    report["rows_in_sheet"] = len(body)

    if not header:
        # Порожній лист — пишемо заголовки самі (ризик §10 п.2; до T07 склад не фіксований).
        if dry_run:
            report["rows_added"] = len(new_rows)
            _print_dry_run(report, new_rows)
            return report
        ws.update(values=[PERSONAL_TITLES], range_name="A1")
        header = PERSONAL_TITLES
        if new_rows:
            start = len(body) + 2  # заголовки + наявний вміст (зазвичай порожній лист)
            ws.update(values=[[r[t] for t in PERSONAL_TITLES] for r in new_rows], range_name=f"A{start}")
        report["rows_added"] = len(new_rows)
        print(report)
        return report

    # Строга перевірка заголовків (§5.1): не збіглися — нічого не пишемо.
    if [str(h).strip() for h in header[: len(PERSONAL_TITLES)]] != PERSONAL_TITLES:
        raise frappe.ValidationError(
            f"Заголовки листа «{sheet_name}» не збігаються зі структурою персональної синхронізації: {header}"
        )

    existing = {}
    for n, r in enumerate(body, start=2):
        cid = (r[0] or "").strip() if r else ""
        if cid:
            existing[cid] = (n, r)

    from gspread.utils import rowcol_to_a1

    updates = []
    added = []
    for new in new_rows:
        cid = str(new["ID клієнта"]).strip()
        values = [new[t] for t in PERSONAL_TITLES]
        if cid in existing:
            n, old = existing[cid]
            changed = sum(
                1
                for i, t in enumerate(PERSONAL_TITLES)
                if t != "Синхронізовано з ERP" and (old[i] if i < len(old) else "") != values[i]
            )
            if changed:
                report["rows_updated"] += 1
                report["cells_changed"] += changed
                for col, value in enumerate(values, start=1):
                    updates.append({"range": rowcol_to_a1(n, col), "values": [[value]]})
        else:
            added.append(values)
    report["rows_added"] = len(added)

    if dry_run:
        _print_dry_run(report, new_rows)
        return report

    for i in range(0, len(updates), 500):
        ws.batch_update(updates[i : i + 500], value_input_option="USER_ENTERED")
    if added:
        ws.update(values=added, range_name=f"A{len(body) + 2}")

    report["error_count"] = len(report["errors"])
    report["errors"] = report["errors"][:50]
    print({k: v for k, v in report.items() if k != "errors"})
    return report


def _print_dry_run(report, new_rows):
    """Dry-run: звіт + примери рядків у консоль (T04 — «що і в якому форматі піде»)."""
    print({k: v for k, v in report.items() if k != "errors"})
    print(f"Заголовки: {PERSONAL_TITLES}")
    for row in new_rows:
        print([row[t] for t in PERSONAL_TITLES])
    print("DRY RUN: лист не змінювався.")
