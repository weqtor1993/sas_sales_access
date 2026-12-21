"""TZ-07 T3.1: щоденні курси EUR і USD з джерел (Приват, Мінфін), середньозважений,
правила курсів (постачальник → напрямок → усі), курси менеджера і клієнта, захисти.

Джерело = готівковий курс продажу, UAH за 1 одиницю валюти (рішення власника 2026-12-21).
Google Фінанси автоматично не отримується (блокує запити, перевірено 2026-12-21) — поле вводиться вручну.
Недоступне джерело не ламає решту: порожнє значення просто не враховується.
Курс менеджера і курс клієнта — за правилами `SAS Rate Rule` (R-40) із захистами (R-41).
"""

import re

import frappe
import requests
from frappe import _
from frappe.utils import get_datetime, getdate, now_datetime, nowdate

CURRENCIES = ("EUR", "USD")
COEF = "EUR/USD (коефіцієнт)"  # € → $: частка курсів EUR/UAH і USD/UAH
ALL_CURRENCIES = CURRENCIES + (COEF,)
BASE_FIELDS = {"Середньозважений": "weighted", "ПриватБанк": "privat", "Мінфін": "minfin", "Google Фінанси": "google"}
ADMIN_ROLE = "System Manager"
SOURCES = ("privat", "minfin", "google")
WEIGHT_FIELDS = {"privat": "weight_privat", "minfin": "weight_minfin", "google": "weight_google"}
DEFAULT_WEIGHTS = {"privat": 0.4, "minfin": 0.3, "google": 0.3}
PRIVAT_URL = "https://api.privatbank.ua/p24api/pubinfo?json&exchange&coursid=5"
MINFIN_URL = "https://minfin.com.ua/ua/currency/"
TIMEOUT = 20
USER_AGENT = "Mozilla/5.0 (compatible; SAS-ERP rates)"


# --- розбір відповідей джерел (чисті функції, перевіряються тестами) ---------------------

def parse_privat(data):
	"""`pubinfo?coursid=5` → {"EUR": продаж, "USD": продаж}."""
	result = {}
	for row in data or []:
		ccy = row.get("ccy")
		if ccy in CURRENCIES and row.get("sale"):
			result[ccy] = float(row["sale"])
	return result


def parse_minfin(html):
	"""Рядок таблиці `type="cash"` для EUR/USD: «купівля / продаж» → беремо другу (продаж)."""
	result = {}
	for row in re.findall(r"<tr[^>]*>.*?</tr>", html or "", re.S):
		if 'type="cash"' not in row:
			continue
		ccy_match = re.search(r"currency/(eur|usd)/", row)
		if not ccy_match:
			continue
		ccy = ccy_match.group(1).upper()
		if ccy in result:
			continue
		numbers = re.findall(r">\s*(\d{2,3}[.,]\d{2,5})\s*<", row)
		if len(numbers) >= 2:
			result[ccy] = float(numbers[1].replace(",", "."))
	return result


def fetch_privat():
	response = requests.get(PRIVAT_URL, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
	response.raise_for_status()
	return parse_privat(response.json())


def fetch_minfin():
	response = requests.get(MINFIN_URL, timeout=TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
	response.raise_for_status()
	return parse_minfin(response.content.decode("utf-8", errors="ignore"))


FETCHERS = {"privat": fetch_privat, "minfin": fetch_minfin}


# --- розрахунок ------------------------------------------------------------------------------

def get_weights():
	"""Ваги з «Налаштування курсів»; якщо запису ще немає — за замовчуванням 0,4 / 0,3 / 0,3."""
	weights = dict(DEFAULT_WEIGHTS)
	# Single, який ще не зберігали, віддає 0 замість значень за замовчуванням — тоді беремо наші.
	saved = frappe.db.exists("Singles", {"doctype": "SAS Rate Settings", "field": "weight_privat"})
	if saved:
		for source, field in WEIGHT_FIELDS.items():
			weights[source] = float(frappe.db.get_single_value("SAS Rate Settings", field) or 0)
	return weights


def weighted_average(values, weights):
	"""Середньозважений за наявними джерелами; ваги решти нормуються. Немає даних → None."""
	pairs = [(float(v), weights.get(s, 0)) for s, v in values.items() if v and weights.get(s, 0) > 0]
	total = sum(w for _v, w in pairs)
	if not pairs or total <= 0:
		return None
	return sum(v * w for v, w in pairs) / total


def scope_key(scope_type, direction=None, supplier=None):
	if scope_type == "Напрямок":
		return f"dir:{direction}"
	if scope_type == "Постачальник":
		return f"sup:{supplier}"
	return "all"


def apply_weighted(doc):
	weights = get_weights()
	values = {s: doc.get(s) for s in SOURCES}
	average = weighted_average(values, weights)
	doc.weighted = round(average, 5) if average is not None else None
	used = [s for s in SOURCES if values[s] and weights.get(s, 0) > 0]
	doc.weights_note = ", ".join(f"{s} {weights[s]:g}" for s in used) if used else ""


# --- оновлення ------------------------------------------------------------------------------

def _get_row(rate_date, currency, key):
	name = frappe.db.exists("SAS Daily Rate", {"rate_date": rate_date, "currency": currency, "scope_key": key})
	return frappe.get_doc("SAS Daily Rate", name) if name else None


def _upsert(rate_date, currency, values):
	"""Рядок «Усі»: записує значення джерел; відсутні не затирають наявні (ручні в т.ч.)."""
	doc = _get_row(rate_date, currency, "all") or frappe.get_doc(
		{"doctype": "SAS Daily Rate", "rate_date": rate_date, "currency": currency, "scope_type": "Усі"}
	)
	for source, value in values.items():
		if value:
			doc.set(source, value)
	doc.fetched_at = now_datetime()
	doc.save(ignore_permissions=True)
	return doc


def _cross(collected):
	"""Коефіцієнт € → $ по кожному джерелу, де є обидва курси."""
	eur, usd = collected.get("EUR", {}), collected.get("USD", {})
	return {s: round(eur[s] / usd[s], 5) for s in eur if s in usd and usd[s]}


def update_rates(on_date=None, fetchers=None):
	"""Тягне джерела, оновлює ринкові рядки і перебудовує курси менеджера/клієнта на дату.

	Повертає звіт {source: "ok" | помилка}. Збій одного джерела не зупиняє інші.
	Якщо жодне джерело не відповіло — записи не чіпаємо.
	"""
	on_date = getdate(on_date or nowdate())
	fetchers = FETCHERS if fetchers is None else fetchers
	collected = {ccy: {} for ccy in CURRENCIES}
	report = {}
	for source, fetch in fetchers.items():
		try:
			rates = fetch()
		except Exception as exc:
			report[source] = f"помилка: {exc}"
			frappe.log_error(title=f"Курси: джерело {source}", message=frappe.get_traceback())
			continue
		missing = [ccy for ccy in CURRENCIES if not rates.get(ccy)]
		report[source] = "ok" if not missing else "немає: " + ", ".join(missing)
		for ccy, value in rates.items():
			if ccy in collected and value:
				collected[ccy][source] = value
	for ccy, values in collected.items():
		if values:
			_upsert(on_date, ccy, values)
	cross = _cross(collected)
	if cross:
		_upsert(on_date, COEF, cross)
	if any(collected.values()):
		build_quotes(on_date)
	return report


# --- правила і розрахунок курсів (T3.1b, T3.1c) -----------------------------------------

def _market(currency, on_date):
	"""Останній ринковий рядок «Усі» на дату або раніше (вихідні, збій джерел)."""
	rows = frappe.get_all(
		"SAS Daily Rate",
		filters={"currency": currency, "scope_key": "all", "rate_date": ["<=", getdate(on_date)]},
		fields=["rate_date", *SOURCES, "weighted"],
		order_by="rate_date desc",
		limit=1,
	)
	return rows[0] if rows else None


def find_rule(currency, for_whom, on_date, supplier=None, direction=None):
	"""Чинне правило: постачальник → напрямок → усі; у межах рівня — з найпізнішою «діє з» ≤ дати."""
	chain = []
	if supplier:
		chain.append(("Постачальник", {"supplier": supplier}))
	if direction:
		chain.append(("Напрямок", {"direction": direction}))
	chain.append(("Усі", {}))
	for scope_type, extra in chain:
		rows = frappe.get_all(
			"SAS Rate Rule",
			filters={
				"currency": currency,
				"for_whom": for_whom,
				"scope_type": scope_type,
				"valid_from": ["<=", getdate(on_date)],
				**extra,
			},
			fields=["name", "base", "mode", "markup", "fixed_rate", "cap_to_client"],
			order_by="valid_from desc, creation desc",
			limit=1,
		)
		if rows:
			return rows[0]
	return None


def _apply_rule(rule, market):
	"""Значення за правилом. Захист (а): ринок вищий за фіксований → ринок + надбавка."""
	base_field = BASE_FIELDS.get(rule.base if rule else "Середньозважений", "weighted")
	base = (market or {}).get(base_field) or (market or {}).get("weighted")
	markup = float(rule.markup or 0) if rule else 0.0
	note = ""
	if rule and rule.mode == "Фіксований курс" and rule.fixed_rate:
		fixed = float(rule.fixed_rate)
		if base and base > fixed:
			return base + markup, f"ринок {base:g} вищий за фіксований {fixed:g}: ринок + надбавка"
		return fixed, note
	return (base + markup if base else None), note


def resolve(currency, supplier=None, direction=None, on_date=None):
	"""Курс менеджера і клієнта на дату для постачальника і напрямку.

	Повертає dict: manager, client, manager_rule, client_rule, note, market_date.
	Захист (б): курс менеджера не вищий за курс клієнта, якщо ввімкнено на правилі менеджера.
	Немає ринкових даних і фіксованого курсу — None.
	"""
	on_date = getdate(on_date or nowdate())
	market = _market(currency, on_date)
	m_rule = find_rule(currency, "Менеджер", on_date, supplier, direction)
	c_rule = find_rule(currency, "Клієнт", on_date, supplier, direction)
	manager, m_note = _apply_rule(m_rule, market)
	client, c_note = _apply_rule(c_rule, market)
	notes = [n for n in (f"клієнт: {c_note}" if c_note else "", f"менеджер: {m_note}" if m_note else "") if n]
	if (
		currency != COEF and m_rule and m_rule.cap_to_client and manager and client and manager > client
	):
		notes.append(f"менеджер {manager:g} вищий за клієнта: взято курс клієнта {client:g}")
		manager = client
	return {
		"manager": round(manager, 4) if manager else None,
		"client": round(client, 4) if client else None,
		"manager_rule": m_rule.name if m_rule else None,
		"client_rule": c_rule.name if c_rule else None,
		"note": "; ".join(notes),
		"market_date": market.rate_date if market else None,
	}


def _scopes():
	"""Області, для яких будуємо рядки: усі, напрямки і постачальники, що мають правила."""
	scopes = [("Усі", None, None)]
	for row in frappe.get_all("SAS Rate Rule", fields=["scope_type", "direction", "supplier"], distinct=True):
		if row.scope_type == "Напрямок" and row.direction:
			item = ("Напрямок", row.direction, None)
		elif row.scope_type == "Постачальник" and row.supplier:
			item = ("Постачальник", None, row.supplier)
		else:
			continue
		if item not in scopes:
			scopes.append(item)
	return scopes


def build_quotes(on_date=None):
	"""Записує курси менеджера і клієнта в рядки області на дату (історія фіксується по днях).

	Рядки минулих днів не чіпаємо. Рядки області сьогодні, для якої правил уже немає, видаляємо.
	"""
	on_date = getdate(on_date or nowdate())
	built = set()
	for scope_type, direction, supplier in _scopes():
		key = scope_key(scope_type, direction, supplier)
		for currency in ALL_CURRENCIES:
			market = _market(currency, on_date)
			if not market:
				continue
			result = resolve(currency, supplier, direction, on_date)
			doc = _get_row(on_date, currency, key) or frappe.get_doc(
				{
					"doctype": "SAS Daily Rate",
					"rate_date": on_date,
					"currency": currency,
					"scope_type": scope_type,
					"direction": direction,
					"supplier": supplier,
				}
			)
			for source in SOURCES:
				doc.set(source, market.get(source))
			doc.manager_rate = result["manager"]
			doc.client_rate = result["client"]
			doc.manager_rule = result["manager_rule"]
			doc.client_rule = result["client_rule"]
			doc.guard_note = result["note"]
			doc.save(ignore_permissions=True)
			built.add(doc.name)
	stale = frappe.get_all(
		"SAS Daily Rate", filters={"rate_date": on_date, "scope_key": ["!=", "all"]}, pluck="name"
	)
	for name in stale:
		if name not in built:
			frappe.delete_doc("SAS Daily Rate", name, ignore_permissions=True, force=True)


# --- підстановка в замовлення (T3.1e) --------------------------------------------------------

@frappe.whitelist()
def get_order_rates(supplier=None, direction=None, on_date=None, currency="EUR"):
	"""Курси менеджера і клієнта для рядка замовлення: за постачальником позиції і напрямком.

	Коефіцієнт € → $ звідси не віддається (закритий від менеджера, R-21).
	"""
	if currency not in CURRENCIES:
		frappe.throw(_("Валюта має бути EUR або USD"))
	result = resolve(currency, supplier, direction, on_date)
	return {"manager": result["manager"], "client": result["client"], "date": result["market_date"]}


def fill_order_rates(doc, method=None):
	"""Sales Order: у рядках без курсів підставляє їх на дату замовлення і фіксує.

	Уже заповнені курси не перераховуються (старі замовлення не змінюються).
	Не адміністратор не може вписати чи змінити курси: збережені значення повертаються,
	у нових рядках підставляються розраховані.
	Напрямок — з рядка (Cost Center) або шапки (`sas_direction`); постачальник — з рядка.
	"""
	fields = ("sas_rate_currency", "sas_rate_manager", "sas_rate_client", "sas_rate_date")
	admin = _is_admin()
	saved = {}
	before = doc.get_doc_before_save() if not admin else None
	if before:
		saved = {r.name: {f: r.get(f) for f in fields} for r in before.get("items") or []}
	on_date = doc.get("transaction_date") or nowdate()
	for row in doc.get("items") or []:
		if not admin:
			old = saved.get(row.get("name"))
			for f in fields:
				row.set(f, old.get(f) if old else None)
		if row.get("sas_rate_manager") or row.get("sas_rate_client"):
			continue
		currency = row.get("sas_rate_currency") or "EUR"
		direction = row.get("cost_center") or doc.get("sas_direction") or doc.get("cost_center")
		result = resolve(currency, row.get("supplier"), direction, on_date)
		row.sas_rate_currency = currency
		row.sas_rate_manager = result["manager"]
		row.sas_rate_client = result["client"]
		row.sas_rate_date = result["market_date"]


# --- доступ (T3.1d) -------------------------------------------------------------------------

def _is_admin(user=None):
	return ADMIN_ROLE in frappe.get_roles(user or frappe.session.user)


def rate_conditions(user=None):
	"""Менеджер і бухгалтер не бачать рядків коефіцієнта € → $ (R-21)."""
	if _is_admin(user):
		return ""
	return f"`tabSAS Daily Rate`.`currency` != {frappe.db.escape(COEF)}"


def rate_permission(doc, ptype=None, user=None, debug=False):
	if _is_admin(user):
		return True
	if ptype not in ("read", "select", None):
		return False
	return doc.get("currency") != COEF


# --- планувальник і кнопка ---------------------------------------------------------------

def _update_hour():
	if frappe.db.exists("DocType", "SAS Rate Settings"):
		hour = frappe.db.get_single_value("SAS Rate Settings", "update_hour")
		if hour is not None:
			return int(hour)
	return 7


def hourly():
	"""Раз на день, не раніше заданої години; невдале оновлення повторюється щогодини.

	«Вдале» — на сьогодні є автооновлений запис EUR і USD із хоча б одним джерелом.
	"""
	now = now_datetime()
	if now.hour < _update_hour():
		return
	today = getdate(now)
	done = frappe.db.count(
		"SAS Daily Rate",
		{"rate_date": today, "scope_key": "all", "fetched_at": [">=", get_datetime(today)], "weighted": [">", 0]},
	)
	if done >= len(CURRENCIES):
		return
	update_rates(today)


@frappe.whitelist()
def update_now():
	"""Кнопка «Оновити зараз» (тільки адміністратор)."""
	frappe.only_for("System Manager")
	report = update_rates()
	frappe.db.commit()
	return report
