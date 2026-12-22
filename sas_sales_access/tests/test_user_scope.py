"""TZ-07 R-46: напрямки і постачальники менеджера на картці користувача → User Permission."""

from unittest.mock import patch

import frappe
from frappe.permissions import has_user_permission
from frappe.tests import IntegrationTestCase

from sas_sales_access import user_scope


class TestUserScope(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)
		self.centers = frappe.get_all("Cost Center", filters={"is_group": 0}, pluck="name", limit=3)
		self.suppliers = frappe.get_all("Supplier", pluck="name", limit=3)
		self.email = f"scope{frappe.generate_hash(length=6)}@example.com"
		self.user = frappe.get_doc({
			"doctype": "User", "email": self.email, "first_name": "Т", "send_welcome_email": 0,
			"roles": [{"role": "SAS Sales Manager"}],
		}).insert(ignore_permissions=True)

	def _perms(self):
		return frappe.get_all("User Permission", filters={"user": self.email}, fields=["allow", "for_value", "applicable_for", "sas_managed"])

	def _save(self, directions=(), suppliers=()):
		self.user.set("sas_user_directions", [{"cost_center": c} for c in directions])
		self.user.set("sas_user_suppliers", [{"supplier": s} for s in suppliers])
		self.user.save(ignore_permissions=True)

	def test_card_directions_become_user_permissions(self):
		self._save(directions=self.centers[:2])
		perms = self._perms()
		self.assertEqual({p.for_value for p in perms if p.allow == "Cost Center"}, set(self.centers[:2]))
		self.assertTrue(all(p.sas_managed for p in perms))

	def test_removing_row_removes_permission(self):
		self._save(directions=self.centers[:2])
		self._save(directions=self.centers[:1])
		self.assertEqual({p.for_value for p in self._perms()}, {self.centers[0]})
		self._save()
		self.assertEqual(self._perms(), [])

	def test_manual_permissions_are_not_touched(self):
		frappe.get_doc({"doctype": "User Permission", "user": self.email, "allow": "Cost Center",
			"for_value": self.centers[2], "apply_to_all_doctypes": 1}).insert(ignore_permissions=True)
		self._save(directions=self.centers[:1])
		self._save()
		self.assertEqual({p.for_value for p in self._perms()}, {self.centers[2]})

	def test_supplier_permissions_cover_orders_and_prices(self):
		self._save(suppliers=self.suppliers[:1])
		applicable = {p.applicable_for for p in self._perms() if p.allow == "Supplier"}
		self.assertEqual(applicable, set(user_scope.SUPPLIER_DOCTYPES))

	def test_idempotent_save(self):
		self._save(directions=self.centers[:1], suppliers=self.suppliers[:1])
		first = len(self._perms())
		self._save(directions=self.centers[:1], suppliers=self.suppliers[:1])
		self.assertEqual(len(self._perms()), first)

	def test_duplicate_row_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self._save(directions=[self.centers[0], self.centers[0]])

	def test_effect_on_orders(self):
		self._save(directions=self.centers[:1])
		own = frappe.new_doc("Sales Order")
		own.cost_center = self.centers[0]
		foreign = frappe.new_doc("Sales Order")
		foreign.cost_center = self.centers[1]
		self.assertTrue(has_user_permission(own, self.email))
		self.assertFalse(has_user_permission(foreign, self.email))
