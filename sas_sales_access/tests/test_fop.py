"""TZ-07 T3.6 (R-43): довідник ФОПів, нумерація рахунків, правила документів і чеків."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import dictionaries as d
from sas_sales_access import fop


class TestFop(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.fop = self._make_fop("T" + frappe.generate_hash(length=5).upper())

	def _make_fop(self, code, **values):
		company = frappe.db.get_single_value("Global Defaults", "default_company")
		fields = {"sas_is_fop": 1, "warehouse_name": code, "company": company, **{k if k.startswith("sas_") else k: v for k, v in values.items()}}
		return frappe.get_doc({"doctype": "Warehouse", **fields}).insert(ignore_permissions=True).name

	def _order(self, **kw):
		base = {
			"buyer_type": d.BUYER_TYPE_FO, "fop": self.fop, "method": d.PAY_PP,
			"payment_status": d.PAY_STATUS_PAID, "docs_status": d.DOCS_NOT_NEEDED,
			"invoice_no": None, "receipt_status": d.RECEIPT_NOT_NEEDED, "receipt_no": None, "receipt_url": None,
		}
		base.update(kw)
		return base

	def test_seeded_fops_and_modes(self):
		for code in d.FOP_REAL_CODES + [d.FOP_CASH_CODE]:
			self.assertTrue(fop.fop_warehouse(code), code)
		self.assertEqual(frappe.db.get_value("Warehouse", fop.fop_warehouse(d.FOP_CASH_CODE), "sas_is_cash"), 1)
		for name in d.PAYMENT_METHODS:
			self.assertTrue(frappe.db.exists("Mode of Payment", name), name)

	def test_invoice_number_format_and_daily_sequence(self):
		self.assertEqual(fop.next_invoice_number(self.fop, "2026-12-21"), "20261221-1")
		self.assertEqual(fop.next_invoice_number(self.fop, "2026-12-21"), "20261221-2")
		self.assertEqual(fop.next_invoice_number(self.fop, "2026-12-22"), "20261222-1")

	def test_counters_are_independent_per_fop(self):
		other = self._make_fop("U" + frappe.generate_hash(length=5).upper())
		self.assertEqual(fop.next_invoice_number(self.fop, "2026-12-21"), "20261221-1")
		self.assertEqual(fop.next_invoice_number(other, "2026-12-21"), "20261221-1")

	def test_invoice_date_cannot_go_back(self):
		fop.next_invoice_number(self.fop, "2026-12-21")
		with self.assertRaises(frappe.ValidationError):
			fop.next_invoice_number(self.fop, "2026-12-20")

	def test_cash_and_disabled_fop_have_no_invoices(self):
		with self.assertRaises(frappe.ValidationError):
			fop.next_invoice_number(fop.fop_warehouse(d.FOP_CASH_CODE), "2026-12-21")
		off = self._make_fop("V" + frappe.generate_hash(length=5).upper(), disabled=1)
		with self.assertRaises(frappe.ValidationError):
			fop.next_invoice_number(off, "2026-12-21")

	def test_cash_fop_cannot_have_iban(self):
		with self.assertRaises(frappe.ValidationError):
			self._make_fop("W" + frappe.generate_hash(length=5).upper(), sas_is_cash=1, sas_iban="UA123")

	def test_fo_pp_needs_nothing(self):
		fop.validate_order_documents(self._order())

	def test_fop_buyer_pp_needs_invoice(self):
		order = self._order(buyer_type=d.BUYER_TYPE_FOP)
		with self.assertRaises(frappe.ValidationError):
			fop.validate_order_documents(order)
		order.update(invoice_no="20261221-1", docs_status=d.DOCS_ISSUED)
		fop.validate_order_documents(order)
		order["docs_status"] = d.DOCS_NOT_NEEDED
		with self.assertRaises(frappe.ValidationError):
			fop.validate_order_documents(order)

	def test_fop_buyer_only_pp_or_vat(self):
		with self.assertRaises(frappe.ValidationError):
			fop.validate_order_documents(self._order(buyer_type=d.BUYER_TYPE_FOP, method=d.PAY_COD))
		fop.validate_order_documents(self._order(buyer_type=d.BUYER_TYPE_FOP, method=d.PAY_VAT, fop=fop.fop_warehouse(d.FOP_CASH_CODE)))

	def test_receipt_required_for_cod_and_card_key(self):
		for method in (d.PAY_COD, d.PAY_CARD_KEY):
			order = self._order(method=method)
			with self.assertRaises(frappe.ValidationError):
				fop.validate_order_documents(order)
			order["receipt_status"] = d.RECEIPT_DEFERRED
			fop.validate_order_documents(order)
			order["receipt_status"] = d.RECEIPT_DONE
			with self.assertRaises(frappe.ValidationError):
				fop.validate_order_documents(order)
			order["receipt_url"] = "https://kasa.vchasno.ua/check-viewer/x"
			fop.validate_order_documents(order)

	def test_cash_methods_need_cash_fop_and_card_key_real_fop(self):
		with self.assertRaises(frappe.ValidationError):
			fop.validate_order_documents(self._order(method=d.PAY_CARD_CASH))
		fop.validate_order_documents(self._order(method=d.PAY_CARD_CASH, fop=fop.fop_warehouse(d.FOP_CASH_CODE)))
		fop.validate_order_documents(self._order(method=d.PAY_OFFICE, fop=fop.fop_warehouse(d.FOP_CASH_CODE)))
		with self.assertRaises(frappe.ValidationError):
			fop.validate_order_documents(
				self._order(method=d.PAY_CARD_KEY, fop=fop.fop_warehouse(d.FOP_CASH_CODE), receipt_status=d.RECEIPT_DEFERRED)
			)

	def test_fop_always_required_but_warranty_skips_rest(self):
		with self.assertRaises(frappe.ValidationError):
			fop.validate_order_documents(self._order(fop=None))
		fop.validate_order_documents({"fop": self.fop, "payment_status": d.PAY_STATUS_WARRANTY})
