"""TZ-07 R-62 (рішення власника 2026-12-23): комісія за переказ коштів постачальнику — довідник «Умови комісії за переказ»
(на постачальника, з датою «діє з»), змінна `комісія_переказу` у загальній формулі. Початково — лише Кьоніг, 4 %.
Оновлює формулу правила «Усі» і створює початковий запис. Ідемпотентно."""

import frappe

from sas_sales_access.patches.v0_1.cost_rules_all_directions import NOTE
from sas_sales_access.patches.v0_1.cost_rules_primary1_single import COMPONENT, FORMULA

KONIG_PCT = 4


def find_konig():
	for row in frappe.get_all("Supplier", fields=["name", "supplier_name"]):
		low = f"{row.name} {row.supplier_name}".lower()
		if any(part in low for part in ("konig", "könig", "кьоніг")):
			return row.name
	return None


def execute():
	for name in frappe.get_all("SAS Cost Rule", filters={"component": COMPONENT, "level": "Позиція", "scope_type": "Усі"}, pluck="name"):
		frappe.db.set_value("SAS Cost Rule", name, {"formula": FORMULA, "note": NOTE})
	konig = find_konig()
	if konig and not frappe.db.exists("SAS Transfer Terms", {"supplier": konig}):
		frappe.get_doc({
			"doctype": "SAS Transfer Terms", "supplier": konig, "valid_from": "2020-01-01", "pct": KONIG_PCT,
			"note": "Початкове значення (рішення власника 2026-12-23)",
		}).insert(ignore_permissions=True)
