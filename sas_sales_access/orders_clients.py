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


PLACEHOLDER_FORMULA = re.compile(r'^=\s*if\(\s*istext\(\s*B\d+\s*\)\s*[;,]\s*"ЗАПОВНИТИ"\s*[;,]\s*\)\s*$', re.I)


def is_placeholder_cell(value, formula, placeholder="ЗАПОВНИТИ"):
	"""Клітинка «ID клієнта» ще не заповнена: текст-заглушка, звичайний або з шаблонної формули власника
	`=if(istext(B..);"ЗАПОВНИТИ";)`. Будь-яка інша формула — не заглушка."""
	if cell_id(value).upper() != placeholder.upper():
		return False
	formula = str(formula or "").strip()
	return not formula.startswith("=") or bool(PLACEHOLDER_FORMULA.match(formula))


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
		if str(formula).startswith("=") and not PLACEHOLDER_FORMULA.match(str(formula).strip()):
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
		if not is_placeholder_cell(cur, formula, placeholder) or norm(values[n - 1][i_name]) != norm(name):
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


# --- Нечіткий пошук для клієнтів, яких не вдалося зіставити точно (T5.2) -----------------------------------------------

STOP_WORDS = {"тов", "фоп", "пп", "тзов", "пат", "ат", "приватне", "підприємство", "компанія", "ооо", "ип", "чп", "фг", "сфг", "гк"}
_CANON = str.maketrans({"ё": "е", "ы": "и", "і": "и", "ї": "и", "є": "е", "э": "е", "й": "и", "ъ": None, "ь": None, "'": None, "’": None, "ʼ": None})
REVIEW_TITLES_V2 = [
	"Рядок у «адреса доставки»", "ПІБ клієнта", "ПІБ отримувача", "Телефон", "Місто / село", "Замовлень у «Замовлення»",
	"Кандидат 1", "Чому 1", "Кандидат 2", "Чому 2", "Кандидат 3", "Чому 3", "Оцінка", "ID (впишіть сюди ваше рішення)",
]


def name_tokens(text):
	"""Нормалізовані токени ПІБ/назви для нечіткого порівняння (без форм власності й ініціалів)."""
	words = norm(text).split()
	return [w.translate(_CANON) for w in words if w not in STOP_WORDS and len(w) > 1]


def _prefix(token):
	return token[:5]


def build_fuzzy_index(customers):
	"""Індекс для нечіткого пошуку: імена клієнтів і контактних осіб → токени; префікс токена → клієнти."""
	aliases = defaultdict(list)  # id → [(токени, показане ім'я)]
	for cid, name in customers.items():
		if name_tokens(name):
			aliases[cid].append((name_tokens(name), name))
	for cid, first, last in frappe.db.sql(
		"select dl.link_name, c.first_name, c.last_name from tabContact c "
		"join `tabDynamic Link` dl on dl.parent = c.name and dl.link_doctype = 'Customer'"
	):
		person = f"{first or ''} {last or ''}".strip()
		if person and cid in customers and len(name_tokens(person)) >= 1:
			aliases[cid].append((name_tokens(person), f"контакт: {person}"))
	prefix = defaultdict(set)
	for cid, items in aliases.items():
		for tokens, _ in items:
			for t in tokens:
				prefix[_prefix(t)].add(cid)
	return aliases, prefix


def fuzzy_candidates(query_names, phone, aliases, prefix, by_phone, by_phone_tail, limit=3):
	"""→ [(id, оцінка 0..1, причина)] найкращі кандидати за ПІБ/назвою (нечітко) і телефоном."""
	from difflib import SequenceMatcher

	scores = {}
	phone_full = by_phone.get(phone_key(phone), set()) if phone_key(phone) else set()
	tail = re.sub(r"\D", "", str(phone or ""))[-7:]
	phone_tail = by_phone_tail.get(tail, set()) if len(tail) == 7 else set()
	for weight, query in query_names:
		q = name_tokens(query)
		if not q:
			continue
		candidates = set()
		for t in q:
			candidates |= prefix.get(_prefix(t), set())
		for cid in candidates:
			for tokens, shown in aliases[cid]:
				best = [max(SequenceMatcher(None, t, a).ratio() for a in tokens) for t in q]
				score = sum(best) / len(q) * (0.9 if len(tokens) > len(q) + 1 else 1.0) * weight
				if len(q) > 1 and best[0] < 0.75:
					score *= 0.6  # прізвище (перше слово) не схоже: збіг лише за ім'ям/по батькові — хибний
				if score >= 0.7 and score > scores.get(cid, (0, ""))[0]:
					scores[cid] = (score, f"ПІБ схожий на «{shown}» ({score:.0%})")
	for cid in phone_full:
		old = scores.get(cid, (0, ""))
		scores[cid] = (min(1.0, old[0] + 0.35) if old[0] else 0.8, ((old[1] + "; ") if old[1] else "") + "телефон збігається")
	for cid in phone_tail - phone_full:
		old = scores.get(cid, (0, ""))
		scores[cid] = (min(1.0, old[0] + 0.15) if old[0] else 0.5, ((old[1] + "; ") if old[1] else "") + "збігаються останні 7 цифр телефону")
	ranked = sorted(scores.items(), key=lambda kv: -kv[1][0])[:limit]
	return [(cid, round(s, 2), why) for cid, (s, why) in ranked]


def review_remaining(sheet_id, placeholder="ЗАПОВНИТИ", dry_run=True):
	"""Для клієнтів «адреса доставки» зі значенням `placeholder` шукає кандидатів нечітко і **замінює** лист `id_збіги`
	(лише якщо це наш лист: заголовок збігається з попереднім або новим складом). ID у «адреса доставки» не пише:
	власник вписує рішення в колонку «ID (впишіть сюди ваше рішення)»."""
	import gspread as gs

	from .sheets_export import _get_client

	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	spreadsheet = _get_client().open_by_key(sheet_id)
	values = spreadsheet.worksheet(ADDRESS_SHEET).get_all_values(value_render_option="UNFORMATTED_VALUE")
	header = [str(h).strip().lower() for h in values[0]]
	col = {k: header.index(k) for k in ("id клієнта", "піб клієнта", "телефон", "місто / село", "піб отримувача") if k in header}
	if "місто / село" not in col and "населений пункт" in header:  # єдина назва колонки після address_normalize
		col["місто / село"] = header.index("населений пункт")
	customers, by_name, by_phone = erp_indexes()
	by_phone_tail = defaultdict(set)
	for key, ids in by_phone.items():
		by_phone_tail[key[-7:]] |= ids
	aliases, prefix = build_fuzzy_index(customers)

	orders = spreadsheet.worksheet(ORDERS_SHEET).get_all_values(value_render_option="UNFORMATTED_VALUE")
	oh = [str(h).strip().lower() for h in orders[0]]
	# У віконці в «Замовлення» немає колонки «піб» клієнта — лічильник замовлень тоді нульовий.
	order_count = Counter(norm(r[oh.index("піб")]) for r in orders[1:] if len(r) > oh.index("піб") and isinstance(r[0], (int, float))) if "піб" in oh else Counter()

	def get(row, key):
		return str(row[col[key]]).strip() if key in col and len(row) > col[key] else ""

	rows = []
	for n, row in enumerate(values[1:], start=2):
		if not get(row, "піб клієнта") or cell_id(row[col["id клієнта"]]).upper() != placeholder.upper():
			continue
		cands = fuzzy_candidates([(1.0, get(row, "піб клієнта")), (0.9, get(row, "піб отримувача"))], get(row, "телефон"), aliases, prefix, by_phone, by_phone_tail)
		cells = []
		for cid, score, why in cands:
			cells += [f"{cid} — {customers[cid]}", f"{why} [{score:.0%}]"]
		cells += [""] * (6 - len(cells))
		top = cands[0][1] if cands else 0
		grade = "імовірно той самий" if top >= 0.9 else ("можливо" if top >= 0.7 else ("слабкий збіг" if cands else "не знайдено"))
		rows.append([n, get(row, "піб клієнта"), get(row, "піб отримувача"), get(row, "телефон"), get(row, "місто / село"),
			order_count.get(norm(get(row, "піб клієнта")), 0)] + cells + [grade, ""])
	rows.sort(key=lambda r: -r[5])  # спочатку клієнти з найбільшою кількістю замовлень
	stat = Counter(r[12] for r in rows)
	report = {"clients": len(rows), "orders_covered": sum(r[5] for r in rows), **dict(stat), "dry_run": dry_run}
	if not dry_run:
		_replace_review(spreadsheet, rows)
	print(report)
	for r in rows[:10]:
		print(r[:2], r[5], r[6:8], r[12])
	if dry_run:
		print("DRY RUN: таблицю не змінено.")
	return report


def _replace_review(spreadsheet, rows):
	"""Очищає і заповнює лист `id_збіги`; чужий лист (інший заголовок) не чіпає."""
	import gspread as gs

	old_titles = ["Рядок у «адреса доставки»", "ПІБ клієнта", "Поточний ID", "Статус", "ID кандидата", "Кандидати в ERP", "Записано"]
	try:
		ws = spreadsheet.worksheet(REVIEW_SHEET)
		head = [str(h).strip() for h in ws.row_values(1)]
		if head[: len(old_titles)] != old_titles and head[: len(REVIEW_TITLES_V2)] != REVIEW_TITLES_V2:
			raise frappe.ValidationError(f"Лист «{REVIEW_SHEET}» має чужий заголовок {head[:5]} — не очищаю.")
		ws.clear()
	except gs.exceptions.WorksheetNotFound:
		ws = spreadsheet.add_worksheet(title=REVIEW_SHEET, rows=len(rows) + 10, cols=len(REVIEW_TITLES_V2))
	if ws.col_count < len(REVIEW_TITLES_V2):
		ws.resize(cols=len(REVIEW_TITLES_V2))
	ws.update(values=[REVIEW_TITLES_V2] + rows, range_name="A1", value_input_option="RAW")
	ws.freeze(rows=1)
	ws.format("1:1", {"textFormat": {"bold": True}})


def apply_top_candidates(sheet_id, grade="імовірно той самий", placeholder="ЗАПОВНИТИ", dry_run=True):
	"""Вписує в «адреса доставки» першого кандидата для рядків `id_збіги` з оцінкою `grade` (рішення власника 2026-12-23).

	Запис лише якщо клітинка досі `placeholder` (не формула), ПІБ збігається, кандидат є в ERP. Якщо власник сам вписав ID
	у колонку рішення — береться він. У `id_збіги` оцінка отримує позначку «— записано», рішення — записаний ID."""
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
	if [str(h).strip() for h in rows[0]][: len(REVIEW_TITLES_V2)] != REVIEW_TITLES_V2:
		raise frappe.ValidationError(f"Лист «{REVIEW_SHEET}» має інший склад колонок; спершу review_remaining.")
	customers, _, _ = erp_indexes()
	i_grade, i_top, i_decision = REVIEW_TITLES_V2.index("Оцінка"), REVIEW_TITLES_V2.index("Кандидат 1"), len(REVIEW_TITLES_V2) - 1

	report, writes, marks, skipped = Counter(), [], [], []
	for k, r in enumerate(rows[1:], start=2):
		if len(r) <= i_grade or str(r[i_grade]).strip() != grade:
			continue
		report["rows"] += 1
		n, name = int(r[0]), r[1]
		decided = cell_id(r[i_decision]) if len(r) > i_decision else ""
		candidate = decided or cell_id(str(r[i_top]).split(" — ")[0])
		cur = cell_id(values[n - 1][i_id]) if len(values) >= n and len(values[n - 1]) > i_id else ""
		formula = formulas[n - 1][i_id] if len(formulas) >= n and len(formulas[n - 1]) > i_id else ""
		if candidate not in customers:
			skipped.append((n, name, "кандидата немає в ERP"))
		elif not is_placeholder_cell(cur, formula, placeholder) or norm(values[n - 1][i_name]) != norm(name):
			skipped.append((n, name, f"у таблиці вже інше значення ({cur[:20]})"))
		else:
			writes.append({"range": rowcol_to_a1(n, i_id + 1), "values": [[int(candidate) if candidate.isdigit() else candidate]]})
			marks.append({"range": rowcol_to_a1(k, i_grade + 1), "values": [[f"{grade} — записано"]]})
			marks.append({"range": rowcol_to_a1(k, i_decision + 1), "values": [[int(candidate) if candidate.isdigit() else candidate]]})
			report["to_write"] += 1
	report["skipped"] = len(skipped)
	report["dry_run"] = dry_run
	if not dry_run and writes:
		address.batch_update(writes, value_input_option="RAW")
		review.batch_update(marks, value_input_option="RAW")
	print(dict(report))
	for s in skipped:
		print("пропущено:", s)
	if dry_run:
		print("DRY RUN: таблицю не змінено.")
	return dict(report)


AD_PREFIX = "ad"


def create_missing_clients(sheet_id, prefix=AD_PREFIX, placeholder="ЗАПОВНИТИ", managers=None, dry_run=True):
	"""Створює в ERP клієнтів для рядків «адреса доставки», яких не вдалося зіставити (рішення власника 2026-12-23).

	Клієнт отримує ID `<prefix>-N` (за замовчуванням `ad-1`, `ad-2`… — «ad» = адреса доставки; як `pvc-` для віконки),
	тип за ПІБ (ТОВ/ФОП/ФО), територія «Ukraine», контакт із телефоном. ID вписується в «адреса доставки».
	Ідемпотентно: якщо клієнт `<prefix>-*` з таким самим ПІБ уже є — береться він, дубль не створюється.
	`managers` — email менеджерів напрямку таблиці (Катя — первинка-1 і вторинка, Надя — первинка-2); вони призначаються
	новим клієнтам, а для повторно використаних додаються до наявних. Рядок `id_збіги` (якщо є) позначається «— створено»."""
	from gspread.utils import rowcol_to_a1

	from .brain_sheets_import import CUSTOMER_TYPE_BY_GROUP, TERRITORY
	from .customer_assignment import set_managers
	from .name_parser import customer_group_for
	from .sheets_export import _get_client

	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	spreadsheet = _get_client().open_by_key(sheet_id)
	address = spreadsheet.worksheet(ADDRESS_SHEET)
	values = address.get_all_values(value_render_option="UNFORMATTED_VALUE")
	formulas = address.get_all_values(value_render_option="FORMULA")
	header = [str(h).strip().lower() for h in values[0]]
	try:
		i_id, i_name, i_phone = header.index("id клієнта"), header.index("піб клієнта"), header.index("телефон")
	except ValueError:
		raise frappe.ValidationError(f"У листі «{ADDRESS_SHEET}» не знайдено колонок «ID клієнта», «ПІБ клієнта», «телефон»: {values[0]}")

	existing = {norm(n): c for c, n in frappe.db.sql("select name, customer_name from tabCustomer where name like %s", (f"{prefix}-%",))}
	numbers = [int(c.rsplit("-", 1)[1]) for c in existing.values() if c.rsplit("-", 1)[1].isdigit()]
	next_n = max(numbers or [0]) + 1

	report, writes, made = Counter(), [], {}
	for n, row in enumerate(values[1:], start=2):
		name = str(row[i_name]).strip() if len(row) > i_name else ""
		if not name:
			continue
		cur = cell_id(row[i_id]) if len(row) > i_id else ""
		formula = formulas[n - 1][i_id] if len(formulas) >= n and len(formulas[n - 1]) > i_id else ""
		if not is_placeholder_cell(cur, formula, placeholder):
			continue
		key = norm(name)
		if key in existing:
			cid = existing[key]
			report["reused"] += 1
		else:
			cid = f"{prefix}-{next_n}"
			next_n += 1
			existing[key] = cid
			made[cid] = (name, str(row[i_phone]).strip() if len(row) > i_phone else "")
			report["to_create"] += 1
		writes.append({"range": rowcol_to_a1(n, i_id + 1), "values": [[cid]]})
		print(n, cid, name)

	report["dry_run"] = dry_run
	if isinstance(managers, str):
		managers = [m for m in re.split(r"[\s,;]+", managers) if m]
	if not dry_run:
		for cid, (name, phone) in made.items():
			doc = frappe.get_doc({
				"doctype": "Customer", "customer_name": name[:140].rstrip(),
				"customer_type": CUSTOMER_TYPE_BY_GROUP[customer_group_for(name)], "territory": TERRITORY,
			})
			if managers:
				set_managers(doc, managers)
			doc.insert(ignore_permissions=True, set_name=cid)
			if phone:
				frappe.get_doc({
					"doctype": "Contact", "first_name": name[:140].rstrip(),
					"links": [{"link_doctype": "Customer", "link_name": cid}],
					"phone_nos": [{"phone": phone, "is_primary_phone": 1, "is_primary_mobile_no": 1}],
				}).insert(ignore_permissions=True)
		frappe.db.commit()
		if managers:
			assign_ad_clients(sheet_id, managers, prefix=prefix, dry_run=False, _address=(values, i_id))
		if writes:
			address.batch_update(writes, value_input_option="RAW")
		try:
			review = spreadsheet.worksheet(REVIEW_SHEET)
			rows = review.get_all_values(value_render_option="UNFORMATTED_VALUE")
			by_row = {int(r[0]): k for k, r in enumerate(rows[1:], start=2) if str(r[0]).isdigit()}
			marks = []
			for w in writes:
				n = int(re.sub(r"\D", "", w["range"]))
				if n in by_row:
					marks.append({"range": rowcol_to_a1(by_row[n], len(REVIEW_TITLES_V2)), "values": [[w["values"][0][0]]]})
					marks.append({"range": rowcol_to_a1(by_row[n], len(REVIEW_TITLES_V2) - 1), "values": [["створено в ERP"]]})
			if marks:
				review.batch_update(marks, value_input_option="RAW")
		except Exception as e:  # лист-довідник необов'язковий
			print("id_збіги не оновлено:", e)
	print(dict(report))
	if dry_run:
		print("DRY RUN: ERP і таблицю не змінено.")
	return dict(report)


def enrich_from_orders(sheet_id, placeholder="ЗАПОВНИТИ", apply_grade="імовірно той самий", dry_run=True):
	"""Для клієнтів «адреса доставки» без ID шукає додаткові телефони і ПІБ отримувача в рядках листа «Замовлення»
	(колонки «телефон», «піб отримувача» — там вони часто заповнені, а в «адреса доставки» ні) і повторює нечіткий пошук
	по всіх знайдених телефонах. Кандидат з оцінкою `apply_grade` вписується в «адреса доставки»; решта лишається
	без змін (далі — `create_missing_clients`). Порожні клітинки: `placeholder=''`."""
	from gspread.utils import rowcol_to_a1

	from .sheets_export import _get_client

	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	spreadsheet = _get_client().open_by_key(sheet_id)
	address = spreadsheet.worksheet(ADDRESS_SHEET)
	values = address.get_all_values(value_render_option="UNFORMATTED_VALUE")
	formulas = address.get_all_values(value_render_option="FORMULA")
	header = [str(h).strip().lower() for h in values[0]]
	try:
		i_id, i_name, i_phone, i_rec = header.index("id клієнта"), header.index("піб клієнта"), header.index("телефон"), header.index("піб отримувача")
	except ValueError:
		raise frappe.ValidationError(f"У листі «{ADDRESS_SHEET}» немає колонок «ID клієнта», «ПІБ клієнта», «телефон», «ПІБ отримувача»: {values[0]}")
	orders = spreadsheet.worksheet(ORDERS_SHEET).get_all_values(value_render_option="UNFORMATTED_VALUE")
	oh = [str(h).strip().lower() for h in orders[0]]
	try:
		o_name, o_phone, o_rec = oh.index("піб"), oh.index("телефон"), oh.index("піб отримувача")
	except ValueError:
		raise frappe.ValidationError(f"У листі «{ORDERS_SHEET}» немає колонок «піб», «телефон», «піб отримувача»: {orders[0]}")
	phones, recs = defaultdict(set), defaultdict(set)
	for r in orders[1:]:
		if len(r) > o_rec and str(r[o_name]).strip():
			key = norm(r[o_name])
			if phone_key(r[o_phone]):
				phones[key].add(str(r[o_phone]).strip())
			if str(r[o_rec]).strip():
				recs[key].add(str(r[o_rec]).strip())

	customers, by_name, by_phone = erp_indexes()
	by_phone_tail = defaultdict(set)
	for key, ids in by_phone.items():
		by_phone_tail[key[-7:]] |= ids
	aliases, prefix = build_fuzzy_index(customers)

	report, writes = Counter(), []
	for n, row in enumerate(values[1:], start=2):
		name = str(row[i_name]).strip() if len(row) > i_name else ""
		if not name:
			continue
		cur = cell_id(row[i_id]) if len(row) > i_id else ""
		formula = formulas[n - 1][i_id] if len(formulas) >= n and len(formulas[n - 1]) > i_id else ""
		if not is_placeholder_cell(cur, formula, placeholder):
			continue
		report["rows"] += 1
		key = norm(name)
		extra_phones = phones.get(key, set())
		extra_recs = recs.get(key, set())
		if extra_phones or extra_recs:
			report["has_extra_data"] += 1
		queries = [(1.0, name), (0.9, str(row[i_rec]))] + [(0.9, x) for x in sorted(extra_recs)]
		best = (0, None, "")
		for phone in [str(row[i_phone])] + sorted(extra_phones):
			for cid, score, why in fuzzy_candidates(queries, phone, aliases, prefix, by_phone, by_phone_tail, limit=1):
				if score > best[0]:
					best = (score, cid, why)
		if best[1] and best[0] >= 0.9 and apply_grade:
			report["to_write"] += 1
			writes.append({"range": rowcol_to_a1(n, i_id + 1), "values": [[int(best[1]) if best[1].isdigit() else best[1]]]})
			print(n, name, "→", best[1], customers[best[1]], f"{best[0]:.0%}", best[2])
	report["dry_run"] = dry_run
	if not dry_run and writes:
		address.batch_update(writes, value_input_option="RAW")
	print(dict(report))
	if dry_run:
		print("DRY RUN: таблицю не змінено.")
	return dict(report)


def assign_ad_clients(sheet_id, managers, prefix=AD_PREFIX, dry_run=True, _address=None):
	"""Додає менеджерів напрямку клієнтам `<prefix>-N`, ID яких стоїть у «адреса доставки» цієї таблиці
	(Катя — первинка-1 і вторинка, Надя — первинка-2; менеджер, який уже є в картці, не дублюється, інші не прибираються).
	Для вже створених клієнтів, коли `create_missing_clients` запускали без `managers`."""
	from .customer_assignment import _ensure_manager, normalize_managers, set_managers
	from .sheets_export import _get_client

	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	if isinstance(managers, str):
		managers = [m for m in re.split(r"[\s,;]+", managers) if m]
	managers = normalize_managers(managers)
	if not managers:
		raise frappe.ValidationError("Не вказано менеджерів")
	if _address:
		values, i_id = _address
		# ID у таблиці ще не записано в цьому прогоні — беремо клієнтів із ERP за ПІБ
		ids = set()
	else:
		values = _get_client().open_by_key(sheet_id).worksheet(ADDRESS_SHEET).get_all_values(value_render_option="UNFORMATTED_VALUE")
		i_id = [str(h).strip().lower() for h in values[0]].index("id клієнта")
		ids = {cell_id(r[i_id]) for r in values[1:] if len(r) > i_id and cell_id(r[i_id]).startswith(f"{prefix}-")}
	if _address:
		names = {norm(r[[str(h).strip().lower() for h in values[0]].index("піб клієнта")]) for r in values[1:]}
		ids = {c for c, n in frappe.db.sql("select name, customer_name from tabCustomer where name like %s", (f"{prefix}-%",)) if norm(n) in names}
	for m in managers:
		_ensure_manager(m)
	report = Counter()
	for cid in sorted(ids):
		doc = frappe.get_doc("Customer", cid)
		have = [r.user for r in doc.get("managers") or []]
		merged = list(dict.fromkeys(have + managers))
		if merged == have:
			report["already"] += 1
			continue
		report["to_assign"] += 1
		if not dry_run:
			set_managers(doc, merged)
			doc.save(ignore_permissions=True)
	if not dry_run:
		frappe.db.commit()
	report["dry_run"] = dry_run
	print(dict(report))
	return dict(report)


def _first_token_close(query, candidate_aliases, threshold=0.85):
	"""Перше слово запиту (прізвище) схоже на перше слово якогось імені кандидата: «Пашков Генадій» ≠ «Сергей Пашков Генадиевич»."""
	from difflib import SequenceMatcher

	q = name_tokens(query)
	# лише назва клієнта (контактні особи — «контакт: …» — не рахуються: збіг за контактом не доводить, що це той самий клієнт)
	return bool(q) and any(tokens and not shown.startswith("контакт:") and SequenceMatcher(None, q[0], tokens[0]).ratio() >= threshold for tokens, shown in candidate_aliases)


def add_missing_address_clients(sheet_id, managers=None, default_channel="База", link_score=0.9, prefix=AD_PREFIX, require_phone=True, dry_run=True):
	"""Клієнти з листа «Замовлення», ПІБ яких немає в «адреса доставки» (рішення власника 2026-12-24).

	Для кожного такого ПІБ: шукаємо в ERP (ПІБ точно / телефон з «Замовлення» → нечітко ≥ `link_score` з перевіркою прізвища);
	знайшли — беремо ID, ні — створюємо клієнта `ad-N` з `managers` (менеджер напрямку). Далі дописуємо рядок у кінець
	«адреса доставки» (ID, ПІБ, РК, пошта, телефон, область, місто, відділення, ПІБ отримувача — з «Замовлення»).
	РК нового рядка — єдиний канал клієнта в ERP, інакше `default_channel`. ПІБ, у якого в «адреса доставки» вже є кілька ID,
	не чіпається (вирішує власник). **`require_phone=True` (рішення власника 2026-12-24):** клієнт без телефону в «Замовлення»
	не створюється і нечітко не зіставляється — з ERP береться лише точний збіг ПІБ; решта в «адреса доставки» не потрапляє,
	і «Замовлення»/конвертер ставлять клієнта-заглушку «Невідомо». Dry-run за замовчуванням; наявні рядки не змінюються."""
	from .brain_sheets_import import CUSTOMER_TYPE_BY_GROUP, TERRITORY
	from .customer_assignment import set_managers
	from .name_parser import customer_group_for
	from .orders_convert import map_header
	from .sheets_export import _get_client

	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	if isinstance(managers, str):
		managers = [m for m in re.split(r"[\s,;]+", managers) if m]
	spreadsheet = _get_client().open_by_key(sheet_id)
	address = spreadsheet.worksheet(ADDRESS_SHEET)
	av = address.get_all_values(value_render_option="UNFORMATTED_VALUE")
	ah = [str(h).strip().lower() for h in av[0]]
	def find(*names):
		"""Індекс колонки «адреса доставки» за одним із можливих заголовків (без урахування пробілів навколо «/»)."""
		flat = [re.sub(r"\s*/\s*", "/", h) for h in ah]
		for n in names:
			if n in flat:
				return flat.index(n)
		return None

	acol = {"id": find("id клієнта"), "name": find("піб клієнта"), "channel": find("рк", "канал трафіку"), "carrier": find("вибір пошти"),
		"phone": find("телефон"), "region": find("область"), "city": find("місто/село", "населений пункт", "місто / село"), "branch": find("нп", "відділення"), "recipient": find("піб отримувача")}
	if acol["id"] is None or acol["name"] is None or acol["channel"] is None:
		raise frappe.ValidationError(f"У листі «{ADDRESS_SHEET}» не знайдено «ID клієнта», «ПІБ клієнта» і колонку каналу (РК / Канал трафіку): {av[0]}")
	known = defaultdict(set)
	for r in av[1:]:
		if len(r) > 1 and str(r[1]).strip():
			known[norm(r[1])].add(cell_id(r[0]))
	last_row = len(av)

	sv = spreadsheet.worksheet(ORDERS_SHEET).get_all_values(value_render_option="UNFORMATTED_VALUE")
	sh = [str(h).strip().lower() for h in sv[0]]
	index = map_header(sv[0])
	col = {k: sh.index(k) for k in ("піб", "телефон", "піб отримувача", "нас. пункт", "область", "відділення") if k in sh}
	carrier_i = index.get("carrier")

	def get(row, key):
		i = col.get(key)
		return str(row[i]).strip() if i is not None and len(row) > i else ""

	wanted = {}  # norm ПІБ → перший рядок «Замовлення» з цим клієнтом + лічильник
	for row in sv[1:]:
		if not row or not isinstance(row[0], (int, float)) or isinstance(row[0], bool) or not get(row, "піб"):
			continue
		key = norm(get(row, "піб"))
		if len(known.get(key, ())) == 0:
			item = wanted.setdefault(key, {"row": row, "n": 0, "phones": set()})
			item["n"] += 1
			if get(row, "телефон"):
				item["phones"].add(get(row, "телефон"))

	customers, by_name, by_phone = erp_indexes()
	by_phone_tail = defaultdict(set)
	for key, ids in by_phone.items():
		by_phone_tail[key[-7:]] |= ids
	aliases, prefix_index = build_fuzzy_index(customers)
	ad_existing = {norm(n): c for c, n in frappe.db.sql("select name, customer_name from tabCustomer where name like %s", (f"{prefix}-%",))}
	numbers = [int(c.rsplit("-", 1)[1]) for c in ad_existing.values() if c.rsplit("-", 1)[1].isdigit()]
	next_n = max(numbers or [0]) + 1

	decisions = []  # (n рядків, ПІБ, рішення, ID, пояснення, рядок для таблиці)
	to_create = {}
	for key, item in sorted(wanted.items(), key=lambda kv: -kv[1]["n"]):
		row = item["row"]
		name = get(row, "піб")
		phones = sorted(item["phones"]) or [""]
		cid, how = None, ""
		for phone in phones:
			status, cands = classify(name, phone, by_name, by_phone)
			if status in ("confident", "phone_only") and len(cands) == 1:
				cid, how = cands[0], "ПІБ збігається" if status == "confident" else "збіг лише за телефоном"
				break
		if not cid and require_phone and not item["phones"]:
			decisions.append((item["n"], name, None, "без телефону → заглушка «Невідомо»", row))
			continue
		if not cid:
			fz = fuzzy_candidates([(1.0, name), (0.9, get(row, "піб отримувача"))], phones[0], aliases, prefix_index, by_phone, by_phone_tail)
			if fz and fz[0][1] >= link_score and _first_token_close(name, aliases[fz[0][0]]):
				cid, how = fz[0][0], f"імовірно той самий: «{customers[fz[0][0]]}» ({fz[0][1]:.0%})"
		if not cid:
			if key in ad_existing:
				cid, how = ad_existing[key], "уже створений ad-"
			else:
				cid, how = f"{prefix}-{next_n}", "створюємо нового"
				next_n += 1
				to_create[cid] = (name, phones[0])
				ad_existing[key] = cid
		decisions.append((item["n"], name, cid, how, row))

	channels = defaultdict(set)
	decisions_stub = [d for d in decisions if d[2] is None]
	decisions = [d for d in decisions if d[2] is not None]
	linked_ids = [d[2] for d in decisions if d[2] not in to_create]
	if linked_ids:
		for r in frappe.get_all("Customer Manager", filters={"parent": ["in", linked_ids], "ad_channel": ["is", "set"]}, fields=["parent", "ad_channel"]):
			channels[r.parent].add(r.ad_channel)
	new_rows = []
	for n, name, cid, how, row in decisions:
		found = channels.get(cid, set())
		channel = next(iter(found)) if len(found) == 1 else default_channel
		values = {"id": cid, "name": name, "channel": channel, "carrier": (str(row[carrier_i]).strip() if carrier_i is not None and len(row) > carrier_i else ""),
			"phone": get(row, "телефон"), "region": get(row, "область"), "city": get(row, "нас. пункт"), "branch": get(row, "відділення"), "recipient": get(row, "піб отримувача")}
		line = [""] * len(av[0])
		for key, i in acol.items():
			if i is not None:
				line[i] = values[key]
		new_rows.append(line)
		print(f"{n:>3} рядків | {name} → {cid} | {how} | РК: {channel}")
	for n, name, _, how, _ in decisions_stub:
		print(f"{n:>3} рядків | {name} → заглушка | {how}")
	report = {"names": len(decisions), "stub_names": len(decisions_stub), "stub_rows": sum(d[0] for d in decisions_stub), "rows_covered": sum(d[0] for d in decisions), "to_create": len(to_create),
		"linked": len(decisions) - len(to_create), "dry_run": dry_run}
	if to_create and not managers and not dry_run:
		raise frappe.ValidationError("Для нових клієнтів вкажіть managers (Надя — первинка-2, Катя — первинка-1 і вторинка).")

	if not dry_run:
		for cid, (name, phone) in to_create.items():
			doc = frappe.get_doc({"doctype": "Customer", "customer_name": name[:140].rstrip(),
				"customer_type": CUSTOMER_TYPE_BY_GROUP[customer_group_for(name)], "territory": TERRITORY})
			set_managers(doc, managers)
			doc.insert(ignore_permissions=True, set_name=cid)
			if phone:
				frappe.get_doc({"doctype": "Contact", "first_name": name[:140].rstrip(),
					"links": [{"link_doctype": "Customer", "link_name": cid}],
					"phone_nos": [{"phone": phone, "is_primary_phone": 1, "is_primary_mobile_no": 1}]}).insert(ignore_permissions=True)
		frappe.db.commit()
		if new_rows:
			address.update(range_name=f"A{last_row + 1}", values=new_rows, value_input_option="RAW")
		report["written_rows"] = len(new_rows)
	print(report)
	if dry_run:
		print("DRY RUN: ERP і таблицю не змінено.")
	return report


def fix_invalid_address_ids(sheet_id, managers=None, link_score=0.9, prefix=AD_PREFIX, dry_run=True):
	"""Рядки «адреса доставки» з ID, якого немає в ERP («сайт», «рекомендар», описка) — нові клієнти (рішення власника 2026-12-24).

	Порядок: ПІБ/телефон точно → єдиний нечіткий кандидат ≥ `link_score` з перевіркою прізвища (два однакових кандидати —
	неоднозначно) → створюємо `ad-N` з `managers` і телефоном. Без телефону — не створюємо (рядок лишається, у звіт).
	Пишемо лише в клітинку «ID клієнта» цього рядка; клітинки з формулою не чіпаємо. Dry-run за замовчуванням."""
	from gspread.utils import rowcol_to_a1

	from .brain_sheets_import import CUSTOMER_TYPE_BY_GROUP, TERRITORY
	from .customer_assignment import set_managers
	from .name_parser import customer_group_for
	from .sheets_export import _get_client

	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	if isinstance(managers, str):
		managers = [m for m in re.split(r"[\s,;]+", managers) if m]
	address = _get_client().open_by_key(sheet_id).worksheet(ADDRESS_SHEET)
	values = address.get_all_values(value_render_option="UNFORMATTED_VALUE")
	formulas = address.get_all_values(value_render_option="FORMULA")
	header = [str(h).strip().lower() for h in values[0]]
	i_id, i_name, i_phone = header.index("id клієнта"), header.index("піб клієнта"), header.index("телефон")
	i_rec = header.index("піб отримувача") if "піб отримувача" in header else None
	customers, by_name, by_phone = erp_indexes()
	by_phone_tail = defaultdict(set)
	for key, ids in by_phone.items():
		by_phone_tail[key[-7:]] |= ids
	aliases, prefix_index = build_fuzzy_index(customers)
	ad_existing = {norm(n): c for c, n in frappe.db.sql("select name, customer_name from tabCustomer where name like %s", (f"{prefix}-%",))}
	numbers = [int(c.rsplit("-", 1)[1]) for c in ad_existing.values() if c.rsplit("-", 1)[1].isdigit()]
	next_n = max(numbers or [0]) + 1

	report, writes, to_create = Counter(), [], {}
	for n, row in enumerate(values[1:], start=2):
		name = str(row[i_name]).strip() if len(row) > i_name else ""
		cur = cell_id(row[i_id]) if len(row) > i_id else ""
		formula = str(formulas[n - 1][i_id]) if len(formulas) >= n and len(formulas[n - 1]) > i_id else ""
		if not name or not cur or cur in customers or formula.startswith("="):
			continue
		phone = str(row[i_phone]).strip() if len(row) > i_phone else ""
		cid, how = None, ""
		status, cands = classify(name, phone, by_name, by_phone)
		if status in ("confident", "phone_only") and len(cands) == 1:
			cid, how = cands[0], "точний збіг (ПІБ/телефон)"
		else:
			fz = fuzzy_candidates([(1.0, name), (0.9, str(row[i_rec]).strip() if i_rec is not None and len(row) > i_rec else "")], phone, aliases, prefix_index, by_phone, by_phone_tail)
			unique = len(fz) == 1 or (len(fz) > 1 and fz[0][1] - fz[1][1] >= 0.03)
			if fz and fz[0][1] >= link_score and unique and _first_token_close(name, aliases[fz[0][0]], threshold=0.9):
				cid, how = fz[0][0], f"імовірно той самий: «{customers[fz[0][0]]}» ({fz[0][1]:.0%})"
		if not cid:
			if not phone:
				report["skipped_no_phone"] += 1
				print(n, repr(cur), name, "→ без телефону, лишається")
				continue
			key = norm(name)
			if key in ad_existing:
				cid, how = ad_existing[key], "уже створений ad-"
			else:
				cid, how = f"{prefix}-{next_n}", "створюємо нового"
				next_n += 1
				to_create[cid] = (name, phone)
				ad_existing[key] = cid
		report["linked" if cid not in to_create else "to_create"] += 1
		writes.append({"range": rowcol_to_a1(n, i_id + 1), "values": [[cid]]})
		print(f"{n}: {cur!r} {name} → {cid} | {how}")

	report["dry_run"] = dry_run
	if to_create and not managers and not dry_run:
		raise frappe.ValidationError("Для нових клієнтів вкажіть managers.")
	if not dry_run:
		for cid, (name, phone) in to_create.items():
			doc = frappe.get_doc({"doctype": "Customer", "customer_name": name[:140].rstrip(),
				"customer_type": CUSTOMER_TYPE_BY_GROUP[customer_group_for(name)], "territory": TERRITORY})
			set_managers(doc, managers)
			doc.insert(ignore_permissions=True, set_name=cid)
			frappe.get_doc({"doctype": "Contact", "first_name": name[:140].rstrip(), "links": [{"link_doctype": "Customer", "link_name": cid}],
				"phone_nos": [{"phone": phone, "is_primary_phone": 1, "is_primary_mobile_no": 1}]}).insert(ignore_permissions=True)
		frappe.db.commit()
		if writes:
			address.batch_update(writes, value_input_option="RAW")
	print(dict(report))
	if dry_run:
		print("DRY RUN: ERP і таблицю не змінено.")
	return dict(report)
