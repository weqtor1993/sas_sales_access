import frappe
from frappe import _
from frappe.model.document import Document

from sas_sales_access.rates import apply_weighted


class SASDailyRate(Document):
	"""Курси джерел на дату і валюту та середньозважений (TZ-07 T3.1a).

	Один запис на пару «дата + валюта». Курси менеджера і клієнта — правила (T3.1b).
	"""

	def validate(self):
		duplicate = frappe.db.exists(
			"SAS Daily Rate",
			{"rate_date": self.rate_date, "currency": self.currency, "name": ["!=", self.name]},
		)
		if duplicate:
			frappe.throw(_("Курс на цю дату і валюту вже є: {0}").format(duplicate))
		for field in ("privat", "minfin", "google"):
			value = self.get(field)
			if value is not None and value < 0:
				frappe.throw(_("Курс не може бути від'ємним"))
		apply_weighted(self)
