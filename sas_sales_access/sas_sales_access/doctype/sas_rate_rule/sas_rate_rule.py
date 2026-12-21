import frappe
from frappe import _
from frappe.model.document import Document

from sas_sales_access.rates import scope_key


class SASRateRule(Document):
	"""Правило курсу: рівень (усі / напрямок / постачальник), валюта, для кого, база,
	надбавка або фіксований курс, «діє з» (TZ-07 R-40, T3.1b). Доступ — System Manager."""

	def validate(self):
		if self.scope_type == "Напрямок" and not self.direction:
			frappe.throw(_("Вкажіть напрямок"))
		if self.scope_type == "Постачальник" and not self.supplier:
			frappe.throw(_("Вкажіть постачальника"))
		if self.scope_type != "Напрямок":
			self.direction = None
		if self.scope_type != "Постачальник":
			self.supplier = None
		if self.mode == "Фіксований курс":
			if not self.fixed_rate or self.fixed_rate <= 0:
				frappe.throw(_("Вкажіть фіксований курс більший за нуль"))
		else:
			self.fixed_rate = None
		if self.for_whom != "Менеджер":
			self.cap_to_client = 0
		duplicate = frappe.db.exists(
			"SAS Rate Rule",
			{
				"currency": self.currency,
				"for_whom": self.for_whom,
				"valid_from": self.valid_from,
				"scope_type": self.scope_type,
				"direction": self.direction or ["is", "not set"],
				"supplier": self.supplier or ["is", "not set"],
				"name": ["!=", self.name],
			},
		)
		if duplicate:
			frappe.throw(_("Таке правило на цю дату вже є: {0}").format(duplicate))

	def on_update(self):
		_rebuild_today()

	def on_trash(self):
		frappe.db.after_commit.add(_rebuild_today)


def _rebuild_today():
	from sas_sales_access.rates import build_quotes

	build_quotes()
