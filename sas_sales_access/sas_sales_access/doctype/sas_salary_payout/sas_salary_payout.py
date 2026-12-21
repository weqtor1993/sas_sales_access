import frappe
from frappe import _
from frappe.model.document import Document


class SASSalaryPayout(Document):
	"""Факт виплати ЗП менеджеру з історією (TZ-07 T3.3, R-42). Створює і змінює тільки адміністратор;
	менеджер бачить лише свої виплати (salary.payout_conditions)."""

	def validate(self):
		if self.orders:
			self.amount = sum(r.amount or 0 for r in self.orders)
		if not self.amount:
			frappe.throw(_("Вкажіть суму виплати або замовлення"))
