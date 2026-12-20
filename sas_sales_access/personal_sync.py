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

Фаза 4 (T11–T12): імпорт персональної таблиці → ERP.
- колонка «ID клієнта» — ключ пошуку рядка `Customer Manager` (parent + user);
- порожні комірки НЕ очищують існуючі значення (§5.2 аналог §5.3 ТЗ-02);
- `cluster` і `last_contact_date` — read-only, не імпортуються (§3, §5.2);
- дати приймаються як дд.мм.рррр і дд.мм.рр (два останні розряди року → 20xx);
- «Резюме» (§4.3, рішення 2026-12-18): розбір — `resume_parser.parse_resume_cell`
  (рік без року виводиться з послідовності, опечатки років виправляються, порядок
  комірки зберігається в `sheet_order`, сортування — `sort_date`); імпорт перезаписує
  записи, створені з комірки (архів перед видаленням), ручні записи не чіпає;
  рядки без дати зберігаються текстом як написано;
- заборонені для прямого застосування значення CJ (УВ/0/недоступний/закрилися/
  міський/війна/розсилка) при імпорті НЕ застосовуються напряму — у звіт
  `workflow_skipped` (рішення T12, узгодити з воркфлоу зняття);
- dry-run за замовчуванням.

Запуск (dry-run за замовчуванням):
    bench --site frontend execute sas_sales_access.personal_sync.export_personal \
        --kwargs "{'manager_email': 'okt1ua.manager@gmail.com', 'limit': 10, 'dry_run': True}"
    bench --site frontend execute sas_sales_access.personal_sync.import_personal \
        --kwargs "{'manager_email': 'okt1ua.manager@gmail.com', 'dry_run': True}"
"""

import time
from datetime import datetime as _datetime, time as _time

import frappe
import gspread as gs

from . import dictionaries as d
from .call_workflow import refresh_cluster
from .install import AD_CHANNEL_VALUES
from .resume_parser import format_resume_line, parse_resume_cell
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
# Прогрес імпорту в лог кожні N рядків таблиці (видно до завершення задачі).
PROGRESS_EVERY = 250

RESUME_MAX_ENTRIES = 200
RESUME_MAX_CHARS = 40_000

LOG_DOCTYPE = "SAS Call Log Entry"
ARCHIVE_DOCTYPE = "SAS Call Log Archive"

# Порядок записів «Резюме» (рішення 2026-12-18): сортування за датою для сортування,
# далі за позицією в комірці, далі за датою розмови.
RESUME_ORDER = "sort_date desc, sheet_order asc, entry_date desc, creation desc"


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

    Формат: «дд.мм.рррр - текст» (розділювач « - », рішення власника 2026-12-17),
    один запис = один рядок, найновіші зверху.
    Обрізка: максимум RESUME_MAX_ENTRIES записів або RESUME_MAX_CHARS символів;
    старіші відкидаються з поміткою «…і ще N старих записів (див. ERP)».
    """
    entries = frappe.get_all(
        "SAS Call Log Entry",
        filters={"customer": customer, "manager": manager_email.strip().lower()},
        fields=["entry_date", "text"],
        order_by=RESUME_ORDER,
    )
    entries = [e for e in entries if (e.get("text") or "").strip()]
    lines = []
    total = len(entries)
    chars = 0
    for e in entries:
        # Дата — лише entry_date (created_at імпорту не є датою розмови, рішення 2026-12-17).
        # Рядок без дати — текст як є (рішення 2026-12-18), без заглушки.
        line = format_resume_line(e.get("entry_date"), e.get("text"))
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


def export_personal_ids(manager_email=None, sheet_id=None, sheet_name=None, dry_run=True, limit=None):
    """Експорт лише ID клієнтів менеджера у той самий персональний лист (TZ-06).

    Копія працюючого `export_personal`: той самий лист і налаштування
    (`SAS Personal Sync Settings`), той самий відбір клієнтів — призначені менеджеру,
    за ID зростаючі (рішення A-02; `limit` — перші N). Відмінність одна: експортується
    лише колонка «ID клієнта» — персональні дані (поля рядка менеджера, резюме, мітка
    синхронізації) не пишуться, інші колонки листа лишаються недоторканими.

    Новий/порожній лист: пишемо повні заголовки `PERSONAL_TITLES` (щоб строгі перевірки
    export_personal/import_personal §5.1 лишилися сумісними), далі — ID в колонці A.
    Лист із заголовками: строга перевірка заголовків, як в export_personal; оновлюється
    лише колонка A (заголовок + ID), якщо рядків у листі більше, ніж ID — зайві не чіпаємо.
    dry_run=True (за замовчуванням) — звіт без запису.

    Запуск (dry-run за замовчуванням):
        bench --site frontend execute sas_sales_access.personal_sync.export_personal_ids \
            --kwargs "{'manager_email': 'okt1ua.manager@gmail.com', 'dry_run': True}"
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
        "rows_written": 0,
        "dry_run": dry_run,
    }

    # Той самий відбір, що й в export_personal; резюме й персональні поля не рахуємо.
    ids = [str(r["parent"]).strip() for r in get_manager_customers(manager_email, limit=limit)]

    sheet = _get_client().open_by_key(sheet_id)
    try:
        ws = sheet.worksheet(sheet_name)
    except gs.exceptions.WorksheetNotFound:
        if dry_run:
            print(f"DRY RUN: лист «{sheet_name}» не знайдено — буде створено з заголовками.")
            report["rows_written"] = len(ids)
            _print_ids_dry_run(report, ids)
            return report
        ws = sheet.add_worksheet(title=sheet_name, rows=len(ids) + 10, cols=len(PERSONAL_TITLES))

    header, body = _read_personal_sheet(ws)
    report["rows_in_sheet"] = len(body)

    if not header:
        # Порожній лист — повні заголовки (сумісність §5.1), далі лише колонка «ID клієнта».
        if dry_run:
            report["rows_written"] = len(ids)
            _print_ids_dry_run(report, ids)
            return report
        ws.update(values=[PERSONAL_TITLES], range_name="A1")
        if ids:
            ws.update(values=[[cid] for cid in ids], range_name="A2")
    else:
        # Строга перевірка заголовків (§5.1) — як в export_personal.
        if [str(h).strip() for h in header[: len(PERSONAL_TITLES)]] != PERSONAL_TITLES:
            raise frappe.ValidationError(
                f"Заголовки листа «{sheet_name}» не збігаються зі структурою персональної синхронізації: {header}"
            )
        if any(any(str(c or "").strip() for c in r[1:]) for r in body):
            # У рядках є дані: перезапис колонки A зсунув би ID відносно них. Наявні рядки
            # не рухаємо, нові ID дописуємо в кінець (як export_personal).
            values = ws.get_all_values()
            present = {str(r[0]).strip() for r in values[1:] if r}
            ids = [cid for cid in ids if cid not in present]
            start = len(values) + 1
        else:
            start = 2
        if dry_run:
            report["rows_written"] = len(ids)
            _print_ids_dry_run(report, ids)
            return report
        # Лише колонка A. Інші колонки не чіпаємо.
        if ids:
            last = start + len(ids) - 1
            if last > ws.row_count:
                ws.add_rows(last - ws.row_count)
            ws.update(values=[[cid] for cid in ids], range_name=f"A{start}")

    report["rows_written"] = len(ids)
    print(report)
    return report


def _print_ids_dry_run(report, ids):
    """Dry-run для export_personal_ids: звіт + перші 10 ID (повний список — у rows_written)."""
    print({k: v for k, v in report.items() if k != "errors"})
    print(f"Перші 10 ID: {ids[:10]}")
    print("DRY RUN: лист не змінювався.")


# ---- імпорт персональної таблиці → ERP (Фаза 4, T11) ----

# Колонки-джерела для імпорту (§3): name/resume/cluster/last_contact_date/synced — ні.
_IMPORT_SKIP = {"name", "resume", "synced", "cluster", "last_contact_date"}
_IMPORT_DATE_FIELDS = {"acquired_date", "last_purchase_date", "next_call_date"}
_ABC_VALUES = ["A+", "A", "B", "C"]  # §4.2: ABC — A+/A/B/C

_SELECT_SOURCES = {
    "ad_channel": AD_CHANNEL_VALUES,
    "client_type": d.CLIENT_TYPE_VALUES,
    "abc": _ABC_VALUES,
    "customer_journey": d.CUSTOMER_JOURNEY_VALUES,
    "funnel_stage": d.FUNNEL_VALUES,
    "competitor": d.COMPETITOR_VALUES,
    "removal_reason": d.REMOVAL_REASONS,
}

def _from_sheet_date(value):
    """Дата з таблиці → ISO YYYY-MM-DD або None (порожньо/невалідною).

    Приймає дд.мм.рррр і дд.мм.рр (рішення 2026-12-16: у персональних таблицях
    часто два останні розряди року — 27.10.22 → 2022-10-27).
    """
    s = str(value or "").strip()
    if not s:
        return None
    for fmt in ("%d.%m.%Y", "%d.%m.%y"):
        try:
            return _datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _same_value(field, current, new):
    """Порівняння з поточним значенням (дати/числа — за типом)."""
    if field in ("ltv", "retention"):
        try:
            return float(str(current or 0).replace(",", ".")) == float(new)
        except (TypeError, ValueError):
            return False
    if not current:
        return False
    if field in _IMPORT_DATE_FIELDS:
        return str(current)[:10] == str(new)
    return str(current) == str(new)


def _norm_text(text):
    return " ".join(str(text or "").split())


def _entry_key(entry_date, text):
    """Ключ зіставлення запису: (дата ISO або None, текст з нормалізованим whitespace)."""
    return (str(entry_date)[:10] if entry_date else None, _norm_text(text))


def _archive_and_delete_entry(name, manager_email):
    """Запис імпорту, якого більше немає в комірці: архів → видалення (перезапис, рішення 2026-12-18)."""
    entry = frappe.get_doc(LOG_DOCTYPE, name)
    frappe.get_doc(
        {
            "doctype": ARCHIVE_DOCTYPE,
            "customer": entry.customer,
            "manager": entry.manager,
            "entry_date": entry.entry_date,
            "result": entry.result,
            "text": entry.text,
            "author": entry.author,
            "created_at": entry.created_at or entry.creation,
        }
    ).insert(ignore_permissions=True)
    frappe.delete_doc(LOG_DOCTYPE, name, ignore_permissions=True)


_ENTRY_FIELDS = ["name", "customer", "entry_date", "text", "sheet_order", "sort_date"]


def _existing_entries(manager_email, cid=None):
    """Записи історії менеджера (або одного клієнта), найстаріші першими."""
    filters = {"manager": manager_email}
    if cid:
        filters["customer"] = cid
    return frappe.get_all("SAS Call Log Entry", filters=filters, fields=_ENTRY_FIELDS, order_by="creation asc")


def _preload_entries(manager_email):
    """Усі записи менеджера одним запитом: {ID клієнта: [записи]} — замість запиту на кожен рядок."""
    by_customer = {}
    for entry in _existing_entries(manager_email):
        by_customer.setdefault(str(entry.customer), []).append(entry)
    return by_customer


def _import_resume(cid, cell, manager_email, report, dry_run, today=None, existing=None):
    """Комірка «Резюме» → записи SAS Call Log Entry (§4.3, перезапис — рішення 2026-12-18).

    Порядок і дати — з resume_parser. Рядок комірки зіставляється з наявним записом
    за датою і текстом: знайдений — оновлюється позиція/sort_date; ні — створюється.
    Записи імпорту (з sheet_order), яких немає в комірці, — архівуються і видаляються.
    Ручні записи (без sheet_order) не видаляються. Порожня комірка нічого не змінює.
    """
    stats = report["resume"]
    if not cell or not str(cell).strip():
        return
    records, parse_stats = parse_resume_cell(cell, today)
    for key, value in parse_stats.items():
        stats[key] = stats.get(key, 0) + value

    if existing is None:
        existing = _existing_entries(manager_email, cid)
    # Зіставлення за ключем через словник (раніше — повний перебір pool для кожного рядка).
    by_key = {}
    for e in existing:
        by_key.setdefault(_entry_key(e.entry_date, e.text), []).append(e)
    plan = []
    for rec in records:
        bucket = by_key.get(_entry_key(rec.entry_date, rec.text))
        if bucket:
            plan.append(("match", bucket.pop(0), rec))  # найстаріший наявний запис першим
        else:
            plan.append(("create", None, rec))
    # Імпортовані (sheet_order > 0), яких більше немає в комірці. Ручні записи мають 0.
    stale = [e for bucket in by_key.values() for e in bucket if (e.sheet_order or 0) > 0]

    for action, match, rec in plan:
        if action == "match":
            stats["matched"] += 1
            if match.sheet_order != rec.sheet_order or str(match.sort_date or "")[:10] != str(rec.sort_date or ""):
                stats["order_updated"] += 1
        else:
            stats["created"] += 1
    stats["archived"] += len(stale)
    if dry_run:
        return

    for e in stale:
        _archive_and_delete_entry(e.name, manager_email)
    for action, match, rec in plan:
        if action == "match":
            if match.sheet_order != rec.sheet_order or str(match.sort_date or "")[:10] != str(rec.sort_date or ""):
                frappe.db.set_value(
                    LOG_DOCTYPE, match.name, {"sheet_order": rec.sheet_order, "sort_date": rec.sort_date},
                    update_modified=False,
                )
            continue
        created_at = None
        if rec.entry_date:
            # created_at від дати запису — щоб старіші дати не виглядали новими (створення ≠ розмова).
            created_at = _datetime.combine(rec.entry_date, _time(12, 0))
        frappe.get_doc(
            {
                "doctype": LOG_DOCTYPE,
                "customer": cid,
                "manager": manager_email,
                "author": manager_email,
                "entry_date": rec.entry_date,
                "result": d.RESULT_OTHER,
                "text": rec.text,
                "sheet_order": rec.sheet_order,
                "sort_date": rec.sort_date,
                "created_at": created_at,
            }
        ).insert(ignore_permissions=True)


def import_personal(manager_email=None, sheet_id=None, sheet_name=None, dry_run=True, limit=None):
    """Імпорт персональної таблиці менеджера в ERP (TZ-06 Фаза 4, T11).

    dry-run за замовчуванням: звіт у консоль, без запису. `limit` — перші N рядків
    (для перевірки на малій вибірці). Порожні комірки існуючі значення не очищують.
    """
    if isinstance(dry_run, str):
        dry_run = dry_run.strip().lower() != "false"
    manager_email = (manager_email or "").strip().lower()
    config = get_personal_sync_config(manager_email)
    sheet_id = sheet_id or (config.spreadsheet_id if config else None)
    sheet_name = sheet_name or (config.sheet_name if config else None)

    report = {
        "manager": manager_email,
        "sheet_id": sheet_id,
        "sheet_name": sheet_name,
        "dry_run": dry_run,
        "rows_total": 0,
        "rows_updated": 0,
        "cells_changed": 0,
        "not_found": [],
        "skipped_values": [],
        "workflow_skipped": [],
        "workflow_notes": [],
        "resume": {
            "created": 0, "matched": 0, "order_updated": 0, "archived": 0,
            "lines": 0, "explicit": 0, "year_inferred": 0, "year_unresolved": 0,
            "no_date": 0, "year_fixed": 0, "order_warnings": 0, "empty_text": 0, "truncation_skipped": 0,
        },
        "errors": [],
    }

    if not manager_email:
        raise frappe.ValidationError("Вкажіть manager_email або переконайтесь, що налаштування є в SAS Personal Sync Settings.")
    if not sheet_id or not sheet_name:
        raise frappe.ValidationError(f"Немає налаштувань персональної синхронізації для {manager_email or '(не вказано)'}")

    sheet = _get_client().open_by_key(sheet_id)
    try:
        ws = sheet.worksheet(sheet_name)
    except gs.exceptions.WorksheetNotFound:
        raise frappe.ValidationError(f"Аркуш '{sheet_name}' не знайдено в таблиці {sheet_id}")

    header, body = _read_personal_sheet(ws)
    # Строга перевірка заголовків (§5.1): імпорт лише у відомий склад колонок.
    if [str(h).strip() for h in header[: len(PERSONAL_TITLES)]] != PERSONAL_TITLES:
        raise frappe.ValidationError(
            f"Заголовки аркуша '{sheet_name}' не збігаються зі складом персональної синхронізації."
            f" Очікувалось: {PERSONAL_TITLES}. Отримано: {[str(h).strip() for h in header[: len(PERSONAL_TITLES)]]}"
        )
    idx = {title: i for i, title in enumerate(PERSONAL_TITLES)}

    if limit:
        body = body[: int(limit)]
    report["rows_total"] = len(body)

    # Лише реальні колонки Customer Manager: «resume» і «synced» — не поля БД (§3).
    row_fields = ["name"] + list(_MANAGER_FIELDS)
    total = len(body)
    started = time.time()
    print(f"[personal_import] старт: {manager_email}, рядків={total}, dry_run={dry_run}", flush=True)
    preloaded = _preload_entries(manager_email)
    seen = set()
    for i, r in enumerate(body, 1):
        cid = str(r[0] or "").strip() if r else ""
        if not cid:
            continue
        # Повторний рядок того самого клієнта читає БД наново: попередній рядок уже міг створити записи.
        existing = None if cid in seen else preloaded.pop(cid, [])
        seen.add(cid)
        try:
            _import_row(cid, r, idx, row_fields, manager_email, report, dry_run, existing)
        except Exception as e:  # noqa: BLE001 — один рядок не валить весь імпорт
            report["errors"].append({"customer": cid, "error": str(e)[:300]})
        if i % PROGRESS_EVERY == 0 or i == total:
            # Прогрес у лог (flush — щоб було видно до завершення задачі).
            print(
                f"[personal_import] {i}/{total} за {time.time() - started:.0f} с: "
                f"оновлено={report['rows_updated']}, створено записів={report['resume']['created']}, "
                f"перезаписано={report['resume']['archived']}, помилок={len(report['errors'])}",
                flush=True,
            )
    report["seconds"] = round(time.time() - started, 1)

    print({k: v for k, v in report.items() if k not in ("errors",)}, flush=True)
    if report["errors"]:
        print("ПОМИЛКИ:")
        for item in report["errors"][:50]:
            print(item)
    if dry_run:
        print("DRY RUN: жодного запису в ERP не зроблено.")
    return report


def _import_row(cid, row, idx, row_fields, manager_email, report, dry_run, existing=None):
    """Один рядок таблиці → оновлення Customer Manager + «Резюме» (§4.2, §5.2)."""
    current = frappe.db.get_value(
        "Customer Manager", {"parent": cid, "user": manager_email}, row_fields, as_dict=True
    )
    if not current:
        report["not_found"].append(cid)
        return

    def cell(title):
        i = idx[title]
        return str(row[i] or "").strip() if i < len(row) else ""

    updates = {}
    for field, title in PERSONAL_COLUMNS:
        if field in _IMPORT_SKIP:
            continue
        raw = cell(title)
        if not raw:
            continue  # порожнє не очищує існуюче значення (§5.2)
        cur = current.get(field)

        if field in _IMPORT_DATE_FIELDS:
            iso = _from_sheet_date(raw)
            if iso is None:
                report["skipped_values"].append({"customer": cid, "field": title, "value": raw, "reason": "невалідна дата"})
                continue
            new = iso
        elif field == "ltv":
            try:
                new = float(raw.replace(" ", "").replace(",", "."))
            except ValueError:
                report["skipped_values"].append({"customer": cid, "field": title, "value": raw, "reason": "не число"})
                continue
        elif field == "retention":
            try:
                new = int(float(raw.replace(" ", "").replace(",", ".")))
            except ValueError:
                report["skipped_values"].append({"customer": cid, "field": title, "value": raw, "reason": "не ціле"})
                continue
        else:
            allowed = _SELECT_SOURCES.get(field)
            if allowed is not None and raw not in allowed:
                report["skipped_values"].append({"customer": cid, "field": title, "value": raw, "reason": "немає в довіднику"})
                continue
            new = raw
            # T12: заборонені для прямого застосування значення CJ — не застосовуємо (§4.2 п.16).
            if field == "customer_journey" and raw in d.CJ_DIRECT_FORBIDDEN and not _same_value(field, cur, new):
                report["workflow_skipped"].append({"customer": cid, "field": title, "value": raw})
                continue

        if _same_value(field, cur, new):
            continue
        updates[field] = new

    # Причина зняття без CJ=УВ — технічно припустимо (адмін), але помічаємо у звіті (T12).
    if "removal_reason" in updates:
        final_cj = str(updates.get("customer_journey", current.get("customer_journey") or ""))
        # «УВ» — значення CJ з dictionaries.md §1 (CJ_NOT_BOUGHT_RELEASE); окремої
        # константи немає, порівнюємо з літералом (§4.2 ТЗ-06 п.16).
        if final_cj != "УВ":
            report["workflow_notes"].append({"customer": cid, "note": f"removal_reason={updates['removal_reason']} без CJ=УВ (CJ={final_cj or 'порожньо'}) — перевірити на T12"})

    _import_resume(cid, cell("Резюме"), manager_email, report, dry_run, existing=existing)

    if not updates:
        return
    report["rows_updated"] += 1
    report["cells_changed"] += len(updates)
    if dry_run:
        return
    frappe.db.set_value("Customer Manager", current.name, updates, update_modified=True)
    # Кластер — похідне поле (§3): перерахунок, якщо змінено джерела формули.
    if any(f in updates for f in ("retention", "last_purchase_date", "abc", "customer_journey", "acquired_date")):
        refresh_cluster(current.name)
