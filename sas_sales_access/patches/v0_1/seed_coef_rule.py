"""TZ-07 T3.1b (рішення власника 2026-12-21): надбавка на коефіцієнт € → $ для віконки.

Надбавка +0,07 пункта до середньозваженого коефіцієнта, для менеджера і клієнта, з 2026-12-21.
Ідемпотентно: правило з тими самими ключами не дублюється. Далі змінює власник в адмінці.
"""

import frappe

VALID_FROM = "2026-12-21"
DIRECTION = "4 - Віконка - okt"
COEF = "EUR/USD (коефіцієнт)"


def execute():
	if not frappe.db.exists("Cost Center", DIRECTION):
		return
	for for_whom in ("Менеджер", "Клієнт"):
		exists = frappe.db.exists(
			"SAS Rate Rule",
			{
				"currency": COEF,
				"for_whom": for_whom,
				"scope_type": "Напрямок",
				"direction": DIRECTION,
				"valid_from": VALID_FROM,
			},
		)
		if exists:
			continue
		frappe.get_doc(
			{
				"doctype": "SAS Rate Rule",
				"scope_type": "Напрямок",
				"direction": DIRECTION,
				"currency": COEF,
				"for_whom": for_whom,
				"valid_from": VALID_FROM,
				"base": "Середньозважений",
				"mode": "Надбавка",
				"markup": 0.07,
				"cap_to_client": 0,
				"note": "Надбавка на коефіцієнт для віконки (рішення власника 2026-12-21)",
			}
		).insert(ignore_permissions=True)
