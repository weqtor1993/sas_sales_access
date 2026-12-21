import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, nowdate

PCT_FIELDS = ("reserve_pct", "vat_foreign_pct", "vat_own_pct")


class SASSupplierTerms(Document):
	"""Умови постачальника з датою початку дії (TZ-07 R-28, T1.2).

	Доступ — тільки System Manager (рішення власника 2026-12-21): менеджер і бухгалтер
	ці умови не бачать. Розрахунок у замовленні бере умови через `get_supplier_terms`.
	"""

	def validate(self):
		for field in PCT_FIELDS:
			value = self.get(field)
			if value is not None and not 0 <= value <= 100:
				frappe.throw(_("Відсоток має бути від 0 до 100"))
		if self.vat_own_mode and self.vat_own_pct is None:
			frappe.throw(_("Вкажіть «ПДВ: свій товар, %»"))
		duplicate = frappe.db.exists(
			"SAS Supplier Terms",
			{
				"supplier": self.supplier,
				"cost_center": self.cost_center or ["is", "not set"],
				"valid_from": self.valid_from,
				"name": ["!=", self.name],
			},
		)
		if duplicate:
			frappe.throw(
				_("Для цього постачальника, напрямку і дати вже є умови: {0}").format(duplicate)
			)


def get_supplier_terms(supplier, cost_center=None, on_date=None):
	"""Чинні умови постачальника на дату: останній рядок із `valid_from <= дата`.

	Рядок для напрямку має перевагу над рядком «для всіх напрямків».
	Повертає dict або None. Умови з майбутньою датою ігноруються до її настання.
	"""
	on_date = getdate(on_date or nowdate())
	filters = {"supplier": supplier, "valid_from": ["<=", on_date]}
	fields = ["name", "supplier", "cost_center", "valid_from", *PCT_FIELDS, "vat_own_mode"]
	if cost_center:
		rows = frappe.get_all(
			"SAS Supplier Terms",
			filters={**filters, "cost_center": cost_center},
			fields=fields,
			order_by="valid_from desc",
			limit=1,
		)
		if rows:
			return rows[0]
	rows = frappe.get_all(
		"SAS Supplier Terms",
		filters={**filters, "cost_center": ["is", "not set"]},
		fields=fields,
		order_by="valid_from desc",
		limit=1,
	)
	return rows[0] if rows else None
