"""TZ-07 R-43 (T3.6): довідник ФОПів і способи оплати (Mode of Payment). Ідемпотентно."""

import frappe

from sas_sales_access.dictionaries import FOP_CASH_CODE, FOP_REAL_CODES, PAYMENT_METHODS


def execute():
	if not frappe.db.exists("DocType", "SAS FOP"):  # довідник видалено (R-59): ФОПи — склади
		for name in PAYMENT_METHODS:
			if not frappe.db.exists("Mode of Payment", name):
				frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": name, "type": "General", "enabled": 1}).insert(ignore_permissions=True)
		return
	for code in FOP_REAL_CODES:
		_ensure_fop(code, {"title": code})
	_ensure_fop(FOP_CASH_CODE, {"title": "💰 Готівка", "is_cash": 1})
	for name in PAYMENT_METHODS:
		if frappe.db.exists("Mode of Payment", name):
			continue
		frappe.get_doc(
			{"doctype": "Mode of Payment", "mode_of_payment": name, "type": "General", "enabled": 1}
		).insert(ignore_permissions=True)


def _ensure_fop(code, values):
	if frappe.db.exists("SAS FOP", code):
		return
	frappe.get_doc({"doctype": "SAS FOP", "code": code, "enabled": 1, **values}).insert(ignore_permissions=True)
