"""TZ-07 R-44: одна формула «Витрати замовлення» (як LET у таблиці) замість окремих складових. Ідемпотентно.

Окремі складові (спайка, доставка, дод. витрати, закладений %, NovaPay, ПДВ метод 1) стали змінними формули, тому
старі правила вимикаються, щоб не рахуватися двічі. Власник міг перейменувати правило «Закупівля» — шукаємо за областю й порядком.
"""

import frappe

from sas_sales_access.patches.v0_1 import seed_cost_rules as seed

OBSOLETE = (
	"Спайка", "Доставка", "Додаткові витрати", "Закладений % постачальника", "NovaPay 1,5 %",
	"ПДВ: допомога з чужим товаром (метод 1)",
)


def execute():
	main = frappe.get_all(
		"SAS Cost Rule", filters={"scope_type": "Усі", "priority": 10, "valid_from": seed.VALID_FROM}, pluck="name", limit=1
	)
	if main:
		frappe.db.set_value(
			"SAS Cost Rule", main[0],
			{"component": seed.MAIN, "mode": "Формула", "formula": seed.MAIN_FORMULA, "pct": 0, "note": seed.MAIN_NOTE},
		)
	for name in frappe.get_all("SAS Cost Rule", filters={"component": ["in", OBSOLETE], "scope_type": "Усі"}, pluck="name"):
		frappe.db.set_value("SAS Cost Rule", name, "enabled", 0)
	for name in frappe.get_all("SAS Cost Rule", filters={"component": "ПДВ: свій товар (метод 2)"}, pluck="name"):
		frappe.db.set_value("SAS Cost Rule", name, {"component": seed.VAT23, "formula": seed.VAT23_FORMULA})
	for needle, component, priority, formula, note in seed.DIRECTION_RULES:
		for direction in frappe.get_all("Cost Center", filters={"cost_center_name": ["like", f"%{needle}%"]}, pluck="name"):
			for name in frappe.get_all(
				"SAS Cost Rule", filters={"scope_type": "Напрямок", "direction": direction, "priority": priority}, pluck="name"
			):
				frappe.db.set_value("SAS Cost Rule", name, {"component": component, "formula": formula, "note": note})
	seed.execute()
