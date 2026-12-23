"""TZ-07 R-62 (переглянуто 2026-12-23): комісія за переказ коштів = закладений % постачальника (без окремого довідника).
Закладений % тепер від суми закупівлі, а не від суми клієнта. Кьоніг: 4,5 % (4 % комісія переказу + 0,5 % власний запас) новим записом
«діє з» сьогодні. Прибирає довідник «Умови комісії за переказ» (якщо був) і оновлює формулу правила «Усі». Ідемпотентно."""

import frappe
from frappe.utils import today

from sas_sales_access.patches.v0_1.cost_rules_all_directions import NOTE
from sas_sales_access.patches.v0_1.cost_rules_primary1_single import COMPONENT, FORMULA

KONIG_PCT = 4.5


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
	if konig:
		last = frappe.get_all("SAS Supplier Terms", filters={"supplier": konig}, fields=["*"], order_by="valid_from desc", limit=1)
		if not last or (last[0].reserve_pct != KONIG_PCT and str(last[0].valid_from) != today()):
			keep = {k: last[0].get(k) for k in ("vat_foreign_pct", "vat_own_mode", "vat_own_pct")} if last else {}
			frappe.get_doc({
				"doctype": "SAS Supplier Terms", "supplier": konig, "valid_from": today(), "reserve_pct": KONIG_PCT, **keep,
				"note": "4,5 % = комісія за переказ ~4 % + 0,5 % власний запас (рішення власника 2026-12-23)",
			}).insert(ignore_permissions=True)
	if frappe.db.exists("DocType", "SAS Transfer Terms"):
		frappe.delete_doc("DocType", "SAS Transfer Terms", force=True, ignore_permissions=True)
	frappe.db.sql_ddl("drop table if exists `tabSAS Transfer Terms`")
