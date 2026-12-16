import frappe
from frappe import _
from frappe.model.document import Document


class SASPersonalSyncSettings(Document):
	"""Параметри персональної синхронізації ERP ↔ Google-таблиця менеджера (TZ-06 T01).

	Один рядок на менеджера: email → spreadsheet_id + sheet_name.
	Другий менеджер підключається додаванням рядка, без змін коду (рішення T01).
	"""

	def validate(self):
		seen = set()
		for row in self.managers:
			row.manager_email = (row.manager_email or "").strip().lower()
			if not row.manager_email:
				frappe.throw(_("Email менеджера обов'язковий"))
			if row.manager_email in seen:
				frappe.throw(_("Менеджер «{0}» уже налаштований").format(row.manager_email))
			seen.add(row.manager_email)