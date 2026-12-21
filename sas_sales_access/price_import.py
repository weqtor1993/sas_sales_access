"""TZ-07 етап 2: імпорт прайсів постачальників (первинка-1, первинка-2) в Item / Item Price.

Джерело — лист «прайс» (CSV-знімок або список рядків). Колонки листа:
  A постачальник · B артикул · C вихідна (РРЦ) · D вхідна · E «Послуги (євро)» · F «Послуги (гривня)»
  · (первинка-2) пари «Ціни дд.мм.рррр» — історія цін.

Правила (рішення власника 2026-12-21, TZ-07 R-32…R-36):
- Рядок послуги (Заточка, Ремонт…, коробка): вихід = C (грн), вхід = D; для первинки-2, де C/D порожні, — E (€) і F (грн).
- Рядок пили: РРЦ = C, вхід = D (€ за метр); спайка: вхід = E, вихід = F (валюта входу залежить від постачальника).
- «знято» / «по запиту» / «внести вручну» / «заборонено» — ціни не створюються (товар лишається в довіднику).
- Гривневі колонки з внутрішнім курсом не імпортуються (вони розрахункові).
- Нова ціна — новий запис Item Price із «діє з»; повторний запуск оновлює ті самі записи, дублів не створює.
- Валюта нестандартних позицій (круги тощо) вгадується за величиною і виводиться у звіті для перевірки.
"""

import csv
import re
from datetime import date, timedelta

import frappe

SERVICE_NAMES = {
	"перепрофілювання", "заточка", "ремонт", "ремонт (лобзік)", "ремонт по гарантії", "ремонт (50)",
	"документи", "інше",
}
NOT_SAW_RE = re.compile(r"круг|ролик|шарошк|манометр|пилорам|індикатор|станок|колесо|абразив", re.I)
NO_PRICE_WORDS = {"знято", "по запиту", "внести вручну", "заборонено"}

# ключ — назва в листі (нижній регістр); значення — (картка Supplier, валюта входу послуг/спайки)
SUPPLIERS = {
	"омікс": ("Омікс", "EUR"),
	"аллтех": ("Аллтех", "EUR"),
	"римар": ("Римар", "UAH"),
	"техноліс": ("Техноліс", "UAH"),
	"фесюк": ("Фесюк", "UAH"),
}

# Кириличні літери, схожі на латинські, — лише для ключа порівняння артикулів.
_LOOKALIKE = str.maketrans({"х": "x", "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "к": "k", "м": "m", "т": "t", "і": "i"})
_HIST_HEADER = re.compile(r"Ціни\s+(\d{2})\.(\d{2})\.(\d{4})")


def num(value):
	"""Число з комірки: 3,45 / «5 700,00» / 3.45 / 3.45 (float). Інше — None."""
	if value is None or value == "":
		return None
	if isinstance(value, (int, float)):
		return float(value)
	s = str(value).replace("\xa0", "").replace(" ", "").replace(",", ".")
	try:
		return float(s)
	except ValueError:
		return None


def clean_name(value):
	return re.sub(r"\s+", " ", str(value or "")).strip()


def item_key(name):
	return clean_name(name).lower().translate(_LOOKALIKE)


def classify(name):
	"""(група, одиниця виміру) за назвою позиції."""
	low = clean_name(name).lower()
	if low in SERVICE_NAMES:
		return "Послуги", "Nos"
	if low.startswith("коробка"):
		return "Пакування", "Nos"
	if NOT_SAW_RE.search(low):
		return "Розхідники і комплектуючі", "Nos"
	return "Стрічкові пили", "Meter"


def _positive(v):
	return v if v is not None and v > 0 else None


def _history_columns(header):
	"""[(дата, індекс колонки вихідної)] за заголовком «Ціни дд.мм.рррр»; колонка вхідної — наступна."""
	out = []
	for i, h in enumerate(header):
		m = _HIST_HEADER.fullmatch(clean_name(h))
		# перша «Ціни …» одразу після F — службова порожня колонка (i == 6), пропускаємо
		if m and i > 6:
			out.append((date(int(m.group(3)), int(m.group(2)), int(m.group(1))), i))
	return sorted(out)


def _cur_by_size(v):
	return "EUR" if v is not None and v < 5 else "UAH"


def parse_rows(rows, current_from):
	"""Чиста функція (без БД). Повертає dict: items, prices, skipped, guesses, duplicates."""
	header, body = rows[0], rows[1:]
	hist_cols = _history_columns(header)
	items, prices, skipped, guesses, duplicates = {}, [], [], [], []
	seen = set()
	for r in body:
		r = list(r) + [""] * (6 - len(r)) if len(r) < 6 else r
		sup_raw, name = clean_name(r[0]).lower(), clean_name(r[1])
		if not name:
			continue
		group, uom = classify(name)
		key = item_key(name)
		items.setdefault(key, {"item_code": name, "group": group, "uom": uom})
		if sup_raw == "загально" or not sup_raw:
			skipped.append(("загальна позиція без постачальника", sup_raw, name))
			continue
		if sup_raw not in SUPPLIERS:
			skipped.append(("невідомий постачальник", sup_raw, name))
			continue
		supplier, weld_cur = SUPPLIERS[sup_raw]
		if (sup_raw, key) in seen:
			duplicates.append((sup_raw, name, r[2], r[3]))
			continue
		seen.add((sup_raw, key))
		rrp, cost = num(r[2]), num(r[3])
		words = {clean_name(r[2]).lower(), clean_name(r[3]).lower()} & NO_PRICE_WORDS
		rec = {
			"supplier": supplier, "key": key, "item_code": name, "uom": uom,
			"in": None, "in_cur": "EUR", "rrp": None, "rrp_cur": "EUR",
			"weld_in": None, "weld_in_cur": None, "weld_out": None, "weld_out_cur": None,
			"valid_from": current_from, "valid_upto": None, "source": "прайс",
		}
		if group == "Послуги":
			rec["rrp_cur"] = "UAH"
			rec["rrp"], rec["in"], rec["in_cur"] = _positive(rrp), _positive(cost), weld_cur
			if rec["rrp"] is None and rec["in"] is None:
				# первинка-2: у послуг заповнені тільки «Послуги: євро / гривня»
				rec["in"], rec["rrp"], rec["in_cur"] = _positive(num(r[4])), _positive(num(r[5])), weld_cur
		elif group == "Пакування":
			rec["rrp"], rec["in"] = _positive(rrp), _positive(cost)
			rec["in_cur"] = rec["rrp_cur"] = weld_cur
		else:
			rec["rrp"], rec["in"] = _positive(rrp), _positive(cost)
			if group == "Розхідники і комплектуючі":
				cur = "UAH" if max(rec["in"] or 0, rec["rrp"] or 0) >= 100 else "EUR"
				rec["in_cur"] = rec["rrp_cur"] = cur
				guesses.append((supplier, name, rec["in"], rec["rrp"], cur))
			else:
				w_in, w_out = _positive(num(r[4])), _positive(num(r[5]))
				if w_in is not None or w_out is not None:
					rec.update(weld_in=w_in, weld_in_cur=weld_cur, weld_out=w_out, weld_out_cur="UAH")
		history = _history(r, hist_cols, group, weld_cur) if hist_cols else []
		if rec["in"] is None:
			rec["valid_from"] = None  # поточної ціни немає
			reason = ("не продається / по запиту" if words else "немає ціни входу")
			if not history:
				skipped.append((reason, sup_raw, name))
		cur_rec = rec if rec["in"] is not None else None
		prices.extend(_chain(rec, cur_rec, history, current_from))
	return {"items": items, "prices": prices, "skipped": skipped, "guesses": guesses, "duplicates": duplicates}


def _history(r, hist_cols, group, weld_cur):
	"""[(дата, вихід, вхід, вал. виходу, вал. входу)] — лише пари, де є вхід."""
	out = []
	for d, i in hist_cols:
		rrp = _positive(num(r[i])) if i < len(r) else None
		cost = _positive(num(r[i + 1])) if i + 1 < len(r) else None
		if cost is None:
			out.append((d, None, None, None, None))  # пробіл у прайсі: ціна знята
			continue
		if group == "Послуги":
			out.append((d, rrp, cost, _cur_by_size(rrp) if rrp else "UAH", _cur_by_size(cost)))
		else:
			out.append((d, rrp, cost, "EUR", "EUR"))
	return out


def _chain(rec, cur_rec, history, current_from):
	"""Склеює історію і поточну ціну в послідовність записів із діапазонами дат."""
	steps = []
	for d, rrp, cost, rc, ic in history:
		if steps and (steps[-1][1:] == (rrp, cost, rc, ic)):
			continue  # та сама ціна — діапазон продовжується
		steps.append((d, rrp, cost, rc, ic))
	if cur_rec is not None:
		cur = (cur_rec["rrp"], cur_rec["in"], cur_rec["rrp_cur"], cur_rec["in_cur"])
		if not steps or steps[-1][1:] != cur:
			steps.append((current_from, *cur))
		else:
			# поточна ціна = остання історична: беремо її і спайку/джерело з поточного запису
			d = steps[-1][0]
			steps[-1] = (d, *cur)
	out = []
	for n, (d, rrp, cost, rc, ic) in enumerate(steps):
		if cost is None:
			continue
		upto = steps[n + 1][0] - timedelta(days=1) if n + 1 < len(steps) else None
		if upto is None and cur_rec is None:
			upto = current_from - timedelta(days=1)
		is_current = cur_rec is not None and n == len(steps) - 1
		item = dict(rec)
		item.update(
			rrp=rrp, rrp_cur=rc, **{"in": cost}, in_cur=ic, valid_from=d, valid_upto=upto,
			source="прайс" if is_current else "імпорт історії",
		)
		if not is_current:
			item.update(weld_in=None, weld_in_cur=None, weld_out=None, weld_out_cur=None)
		out.append(item)
	return out


# --- запис у БД -----------------------------------------------------------------------------

def _list_for(currency):
	return f"Закупівля {currency}"


def read_csv(path):
	with open(path, encoding="utf-8-sig", newline="") as f:
		return list(csv.reader(f))


def import_price_rows(rows, dry_run=True, current_from="2026-12-21", parser=None, create_suppliers=False, batch=500, exclude_suppliers=()):
	"""Імпорт одного листа «прайс». dry_run=True — лише звіт. Повертає dict зі звітом.

	parser(rows, current_from) -> dict(items, prices, skipped, ...); за замовчуванням — первинка.
	create_suppliers=True створює відсутніх постачальників, що мають ціни (інакше — лише у звіті).
	"""
	current_from = frappe.utils.getdate(current_from)
	parsed = (parser or parse_rows)(rows, current_from)
	return write_parsed(parsed, dry_run=dry_run, create_suppliers=create_suppliers, batch=batch, exclude_suppliers=exclude_suppliers)


def write_parsed(parsed, dry_run=True, create_suppliers=False, batch=500, exclude_suppliers=()):
	excluded = {x.lower() for x in exclude_suppliers}
	suppliers = {n.lower(): n for n in frappe.get_all("Supplier", pluck="name")}
	existing_items = {}
	for it in frappe.get_all("Item", fields=["name", "item_code"]):
		existing_items[item_key(it.item_code)] = it.name

	report = {
		"dry_run": dry_run, "items_new": 0, "items_existing": 0, "prices_new": 0, "prices_updated": 0,
		"skipped": parsed["skipped"], "guesses": parsed.get("guesses", []), "duplicates": parsed["duplicates"],
		"unknown_suppliers": {}, "suppliers_created": [], "errors": [],
	}
	for k in ("conflicts", "unknown_currency"):
		if k in parsed:
			report[k] = parsed[k]

	# Постачальники: наявні (без урахування регістру) або створюються за прапорцем.
	for p in parsed["prices"]:
		name = p["supplier"]
		if name and name.lower() not in suppliers:
			report["unknown_suppliers"][name] = report["unknown_suppliers"].get(name, 0) + 1
	if create_suppliers and not dry_run:
		for name in list(report["unknown_suppliers"]):
			if name.lower() in excluded:
				continue  # не створюється (рішення власника)
			if name.lower() not in suppliers:  # варіанти написання одного імені (ZELKO / zelko) — одна картка
				suppliers[name.lower()] = _create_supplier(name)
				report["suppliers_created"].append(name)
			report["unknown_suppliers"].pop(name)

	if not dry_run:
		_ensure_groups(parsed.get("groups", {}))
	current = {
		item_key(r.item_code): r for r in frappe.get_all("Item", fields=["name", "item_code", "sas_availability", "sas_site_sku"])
	}
	item_name = {}
	done = 0
	for key, it in parsed["items"].items():
		if key in existing_items:
			item_name[key] = existing_items[key]
			report["items_existing"] += 1
			if not dry_run:
				_sync_item_flags(current.get(key), it)
			continue
		report["items_new"] += 1
		if dry_run:
			continue
		try:
			doc = frappe.get_doc(
				{
					"doctype": "Item", "item_code": it["item_code"], "item_name": it["item_code"][:140],
					"item_group": it["group"], "stock_uom": it["uom"], "is_stock_item": 0, "description": it["item_code"],
					"sas_availability": it.get("availability") or "", "sas_site_sku": it.get("site_sku") or "",
				}
			).insert(ignore_permissions=True)
			item_name[key] = doc.name
		except Exception as e:  # noqa: BLE001 — звіт важливіший за зупинку
			report["errors"].append(("item", it["item_code"], str(e)[:200]))
		done += 1
		if done % batch == 0:
			frappe.db.commit()
			print(f"items {done}", flush=True)
	done = 0
	for p in parsed["prices"]:
		if p["supplier"]:
			sup = suppliers.get(p["supplier"].lower())
			if not sup:
				continue  # постачальника ще немає — у звіті unknown_suppliers
		else:
			sup = None  # власна послуга без постачальника
		code = item_name.get(p["key"])
		if dry_run:
			report["prices_new"] += 1
			continue
		if not code:
			continue  # помилка створення товару вже у звіті
		try:
			created = _upsert_price(p, code, sup)
			report["prices_new" if created else "prices_updated"] += 1
		except Exception as e:  # noqa: BLE001
			report["errors"].append(("price", f'{p["supplier"]} / {p["item_code"]} / {p["valid_from"]}', str(e)[:200]))
		done += 1
		if done % batch == 0:
			frappe.db.commit()
			print(f"prices {done}", flush=True)
	if not dry_run:
		frappe.db.commit()
	return report


def _ensure_groups(groups):
	"""groups: {назва: (батьківська, is_group)}; батьківські створюються першими."""
	for name, (parent, is_group) in sorted(groups.items(), key=lambda kv: kv[1][0] != "All Item Groups"):
		if frappe.db.exists("Item Group", name):
			continue
		frappe.get_doc(
			{"doctype": "Item Group", "item_group_name": name, "parent_item_group": parent, "is_group": 1 if is_group else 0}
		).insert(ignore_permissions=True)


def _sync_item_flags(row, it):
	"""Статус позиції відображає прайс (оновлюється), артикул на сайті лише заповнюється, ніколи не затирається."""
	if row is None:
		return
	new_av = it.get("availability") or ""
	if (row.sas_availability or "") != new_av:
		frappe.db.set_value("Item", row.name, "sas_availability", new_av, update_modified=False)
	if it.get("site_sku") and not row.sas_site_sku:
		frappe.db.set_value("Item", row.name, "sas_site_sku", it["site_sku"], update_modified=False)


def _create_supplier(name):
	group = frappe.db.get_single_value("Buying Settings", "supplier_group")
	if not group or frappe.db.get_value("Supplier Group", group, "is_group"):
		group = "Local" if frappe.db.exists("Supplier Group", "Local") else frappe.db.get_value(
			"Supplier Group", {"is_group": 0}, "name"
		)
	doc = frappe.get_doc(
		{"doctype": "Supplier", "supplier_name": name, "supplier_group": group, "supplier_type": "Company"}
	).insert(ignore_permissions=True)
	return doc.name


def _upsert_price(p, item_code, supplier):
	filters = {
		"item_code": item_code, "price_list": _list_for(p["in_cur"]),
		"valid_from": p["valid_from"], "uom": p["uom"], "buying": 1,
	}
	if supplier:
		filters["supplier"] = supplier
		name = frappe.db.get_value("Item Price", filters, "name")
	else:
		name = frappe.db.get_value("Item Price", {**filters, "supplier": ["is", "not set"]}, "name")
	values = {
		"price_list_rate": p["in"], "currency": p["in_cur"], "valid_upto": p["valid_upto"],
		"sas_rrp": p["rrp"], "sas_rrp_currency": p["rrp_cur"] if p["rrp"] is not None else None,
		"sas_weld_in": p["weld_in"], "sas_weld_in_currency": p["weld_in_cur"],
		"sas_weld_out": p["weld_out"], "sas_weld_out_currency": p["weld_out_cur"],
		"sas_source": p["source"], "sas_confirmed_on": p.get("confirmed_on"),
	}
	if name:
		doc = frappe.get_doc("Item Price", name)
		doc.update(values)
		doc.save(ignore_permissions=True)
		return False
	frappe.get_doc({"doctype": "Item Price", **filters, **values}).insert(ignore_permissions=True)
	return True


def run(path_p1, path_p2, dry_run=1, current_from="2026-12-21"):
	"""bench execute sas_sales_access.price_import.run --kwargs '{"path_p1": "...", "path_p2": "...", "dry_run": 1}'"""
	dry = bool(int(dry_run))
	result = {}
	for label, path in (("первинка-1", path_p1), ("первинка-2", path_p2)):
		rep = import_price_rows(read_csv(path), dry_run=dry, current_from=current_from)
		result[label] = {k: (v if not isinstance(v, list) else {"count": len(v), "first": v[:40]}) for k, v in rep.items()}
	return result
