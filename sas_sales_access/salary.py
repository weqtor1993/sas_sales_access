"""TZ-07 T3.3 (R-42): умови ЗП менеджера, відсоток для замовлення, права на виплати.

Умови — рядки `SAS Manager Terms` на картці користувача (вкладка «Умови ЗП», доступ лише System Manager).
Відсоток: канал замовлення порожній або «База» — власний продаж (40 %), будь-який інший — реклама (20 %).
Напрямок у рядку сильніший за рядок «усі напрямки»; з кількох рядків береться останній `valid_from <= дата`.
ЗП = % × прибуток, від'ємний прибуток дає від'ємну ЗП (рішення власника 2026-12-21).
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

OWN_CHANNEL = "База"
TERMS_FIELD = "sas_manager_terms"


def get_manager_terms(user, cost_center=None, on_date=None):
	"""Чинний рядок умов менеджера на дату і напрямок або None."""
	on_date = getdate(on_date or nowdate())
	rows = frappe.get_all(
		"SAS Manager Terms",
		filters={"parent": user, "parenttype": "User", "valid_from": ["<=", on_date]},
		fields=["direction", "valid_from", "own_pct", "ad_pct", "idx"],
		order_by="valid_from desc, idx desc",
		parent_doctype="User",
	)
	if cost_center:
		for row in rows:
			if row.direction == cost_center:
				return row
	for row in rows:
		if not row.direction:
			return row
	return None


def is_ad_channel(ad_channel):
	value = (ad_channel or "").strip()
	return bool(value) and value.casefold() != OWN_CHANNEL.casefold()


def salary_percent(user, cost_center=None, ad_channel=None, on_date=None):
	"""Відсоток ЗП для замовлення; None, якщо умов немає."""
	terms = get_manager_terms(user, cost_center, on_date)
	if not terms:
		return None
	return flt(terms.ad_pct if is_ad_channel(ad_channel) else terms.own_pct)


def calc_salary(profit, percent):
	if percent is None:
		return None
	return round(flt(profit) * flt(percent) / 100, 2)


def validate_user_terms(doc, method=None):
	rows = doc.get(TERMS_FIELD) or []
	seen = set()
	for row in rows:
		for field in ("own_pct", "ad_pct"):
			if not 0 <= flt(row.get(field)) <= 100:
				frappe.throw(_("Рядок {0}: відсоток має бути від 0 до 100").format(row.idx))
		key = (row.direction or "", str(row.valid_from))
		if key in seen:
			frappe.throw(_("Рядок {0}: для цього напрямку і дати умови вже є").format(row.idx))
		seen.add(key)


def payout_conditions(user=None):
	user = user or frappe.session.user
	if "System Manager" in frappe.get_roles(user):
		return ""
	return "`tabSAS Salary Payout`.`manager` = {}".format(frappe.db.escape(user))


def payout_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if "System Manager" in frappe.get_roles(user):
		return True
	if ptype in ("read", "select", None):
		return doc.get("manager") == user
	return False
