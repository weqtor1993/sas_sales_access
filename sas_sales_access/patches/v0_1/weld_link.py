"""TZ-07 T4.2в (R-50, рішення власника 2026-12-22): зв'язок «полотно → спайка» на ціні пили.

- група товарів «Спайка» (усі товари-типи спайки переносяться в неї);
- поле `Item Price.sas_weld_item` (Link Item): яка спайка за замовчуванням додається до цього полотна в цього постачальника;
- початкове заповнення зі старих значень (дані з бекапу — `weld_link_data.py`: що стояло на цінах пил до R-49).
Ідемпотентний: наявні зв'язки не перезаписуються.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

GROUP = "Спайка"
FIELD = {
	"fieldname": "sas_weld_item", "label": "Спайка (додається до полотна)", "fieldtype": "Link", "options": "Item",
	"insert_after": "sas_price_col",
}


def execute():
	from sas_sales_access.patches.v0_1.weld_link_data import DATA

	if not frappe.db.exists("Item Group", GROUP):
		frappe.get_doc(
			{"doctype": "Item Group", "item_group_name": GROUP, "parent_item_group": "All Item Groups", "is_group": 0}
		).insert(ignore_permissions=True)
	create_custom_fields({"Item Price": [FIELD]}, ignore_validate=True)
	frappe.db.set_value(
		"Custom Field", {"dt": "Item Price", "fieldname": "sas_source"}, "insert_after", "sas_weld_item", update_modified=False
	)
	for item in DATA:
		if frappe.db.exists("Item", item):
			frappe.db.set_value("Item", item, "item_group", GROUP, update_modified=False)
	for item, by_supplier in DATA.items():
		for supplier, saws in by_supplier.items():
			for saw in saws:
				price = frappe.db.get_value(
					"Item Price",
					{"item_code": saw, "supplier": supplier, "buying": 1, "valid_upto": ["is", "not set"]},
					["name", "sas_weld_item"], as_dict=True,
				)
				if price and not price.sas_weld_item:
					frappe.db.set_value("Item Price", price.name, "sas_weld_item", item, update_modified=False)
	frappe.clear_cache(doctype="Item Price")
