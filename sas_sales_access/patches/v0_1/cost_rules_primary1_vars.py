"""TZ-07 R-61 (рішення власника 2026-12-23): формула Первинки-1 — готові змінні (комісія_новапей, комісія_постачальника,
витрати_на_пдв) замість з_пдв(...). Лише оновлює формулу й примітку існуючого правила. Ідемпотентно."""

import frappe

from sas_sales_access.patches.v0_1.cost_rules_primary1_single import COMPONENT, FORMULA, NOTE


def execute():
	for name in frappe.get_all("SAS Cost Rule", filters={"component": COMPONENT, "level": "Позиція", "scope_type": "Напрямок"}, pluck="name"):
		frappe.db.set_value("SAS Cost Rule", name, {"formula": FORMULA, "note": NOTE})
