"""TZ-07 R-47: NovaPay у формулі Первинки-1 записано умовою `if спосіб_оплати == "накладний платіж"`. Ідемпотентно."""

import frappe

from sas_sales_access.patches.v0_1 import seed_cost_rules as seed


def execute():
	for name in frappe.get_all(
		"SAS Cost Rule",
		filters={"component": seed.MAIN, "scope_type": "Напрямок", "direction": ["like", f"%{seed.DIRECTION}%"]},
		pluck="name",
	):
		frappe.db.set_value("SAS Cost Rule", name, {"formula": seed.P1_FORMULA, "note": seed.P1_NOTE})
