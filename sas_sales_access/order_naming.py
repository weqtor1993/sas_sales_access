"""Номер замовлення (TZ-07 R-66): `префікс-РРРРММДД-NNN`, напр. `P1-20261223-001`.

Префікс — поле `Cost Center.sas_order_prefix` (редагується в адмінці). Дата — дата замовлення, а не дата створення запису.
Лічильник — стандартний (`make_autoname`), окремий на кожен префікс і день.
Явно заданий номер (імпорт історії, `frappe.flags.in_import`) не чіпається.
"""

import re

import frappe
from frappe import _
from frappe.model.naming import make_autoname
from frappe.utils import getdate, nowdate

PREFIX_RE = re.compile(r"^[A-Za-z0-9]+$")

# Початкові префікси за назвою напрямку (рішення власника 2026-12-23); уже задане не чіпаємо.
DEFAULT_PREFIXES = (("Первинка-1", "P1"), ("Первинка-2", "P2"), ("Вторинка", "V1"), ("Віконка", "W1"))


def normalize_prefix(value):
	return (value or "").strip().upper()


def order_prefix(cost_center):
	return frappe.db.get_value("Cost Center", cost_center, "sas_order_prefix") if cost_center else None


def build_series_key(prefix, date):
	"""Ключ серії: `P1-20261223-` (дата замовлення)."""
	return f"{prefix}-{getdate(date).strftime('%Y%m%d')}-"


def autoname(doc, method=None):
	"""Хук `autoname` Sales Order: напрямок → префікс → `префікс-РРРРММДД-NNN`.

	Замовлення без напрямку (старі тестові, створені в обхід форми) лишається за стандартною нумерацією;
	напрямок без префікса — помилка."""
	if doc.get("name") and frappe.flags.in_import:
		return
	direction = doc.get("sas_direction") or doc.get("cost_center")
	if not direction:
		return
	prefix = order_prefix(direction)
	if not prefix:
		frappe.throw(_("У напрямку {0} не задано «Префікс замовлення». Вкажіть його в картці напрямку (Центр витрат).").format(direction))
	doc.name = make_autoname(build_series_key(prefix, doc.get("transaction_date") or nowdate()) + ".###", doc.doctype)


def validate_cost_center(doc, method=None):
	"""Префікс: лише латиниця і цифри, великими літерами, унікальний серед напрямків."""
	prefix = normalize_prefix(doc.get("sas_order_prefix"))
	doc.sas_order_prefix = prefix or None
	if not prefix:
		return
	if not PREFIX_RE.match(prefix):
		frappe.throw(_("Префікс замовлення може містити лише латинські літери і цифри."))
	clash = frappe.db.get_value("Cost Center", {"sas_order_prefix": prefix, "name": ["!=", doc.name]}, "name")
	if clash:
		frappe.throw(_("Префікс {0} уже використовується напрямком {1}.").format(prefix, clash))
	before = doc.get_doc_before_save()
	if before and before.get("sas_order_prefix") and before.sas_order_prefix != prefix:
		frappe.msgprint(_("Новий префікс діє лише на нові замовлення; номери наявних не змінюються."), indicator="orange", alert=True)


def seed_prefixes():
	"""Початкові префікси для напрямків, де поле порожнє (ідемпотентно)."""
	used = set(frappe.get_all("Cost Center", filters={"sas_order_prefix": ["is", "set"]}, pluck="sas_order_prefix"))
	for name, current in frappe.get_all("Cost Center", fields=["name", "sas_order_prefix"], filters={"is_group": 0}, as_list=True):
		if current:
			continue
		for needle, prefix in DEFAULT_PREFIXES:
			if needle in name and prefix not in used:
				frappe.db.set_value("Cost Center", name, "sas_order_prefix", prefix, update_modified=False)
				used.add(prefix)
				break
