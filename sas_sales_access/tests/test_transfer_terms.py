"""TZ-07 R-62: комісія за переказ коштів постачальнику (довідник з датою «діє з», змінна `комісія_переказу`)."""

from unittest.mock import patch

import frappe
from frappe import _dict
from frappe.tests import IntegrationTestCase

from sas_sales_access import cost_rules as cr
from sas_sales_access.sas_sales_access.doctype.sas_transfer_terms.sas_transfer_terms import get_transfer_pct
from sas_sales_access.tests.test_cost_rules import DATE, FakeOrder, _order, _row


class TestTransferTerms(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)
		self.sup = frappe.get_all("Supplier", pluck="name", limit=1)[0]
		frappe.db.delete("SAS Transfer Terms", {"supplier": self.sup})

	def _add(self, valid_from, pct, supplier=None):
		return frappe.get_doc({"doctype": "SAS Transfer Terms", "supplier": supplier or self.sup, "valid_from": valid_from, "pct": pct}).insert(ignore_permissions=True)

	def test_rate_follows_valid_from_per_supplier(self):
		self._add("2020-01-01", 4)
		self._add("2027-01-01", 5)
		self.assertEqual(get_transfer_pct(self.sup, "2026-12-31"), 4)
		self.assertEqual(get_transfer_pct(self.sup, "2027-01-01"), 5)

	def test_supplier_without_record_has_zero(self):
		self.assertEqual(get_transfer_pct(self.sup, DATE), 0)
		self.assertEqual(get_transfer_pct(None, DATE), 0)

	def test_same_date_twice_rejected_but_other_supplier_ok(self):
		self._add("2026-06-01", 4)
		with self.assertRaises(frappe.ValidationError):
			self._add("2026-06-01", 5)
		other = next(s for s in frappe.get_all("Supplier", pluck="name") if s != self.sup)
		frappe.db.delete("SAS Transfer Terms", {"supplier": other})
		self._add("2026-06-01", 5, other)

	def test_percent_range(self):
		with self.assertRaises(frappe.ValidationError):
			self._add("2026-06-01", 101)

	def test_only_system_manager_has_access(self):
		self.assertEqual({p.role for p in frappe.get_meta("SAS Transfer Terms").permissions}, {"System Manager"})

	def _vars(self, supplier, **row_kw):
		row = _row(supplier=supplier, **row_kw)
		return cr.row_variables(_order([row]), row, DATE)

	def test_variable_is_percent_of_purchase_in_money(self):
		self._add("2020-01-01", 4)
		vals = self._vars(self.sup, qty=10, sas_price_supplier=100, sas_price_currency="UAH")
		self.assertEqual(vals["комісія_переказу"], 40.0)  # 4 % від закупівлі 1000

	def test_variable_zero_without_record(self):
		self.assertEqual(self._vars(self.sup, qty=10, sas_price_supplier=100)["комісія_переказу"], 0.0)

	def test_variable_uses_dollar_purchase_when_coefficient_set(self):
		self._add("2020-01-01", 4)
		row = _row(supplier=self.sup, qty=2, sas_price_supplier=10, sas_price_currency="EUR", sas_rate_manager=50)
		order = _order([row], sas_eur_usd=1.2)
		with patch("sas_sales_access.rates.resolve", return_value={"manager": 44.0}):
			vals = cr.row_variables(order, row, DATE)
		self.assertEqual(vals["комісія_переказу"], round(0.04 * 2 * 10 * 1.2 * 44, 2))  # 42,24

	def test_general_formula_adds_transfer_fee(self):
		self._add("2020-01-01", 4)
		row = _row(supplier=self.sup, qty=10, sas_price_supplier=100, sas_price_currency="UAH", amount=2000)
		order = _order([row])
		with patch.object(cr, "_terms", return_value=_dict(reserve_pct=0, vat_foreign_pct=0, vat_own_pct=0, vat_own_mode=None)):
			total = sum(a for _r, _c, a, _t in cr.row_costs(order, row, DATE))
		self.assertEqual(total, 1040.0)  # 1000 + 4 %
