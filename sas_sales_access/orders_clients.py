"""Зіставлення клієнтів із таблиці замовлень з клієнтами ERP (TZ-07, T5.2; рішення власника 2026-12-23).

У таблицях вторинки, первинки-2 і віконки немає ID клієнта в листі «Замовлення». Власник підтягує його формулою
за ПІБ із листа «адреса доставки» (колонка «ID клієнта»). Для клієнтів, у яких ID там невідомий («ЗАПОВНИТИ», «сайт»,
неіснуючий), цей скрипт шукає клієнта в ERP і вписує ID в «адреса доставки» — тоді формула в «Замовлення» його підхопить.

Правила:
- вписуємо **лише впевнені збіги**: ПІБ точно збігається з одним клієнтом ERP, і телефон (якщо знайдено) вказує на того самого;
- решта (тільки телефон, ПІБ і телефон на різних клієнтів, неоднозначно, не знайдено) **не вписується**, а йде в лист
  `id_збіги` для перегляду власником (з кандидатами);
- клітинки з формулою не чіпаємо; перезаписуються лише клітинки з невалідним ID;
- лист `id_збіги` створюється лише якщо його немає (інакше — помилка); `wipe` недоступний.

Запуск (dry-run за замовчуванням):
    bench --site frontend execute sas_sales_access.orders_clients.fill_address_ids \
        --kwargs "{'sheet_id': '<id таблиці>', 'dry_run': True}"
"""

import re
from collections import Counter, defaultdict

import frappe

REVIEW_SHEET = "id_збіги"
ADDRESS_SHEET = "адреса доставки"
ORDERS_SHEET = "Замовлення"


def norm(text):
	"""Нормалізація ПІБ: регістр, ё→е, лише літери і цифри."""
	return re.sub(r"[^0-9a-zа-яіїєґё]+", " ", str(text or "").lower().replace("ё", "е")).strip()


def phone_key(text):
	"""Телефон → останні 9 цифр (без коду країни); менше 9 цифр — порожньо."""
	digits = re.sub(r"\D", "", str(text or ""))
	return digits[-9:] if len(digits) >= 9 else ""


def cell_id(value):
	if isinstance(value, float) and value.is_integer():
		value = int(value)
	return str(value).strip()


def erp_indexes():
	"""(ім'я клієнтів {id: ПІБ}, {нормалізований ПІБ: {id}}, {телефон: {id}}) з ERP."""
	customers = dict(frappe.db.sql("select name, customer_name from tabCustomer"))
	by_name = defaultdict(set)
	for name, customer_name in customers.items():
		by_name[norm(customer_name)].add(name)
	by_phone = defaultdict(set)
	for link, phone in frappe.db.sql(
		"select dl.link_name, cp.phone from `tabContact Phone` cp "
		"join `tabDynamic Link` dl on dl.parent = cp.parent and dl.link_doctype = 'Customer'"
	):
		if phone_key(phone):
			by_phone[phone_key(phone)].add(link)
	return customers, by_name, by_phone


def classify(name, phone, by_name, by_phone):
	"""→ (статус, кандидати). Статуси: confident | phone_only | conflict | ambiguous | none."""
	named = by_name.get(norm(name), set())
	phoned = by_phone.get(phone_key(phone), set()) if phone_key(phone) else set()
	if len(named) == 1 and (not phoned or phoned == named or named <= phoned):
		return "confident", sorted(named)
	if len(named) == 1 and phoned:
		return "conflict", sorted(named | phoned)
	if len(named) > 1:
		both = named & phoned
		return ("confident", sorted(both)) if len(both) == 1 else ("ambiguous", sorted(named | phoned))
	if len(phoned) == 1:
		return "phone_only", sorted(phoned)
	if len(phoned) > 1:
		return "ambiguous", sorted(phoned)
	return "none", []


STATUS_TEXT = {
	"confident": "впевнений збіг (ПІБ; телефон не суперечить)",
	"phone_only": "ПІБ не знайдено, збіг лише за телефоном",
	"conflict": "ПІБ і телефон вказують на різних клієнтів",
	"ambiguous": "кілька можливих клієнтів",
	"none": "не знайдено в ERP",
}


def fill_address_ids(sheet_id, address_sheet=ADDRESS_SHEET, orders_sheet=ORDERS_SHEET, dry_run=True):
	"""Вписує ID впевнено зіставлених клієнтів у «адреса доставки», решту виводить у лист `id_збіги`."""
	import gspread as gs

	from .sheets_export import _get_client

	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	spreadsheet = _get_client().open_by_key(sheet_id)
	ws = spreadsheet.worksheet(address_sheet)
	values = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
	formulas = ws.get_all_values(value_render_option="FORMULA")
	header = [str(h).strip().lower() for h in values[0]]
	try:
		i_id, i_name, i_phone = header.index("id клієнта"), header.index("піб клієнта"), header.index("телефон")
	except ValueError:
		raise frappe.ValidationError(f"У листі «{address_sheet}» не знайдено колонок «ID клієнта», «ПІБ клієнта», «телефон»: {values[0]}")

	customers, by_name, by_phone = erp_indexes()
	report = Counter()
	updates, review = [], []
	filled_names = set()
	for n, row in enumerate(values[1:], start=2):
		name = row[i_name] if len(row) > i_name else ""
		if not str(name).strip():
			continue
		report["rows"] += 1
		current = cell_id(row[i_id]) if len(row) > i_id else ""
		formula = formulas[n - 1][i_id] if len(formulas) >= n and len(formulas[n - 1]) > i_id else ""
		if current in customers:
			if norm(customers[current]) != norm(name):
				report["id_name_differs"] += 1
				review.append([n, name, current, "ID є, але ПІБ клієнта в ERP інший", current, customers[current], "ні"])
			continue
		if str(formula).startswith("="):
			report["skipped_formula"] += 1
			continue
		report["invalid_id"] += 1
		status, candidates = classify(name, row[i_phone] if len(row) > i_phone else "", by_name, by_phone)
		report[status] += 1
		label = "; ".join(f"{c} {customers.get(c, '')}" for c in candidates[:3])
		if status == "confident":
			updates.append({"range": gs.utils.rowcol_to_a1(n, i_id + 1), "values": [[int(candidates[0]) if candidates[0].isdigit() else candidates[0]]]})
			filled_names.add(norm(name))
		review.append([n, name, current, STATUS_TEXT[status], candidates[0] if len(candidates) == 1 else "", label, "так" if status == "confident" else "ні"])

	# Скільки рядків «Замовлення» без ID це закриє (формула в таблиці бере ID за ПІБ).
	orders = spreadsheet.worksheet(orders_sheet).get_all_values(value_render_option="UNFORMATTED_VALUE")
	oh = [str(h).strip().lower() for h in orders[0]]
	if "id" in oh and "піб" in oh:
		o_id, o_name = oh.index("id"), oh.index("піб")
		unresolved = [r for r in orders[1:] if len(r) > o_name and str(r[o_name]).strip() and isinstance(r[0], (int, float)) and cell_id(r[o_id] if len(r) > o_id else "") not in customers]
		report["order_rows_without_id"] = len(unresolved)
		report["order_rows_resolved_by_this"] = sum(1 for r in unresolved if norm(r[o_name]) in filled_names)

	report["to_write"] = len(updates)
	report["dry_run"] = dry_run
	if not dry_run:
		if updates:
			ws.batch_update(updates, value_input_option="RAW")
		_write_review(spreadsheet, review)
		report["review_rows"] = len(review)
	print(dict(report))
	for r in review[:15]:
		print(r)
	if dry_run:
		print("DRY RUN: таблицю не змінено.")
	return dict(report)


def _write_review(spreadsheet, review):
	import gspread as gs

	titles = ["Рядок у «адреса доставки»", "ПІБ клієнта", "Поточний ID", "Статус", "ID кандидата", "Кандидати в ERP", "Записано"]
	try:
		spreadsheet.worksheet(REVIEW_SHEET)
		raise frappe.ValidationError(f"Лист «{REVIEW_SHEET}» уже існує: перейменуйте або видаліть його вручну, запис лише в новий лист.")
	except gs.exceptions.WorksheetNotFound:
		pass
	ws = spreadsheet.add_worksheet(title=REVIEW_SHEET, rows=len(review) + 10, cols=len(titles))
	ws.update(values=[titles] + review, range_name="A1", value_input_option="RAW")
	ws.freeze(rows=1)
	ws.format("1:1", {"textFormat": {"bold": True}})


def apply_review_candidates(sheet_id, status_contains="лише за телефоном", placeholder="ЗАПОВНИТИ", dry_run=True):
	"""Вписує в «адреса доставки» кандидатів із листа `id_збіги`, які власник переглянув і підтвердив (T5.2).

	Беруться рядки, де «Статус» містить `status_contains`, «ID кандидата» один і не порожній, «Записано» = ні.
	Запис — лише якщо в «адреса доставки» клітинка досі дорівнює `placeholder` (не формула, не змінена власником) і ПІБ
	у рядку збігається з `id_збіги`. У `id_збіги` ставиться «Записано = так». Решта лишається як є."""
	import gspread as gs
	from gspread.utils import rowcol_to_a1

	from .sheets_export import _get_client

	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	spreadsheet = _get_client().open_by_key(sheet_id)
	address = spreadsheet.worksheet(ADDRESS_SHEET)
	values = address.get_all_values(value_render_option="UNFORMATTED_VALUE")
	formulas = address.get_all_values(value_render_option="FORMULA")
	header = [str(h).strip().lower() for h in values[0]]
	i_id, i_name = header.index("id клієнта"), header.index("піб клієнта")
	review = spreadsheet.worksheet(REVIEW_SHEET)
	rows = review.get_all_values(value_render_option="UNFORMATTED_VALUE")
	customers, _, _ = erp_indexes()

	report, writes, marks, skipped = Counter(), [], [], []
	for k, r in enumerate(rows[1:], start=2):
		if len(r) < 7 or status_contains not in str(r[3]) or str(r[6]).strip() != "ні":
			continue
		report["candidates"] += 1
		n, name, candidate = int(r[0]), r[1], cell_id(r[4])
		if not candidate or candidate not in customers:
			skipped.append((n, name, "кандидата немає в ERP"))
			continue
		cur = cell_id(values[n - 1][i_id]) if len(values) >= n and len(values[n - 1]) > i_id else ""
		formula = formulas[n - 1][i_id] if len(formulas) >= n and len(formulas[n - 1]) > i_id else ""
		if str(formula).startswith("=") or cur.upper() != placeholder.upper() or norm(values[n - 1][i_name]) != norm(name):
			skipped.append((n, name, f"у таблиці вже інше значення ({cur[:20]}) або рядок змінено"))
			continue
		writes.append({"range": rowcol_to_a1(n, i_id + 1), "values": [[int(candidate) if candidate.isdigit() else candidate]]})
		marks.append({"range": rowcol_to_a1(k, 7), "values": [["так"]]})
		report["to_write"] += 1
	report["skipped"] = len(skipped)
	report["dry_run"] = dry_run
	if not dry_run:
		if writes:
			address.batch_update(writes, value_input_option="RAW")
			review.batch_update(marks, value_input_option="RAW")
	print(dict(report))
	for s in skipped:
		print("пропущено:", s)
	if dry_run:
		print("DRY RUN: таблицю не змінено.")
	return dict(report)
