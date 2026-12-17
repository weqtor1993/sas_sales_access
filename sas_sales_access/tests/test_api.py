# T07: whitelisted-методи import_sheets / export_sheets з перевіркою ролі.

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import api

MGR = "sas-test-api-mgr@example.com"


def _ensure_manager():
    if not frappe.db.exists("User", MGR):
        frappe.get_doc(
            {
                "doctype": "User",
                "email": MGR,
                "first_name": "SAS Test API Mgr",
                "send_welcome_email": 0,
                "roles": [{"role": "Sales User"}, {"role": "SAS Sales Manager"}],
            }
        ).insert(ignore_permissions=True)
    return MGR


class TestApiRoleCheck(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.mgr = _ensure_manager()

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        super().tearDownClass()

    def test_manager_denied_import(self):
        frappe.set_user(self.mgr)
        with self.assertRaises(frappe.PermissionError):
            api.import_sheets("dummy-sheet-id")

    def test_manager_denied_export(self):
        frappe.set_user(self.mgr)
        with self.assertRaises(frappe.PermissionError):
            api.export_sheets("dummy-sheet-id")

    def test_manager_denied_export_ids(self):
        frappe.set_user(self.mgr)
        with self.assertRaises(frappe.PermissionError):
            api.export_ids("dummy-sheet-id")

    def test_admin_passes_role_check(self):
        # Адмін проходить перевірку ролі; саму роботу імітуємо моком,
        # щоб не чіпати Google API.
        frappe.set_user("Administrator")
        with patch.object(api, "_import_sheets", return_value={"ok": True}) as m:
            self.assertEqual(api.import_sheets("dummy-sheet-id"), {"ok": True})
            m.assert_called_once_with("dummy-sheet-id", dry_run=True, limit=None, offset=None)
        with patch.object(api, "_export_sheets", return_value={"ok": True}) as m:
            self.assertEqual(api.export_sheets("dummy-sheet-id", dry_run=False), {"ok": True})
            m.assert_called_once_with("dummy-sheet-id", dry_run=False, limit=None, offset=None)
        with patch.object(api, "_export_ids", return_value={"ok": True}) as m:
            self.assertEqual(api.export_ids("dummy-sheet-id"), {"ok": True})
            m.assert_called_once_with("dummy-sheet-id", dry_run=True)

    def test_methods_are_whitelisted(self):
        # frappe.whitelist() реєструє функцію в множині frappe.whitelisted.
        self.assertIn(api.import_sheets, frappe.whitelisted)
        self.assertIn(api.export_sheets, frappe.whitelisted)
        self.assertIn(api.export_ids, frappe.whitelisted)