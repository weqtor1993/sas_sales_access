"""TZ-07 R-61 (рішення власника 2026-12-23): формула витрат Вторинки — та сама, що Первинки-1 (копія правила). Ідемпотентно."""

import frappe

from sas_sales_access.patches.v0_1.cost_rules_primary1_single import COMPONENT, FORMULA, NOTE


def execute():
	note = NOTE.replace("Первинка-1, формула таблиці (LET) одним правилом", "Вторинка: та сама формула, що Первинка-1", 1)
	for direction in frappe.get_all("Cost Center", filters={"cost_center_name": ["like", "%Вторинка%"]}, pluck="name"):
		if frappe.db.exists("SAS Cost Rule", {"component": COMPONENT, "level": "Позиція", "scope_type": "Напрямок", "direction": direction}):
			continue
		frappe.get_doc({
			"doctype": "SAS Cost Rule", "component": COMPONENT, "level": "Позиція", "enabled": 1, "valid_from": "2020-01-01",
			"priority": 10, "scope_type": "Напрямок", "direction": direction, "mode": "Формула", "formula": FORMULA, "note": note,
		}).insert(ignore_permissions=True)
