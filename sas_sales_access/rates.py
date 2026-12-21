"""TZ-07 T3.1a: щоденні курси EUR і USD з джерел (Приват, Мінфін) і середньозважений.

Джерело = готівковий курс продажу, UAH за 1 одиницю валюти (рішення власника 2026-12-21).
Google Фінанси автоматично не отримується (блокує запити, перевірено 2026-12-21) — поле вводиться вручну.
Недоступне джерело не ламає решту: порожнє значення просто не враховується.
Курси менеджера і клієнта (правила) — T3.1b, тут їх немає.
"""

import re

import frappe
import requests
from frappe.utils import get_datetime, getdate, now_datetime, nowdate

CURRENCIES = ("EUR", "USD")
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


def apply_weighted(doc):
	weights = get_weights()
	values = {s: doc.get(s) for s in SOURCES}
	average = weighted_average(values, weights)
	doc.weighted = round(average, 5) if average is not None else None
	used = [s for s in SOURCES if values[s] and weights.get(s, 0) > 0]
	doc.weights_note = ", ".join(f"{s} {weights[s]:g}" for s in used) if used else ""


# --- оновлення ------------------------------------------------------------------------------

def _upsert(rate_date, currency, values):
	"""Записує значення джерел; відсутні джерела не затирають уже наявні (ручні в т.ч.)."""
	name = frappe.db.exists("SAS Daily Rate", {"rate_date": rate_date, "currency": currency})
	doc = (
		frappe.get_doc("SAS Daily Rate", name)
		if name
		else frappe.get_doc({"doctype": "SAS Daily Rate", "rate_date": rate_date, "currency": currency})
	)
	for source, value in values.items():
		if value:
			doc.set(source, value)
	doc.fetched_at = now_datetime()
	doc.save(ignore_permissions=True)
	return doc


def update_rates(on_date=None, fetchers=None):
	"""Тягне джерела, оновлює записи на дату. Повертає звіт: {source: "ok" | помилка}.

	Збій одного джерела не зупиняє інші. Якщо жодне джерело не відповіло — записи не чіпаємо.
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
	return report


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
		{"rate_date": today, "fetched_at": [">=", get_datetime(today)], "weighted": [">", 0]},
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
