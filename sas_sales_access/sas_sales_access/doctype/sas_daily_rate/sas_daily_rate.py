import frappe
from frappe import _
from frappe.model.document import Document

from sas_sales_access.rates import apply_weighted, scope_key


class SASDailyRate(Document):
	"""Курси на дату, валюту і область (усі / напрямок / постачальник) — TZ-07 T3.1a, T3.1b.

	Рядок «Усі» — ринкові курси джерел і середньозважений; рядки напрямків і постачальників —
	готові курси менеджера і клієнта за правилами. Поля джерел — permlevel 1 (лише адміністратор);
	менеджер і бухгалтер бачать і не редагують лише курс менеджера і курс клієнта.
	"""

	def validate(self):
		self.scope_type = self.scope_type or "Усі"
		self.scope_key = scope_key(self.scope_type, self.direction, self.supplier)
		duplicate = frappe.db.exists(
			"SAS Daily Rate",
			{
				"rate_date": self.rate_date,
				"currency": self.currency,
				"scope_key": self.scope_key,
				"name": ["!=", self.name],
			},
		)
		if duplicate:
			frappe.throw(_("Курс на цю дату, валюту і область вже є: {0}").format(duplicate))
		for field in ("privat", "minfin", "google"):
			value = self.get(field)
			if value is not None and value < 0:
				frappe.throw(_("Курс не може бути від'ємним"))
		apply_weighted(self)
