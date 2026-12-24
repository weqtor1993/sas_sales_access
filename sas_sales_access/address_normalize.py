"""Приведення листа «адреса доставки» до довідників НП і УП (TZ-07, T5.3в; рішення власника 2026-12-24).

Логіка зіставлення — `address_match.py` (чиста, тестується окремо). Тут — читання/запис Google-таблиць.
Інструкція і порядок дій — docs/reference/address-normalize.md.

Запуск (у контейнері backend, сайт `frontend`), dry-run за замовчуванням:
    bench --site frontend execute sas_sales_access.address_normalize.normalize_addresses \
        --kwargs "{'sheet_id': '<id таблиці>'}"

Що змінює при `dry_run=False` (і лише це):
1. резервна копія листа — лист `адреса_до_змін` (якщо вже є — це перша, оригінальна копія, лишається) + JSON `backup_path`;
2. **єдина послідовність колонок** (LAYOUT) однакова в усіх таблицях: колонки переставляються через moveDimension
   (формули самого листа й посилання на нього перераховує Google), відсутні додаються, назви уніфікуються;
   невідомі колонки лишаються в кінці;
3. значення «населений пункт / область / відділення» (лише номер) для рядків «виправлено» і «ймовірно»
   (власник 2026-12-24: «ймовірно» теж виправляємо), клітинки з формулою не чіпаються;
4. «вибір пошти» — лише Нова Пошта / Укрпошта / Самовивіз; «спосіб доставки» — відділення-відділення,
   відділення-адреса, відділення-поштомат; адреса (вулиця) — окрема колонка;
5. лист `адреса_правила` — лише те, що лишилось «перевірити»; рішення власника зберігаються між запусками.
`wipe`/видалення рядків недоступні.
"""

import csv
import json
import re
from collections import Counter

import frappe

from . import address_match as am

REF_SHEET_ID = "1liOGDJhoWQsUafZYdYDVpyx9deF9WpmxmQlSraPW12Y"
NP_SHEET, UP_SHEET = "NpDepartment", "UpDepartment"
ADDRESS_SHEET = "адреса доставки"
RULES_SHEET = "адреса_правила"
BACKUP_SHEET = "адреса_до_змін"

# Єдина послідовність колонок: ключ → (заголовок, можливі старі заголовки у нижньому регістрі)
LAYOUT = [
	("id", "ID клієнта", ("id клієнта",)),
	("name", "ПІБ клієнта", ("піб клієнта",)),
	("carrier", "вибір пошти", ("вибір пошти", "вибрі пошти")),
	("method", "спосіб доставки", ("спосіб доставки",)),
	("phone", "телефон", ("телефон",)),
	("city", "населений пункт", ("населений пункт", "місто / село", "місто/село", "місто", "нас. пункт")),
	("oblast", "область", ("область",)),
	("district", "район", ("район",)),
	("dept", "відділення", ("відділення", "нп")),
	("street", "адреса (вулиця)", ("адреса (вулиця)",)),
	("recipient", "ПІБ отримувача", ("піб отримувача",)),
	("legal", "НАЗВА ЮР ОСОБИ", ("назва юр особи",)),
	("edrpou", "КОД ЄРДПОУ", ("код єрдпоу",)),
	("doc_address", "АДРЕСА ДЛЯ ДОКУМЕНТІВ", ("адреса для документів",)),
	("check", "перевірка адреси", ("перевірка адреси",)),
	("comment", "коментар до адреси", ("коментар до адреси",)),
	("channel", "канал трафіку", ("канал трафіку", "рк")),
]
SERVICE_KEYS = ("method", "street", "district", "check", "comment")

CARRIER_NP, CARRIER_UP, CARRIER_PICKUP = "Нова Пошта", "Укрпошта", "Самовивіз"  # написання «Нова Пошта» — як у таблицях
METHOD_BRANCH, METHOD_ADDRESS, METHOD_POSTOMAT = "відділення-відділення", "відділення-адреса", "відділення-поштомат"
METHODS = [METHOD_BRANCH, METHOD_ADDRESS, METHOD_POSTOMAT]

RULE_TITLES = ["було: населений пункт", "було: область", "було: відділення (приклад)", "рядків", "статус", "пропозиція: населений пункт",
	"пропозиція: область", "причина", "інші кандидати", "прийняти (так)", "своє: населений пункт", "своє: область"]


def _flag(value):
	return value.lower() != "false" if isinstance(value, str) else bool(value)


def classify_columns(header):
	"""Ключ колонки LAYOUT для кожної наявної колонки (None — невідома, лишається в кінці)."""
	h = [str(x).strip().lower() for x in header]
	keys = [None] * len(h)
	for key, _title, aliases in LAYOUT:
		for alias in aliases:
			if alias in h and keys[h.index(alias)] is None:
				keys[h.index(alias)] = key
				break
	if "carrier" not in keys and "телефон" in h:  # у первинці-2 колонка «Вибір пошти» без назви перед телефоном
		i = h.index("телефон") - 1
		if i >= 0 and not h[i] and keys[i] is None:
			keys[i] = "carrier"
	return keys


def _columns(header):
	keys = classify_columns(header)
	cols = {k: i for i, k in enumerate(keys) if k}
	missing = [k for k in ("name", "city", "oblast", "dept") if k not in cols]
	if missing:
		raise frappe.ValidationError(f"У листі «{ADDRESS_SHEET}» не знайдено колонок {missing}: {header}. Узгодьте з власником, скрипт не підганяємо.")
	return cols


def layout_plan(header):
	"""Цільовий порядок: [(ключ | індекс старої колонки, заголовок)]; відсутні колонки LAYOUT створюються."""
	keys = classify_columns(header)
	target = [(key, title) for key, title, _ in LAYOUT]
	extras = [("old", i) for i, k in enumerate(keys) if k is None]
	return target, extras, keys


def apply_layout(spreadsheet, ws, header):
	"""Переставляє колонки в єдину послідовність (moveDimension), додає відсутні, уніфікує заголовки."""
	target, extras, keys = layout_plan(header)
	ids = [("k", k) if k else ("x", i) for i, k in enumerate(keys)]
	# «канал трафіку» — в самому кінці, після невідомих колонок
	main = [key for key, _ in target if key != "channel"]
	order = [("k", key) for key in main] + [("x", i) for i, k in enumerate(keys) if k is None] + [("k", "channel")]
	requests = []
	sheet_id = ws.id
	for pos, item in enumerate(order):
		if item in ids:
			j = ids.index(item)
			if j != pos:
				requests.append({"moveDimension": {"source": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": j, "endIndex": j + 1},
					"destinationIndex": pos if pos < j else pos + 1}})
				ids.insert(pos, ids.pop(j))
		else:
			requests.append({"insertDimension": {"range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": pos, "endIndex": pos + 1},
				"inheritFromBefore": False}})
			ids.insert(pos, item)
	if requests:
		spreadsheet.batch_update({"requests": requests})
	pos_of = {item[1]: pos for pos, item in enumerate(order) if item[0] == "k"}
	titles = [{"range": f"{_col(pos_of[key])}1", "values": [[title]]} for key, title in target]
	ws.batch_update(titles, value_input_option="RAW")
	ws.format("1:1", {"textFormat": {"bold": True}})
	_set_method_validation(spreadsheet, ws, [key for key, _ in target].index("method"))
	return len(requests)


def _col(index):
	import gspread as gs

	return gs.utils.rowcol_to_a1(1, index + 1)[:-1]


def _set_method_validation(spreadsheet, ws, col_index):
	rule = {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": m} for m in METHODS]}, "showCustomUi": True, "strict": False}
	spreadsheet.batch_update({"requests": [{"setDataValidation": {"range": {"sheetId": ws.id, "startRowIndex": 1, "startColumnIndex": col_index,
		"endColumnIndex": col_index + 1}, "rule": rule}}]})


def load_reference(spreadsheet_ref=None):
	from .sheets_export import _get_client

	ref_sheet = _get_client().open_by_key(spreadsheet_ref or REF_SHEET_ID)
	np_rows = ref_sheet.worksheet(NP_SHEET).get_all_values(value_render_option="UNFORMATTED_VALUE")[1:]
	up_rows = ref_sheet.worksheet(UP_SHEET).get_all_values(value_render_option="UNFORMATTED_VALUE")[1:]
	return am.Reference(np_rows, up_rows)


def delivery(place, dept, carrier_cell):
	"""(вибір пошти, спосіб доставки). Перевізники поза довідником (Інтайм, автобус, САТ…) вибір пошти не змінюють — лише коментар."""
	cell = str(carrier_cell or "").strip()
	low = cell.lower()
	carrier = cell
	if dept.carrier == "Укрпошта" or "укр" in low:
		carrier = CARRIER_UP
	elif dept.carrier == "Самовивіз" or "самовивіз" in low:
		carrier = CARRIER_PICKUP
	elif not cell and (dept.number or dept.street or dept.point or place.city):
		carrier = CARRIER_NP
	elif low.startswith("нова"):
		carrier = CARRIER_NP
	if carrier == CARRIER_PICKUP or dept.carrier in ("Інтайм", "Делівері", "САТ", "Автобус", "Омікс"):
		return carrier, ""
	point = dept.point
	if not point and dept.number:
		point = am.POINT_POSTOMAT if dept.verified != "так" and int(dept.number) >= 1000 else am.POINT_BRANCH
	if not point and dept.street:
		point = am.POINT_ADDRESS
	method = {am.POINT_BRANCH: METHOD_BRANCH, am.POINT_POSTOMAT: METHOD_POSTOMAT, am.POINT_ADDRESS: METHOD_ADDRESS}.get(point, "")
	return carrier, method


def analyse_row(ref, row, cols, formulas_row, decisions=None):
	"""Результат для одного рядка (без запису)."""
	get = lambda key: (row[cols[key]] if cols.get(key) is not None and len(row) > cols[key] else "")
	is_formula = lambda key: cols.get(key) is not None and len(formulas_row) > cols[key] and str(formulas_row[cols[key]]).startswith("=")
	city_raw, oblast_raw, dept_raw = get("city"), get("oblast"), get("dept")
	dept = am.parse_dept(dept_raw)
	decided = decisions.get((str(city_raw).strip(), str(oblast_raw).strip())) if decisions else None
	if decided:
		place = am.resolve_place(ref, decided[0], decided[1], dept.number)
		if place.status in ("перевірити", "порожньо"):  # власник сказав — довіряємо його тексту
			place = am.Place(city=decided[0], oblast=decided[1], status="виправлено", reasons=["рішення власника"])
		else:
			place.status, place.conf = "виправлено", "точно"
			place.reasons.append("рішення власника")
	else:
		place = am.resolve_place(ref, city_raw, oblast_raw, dept.number)
	am.verify_dept(ref, place, dept, str(get("carrier")))
	carrier, method = delivery(place, dept, get("carrier"))
	notes = list(place.reasons)
	raw_dept = str(dept_raw).strip()
	captured = bool(dept.carrier or dept.point or dept.street)  # текст відділення перенесено в інші колонки
	if captured and not dept.number and raw_dept:
		notes.append(f"у відділенні було: «{raw_dept}»")
	elif dept.note and not captured:
		notes.append(f"відділення (не розпізнано): «{dept.note}»")
	if dept.hint:
		notes.append(f"адреса відділення з таблиці: «{dept.hint}»")
	if dept.verified == "ні" and dept.number:
		notes.append(f"відділення {dept.number} не знайдено в довіднику для цього міста")
	street = dept.street
	if place.street:  # вулиця з комірки міста/області: адреса лише без номера відділення, інакше — в коментар
		if dept.number:
			notes.append(f"вулиця в комірці міста: «{place.street}»")
		else:
			street = street or place.street
			if method in ("", METHOD_BRANCH) and carrier != CARRIER_PICKUP:
				method = METHOD_ADDRESS
	status = place.status
	if status in ("ok", "виправлено") and dept.verified == "ні":
		status = "перевірити відділення"
	return {
		"place": place, "dept": dept, "carrier": carrier, "method": method, "status": status, "street": street, "notes": notes,
		"clear_dept": captured and not dept.number and bool(raw_dept),
		"formula": {k: is_formula(k) for k in ("city", "oblast", "dept", "carrier")},
		"raw": (str(city_raw), str(oblast_raw), str(dept_raw)),
	}


def _read_decisions(spreadsheet):
	import gspread as gs

	try:
		ws = spreadsheet.worksheet(RULES_SHEET)
	except gs.exceptions.WorksheetNotFound:
		return {}
	rows = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
	decisions = {}
	for r in rows[1:]:
		r = list(r) + [""] * (len(RULE_TITLES) - len(r))
		key = (str(r[0]).strip(), str(r[1]).strip())
		if str(r[9]).strip().lower() in ("так", "yes", "+") and str(r[5]).strip():
			decisions[key] = (str(r[5]).strip(), str(r[6]).strip())
		elif str(r[10]).strip():
			decisions[key] = (str(r[10]).strip(), str(r[11]).strip())
	return decisions


def normalize_addresses(sheet_id, reference_id=None, address_sheet=ADDRESS_SHEET, dry_run=True, apply_probable=True,
		limit=None, report_path=None, backup_path=None):
	"""Зіставляє «адреса доставки» з довідниками НП/УП і зводить лист до єдиної послідовності колонок. Dry-run: нічого не пише."""
	import gspread as gs

	from .sheets_export import _get_client

	dry_run, apply_probable = _flag(dry_run), _flag(apply_probable)
	spreadsheet = _get_client().open_by_key(sheet_id)
	ws = spreadsheet.worksheet(address_sheet)
	values = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
	formulas = ws.get_all_values(value_render_option="FORMULA")
	_columns(values[0])  # перевірка, що лист розпізнається
	ref = load_reference(reference_id)
	decisions = _read_decisions(spreadsheet)

	if not dry_run:  # копія — до будь-яких змін
		if backup_path:
			with open(backup_path, "w", encoding="utf-8") as f:
				json.dump({"sheet": address_sheet, "header": formulas[0], "rows": formulas[1:]}, f, ensure_ascii=False)
		_write_backup_sheet(spreadsheet, formulas)
		moved = apply_layout(spreadsheet, ws, values[0])
		values = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
		formulas = ws.get_all_values(value_render_option="FORMULA")
		print(f"Послідовність колонок: виконано {moved} операцій")
	cols = _columns(values[0])
	for _key, _t, _a in LAYOUT:  # на dry-run нових колонок ще немає — позиції нижче використовуються лише для звіту
		cols.setdefault(_key, None)

	report, rules, results, updates = Counter(), {}, [], []
	for n, row in enumerate(values[1:], start=2):
		if limit and n - 1 > int(limit):
			break
		if not any(str(x).strip() for x in row):
			continue
		f_row = formulas[n - 1] if len(formulas) >= n else []
		if not any(str(row[cols[k]]).strip() for k in ("city", "oblast", "dept") if len(row) > cols[k]):
			report["порожньо"] += 1
			continue
		res = analyse_row(ref, row, cols, f_row, decisions)
		res["n"] = n
		results.append(res)
		report[res["status"]] += 1
		place, dept = res["place"], res["dept"]
		if place.status == "перевірити":
			r = rules.setdefault(res["raw"][:2], {"count": 0, "example_dept": res["raw"][2], "res": res})
			r["count"] += 1

		def put(key, new_value, formula_key=None):
			i = cols.get(key)
			if i is None or res["formula"].get(formula_key or key):
				return
			old = row[i] if len(row) > i else ""
			if str(old) != str(new_value):
				updates.append((n, i, new_value))

		if place.status == "виправлено" or (place.status == "ймовірно" and apply_probable):
			if place.city:
				put("city", place.city)
			if place.oblast:
				put("oblast", place.oblast)
		elif place.status == "перевірити":
			# місто не визначено, але безпечне чистимо: область — за довідником, назва — без «с./м./смт», район — в колонку «район»
			if place.oblast:
				put("oblast", place.oblast)
			cc = place.city_clean
			raw_city = str(res["raw"][0]).strip()
			if cc and cc != raw_city and not any("не місто" in r for r in place.reasons) and not re.search(r"\d", cc) and len(cc.split()) <= 3:
				put("city", cc[:1].upper() + cc[1:])
		if dept.number:
			put("dept", int(dept.number) if dept.number.isdigit() else dept.number)
		elif res["clear_dept"] and str(row[cols["dept"]] if len(row) > cols["dept"] else "").strip().lower() != "автобус":  # «автобус» — рішення власника
			put("dept", "")
		if res["carrier"]:
			put("carrier", res["carrier"])
		old_status = str(row[cols["check"]]).strip() if cols.get("check") is not None and len(row) > cols["check"] else ""
		old_comment = str(row[cols["comment"]]).strip() if cols.get("comment") is not None and len(row) > cols["comment"] else ""
		status = res["status"]
		if status == "ok" and old_status in ("виправлено", "ймовірно"):
			status = old_status  # повторний запуск не стирає позначку про те, що адресу виправлено
		comment = "; ".join(res["notes"]) or old_comment
		res["extra"] = {
			"method": res["method"], "street": res["street"], "district": place.district.replace("р-н", "район") if place.district else "",
			"check": status, "comment": comment,
		}
		for key, value in res["extra"].items():
			if key in ("method", "street", "district", "comment"):
				# повторний запуск: «відділення» вже очищене від тексту, тож ці значення з нього більше не отримати — наявне не стираємо
				old = str(row[cols[key]]).strip() if cols.get(key) is not None and len(row) > cols[key] else ""
				if old and (not str(value).strip() or (key == "comment" and str(value) in old)):
					continue
			if key == "comment" and "відділення не вказано — прийнято №1" in str(row[cols["comment"]] if len(row) > cols["comment"] else ""):
				if value and "відділення не вказано" not in value:
					value = f"{value}; відділення не вказано — прийнято №1"  # правило власника — не губимо при повторному запуску
			put(key, value)

	report["клітинок до запису"] = len(updates)
	report["клітинок за колонками"] = dict(Counter(values[0][i] for _n, i, _v in updates))
	summary = {
		"рядків з адресою": len(results), **dict(report), "унікальних «перевірити» у правилах": len(rules), "рішень власника": len(decisions),
		"вибір пошти": dict(Counter(r["carrier"] for r in results)), "спосіб доставки": dict(Counter(r["method"] for r in results)),
		"відділення перевірено": dict(Counter(r["dept"].verified or "-" for r in results if r["dept"].number)), "dry_run": dry_run,
	}
	if report_path:
		with open(report_path, "w", encoding="utf-8-sig", newline="") as f:
			w = csv.writer(f)
			w.writerow(["рядок", "було: населений пункт", "було: область", "було: відділення", "статус", "стало: населений пункт", "стало: область",
				"відділення", "вибір пошти", "спосіб доставки", "адреса (вулиця)", "коментар"])
			for r in results:
				p = r["place"]
				w.writerow([r["n"], *r["raw"], r["status"], p.city, p.oblast, r["dept"].number, r["carrier"], r["method"], r["street"], "; ".join(r["notes"])])
	print(json.dumps(summary, ensure_ascii=False, indent=1))
	if dry_run:
		print("DRY RUN: таблицю не змінено (послідовність колонок теж).")
		return summary

	cells = [{"range": gs.utils.rowcol_to_a1(n, i + 1), "values": [[value]]} for n, i, value in updates]
	for k in range(0, len(cells), 400):
		ws.batch_update(cells[k:k + 400], value_input_option="RAW")
	_write_rules_sheet(spreadsheet, rules)
	summary["записано клітинок"] = len(cells)
	print(f"Записано: {len(cells)} клітинок, правил у `{RULES_SHEET}`: {len(rules)}")
	return summary


def _write_backup_sheet(spreadsheet, formulas):
	"""Копія листа до змін. Якщо вона вже є — це оригінал із першого запуску, лишаємо його."""
	import gspread as gs

	try:
		spreadsheet.worksheet(BACKUP_SHEET)
		print(f"Лист «{BACKUP_SHEET}» уже є — лишається копія першого запуску.")
		return
	except gs.exceptions.WorksheetNotFound:
		pass
	width = max(len(r) for r in formulas)
	ws = spreadsheet.add_worksheet(title=BACKUP_SHEET, rows=len(formulas) + 5, cols=width)
	ws.update(values=[list(r) + [""] * (width - len(r)) for r in formulas], range_name="A1", value_input_option="RAW")


def _write_rules_sheet(spreadsheet, rules):
	"""Лист правил: лише «перевірити»; наявні рішення власника зберігаються."""
	import gspread as gs

	try:
		ws = spreadsheet.worksheet(RULES_SHEET)
		old = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")[1:]
	except gs.exceptions.WorksheetNotFound:
		ws, old = None, []
	kept = {(str(r[0]).strip(), str(r[1]).strip()): r for r in old if len(r) >= 12 and (str(r[9]).strip() or str(r[10]).strip())}
	rows = []
	for (city, oblast), r in sorted(rules.items(), key=lambda kv: -kv[1]["count"]):
		p = r["res"]["place"]
		cand = "; ".join(f"{c[0]} ({c[1]}, {c[2]}, {c[3]} %)" for c in p.candidates[:4])
		decision = kept.get((city, oblast))
		rows.append([city, oblast, r["example_dept"], r["count"], r["res"]["status"], p.city, p.oblast, "; ".join(r["res"]["notes"])[:300], cand,
			decision[9] if decision else "", decision[10] if decision else "", decision[11] if decision else ""])
	if ws is None:
		ws = spreadsheet.add_worksheet(title=RULES_SHEET, rows=len(rows) + 10, cols=len(RULE_TITLES))
	else:
		ws.clear()
	ws.update(values=[RULE_TITLES] + rows, range_name="A1", value_input_option="RAW")
	ws.freeze(rows=1)
	ws.format("1:1", {"textFormat": {"bold": True}})


def _clean_district(value):
	"""Район без області: «Київська обл., Обухівський район» → «Обухівський район»; «Львівська обл.» → ''."""
	import re

	parts = [p.strip() for p in re.split(r"[,;]", str(value)) if p.strip()]
	kept = [p for p in parts if not re.search(r"обл", p, re.I)]
	kept = [re.sub(r"\s*р-н\.?$", " район", p) if p.lower().endswith("р-н") or p.lower().endswith("р-н.") else p for p in kept]
	kept = [f"{p} район" if re.fullmatch(r"[А-ЯІЇЄҐа-яіїєґ'’ʼ\-]+(ий|ій)", p) else p for p in kept]  # «Самбірський» → «Самбірський район»
	return ", ".join(kept)


def apply_defaults(sheet_id, address_sheet=ADDRESS_SHEET, dry_run=True, backup_path=None):
	"""Правила власника (2026-12-24), застосовуються ПІСЛЯ normalize_addresses; формульні клітинки не чіпає.

	1. «район»: області з клітинки прибираються, лишається тільки район.
	2. Немає нічого (телефон, населений пункт, область, відділення, вулиця) і немає приміток про перевізника → «вибір пошти» = Самовивіз, спосіб порожній.
	3. Є телефон і населений пункт, відділення і спосіб порожні, перевізник Нова Пошта, приміток про інший перевізник немає → відділення 1,
	   спосіб «відділення-відділення» (менеджер не писала, бо це само собою перше відділення).
	"""
	import gspread as gs

	from .sheets_export import _get_client

	dry_run = _flag(dry_run)
	ws = _get_client().open_by_key(sheet_id).worksheet(address_sheet)
	values = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
	formulas = ws.get_all_values(value_render_option="FORMULA")
	cols = _columns(values[0])
	for k in ("carrier", "method", "phone", "street", "district", "comment"):
		if k not in cols:
			raise frappe.ValidationError(f"У листі «{address_sheet}» немає колонки «{k}». Спершу normalize_addresses.")
	if not dry_run and backup_path:
		with open(backup_path, "w", encoding="utf-8") as f:
			json.dump({"sheet": address_sheet, "header": formulas[0], "rows": formulas[1:]}, f, ensure_ascii=False)

	def cell(row, key):
		return str(row[cols[key]]).strip() if len(row) > cols[key] else ""

	updates, stats, skipped = [], Counter(), Counter()
	for n, row in enumerate(values[1:], start=2):
		if not any(str(x).strip() for x in row):
			continue
		f_row = formulas[n - 1] if len(formulas) >= n else []

		def put(key, value):
			i = cols[key]
			if len(f_row) > i and str(f_row[i]).startswith("="):
				return False
			updates.append((n, i, value))
			return True

		district = cell(row, "district")
		if district:
			new = _clean_district(district)
			if new != district and put("district", new):
				stats["район: прибрано область"] += 1
		comment = cell(row, "comment")
		foreign = "у відділенні було" in comment or "адреса відділення з таблиці" in comment
		phone, city, oblast, dept, street = (cell(row, k) for k in ("phone", "city", "oblast", "dept", "street"))
		carrier, method = cell(row, "carrier"), cell(row, "method")
		if not any((phone, city, oblast, dept, street)):
			if foreign:
				skipped["порожній рядок, але є примітка про перевізника"] += 1
			elif carrier != CARRIER_PICKUP:
				if put("carrier", CARRIER_PICKUP):
					stats["самовивіз (немає даних)"] += 1
					if method:
						put("method", "")
		elif phone and city and not dept and not method and carrier == CARRIER_NP:
			if foreign:
				skipped["немає відділення, але є примітка про іншого перевізника"] += 1
			else:
				put("dept", 1)
				put("method", METHOD_BRANCH)
				put("comment", "; ".join(x for x in (comment, "відділення не вказано — прийнято №1") if x))
				stats["відділення №1 за замовчуванням"] += 1
	summary = {"dry_run": dry_run, **dict(stats), "пропущено": dict(skipped), "клітинок": len(updates)}
	print(json.dumps(summary, ensure_ascii=False, indent=1))
	if dry_run:
		return summary
	cells = [{"range": gs.utils.rowcol_to_a1(n, i + 1), "values": [[v]]} for n, i, v in updates]
	for k in range(0, len(cells), 400):
		ws.batch_update(cells[k:k + 400], value_input_option="RAW")
	print(f"Записано: {len(cells)} клітинок")
	return summary


CARRIER_INTIME = "Інтайм"
CARRIERS = [CARRIER_NP, CARRIER_UP, CARRIER_INTIME, CARRIER_PICKUP]


def _set_carrier_validation(spreadsheet, ws, col_index):
	rule = {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": c} for c in CARRIERS]}, "showCustomUi": True, "strict": True}
	spreadsheet.batch_update({"requests": [{"setDataValidation": {"range": {"sheetId": ws.id, "startRowIndex": 1, "startColumnIndex": col_index,
		"endColumnIndex": col_index + 1}, "rule": rule}}]})


def apply_carriers(sheet_id, address_sheet=ADDRESS_SHEET, dry_run=True, backup_path=None):
	"""Перевізники поза довідником НП/УП за текстом, що був у «відділенні» (примітка «у відділенні було: «…»»). Рішення власника 2026-12-24.

	автобус  → вибір пошти Самовивіз, відділення «автобус», спосіб порожній;
	омікс    → Самовивіз (людина забирала від постачальника), без уточнень, примітка прибирається;
	Інтайм   → вибір пошти «Інтайм», номер відділення з тексту (якщо є) і «відділення-відділення»;
	Укрпошта → вибір пошти «Укрпошта»;
	адресна  → Нова Пошта, «відділення-адреса» (уже виставляє normalize_addresses; тут лише перевірка).
	Неоднозначне («автобус/адресна») не чіпає, а повертає у звіті. Також оновлює випадний список у колонці «вибір пошти».
	"""
	import re

	import gspread as gs

	from .sheets_export import _get_client

	dry_run = _flag(dry_run)
	spreadsheet = _get_client().open_by_key(sheet_id)
	ws = spreadsheet.worksheet(address_sheet)
	values = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
	formulas = ws.get_all_values(value_render_option="FORMULA")
	cols = _columns(values[0])
	if not dry_run and backup_path:
		with open(backup_path, "w", encoding="utf-8") as f:
			json.dump({"sheet": address_sheet, "header": formulas[0], "rows": formulas[1:]}, f, ensure_ascii=False)
	updates, stats, left = [], Counter(), []
	pat = re.compile(r"(?:;\s*)?у відділенні було: «([^»]*)»")
	for n, row in enumerate(values[1:], start=2):
		comment = str(row[cols["comment"]]).strip() if len(row) > cols["comment"] else ""
		m = pat.search(comment)
		if not m:
			continue
		text, low = m.group(1).strip(), m.group(1).strip().lower()
		f_row = formulas[n - 1] if len(formulas) >= n else []

		def put(key, value):
			i = cols[key]
			if not (len(f_row) > i and str(f_row[i]).startswith("=")):
				updates.append((n, i, value))

		def drop_note():
			put("comment", pat.sub("", comment, count=1).strip(" ;"))

		if "автобус" in low and "адресн" in low:
			left.append((n, text))
		elif "автобус" in low:
			put("carrier", CARRIER_PICKUP)
			put("dept", "автобус")
			put("method", "")
			drop_note()
			stats["автобус → самовивіз, відділення «автобус»"] += 1
		elif "омікс" in low or "оміксі" in low:
			put("carrier", CARRIER_PICKUP)
			put("method", "")
			if low in ("омікс",):
				drop_note()
			stats["омікс → самовивіз"] += 1
		elif "інтайм" in low or "intime" in low:
			num = re.search(r"(\d+)", text)
			put("carrier", CARRIER_INTIME)
			if num:
				put("dept", int(num.group(1)))
				put("method", METHOD_BRANCH)
			drop_note()
			stats["Інтайм"] += 1
		elif "укрпошта" in low or "укр пошта" in low:
			put("carrier", CARRIER_UP)
			drop_note()
			stats["Укрпошта"] += 1
	summary = {"dry_run": dry_run, **dict(stats), "залишено без змін (неоднозначно)": left, "клітинок": len(updates)}
	print(json.dumps(summary, ensure_ascii=False, indent=1))
	if dry_run:
		return summary
	cells = [{"range": gs.utils.rowcol_to_a1(n, i + 1), "values": [[v]]} for n, i, v in updates]
	for k in range(0, len(cells), 400):
		ws.batch_update(cells[k:k + 400], value_input_option="RAW")
	_set_carrier_validation(spreadsheet, ws, cols["carrier"])
	print(f"Записано: {len(cells)} клітинок; список «вибір пошти»: {', '.join(CARRIERS)}")
	return summary
