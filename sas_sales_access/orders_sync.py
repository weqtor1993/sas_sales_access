"""Обмін замовленнями ERP ↔ Google-таблиця (TZ-07, етап 5; рішення R-66).

Зараз реалізовано лише **створення листа `замовлення_erp` із заголовками** (T5.3).
Імпорт (таблиця → ERP) і експорт (ERP → таблиця) — T5.4–T5.6, окремі функції за зразком `personal_sync.py`.

Правила листа:
- один лист-обмін на таблицю (на напрямок); назва — `замовлення_erp`;
- **рядок = позиція замовлення**; ID замовлення (R-66) однаковий на всіх рядках замовлення;
- склад і порядок колонок — `ORDER_COLUMNS`; заголовки перевіряються строго (`frappe.ValidationError`);
- скрипт нічого не очищає (`wipe` недоступний): лист із даними з іншими заголовками не змінюється;
  лист без даних (лише заголовки) дозволено переписати — поки склад колонок погоджується.

Запуск (dry-run за замовчуванням):
    bench --site frontend execute sas_sales_access.orders_sync.create_orders_sheet \
        --kwargs "{'sheet_id': '<id таблиці>', 'dry_run': False}"
"""

import frappe
import gspread as gs

from .sheets_export import _get_client

ORDERS_SHEET = "замовлення_erp"

# Рівні колонки:
#   order — значення на замовлення, повторюється на кожному його рядку (різні значення = конфлікт у звіті);
#   row   — значення позиції;
#   sum   — сума по позиції; сума по ID замовлення = сума замовлення (звірка грошей, Додаток Г.3);
#   ctrl  — тільки для звірки, в ERP не записується;
#   sys   — службова, пише скрипт.
# Третій елемент — куди піде в ERP (SO — Sales Order, SOI — рядок замовлення).
ORDER_COLUMNS = [
	# (ключ, заголовок, рівень, куди в ERP)
	("name", "ID замовлення", "order", "SO.name (R-66)"),
	("date", "Дата замовлення", "order", "SO.transaction_date"),
	("customer_id", "ID клієнта", "order", "SO.customer (1-й спосіб зіставлення)"),
	("customer_name", "ПІБ клієнта", "order", "SO.customer (3-й спосіб)"),
	("manager", "Менеджер", "order", "SO.sas_manager"),
	("channel", "Рекламний канал", "order", "SO.sas_sales_source"),
	("buyer_type", "Тип покупця", "order", "SO.sas_buyer_type (ФО / ФОП)"),
	("fop", "ФОП", "order", "SO.sas_fop (КОЕ, КЮІ, РГБ, 💰)"),
	("payment_method", "Спосіб оплати", "order", "SO.sas_payment_method"),
	("payment_status", "Статус оплати", "order", "SO.sas_payment_status"),
	("advance", "Аванс, грн", "sum", "SO.sas_advance"),
	("docs_status", "Статус документів", "order", "SO.sas_docs_status"),
	("invoice_no", "Номер рахунку", "order", "SO.sas_invoice_no"),
	("receipt_status", "Статус чека", "order", "SO.sas_receipt_status"),
	("receipt_no", "Номер чека", "order", "SO.sas_receipt_no"),
	("receipt_url", "Посилання на чек", "order", "SO.sas_receipt_url"),
	("delivery_status", "Статус доставки", "order", "SO.sas_delivery_status"),
	("carrier", "Перевізник", "order", "SO.sas_carrier"),
	("ttn", "ТТН", "order", "SO.sas_ttn"),
	("recipient_name", "ПІБ одержувача", "order", "Address / Contact замовлення (R-55)"),
	("recipient_phone", "Телефон одержувача", "order", "Contact замовлення; 2-й спосіб зіставлення клієнта"),
	("recipient_city", "Населений пункт", "order", "Address замовлення"),
	("recipient_region", "Область", "order", "Address замовлення"),
	("recipient_branch", "Відділення", "order", "Address замовлення"),
	("supplier", "Постачальник (склад)", "row", "SOI.supplier (+ SO.sas_supplier; R-51)"),
	("item", "Товар (артикул)", "row", "SOI.item_code"),
	("saw_length", "Довжина пили, м", "row", "→ SOI.qty у метрах = довжина × к-сть (пили)"),
	("qty", "Кількість", "row", "SOI.qty"),
	("price_client", "Ціна клієнта (РРЦ)", "row", "SOI.sas_price_client"),
	("price_client_cur", "Валюта РРЦ", "row", "SOI.sas_price_client_currency"),
	("price_supplier", "Ціна входу (дилер)", "row", "SOI.sas_price_supplier"),
	("price_supplier_cur", "Валюта входу", "row", "SOI.sas_price_currency"),
	("rate_client", "Курс клієнта", "row", "SOI.sas_rate_client"),
	("rate_manager", "Курс менеджера", "row", "SOI.sas_rate_manager"),
	("delivery_amount", "Доставка, грн", "sum", "SOI.sas_delivery_amount"),
	("amount", "Вартість, грн", "sum", "SOI.amount → SO.grand_total (сума клієнта)"),
	("cost", "Витрати, грн", "sum", "SO.sas_cost_total + sas_cost_fixed (історія без формул)"),
	("profit", "Прибуток, грн", "ctrl", "не записується; звірка з sas_profit"),
	("salary_paid", "ЗП виплачено", "order", "SO.sas_salary_paid"),
	("batch_no", "Поставка (партія)", "order", "SO.sas_batch_no (віконка)"),
	("eur_usd", "Коефіцієнт € → $", "order", "SO.sas_eur_usd (віконка)"),
	("reconcile_status", "Статус звірки", "order", "SO.sas_reconcile_status"),
	("reconcile_period", "Погоджено бухгалтером", "order", "SO.sas_reconcile_period"),
	("reconcile_date", "Дата проведення", "order", "SO.sas_reconcile_date"),
	("source_row", "Рядок у листі «Замовлення»", "ctrl", "не записується; для діагностики і звіту незіставлених"),
	("synced", "Синхронізовано з ERP", "sys", "пише скрипт"),
	("result", "Результат обміну", "sys", "пише скрипт (ок / конфлікт / помилка)"),
]

ORDER_TITLES = [c[1] for c in ORDER_COLUMNS]
assert len(set(ORDER_TITLES)) == len(ORDER_TITLES), "заголовки колонок мають бути унікальними"


def plan_orders_sheet(header, body):
	"""Що робити з наявним листом: `create` | `ok` | `rewrite_header` | `error` (чиста функція, без запису).

	`header` — перший рядок листа (або []), `body` — непорожні рядки під ним.
	"""
	current = [str(h).strip() for h in header]
	while current and not current[-1]:
		current.pop()
	if not current and not body:
		return "create"
	if current == ORDER_TITLES:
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


def create_orders_sheet(sheet_id, sheet_name=ORDERS_SHEET, dry_run=True):
	"""Створює лист `замовлення_erp` із заголовками у вказаній таблиці (T5.3).

	Лист без даних (немає або лише заголовки) створюється/оновлюється; лист із даними і чужими заголовками — помилка.
	Нічого не очищає, інших листів не чіпає.
	"""
	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	if not sheet_id:
		raise frappe.ValidationError("Вкажіть sheet_id таблиці.")

	spreadsheet = _get_client().open_by_key(sheet_id)
	try:
		ws = spreadsheet.worksheet(sheet_name)
		header, body = _read_header_and_body(ws)
	except gs.exceptions.WorksheetNotFound:
		ws, header, body = None, [], []

	action = plan_orders_sheet(header, body)
	report = {"sheet_id": sheet_id, "sheet": sheet_name, "title": spreadsheet.title, "action": action, "columns": len(ORDER_TITLES), "rows_with_data": len(body), "dry_run": dry_run}

	if action == "error":
		raise frappe.ValidationError(
			f"Лист «{sheet_name}» уже містить дані ({len(body)} рядків) і інші заголовки — нічого не змінено. Заголовки: {header}"
		)
	if dry_run or action == "ok":
		print(report)
		if dry_run:
			print(f"DRY RUN: заголовки ({len(ORDER_TITLES)}): {ORDER_TITLES}")
		return report

	if ws is None:
		ws = spreadsheet.add_worksheet(title=sheet_name, rows=1000, cols=len(ORDER_TITLES))
	elif ws.col_count < len(ORDER_TITLES):
		ws.resize(cols=len(ORDER_TITLES))
	ws.update(values=[ORDER_TITLES], range_name="A1")
	# Вигляд: заголовок жирний, закріплений рядок, ширина колонок за замовчуванням.
	ws.freeze(rows=1)
	ws.format("1:1", {"textFormat": {"bold": True}})
	print(report)
	return report


def columns_markdown():
	"""Таблиця колонок для довідки (docs/reference/orders-sheet.md)."""
	levels = {"order": "замовлення", "row": "позиція", "sum": "сума", "ctrl": "контроль", "sys": "службова"}
	lines = ["| № | Колонка листа | Рівень | Куди в ERP |", "|---|---|---|---|"]
	for n, (_, title, level, target) in enumerate(ORDER_COLUMNS, start=1):
		lines.append(f"| {n} | {title} | {levels[level]} | {target} |")
	return "\n".join(lines)
