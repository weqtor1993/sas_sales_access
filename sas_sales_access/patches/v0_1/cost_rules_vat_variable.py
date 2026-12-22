"""TZ-07 R-47: NovaPay як умова if; ПДВ — одна змінна `пдв` у формулі (замість трьох змінних про режими). Оновлює формулу Первинки-1. Ідемпотентно."""

import frappe

from sas_sales_access.patches.v0_1 import seed_cost_rules as seed


def execute():
	for name in frappe.get_all(
		"SAS Cost Rule",
		filters={"component": seed.MAIN, "scope_type": "Напрямок", "direction": ["like", f"%{seed.DIRECTION}%"]},
		pluck="name",
	):
		frappe.db.set_value("SAS Cost Rule", name, {"formula": seed.P1_FORMULA, "note": seed.P1_NOTE})
