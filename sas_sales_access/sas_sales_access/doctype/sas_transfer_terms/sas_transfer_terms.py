import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, nowdate


class SASTransferTerms(Document):
	"""Комісія за переказ коштів постачальнику з датою початку дії (TZ-07 R-62).

	Задається на рівні постачальника; постачальник без запису не має комісії (0). Доступ — лише System Manager.
	Розрахунок витрат бере ставку через `get_transfer_pct`."""

	def validate(self):
		if self.pct is None or not 0 <= self.pct <= 100:
			frappe.throw(_("Відсоток має бути від 0 до 100"))
		duplicate = frappe.db.exists(
			"SAS Transfer Terms", {"supplier": self.supplier, "valid_from": self.valid_from, "name": ["!=", self.name]}
		)
		if duplicate:
			frappe.throw(_("Для цього постачальника і дати вже є комісія за переказ: {0}").format(duplicate))


def get_transfer_pct(supplier, on_date=None):
	"""Чинна на дату комісія за переказ постачальнику, %: запис з найпізнішим `valid_from` ≤ дата. Немає запису — 0."""
	if not supplier:
		return 0.0
	rows = frappe.get_all(
		"SAS Transfer Terms",
		filters={"supplier": supplier, "valid_from": ["<=", getdate(on_date or nowdate())]},
		fields=["pct"], order_by="valid_from desc", limit=1,
	)
	return flt(rows[0].pct) if rows else 0.0
