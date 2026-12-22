"""TZ-07 R-47: лишається одне правило — формула Первинки-1; решту правил (загальні, віконка, вимкнені складові) видаляємо.

Напрямки власник проходить по черзі й вводить їхні формули сам разом з Claude. Ідемпотентно.
"""

import frappe

from sas_sales_access.patches.v0_1 import seed_cost_rules as seed


def execute():
	seed.execute()
	keep = set(
		frappe.get_all(
			"SAS Cost Rule",
			filters={"component": seed.MAIN, "scope_type": "Напрямок", "valid_from": seed.VALID_FROM, "direction": ["like", f"%{seed.DIRECTION}%"]},
			pluck="name",
		)
	)
	for name in frappe.get_all("SAS Cost Rule", pluck="name"):
		if name not in keep:
			frappe.delete_doc("SAS Cost Rule", name, ignore_permissions=True, force=True)
	for name in keep:
		frappe.db.set_value("SAS Cost Rule", name, {"formula": seed.P1_FORMULA, "note": seed.P1_NOTE, "enabled": 1, "pct": 0})
