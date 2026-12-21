"""TZ-07 R-28: умови постачальника з датою початку дії (SAS Supplier Terms)."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.sas_sales_access.doctype.sas_supplier_terms.sas_supplier_terms import (
	get_supplier_terms,
)


class TestSupplierTerms(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.supplier = frappe.get_doc(
			{"doctype": "Supplier", "supplier_name": "SAS Test " + frappe.generate_hash(length=8), "supplier_group": "Local"}
		).insert(ignore_permissions=True)

	def _terms(self, valid_from, pct, **extra):
		return frappe.get_doc(
			{"doctype": "SAS Supplier Terms", "supplier": self.supplier.name,
			 "valid_from": valid_from, "reserve_pct": pct, **extra}
		).insert(ignore_permissions=True)

	def test_picks_latest_row_not_after_date(self):
		self._terms("2026-01-01", 1.5)
		self._terms("2026-06-01", 2.0)
		self.assertEqual(get_supplier_terms(self.supplier.name, on_date="2026-03-01").reserve_pct, 1.5)
		self.assertEqual(get_supplier_terms(self.supplier.name, on_date="2026-06-01").reserve_pct, 2.0)

	def test_future_terms_apply_only_from_their_date(self):
		self._terms("2026-01-01", 1.5)
		self._terms("2027-01-01", 3.0)
		self.assertEqual(get_supplier_terms(self.supplier.name, on_date="2026-12-31").reserve_pct, 1.5)
		self.assertEqual(get_supplier_terms(self.supplier.name, on_date="2027-01-01").reserve_pct, 3.0)

	def test_no_terms_returns_none(self):
		self.assertIsNone(get_supplier_terms(self.supplier.name, on_date="2026-01-01"))

	def test_rejects_percent_over_100_and_duplicates(self):
		with self.assertRaises(frappe.ValidationError):
			self._terms("2026-01-01", 150)
		self._terms("2026-01-01", 1)
		with self.assertRaises(frappe.ValidationError):
			self._terms("2026-01-01", 2)

	def test_own_vat_mode_requires_percent(self):
		with self.assertRaises(frappe.ValidationError):
			self._terms("2026-01-01", 1, vat_own_mode="зменшує чистий прибуток на %")
