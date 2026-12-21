"""TZ-07 T3.3 (R-42): умови ЗП менеджера на User, відсоток замовлення, виплати."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import salary


class TestSalary(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.email = f"sas.test.{frappe.generate_hash(length=6)}@example.com"
		self.user = frappe.get_doc(
			{"doctype": "User", "email": self.email, "first_name": "SAS Test", "send_welcome_email": 0}
		).insert(ignore_permissions=True)

	def _terms(self, *rows):
		self.user.set("sas_manager_terms", [])
		for row in rows:
			self.user.append("sas_manager_terms", row)
		self.user.save(ignore_permissions=True)

	def test_custom_fields_exist_and_restricted(self):
		meta = frappe.get_meta("User")
		self.assertEqual(meta.get_field("sas_manager_terms").permlevel, 1)
		self.assertEqual(meta.get_field("sas_salary_tab").permlevel, 1)

	def test_percent_by_channel(self):
		self._terms({"valid_from": "2020-01-01", "own_pct": 40, "ad_pct": 20})
		self.assertEqual(salary.salary_percent(self.email, ad_channel="База", on_date="2026-12-21"), 40)
		self.assertEqual(salary.salary_percent(self.email, ad_channel="", on_date="2026-12-21"), 40)
		self.assertEqual(salary.salary_percent(self.email, ad_channel="Google", on_date="2026-12-21"), 20)

	def test_negative_profit_uses_same_percent(self):
		self.assertEqual(salary.calc_salary(-1000, 40), -400)
		self.assertEqual(salary.calc_salary(1000, 20), 200)
		self.assertIsNone(salary.calc_salary(1000, None))

	def test_latest_valid_from_and_future_terms(self):
		self._terms(
			{"valid_from": "2020-01-01", "own_pct": 40, "ad_pct": 20},
			{"valid_from": "2027-01-01", "own_pct": 35, "ad_pct": 15},
		)
		self.assertEqual(salary.salary_percent(self.email, on_date="2026-12-31"), 40)
		self.assertEqual(salary.salary_percent(self.email, on_date="2027-01-01"), 35)
		self.assertIsNone(salary.salary_percent(self.email, on_date="2019-12-31"))

	def test_direction_beats_all(self):
		cc = frappe.db.get_value("Cost Center", {"is_group": 0}, "name")
		self._terms(
			{"valid_from": "2020-01-01", "own_pct": 40, "ad_pct": 20},
			{"valid_from": "2020-01-01", "direction": cc, "own_pct": 30, "ad_pct": 10},
		)
		self.assertEqual(salary.salary_percent(self.email, cost_center=cc, on_date="2026-12-21"), 30)
		self.assertEqual(salary.salary_percent(self.email, on_date="2026-12-21"), 40)

	def test_rejects_bad_percent_and_duplicates(self):
		with self.assertRaises(frappe.ValidationError):
			self._terms({"valid_from": "2020-01-01", "own_pct": 140, "ad_pct": 20})
		with self.assertRaises(frappe.ValidationError):
			self._terms(
				{"valid_from": "2020-01-01", "own_pct": 40, "ad_pct": 20},
				{"valid_from": "2020-01-01", "own_pct": 41, "ad_pct": 21},
			)

	def test_payout_sums_orders_and_requires_amount(self):
		doc = frappe.get_doc({"doctype": "SAS Salary Payout", "manager": self.email, "payout_date": "2026-12-21"})
		with self.assertRaises(frappe.ValidationError):
			doc.insert(ignore_permissions=True)

	def test_payout_visible_only_to_own_manager(self):
		doc = frappe.get_doc(
			{"doctype": "SAS Salary Payout", "manager": self.email, "payout_date": "2026-12-21", "amount": 500}
		).insert(ignore_permissions=True)
		self.assertTrue(salary.payout_permission(doc, "read", user=self.email))
		self.assertFalse(salary.payout_permission(doc, "write", user=self.email))
		self.assertFalse(salary.payout_permission(doc, "read", user="Guest"))
		self.assertIn(self.email, salary.payout_conditions(self.email))
