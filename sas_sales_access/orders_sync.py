"""Обмін замовленнями ERP ↔ Google-таблиця (TZ-07, етап 5; рішення R-66).

Зараз реалізовано лише **створення листа `замовлення_erp` із заголовками** (T5.3).
Імпорт (таблиця → ERP) і експорт (ERP → таблиця) — T5.4–T5.6, окремі функції за зразком `personal_sync.py`.

Правила листа:
- один лист-обмін на таблицю (на напрямок); назва — `замовлення_erp`;
- **рядок = позиція замовлення**; ID замовлення (R-66) однаковий на всіх рядках замовлення;
- склад і порядок колонок — `ORDER_COLUMNS`; заголовки перевіряються строго (`frappe.ValidationError`);
- скрипт нічого не очищає (`wipe` недоступний): лист із даними з іншими заголовками не змінюється;
  лист без даних (лише заголовки) дозволено переписати — поки склад колонок погоджується.

Запуск (dry-run за замовчуванням; calc_type: пили — первинка-1 і 2, стандартний — вторинка, віконка):
    bench --site frontend execute sas_sales_access.orders_sync.create_orders_sheet \
        --kwargs "{'sheet_id': '<id таблиці>', 'calc_type': 'пили', 'dry_run': False}"
"""

import frappe
import gspread as gs

from .sheets_export import _get_client

ORDERS_SHEET = "замовлення_erp"

# Склад колонок повторює порядок і назви листа «Замовлення» первинки-1 (рішення власника 2026-12-23: «максимально
# наблизити до того, що є», щоб лист заповнювався простими посиланнями на лист «Замовлення»). Нове — лише перша колонка
# «ID замовлення» і службові в кінці. Не переносяться (рішення T4.1, R-44): оплата доставки, швидке замовлення, зварка,
# коробка, метраж, сталь, послуги, борги (T-SUP), звірки; LTV рахує ERP.
#
# Рівні колонки:
#   order — значення на замовлення, повторюється на кожному його рядку (різні значення = конфлікт у звіті);
#   row   — значення позиції;
#   sum   — сума по позиції; сума по ID замовлення = сума замовлення (звірка грошей, Додаток Г.3);
#   ctrl  — тільки для звірки/діагностики, в ERP не записується;
#   sys   — службова, пише скрипт.
# Четвертий елемент — куди піде в ERP (SO — Sales Order, SOI — рядок замовлення).
# П'ятий (необов'язковий) — типи розрахунку напрямку, де колонка потрібна (за замовчуванням усі).
SAW, WINDOW = ("пили",), ("віконка",)

ORDER_COLUMNS = [
	# (ключ, заголовок, рівень, куди в ERP[, типи розрахунку])
	("name", "ID замовлення", "order", "SO.name (R-66)"),
	("date", "Дата", "order", "SO.transaction_date"),
	("channel", "Рекламний канал (рк)", "order", "SO.sas_sales_source"),
	("customer_id", "ID клієнта", "order", "SO.customer (1-й спосіб зіставлення; є лише в первинці-1)"),
	("customer_name", "ПІБ клієнта", "order", "SO.customer (3-й спосіб зіставлення)"),
	("item", "Товар", "row", "SOI.item_code"),
	("saw_length", "Довжина пили", "row", "→ SOI.qty у метрах = довжина × к-сть", SAW),
	("qty", "К-сть", "row", "SOI.qty"),
	("price_client", "Ціна клієнт (РРЦ)", "row", "SOI.sas_price_client (валюта — з прайсу товару)"),
	("price_supplier", "Ціна дилер", "row", "SOI.sas_price_supplier (валюта — з прайсу товару)"),
	("rate_client", "Курс клієнта", "row", "SOI.sas_rate_client"),
	("rate_manager", "Курс менеджера", "row", "SOI.sas_rate_manager"),
	("batch_no", "Поставка (партія)", "order", "SO.sas_batch_no", WINDOW),
	("eur_usd", "Коефіцієнт € → $", "order", "SO.sas_eur_usd", WINDOW),
	("delivery_amount", "Доставка", "sum", "SOI.sas_delivery_amount"),
	("advance", "Аванс", "sum", "SO.sas_advance"),
	("amount", "Вартість замовлення", "sum", "SOI.amount → SO.grand_total (сума клієнта)"),
	("cost", "Витрати", "sum", "SO.sas_cost_total + sas_cost_fixed (історія без формул)"),
	("profit", "Дохід", "ctrl", "не записується; звірка з sas_profit"),
	("salary_paid", "Оплата з-п", "order", "SO.sas_salary_paid (о / − / −20 → розбір скриптом)"),
	("manager", "Менеджер", "order", "SO.sas_manager"),
	("payment_status", "Статус оплати", "order", "SO.sas_payment_status"),
	("delivery_status", "Статус доставки", "order", "SO.sas_delivery_status"),
	("docs", "Документи", "order", "розбір скриптом: SO.sas_buyer_type, SO.sas_fop, SO.sas_docs_status, SO.sas_payment_method (Додаток Б.6)"),
	("receipt", "Чек", "order", "розбір скриптом: SO.sas_receipt_status / sas_receipt_no / sas_receipt_url, SO.sas_payment_method"),
	("supplier", "Склад (постачальник)", "row", "SOI.supplier (+ SO.sas_supplier; R-51)"),
	("carrier", "Вибір пошти", "order", "SO.sas_carrier"),
	("recipient_phone", "Телефон", "order", "адреса доставки (текст); 2-й спосіб зіставлення клієнта"),
	("recipient_city", "Нас. пункт", "order", "адреса доставки (текст)"),
	("recipient_region", "Область", "order", "адреса доставки (текст)"),
	("recipient_branch", "Відділення", "order", "адреса доставки (текст)"),
	("recipient_name", "ПІБ отримувача", "order", "адреса доставки (текст)"),
	("ttn", "Номер ТТН", "order", "SO.sas_ttn"),
	("source_row", "Рядок у листі «Замовлення»", "ctrl", "не записується; діагностика і звіт незіставлених"),
	("synced", "Синхронізовано з ERP", "sys", "пише скрипт"),
	("result", "Результат обміну", "sys", "пише скрипт (ок / конфлікт / помилка)"),
]


def columns_for(calc_type="пили"):
	"""Колонки листа для типу розрахунку напрямку (колонки напрямку — лише там, де потрібні)."""
	return [c for c in ORDER_COLUMNS if len(c) < 5 or calc_type in c[4]]


ORDER_TITLES = [c[1] for c in ORDER_COLUMNS]  # усі колонки (повний набір)
assert len(set(ORDER_TITLES)) == len(ORDER_TITLES), "заголовки колонок мають бути унікальними"


def titles_for(calc_type="пили"):
	return [c[1] for c in columns_for(calc_type)]


def plan_orders_sheet(header, body, titles=None):
	"""Що робити з наявним листом: `create` | `ok` | `rewrite_header` | `error` (чиста функція, без запису).

	`header` — перший рядок листа (або []), `body` — непорожні рядки під ним, `titles` — очікувані заголовки.
	"""
	titles = titles or ORDER_TITLES
	current = [str(h).strip() for h in header]
	while current and not current[-1]:
		current.pop()
	if not current and not body:
		return "create"
	if current == titles:
		return "ok"
	if not body:
		return "rewrite_header"  # даних немає — склад колонок ще погоджується
	return "error"


def _read_header_and_body(ws):
	values = ws.get_all_values()
	if not values:
		return [], []
	body = [r for r in values[1:] if any((c or "").strip() for c in r)]
	return values[0], body


def create_orders_sheet(sheet_id, sheet_name=ORDERS_SHEET, calc_type="пили", dry_run=True):
	"""Створює лист `замовлення_erp` із заголовками у вказаній таблиці (T5.3).

	Лист без даних (немає або лише заголовки) створюється/оновлюється; лист із даними і чужими заголовками — помилка.
	Нічого не очищає, інших листів не чіпає.
	"""
	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	if not sheet_id:
		raise frappe.ValidationError("Вкажіть sheet_id таблиці.")
	titles = titles_for(calc_type)

	spreadsheet = _get_client().open_by_key(sheet_id)
	try:
		ws = spreadsheet.worksheet(sheet_name)
		header, body = _read_header_and_body(ws)
	except gs.exceptions.WorksheetNotFound:
		ws, header, body = None, [], []

	action = plan_orders_sheet(header, body, titles)
	report = {"sheet_id": sheet_id, "sheet": sheet_name, "title": spreadsheet.title, "action": action, "calc_type": calc_type, "columns": len(titles), "rows_with_data": len(body), "dry_run": dry_run}

	if action == "error":
		raise frappe.ValidationError(
			f"Лист «{sheet_name}» уже містить дані ({len(body)} рядків) і інші заголовки — нічого не змінено. Заголовки: {header}"
		)
	if dry_run or action == "ok":
		print(report)
		if dry_run:
			print(f"DRY RUN: заголовки ({len(titles)}): {titles}")
		return report

	if ws is None:
		ws = spreadsheet.add_worksheet(title=sheet_name, rows=1000, cols=len(titles))
	elif ws.col_count < len(titles):
		ws.resize(cols=len(titles))
	if action == "rewrite_header":
		ws.batch_clear(["1:1"])  # лише рядок заголовка; даних у листі немає (перевірено вище)
	ws.update(values=[titles], range_name="A1")
	# Вигляд: заголовок жирний, закріплений рядок, ширина колонок за замовчуванням.
	ws.freeze(rows=1)
	ws.format("1:1", {"textFormat": {"bold": True}})
	print(report)
	return report


def columns_markdown(calc_type=None):
	"""Таблиця колонок для довідки (docs/reference/orders-sheet.md)."""
	levels = {"order": "замовлення", "row": "позиція", "sum": "сума", "ctrl": "контроль", "sys": "службова"}
	lines = ["| № | Колонка листа | Рівень | Напрямки | Куди в ERP |", "|---|---|---|---|---|"]
	for n, col in enumerate(ORDER_COLUMNS, start=1):
		_, title, level, target = col[:4]
		where = "лише " + ", ".join(col[4]) if len(col) > 4 else "усі"
		lines.append(f"| {n} | {title} | {levels[level]} | {where} | {target} |")
	return "\n".join(lines)
