"""TZ-07 T1.4: початковий список постачальників (з формул таблиць замовлень, 2026-12-21).

Тільки створення карток Supplier; умови (відсотки) вносить власник в `SAS Supplier Terms`.
Ідемпотентно: наявні постачальники (за назвою без урахування регістру) пропускаються.
Список не підтверджено власником повністю — див. TZ-07 T1.1.
"""

import frappe

SUPPLIERS = [
	"Омікс", "Римар", "Техноліс", "Фесюк", "Аллтех", "Грітул", "CMT",
	"ukrtool", "FDB", "К-П", "KMA", "virok", "vitals", "esco",
	"Будпостач", "tekman", "А. Баліцький",
]


def execute():
	# Група має бути не груповою (ERPNext забороняє «All Supplier Groups»).
	group = frappe.db.get_single_value("Buying Settings", "supplier_group")
	if not group or frappe.db.get_value("Supplier Group", group, "is_group"):
		group = "Local" if frappe.db.exists("Supplier Group", "Local") else frappe.db.get_value(
			"Supplier Group", {"is_group": 0}, "name"
		)
	existing = {n.lower() for n in frappe.get_all("Supplier", pluck="supplier_name")}
	for name in SUPPLIERS:
		if name.lower() in existing:
			continue
		frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": name,
				"supplier_group": group,
				"supplier_type": "Company",
			}
		).insert(ignore_permissions=True)
