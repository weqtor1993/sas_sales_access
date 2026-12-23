"""TZ-07 R-26: комісія NovaPay з датою «діє з»."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import cost_rules as cr
from sas_sales_access.sas_sales_access.doctype.sas_novapay_terms.sas_novapay_terms import get_novapay_pct


class TestNovaPayTerms(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)
		frappe.db.delete("SAS NovaPay Terms")

	def _add(self, valid_from, pct):
		return frappe.get_doc({"doctype": "SAS NovaPay Terms", "valid_from": valid_from, "pct": pct}).insert(ignore_permissions=True)

	def test_rate_follows_valid_from(self):
		self._add("2020-01-01", 1.5)
		self._add("2027-01-01", 2)
		self.assertEqual(get_novapay_pct("2026-12-31"), 1.5)
		self.assertEqual(get_novapay_pct("2027-01-01"), 2)
		self.assertEqual(get_novapay_pct("2030-05-05"), 2)

	def test_no_record_before_first_date(self):
		self._add("2026-06-01", 1.5)
		self.assertEqual(get_novapay_pct("2026-05-31"), 0)

	def test_same_date_twice_rejected(self):
		self._add("2026-06-01", 1.5)
		with self.assertRaises(frappe.ValidationError):
			self._add("2026-06-01", 2)

	def test_percent_range(self):
		with self.assertRaises(frappe.ValidationError):
			self._add("2026-06-01", 120)

	def test_cost_rules_use_dated_rate(self):
		self._add("2020-01-01", 1.5)
		self._add("2027-01-01", 3)
		self.assertEqual(cr.novapay_pct("2026-12-23"), 1.5)
		self.assertEqual(cr.novapay_pct("2027-02-01"), 3)

	def test_only_system_manager_has_access(self):
		roles = {p.role for p in frappe.get_meta("SAS NovaPay Terms").permissions}
		self.assertEqual(roles, {"System Manager"})
