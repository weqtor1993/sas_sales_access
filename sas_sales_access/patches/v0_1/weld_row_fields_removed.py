"""TZ-07 T4.2в (R-49): формула витрат без `метраж` і `спайка`; з рядка замовлення видаляються поля пили
(`sas_length_m`, `sas_total_m`, `sas_weld`, `sas_weld_amount`): полотно і спайка — звичайні рядки замовлення.

Формули Первинки-1/2: прибираються `(метраж if метраж else к_сть)` → `к_сть` і доданок `+ спайка`.
Замовлень на стенді на момент виконання немає; даних, що втрачаються, нема. Ідемпотентний.
"""

import frappe

FIELDS = ("sas_length_m", "sas_total_m", "sas_weld", "sas_weld_amount")


def execute():
	for name in frappe.get_all("SAS Cost Rule", filters={"mode": "Формула"}, pluck="name"):
		formula = frappe.db.get_value("SAS Cost Rule", name, "formula") or ""
		new = formula.replace("(метраж if метраж else к_сть)", "к_сть").replace(" + спайка", "")
		if new != formula:
			frappe.db.set_value("SAS Cost Rule", name, "formula", new, update_modified=False)
	for fieldname in FIELDS:
		frappe.db.delete("Custom Field", {"name": f"Sales Order Item-{fieldname}"})
		if frappe.db.has_column("Sales Order Item", fieldname):
			frappe.db.sql_ddl(f"alter table `tabSales Order Item` drop column `{fieldname}`")
	frappe.clear_cache(doctype="Sales Order Item")
