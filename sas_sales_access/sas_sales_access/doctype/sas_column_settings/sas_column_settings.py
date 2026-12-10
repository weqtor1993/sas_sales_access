import frappe
from frappe import _
from frappe.model.document import Document

from sas_sales_access import column_settings as cs


class SASColumnSettings(Document):
	def validate(self):
		self._check_rows()
		self._check_zone_changes()

	def _check_rows(self):
		seen = set()
		for row in self.columns:
			if row.field_key in seen:
				frappe.throw(_("Ключ поля «{0}» повторюється").format(row.field_key))
			seen.add(row.field_key)

			if row.scope not in cs.TARGET_BY_SCOPE:
				frappe.throw(_("Невідома зона «{0}» для поля «{1}»").format(row.scope, row.field_key))
			row.target = cs.target_for_scope(row.scope)

			if row.is_exchanged and row.scope != cs.SCOPE_SHARED:
				frappe.throw(_("Персональна колонка «{0}» не може бути в обміні").format(row.field_key))

	def _check_zone_changes(self):
		"""Зміна зони існуючого поля дозволена, лише якщо в поточній зоні немає значень (TZ-01 §3)."""
		saved = frappe.get_doc(self.doctype, self.name)
		saved_rows = {r.field_key: r for r in saved.columns}

		for row in self.columns:
			old = saved_rows.get(row.field_key)
			if not old or old.scope == row.scope:
				continue

			old_target = cs.target_for_scope(old.scope)
			filled = cs.filled_count(old_target, row.field_key)
			if filled:
				frappe.throw(
					_(
						"Колонка «{0}» має значення ({1} зап.) у зоні «{2}». Зміна зони потребує міграції даних, "
						"яку погоджує власник (TZ-01 §3)."
					).format(row.field_key, filled, old.scope)
				)
