"""TZ-07 T2.3b / T2.6: права менеджера за перемикачем на постачальнику; застарілі ціни."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from sas_sales_access import price_access as pa

MANAGER = "sas.price.manager@example.com"


def _mk_user(email, roles):
	if frappe.db.exists("User", email):
		frappe.delete_doc("User", email, force=True, ignore_permissions=True)
	frappe.get_doc(
		{"doctype": "User", "email": email, "first_name": "T", "send_welcome_email": 0,
		 "roles": [{"role": r} for r in roles]}
	).insert(ignore_permissions=True)


class TestPriceAccess(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		_mk_user(MANAGER, ["SAS Sales Manager"])
		self.addCleanup(frappe.set_user, "Administrator")
		tag = frappe.generate_hash(length=6)
		self.open = self._supplier("SAS Test open " + tag, 1)
		self.closed = self._supplier("SAS Test closed " + tag, 0)
		self.item = frappe.get_doc(
			{"doctype": "Item", "item_code": "SAS-T-" + tag, "item_name": "t", "item_group": "Оснащення",
			 "stock_uom": "Nos", "is_stock_item": 0}
		).insert(ignore_permissions=True)

	def _supplier(self, name, flag):
		return frappe.get_doc(
			{"doctype": "Supplier", "supplier_name": name, "supplier_group": "Local", pa.FLAG: flag}
		).insert(ignore_permissions=True).name

	def _price(self, supplier, **kw):
		return frappe.get_doc(
			{"doctype": "Item Price", "item_code": self.item.name, "price_list": "Закупівля EUR",
			 "price_list_rate": 5, "supplier": supplier, **kw}
		).insert(ignore_permissions=True)

	def test_manager_rights_follow_supplier_switch(self):
		p_open, p_closed = self._price(self.open), self._price(self.closed)
		self.assertTrue(pa.item_price_permission(p_open, "write", MANAGER))
		self.assertTrue(pa.item_price_permission(p_open, "create", MANAGER))
		self.assertFalse(pa.item_price_permission(p_open, "delete", MANAGER))
		self.assertFalse(pa.item_price_permission(p_closed, "write", MANAGER))
		self.assertFalse(pa.item_price_permission(p_closed, "read", MANAGER))
		self.assertTrue(pa.item_price_permission(p_closed, "delete", "Administrator"))

	def test_any_system_manager_is_admin_not_only_administrator(self):
		_mk_user("sas.price.admin@example.com", ["System Manager"])
		p = self._price(self.closed)
		self.assertTrue(pa.item_price_permission(p, "delete", "sas.price.admin@example.com"))
		self.assertEqual(pa.item_price_conditions("sas.price.admin@example.com"), "")

	def test_manager_query_limited_to_flagged_suppliers(self):
		self._price(self.open), self._price(self.closed)
		frappe.set_user(MANAGER)
		suppliers = {r.supplier for r in frappe.get_list("Item Price", filters={"item_code": self.item.name}, fields=["supplier"])}
		self.assertEqual(suppliers, {self.open})

	def test_manager_can_create_item_only_with_flagged_supplier(self):
		ok = frappe.new_doc("Item")
		ok.append("supplier_items", {"supplier": self.open})
		no = frappe.new_doc("Item")
		no.append("supplier_items", {"supplier": self.closed})
		self.assertTrue(pa.item_permission(ok, "create", MANAGER))
		self.assertFalse(pa.item_permission(no, "create", MANAGER))
		self.assertFalse(pa.item_permission(self.item, "delete", MANAGER))

	def test_manager_cannot_change_switches(self):
		frappe.set_user(MANAGER)
		sup = frappe.get_doc("Supplier", self.closed)
		sup.sas_managers_edit_prices = 1
		with self.assertRaises(frappe.PermissionError):
			sup.save(ignore_permissions=True)

	def test_stale_flag_follows_supplier_switch_and_days(self):
		old = add_days(nowdate(), -40)
		p = self._price(self.open, valid_from=old)
		self.assertEqual(frappe.db.get_value("Item Price", p.name, "sas_is_stale"), 0)  # перемикач вимкнено
		sup = frappe.get_doc("Supplier", self.open)
		sup.sas_stale_highlight, sup.sas_stale_days = 1, 30
		sup.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Item Price", p.name, "sas_is_stale"), 1)
		sup.sas_stale_days = 60
		sup.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Item Price", p.name, "sas_is_stale"), 0)

	def test_confirmed_date_resets_staleness(self):
		sup = frappe.get_doc("Supplier", self.open)
		sup.sas_stale_highlight, sup.sas_stale_days = 1, 30
		sup.save(ignore_permissions=True)
		p = self._price(self.open, valid_from=add_days(nowdate(), -90), sas_confirmed_on=add_days(nowdate(), -5))
		self.assertEqual(p.sas_is_stale, 0)
		self.assertEqual(self._price(self.open, price_list="Закупівля UAH", valid_from=add_days(nowdate(), -90)).sas_is_stale, 1)
