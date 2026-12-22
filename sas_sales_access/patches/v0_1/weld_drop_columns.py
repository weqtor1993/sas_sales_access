"""TZ-07 T4.2в: після `weld_to_items` прибирає з таблиці `tabItem Price` колонки старої спайки (дані вже перенесено
в товари «Спайка …», бекап — crm/_backup/weld_on_item_price_2026-12-22.json). Ідемпотентний."""

import frappe

COLUMNS = ("sas_weld_in", "sas_weld_in_currency", "sas_weld_out", "sas_weld_out_currency")


def execute():
	if frappe.db.exists("Custom Field", {"dt": "Item Price", "fieldname": ["in", COLUMNS]}):
		return  # поля ще є — спершу має виконатися weld_to_items
	for col in COLUMNS:
		if frappe.db.has_column("Item Price", col):
			frappe.db.sql_ddl(f"alter table `tabItem Price` drop column `{col}`")
	frappe.clear_cache(doctype="Item Price")
