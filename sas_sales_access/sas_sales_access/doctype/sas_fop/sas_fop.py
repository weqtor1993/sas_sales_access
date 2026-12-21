import frappe
from frappe import _
from frappe.model.document import Document


class SASFOP(Document):
	"""Наш ФОП (КЮІ, КОЕ, РГБ) і запис «💰» (готівка) — TZ-07 R-43.

	Доступ — тільки System Manager; хто вибирає ФОП у замовленні, вирішується в T4.1/T4.4.
	"""

	def validate(self):
		self.code = (self.code or "").strip()
		if self.is_cash:
			if self.iban:
				frappe.throw(_("Для запису «Готівка» IBAN не вказується"))
			self.last_invoice_date = None
			self.last_invoice_seq = 0
