from frappe.model.document import Document


class SASOrderCostLine(Document):
	"""Рядок складу витрат замовлення: яка складова, скільки і за яким правилом (TZ-07 R-44)."""
