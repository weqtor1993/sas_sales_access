"""TZ-07 T4.2в (R-48, рішення власника 2026-12-22): спайка — окремі товари, а не поля ціни пили.

Було: `Item Price.sas_weld_in/_out` (+ валюти) на кожній ціні пили. Стало: товари-типи спайки
(група «Послуги», Nos) із ціною входу (`price_list_rate`) і виходу (`sas_rrp`) на кожного постачальника;
поля спайки на ціні пили видаляються. У замовленні рядок спайки менеджер додає сам, як будь-який товар.

Тип визначається за (постачальник, вхід, вихід) — таблиця MAPPING. Якщо знайдено комбінацію,
якої немає в таблиці, патч нічого не видаляє і падає з переліком (дані не втрачаються).
Фесюк: уся спайка 50 / 60 грн (60 / 60 у прайсі було помилкою, підтверджено власником).
Бекап старих даних — `crm/_backup/weld_on_item_price_2026-12-22.json`. Ідемпотентний.
"""

import frappe

VALID_FROM = "2026-12-21"
GROUP = "Послуги"
COMMON, WOODMIZER, BIMETAL, ARNTZ = "Спайка звичайна", "Спайка Wood-Mizer", "Спайка біметал", "Спайка Arntz Sprint"

# (постачальник, вхід, вихід) -> товар. Фесюк обробляється окремо (будь-яка комбінація -> звичайна 50/60).
MAPPING = {
	("Аллтех", 1.5, 85.0): COMMON,
	("Аллтех", 2.0, 150.0): WOODMIZER,
	("Омікс", 1.1, 70.0): COMMON,
	("Омікс", 1.9, 80.0): ARNTZ,
	("Омікс", 2.1, 80.0): BIMETAL,
	("Римар", 45.0, 55.0): COMMON,
	("Техноліс", 45.0, 55.0): COMMON,
}
FESYUK_PRICE = (50.0, 60.0)
OLD_FIELDS = ("sas_weld_in", "sas_weld_in_currency", "sas_weld_out", "sas_weld_out_currency", "sas_price_col2")


def _ensure_item(name):
	if frappe.db.exists("Item", name):
		return name
	frappe.get_doc(
		{
			"doctype": "Item", "item_code": name, "item_name": name, "item_group": GROUP, "stock_uom": "Nos",
			"is_stock_item": 0, "description": name,
		}
	).insert(ignore_permissions=True)
	return name


def _ensure_price(item, supplier, cost, cost_cur, out):
	filters = {
		"item_code": item, "supplier": supplier, "price_list": f"Закупівля {cost_cur}", "valid_from": VALID_FROM,
		"uom": "Nos", "buying": 1,
	}
	if frappe.db.exists("Item Price", filters):
		return False
	frappe.get_doc(
		{
			"doctype": "Item Price", **filters, "currency": cost_cur, "price_list_rate": cost,
			"sas_rrp": out, "sas_rrp_currency": "UAH", "sas_source": "прайс",
		}
	).insert(ignore_permissions=True)
	return True


def execute():
	if not frappe.db.has_column("Item Price", "sas_weld_in"):
		return  # уже перенесено
	rows = frappe.db.sql(
		"""select supplier, sas_weld_in, sas_weld_in_currency, sas_weld_out from `tabItem Price`
		where coalesce(sas_weld_in, 0) > 0 or coalesce(sas_weld_out, 0) > 0""",
		as_dict=True,
	)
	combos, unmapped = {}, set()
	for r in rows:
		cost, out = round(float(r.sas_weld_in or 0), 2), round(float(r.sas_weld_out or 0), 2)
		if r.supplier == "Фесюк":
			item, cost, out = COMMON, *FESYUK_PRICE
		else:
			item = MAPPING.get((r.supplier, cost, out))
		if not item:
			unmapped.add((r.supplier, cost, out))
			continue
		combos[(item, r.supplier, cost, r.sas_weld_in_currency or "UAH", out)] = None
	if unmapped:
		frappe.throw(f"Спайка: немає типу для комбінацій {sorted(unmapped)} — дані не змінено")

	for item, supplier, cost, cur, out in combos:
		_ensure_item(item)
		_ensure_price(item, supplier, cost, cur, out)

	for fieldname in OLD_FIELDS:
		name = frappe.db.get_value("Custom Field", {"dt": "Item Price", "fieldname": fieldname})
		if name:
			frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)
	frappe.db.set_value(
		"Custom Field", {"dt": "Item Price", "fieldname": "sas_source"}, "insert_after", "sas_price_col", update_modified=False
	)
	frappe.clear_cache(doctype="Item Price")
