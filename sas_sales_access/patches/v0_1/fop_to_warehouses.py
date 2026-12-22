"""TZ-07 R-57 (рішення власника 2026-12-22): ФОП = склад. Довідник `SAS FOP` переноситься у склади (`Warehouse`).

- кожен ФОП (КОЕ, КЮІ, РГБ, «Готівка») — склад з ознакою `sas_is_fop`, IBAN, «готівка», лічильником рахунків; склад «Склад <код>» перейменовується в «<код>»;
- у замовленнях `sas_fop` переписується на назву складу;
- стандартні склади ERPNext (Finished Goods, Goods In Transit, Work In Progress, Stores) видаляються, якщо на них немає посилань;
- менеджер і бухгалтер отримують право читати склади (щоб вибрати ФОП у замовленні).

`SAS FOP` лишається порожньою довідкою для відкату (видалення — наступним етапом). Ідемпотентний.
"""

import frappe

DEFAULT_WAREHOUSES = ("Finished Goods", "Goods In Transit", "Work In Progress", "Stores")


def execute():
	if not frappe.db.exists("DocType", "SAS FOP"):  # довідник видалено (R-59)
		return
	from sas_sales_access import order_fields

	order_fields.ensure_order_fields()  # поля складу
	order_fields.ensure_warehouse_permissions()
	company = frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name")
	abbr = frappe.db.get_value("Company", company, "abbr")
	root = frappe.db.get_value("Warehouse", {"company": company, "is_group": 1, "parent_warehouse": ["is", "not set"]}, "name")
	mapping = {}
	for fop in frappe.get_all("SAS FOP", fields=["*"]):
		code = fop.code
		title = fop.title if fop.is_cash else code
		target = f"{title} - {abbr}"
		old = fop.get("warehouse")
		if old and old != target and frappe.db.exists("Warehouse", old) and not frappe.db.exists("Warehouse", target):
			frappe.rename_doc("Warehouse", old, target, force=True)
		if not frappe.db.exists("Warehouse", target):
			frappe.get_doc(
				{"doctype": "Warehouse", "warehouse_name": title, "company": company, "parent_warehouse": root, "is_group": 0}
			).insert(ignore_permissions=True)
		frappe.db.set_value(
			"Warehouse", target,
			{
				"warehouse_name": title, "sas_is_fop": 1, "sas_is_cash": 1 if fop.is_cash else 0, "sas_iban": fop.iban, "disabled": 0 if fop.enabled else 1,
				"sas_last_invoice_date": fop.last_invoice_date, "sas_last_invoice_seq": fop.last_invoice_seq or 0,
			},
			update_modified=False,
		)
		mapping[code] = target
		mapping[old or code] = target
	for old, new in mapping.items():
		frappe.db.sql("update `tabSales Order` set sas_fop = %s where sas_fop = %s", (new, old))
	for name in DEFAULT_WAREHOUSES:
		full = f"{name} - {abbr}"
		if frappe.db.exists("Warehouse", full):
			frappe.db.sql("update `tabCompany` set default_warehouse = null where default_warehouse = %s", full)
			try:
				frappe.delete_doc("Warehouse", full, ignore_permissions=True, force=False)
			except frappe.LinkExistsError:
				frappe.log_error(f"Склад {full} не видалено: є посилання", "fop_to_warehouses")
	frappe.clear_cache()
