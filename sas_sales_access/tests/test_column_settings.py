from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import column_settings as cs
from sas_sales_access.customer_assignment import assign_customer_to_managers

MGR = "sas-cs-mgr@example.com"
CUST_NAME = "SAS Test Column Settings"
COUNT = "sas_sales_access.column_settings.filled_count"


def _ensure_user(email):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": email.split("@")[0],
				"send_welcome_email": 0,
				"roles": [{"role": "Sales User"}, {"role": "SAS Sales Manager"}],
			}
		).insert(ignore_permissions=True)
	return email


class TestColumnSettings(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self._save([])

	def tearDown(self):
		frappe.set_user("Administrator")
		self._save([])

	def _save(self, rows):
		doc = frappe.get_doc("SAS Column Settings")
		doc.columns = []
		for row in rows:
			doc.append("columns", row)
		doc.save(ignore_permissions=True)

	def _stored(self):
		return frappe.get_doc("SAS Column Settings").columns

	def test_target_follows_scope(self):
		self._save([{"field_key": "t_field", "label": "T", "scope": "Персональна"}])
		self.assertEqual(self._stored()[0].target, "Customer Manager")

		with mock.patch(COUNT, return_value=0):
			self._save([{"field_key": "t_field", "label": "T", "scope": "Спільна"}])
		self.assertEqual(self._stored()[0].target, "Customer")

	def test_exchange_only_for_shared(self):
		with self.assertRaises(frappe.ValidationError):
			self._save([{"field_key": "e_field", "label": "E", "scope": "Персональна", "is_exchanged": 1}])

	def test_duplicate_field_key_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self._save(
				[
					{"field_key": "d_field", "label": "A", "scope": "Спільна"},
					{"field_key": "d_field", "label": "B", "scope": "Спільна"},
				]
			)

	def test_new_field_is_not_a_zone_change(self):
		# Нове поле без попередньої зони не блокується, навіть якщо в кінцевій зоні вже є дані.
		with mock.patch(COUNT, return_value=5):
			self._save([{"field_key": "n_field", "label": "N", "scope": "Персональна"}])
		self.assertEqual(self._stored()[0].scope, "Персональна")

	def test_empty_column_zone_change_allowed(self):
		self._save([{"field_key": "z_field", "label": "Z", "scope": "Персональна"}])
		with mock.patch(COUNT, return_value=0):
			self._save([{"field_key": "z_field", "label": "Z", "scope": "Спільна"}])
		self.assertEqual(self._stored()[0].scope, "Спільна")

	def test_filled_column_zone_change_blocked(self):
		self._save([{"field_key": "f_field", "label": "F", "scope": "Персональна"}])
		with mock.patch(COUNT, return_value=3):
			with self.assertRaises(frappe.ValidationError):
				self._save([{"field_key": "f_field", "label": "F", "scope": "Спільна"}])
		self.assertEqual(self._stored()[0].scope, "Персональна")

	def test_filled_count_reads_database(self):
		user = _ensure_user(MGR)
		customer = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": CUST_NAME,
				"customer_type": "Individual",
				"customer_group": "ФО",
				"territory": "All Territories",
				"sphere": [{"sphere": "деревообробка: первинна"}],
			}
		).insert(ignore_permissions=True)
		try:
			assign_customer_to_managers(customer.name, [user])
			row = frappe.db.get_value("Customer Manager", {"parent": customer.name, "user": user}, "name")
			frappe.db.set_value("Customer Manager", row, "customer_journey", "1")

			self.assertGreaterEqual(cs.filled_count("Customer Manager", "customer_journey"), 1)
			self.assertEqual(cs.filled_count("Customer Manager", "no_such_field_xyz"), 0)
		finally:
			frappe.delete_doc("Customer", customer.name, force=1, ignore_permissions=True)
