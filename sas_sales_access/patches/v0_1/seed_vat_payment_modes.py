"""TZ-07 R-31: способи оплати з ПДВ (Mode of Payment) + умови Грітул.

«ПДВ» — оплату з ПДВ приймає сам постачальник замовлення;
«ПДВ Омікс» / «ПДВ Аллтех» — оплату за товар іншого постачальника приймає Омікс / Аллтех.
Ідемпотентно. Умови Грітул (0,5 %, рішення власника 2026-12-21) додаються тією ж логікою,
що й початкові умови: постачальникам, у яких умови вже є, нічого не змінюється.
"""

import frappe

from sas_sales_access.patches.v0_1 import seed_supplier_terms

MODES = ["ПДВ", "ПДВ Омікс", "ПДВ Аллтех"]


def execute():
	for name in MODES:
		if frappe.db.exists("Mode of Payment", name):
			continue
		frappe.get_doc(
			{"doctype": "Mode of Payment", "mode_of_payment": name, "type": "General", "enabled": 1}
		).insert(ignore_permissions=True)
	seed_supplier_terms.execute()
