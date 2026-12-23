"""TZ-07 R-64 (рішення власника 2026-12-23): чек потрібен за способом оплати — галочка «Потрібен чек» у `Mode of Payment`
(накладний платіж, картка-ключ); п'ять стандартних способів ERPNext (Bank Draft, Cash, Cheque, Credit Card, Wire Transfer) видаляються
(якщо на них уже є посилання — вимикаються). Ідемпотентно."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from sas_sales_access import dictionaries as d
from sas_sales_access.order_fields import MODE_OF_PAYMENT_FIELDS

STANDARD_MODES = ("Bank Draft", "Cash", "Cheque", "Credit Card", "Wire Transfer")


def execute():
	create_custom_fields({"Mode of Payment": MODE_OF_PAYMENT_FIELDS}, ignore_validate=True)
	for method in (d.PAY_COD, d.PAY_CARD_KEY):
		if frappe.db.exists("Mode of Payment", method):
			frappe.db.set_value("Mode of Payment", method, "sas_needs_receipt", 1)
	for name in STANDARD_MODES:
		if not frappe.db.exists("Mode of Payment", name):
			continue
		try:
			frappe.delete_doc("Mode of Payment", name, force=False, ignore_permissions=True)
		except frappe.LinkExistsError:
			frappe.db.set_value("Mode of Payment", name, "enabled", 0)
	frappe.clear_cache(doctype="Mode of Payment")
