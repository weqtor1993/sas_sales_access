"""Персональна синхронізація: база клієнтів менеджера (ERP ↔ Google-таблиця), TZ-06.

Параметри синхронізації (spreadsheet_id + sheet_name на менеджера) зберігаються
в Single DocType `SAS Personal Sync Settings` (рішення T01, 2026-12-16):
другий менеджер підключається додаванням рядка в налаштуваннях, без змін коду.

Сейчас тут лише читання налаштувань (T01). Експорт/імпорт — T02+.
"""

import frappe


def get_personal_sync_config(manager_email):
	"""Повертає {manager_email, spreadsheet_id, sheet_name} для менеджера або None.

>Email у налаштуваннях зберігається в нижньому регістрі (validate DocType).
	"""
	if not manager_email:
		return None
	row = frappe.db.get_value(
		"SAS Personal Sync Manager",
		{"manager_email": manager_email.strip().lower()},
		["manager_email", "spreadsheet_id", "sheet_name"],
		as_dict=True,
	)
	return row