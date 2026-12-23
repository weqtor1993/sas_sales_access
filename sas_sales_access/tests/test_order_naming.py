"""TZ-07 R-66: номер замовлення префікс-РРРРММДД-NNN."""

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import order_naming as on


def _cc(name, prefix=None):
	return frappe.get_doc({
		"doctype": "Cost Center", "cost_center_name": name, "company": frappe.get_all("Company", pluck="name")[0],
		"parent_cost_center": frappe.db.get_value("Cost Center", {"is_group": 1}, "name"), "sas_order_prefix": prefix,
	})


class TestOrderNaming(IntegrationTestCase):
	def test_series_key_uses_order_date(self):
		self.assertEqual(on.build_series_key("P1", "2026-12-23"), "P1-20261223-")
		self.assertEqual(on.build_series_key("W1", "2025-01-05"), "W1-20250105-")

	def _center(self, prefix, name="інший"):
		return frappe._dict(sas_order_prefix=prefix, name=name, get_doc_before_save=lambda: None)

	def test_prefix_validated_and_normalized(self):
		with self.assertRaises(frappe.ValidationError):
			on.validate_cost_center(self._center("П-1"))
		doc = self._center(" z9 ")
		on.validate_cost_center(doc)
		self.assertEqual(doc.sas_order_prefix, "Z9")

	def test_duplicate_prefix_blocked(self):
		if not frappe.db.get_value("Cost Center", {"sas_order_prefix": "P1"}, "name"):
			self.skipTest("префікси не засіяні")
		with self.assertRaises(frappe.ValidationError):
			on.validate_cost_center(self._center("p1"))

	def test_seeded_prefixes(self):
		got = {frappe.db.get_value("Cost Center", n, "sas_order_prefix") for n in frappe.get_all("Cost Center", filters={"is_group": 0}, pluck="name")}
		self.assertTrue({"P1", "P2", "V1", "W1"} <= got)

	def test_autoname_format_and_counter(self):
		cc = frappe.db.get_value("Cost Center", {"sas_order_prefix": "P1"}, "name")
		doc = frappe._dict(name=None, doctype="Sales Order", sas_direction=cc, transaction_date="2031-03-07")
		on.autoname(doc)
		self.assertRegex(doc.name, r"^P1-20310307-\d{3}$")
		first = int(doc.name[-3:])
		doc2 = frappe._dict(name=None, doctype="Sales Order", sas_direction=cc, transaction_date="2031-03-07")
		on.autoname(doc2)
		self.assertEqual(int(doc2.name[-3:]), first + 1)
		other = frappe._dict(name=None, doctype="Sales Order", sas_direction=cc, transaction_date="2031-03-08")
		on.autoname(other)
		self.assertTrue(other.name.startswith("P1-20310308-"))
		self.assertEqual(other.name[-3:], "001")
		frappe.db.delete("Series", {"name": ["in", ["P1-20310307-", "P1-20310308-"]]})

	def test_missing_prefix_blocks_and_no_direction_falls_back(self):
		cc = frappe.db.get_value("Cost Center", {"sas_order_prefix": ["is", "not set"], "is_group": 0}, "name")
		if cc:
			with self.assertRaises(frappe.ValidationError):
				on.autoname(frappe._dict(name=None, doctype="Sales Order", sas_direction=cc, transaction_date="2031-03-07"))
		doc = frappe._dict(name=None, doctype="Sales Order", transaction_date="2031-03-07")
		on.autoname(doc)
		self.assertIsNone(doc.name)

	def test_explicit_name_kept_on_import(self):
		cc = frappe.db.get_value("Cost Center", {"sas_order_prefix": "P1"}, "name")
		doc = frappe._dict(name="P1-20200101-007", doctype="Sales Order", sas_direction=cc, transaction_date="2020-01-01")
		frappe.flags.in_import = True
		try:
			on.autoname(doc)
		finally:
			frappe.flags.in_import = False
		self.assertEqual(doc.name, "P1-20200101-007")
