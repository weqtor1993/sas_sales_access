"""TZ-07 R-60 (рішення власника 2026-12-23): комісія за переказ Кьоніга — 4 % замість початкових 6 %. Ідемпотентно."""

import frappe

OLD = "0.06 * к_сть * ціна_входу * коеф_євро_долар * курс_usd"
NEW = "0.04 * к_сть * ціна_входу * коеф_євро_долар * курс_usd"


def execute():
	for name in frappe.get_all("SAS Cost Rule", filters={"component": "Комісія за переказ", "formula": OLD}, pluck="name"):
		frappe.db.set_value("SAS Cost Rule", name, "formula", NEW)
