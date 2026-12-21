"""TZ-07 T3.1b (рішення власника 2026-12-21): початкові правила курсів EUR за напрямками.

Надбавка в гривнях до середньозваженого курсу, однакова для менеджера і клієнта:
- 1 - Первинка-1: +2
- 3 - Вторинка: +1,5
- 2 - Первинка-2: +2
- 4 - Віконка: +2
Діє з 2026-12-21. Коефіцієнт € → $ тут не заводимо (формат уточнюється окремо).
Ідемпотентно: правило з тими самими ключами (валюта, роль, напрямок, дата) не дублюється.
Далі власник змінює правила в адмінці; патч більше не перезаписує їх.
"""

import frappe

VALID_FROM = "2026-12-21"
SEEDS = [
	("1 - Первинка-1 - okt", 2.0),
	("3 - Вторинка - okt", 1.5),
	("2 - Первинка-2 - okt", 2.0),
	("4 - Віконка - okt", 2.0),
]


def execute():
	for direction, markup in SEEDS:
		if not frappe.db.exists("Cost Center", direction):
			continue
		for for_whom in ("Менеджер", "Клієнт"):
			exists = frappe.db.exists(
				"SAS Rate Rule",
				{
					"currency": "EUR",
					"for_whom": for_whom,
					"scope_type": "Напрямок",
					"direction": direction,
					"valid_from": VALID_FROM,
				},
			)
			if exists:
				continue
			frappe.get_doc(
				{
					"doctype": "SAS Rate Rule",
					"scope_type": "Напрямок",
					"direction": direction,
					"currency": "EUR",
					"for_whom": for_whom,
					"valid_from": VALID_FROM,
					"base": "Середньозважений",
					"mode": "Надбавка",
					"markup": markup,
					"cap_to_client": 1 if for_whom == "Менеджер" else 0,
					"note": "Початкове правило (рішення власника 2026-12-21)",
				}
			).insert(ignore_permissions=True)
