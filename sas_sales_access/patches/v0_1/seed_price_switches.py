"""TZ-07 T2.3b / T2.6 (рішення власника 2026-12-21): початкові значення перемикачів прайсу на постачальниках.

- «Менеджерам дозволено створювати позиції і змінювати ціни» — усім, крім постачальників первинки;
- «Підсвічувати застарілі ціни» (30 днів) — лише постачальникам первинки.
Постачальники первинки: Омікс, Римар, Техноліс, Фесюк, Аллтех (первинка-1, 2), Грітул (первинка-2).
Виконується один раз; далі власник міняє в адмінці.
"""

import frappe

PRIMARY = ("Омікс", "Римар", "Техноліс", "Фесюк", "Аллтех", "Грітул")


def execute():
	from sas_sales_access.price_access import refresh_stale

	for name in frappe.get_all("Supplier", pluck="name"):
		primary = name in PRIMARY
		frappe.db.set_value(
			"Supplier", name,
			{
				"sas_managers_edit_prices": 0 if primary else 1,
				"sas_stale_highlight": 1 if primary else 0,
				"sas_stale_days": 30,
			},
			update_modified=False,
		)
	refresh_stale()
