"""TZ-07 R-46: напрямки і постачальники менеджера — на картці користувача (вкладка «Ролі та дозволи»).

Директор вибирає в картці користувача напрямки і постачальників; код синхронізує їх зі стандартними
`User Permission` (нативний механізм ERPNext), позначаючи створені записи `sas_managed`. Записи, додані вручну
в «Дозволах користувача», не чіпаються. Порожня таблиця — без обмеження за цією ознакою.

- напрямок → усі документи з цим полем (Замовлення, рядки тощо);
- постачальник → замовлення, ціни постачальників і картка постачальника.
"""

import frappe
from frappe import _

DIRECTIONS_FIELD = "sas_user_directions"
SUPPLIERS_FIELD = "sas_user_suppliers"
SUPPLIER_DOCTYPES = ("Sales Order", "Item Price", "Supplier")


def _wanted(doc):
	"""Множина (allow, for_value, applicable_for) за таблицями картки."""
	wanted = set()
	for row in doc.get(DIRECTIONS_FIELD) or []:
		if row.cost_center:
			wanted.add(("Cost Center", row.cost_center, None))
	for row in doc.get(SUPPLIERS_FIELD) or []:
		if row.supplier:
			for doctype in SUPPLIER_DOCTYPES:
				wanted.add(("Supplier", row.supplier, doctype))
	return wanted


def validate_user_scope(doc, method=None):
	for field, key in ((DIRECTIONS_FIELD, "cost_center"), (SUPPLIERS_FIELD, "supplier")):
		seen = set()
		for row in doc.get(field) or []:
			value = row.get(key)
			if value in seen:
				frappe.throw(_("«{0}» вказано двічі").format(value))
			seen.add(value)


def sync_user_permissions(doc, method=None):
	"""on_update користувача: додає відсутні й прибирає зайві `User Permission` цього застосунку."""
	if doc.name in ("Administrator", "Guest") or not frappe.db.has_column("User Permission", "sas_managed"):
		return
	wanted = _wanted(doc)
	existing = frappe.get_all(
		"User Permission", filters={"user": doc.name},
		fields=["name", "allow", "for_value", "applicable_for", "apply_to_all_doctypes", "sas_managed"],
	)
	have = set()
	for row in existing:
		key = (row.allow, row.for_value, None if row.apply_to_all_doctypes else row.applicable_for)
		if row.sas_managed and key not in wanted:
			frappe.delete_doc("User Permission", row.name, ignore_permissions=True, force=True)
		else:
			have.add(key)
	for allow, value, applicable_for in sorted(wanted - have, key=str):
		frappe.get_doc({
			"doctype": "User Permission", "user": doc.name, "allow": allow, "for_value": value,
			"apply_to_all_doctypes": 0 if applicable_for else 1, "applicable_for": applicable_for,
			"sas_managed": 1,
		}).insert(ignore_permissions=True)
	frappe.clear_cache(user=doc.name)
