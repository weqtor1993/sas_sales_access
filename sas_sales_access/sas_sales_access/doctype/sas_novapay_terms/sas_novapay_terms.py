import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, nowdate


class SASNovaPayTerms(Document):
	"""Комісія NovaPay з датою початку дії (TZ-07 R-26): ставка змінюється, старі замовлення лишаються за старою.

	Доступ — лише System Manager. Розрахунок витрат бере ставку через `get_novapay_pct`."""

	def validate(self):
		if self.pct is None or not 0 <= self.pct <= 100:
			frappe.throw(_("Відсоток має бути від 0 до 100"))
		duplicate = frappe.db.exists("SAS NovaPay Terms", {"valid_from": self.valid_from, "name": ["!=", self.name]})
		if duplicate:
			frappe.throw(_("На цю дату вже є комісія NovaPay: {0}").format(duplicate))


def get_novapay_pct(on_date=None):
	"""Чинна на дату комісія NovaPay, %: запис з найпізнішим `valid_from` ≤ дата. Немає запису — 0."""
	rows = frappe.get_all(
		"SAS NovaPay Terms",
		filters={"valid_from": ["<=", getdate(on_date or nowdate())]},
		fields=["pct"], order_by="valid_from desc", limit=1,
	)
	return flt(rows[0].pct) if rows else 0.0
