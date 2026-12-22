"""TZ-07 R-56 (рішення власника 2026-12-22): склад-джерело замовлення = склад ФОПа.

Для кожного ФОПа (КОЕ, КЮІ, РГБ і «Готівка») створюється свій склад «Склад <код>» у компанії замовлень і записується в `SAS FOP.warehouse`.
Стандартні склади ERPNext не чіпаємо. Ідемпотентний: уже заповнений склад ФОПа не змінюється.
"""

import frappe


def execute():
	if not frappe.db.exists("DocType", "SAS FOP"):  # довідник видалено (R-59)
		return
	company = frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name")
	if not company:
		return
	root = frappe.db.get_value("Warehouse", {"company": company, "is_group": 1, "parent_warehouse": ["is", "not set"]}, "name")
	for fop in frappe.get_all("SAS FOP", fields=["name", "code", "warehouse"]):
		if fop.warehouse:
			continue
		title = f"Склад {fop.code}"
		name = frappe.db.get_value("Warehouse", {"warehouse_name": title, "company": company}, "name")
		if not name:
			doc = frappe.get_doc(
				{"doctype": "Warehouse", "warehouse_name": title, "company": company, "parent_warehouse": root, "is_group": 0}
			).insert(ignore_permissions=True)
			name = doc.name
		frappe.db.set_value("SAS FOP", fop.name, "warehouse", name, update_modified=False)
