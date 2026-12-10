"""TZ-02 T03: парсер колонки «Менеджер» і правило «порожня комірка не знімає призначення»."""

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.brain_sheets_import import _managers
from sas_sales_access.customer_assignment import assign_customer_to_managers

MGR_A = "sas-test-cell-a@example.com"
MGR_B = "sas-test-cell-b@example.com"
CUSTOMER_NAME = "SAS Test Manager Cell"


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


class TestManagersParser(IntegrationTestCase):
    def test_newline_separated(self):
        self.assertEqual(_managers("a@x.ua\nb@x.ua"), ["a@x.ua", "b@x.ua"])

    def test_semicolon_and_comma_separated(self):
        self.assertEqual(_managers("a@x.ua;b@x.ua"), ["a@x.ua", "b@x.ua"])
        self.assertEqual(_managers("a@x.ua, b@x.ua"), ["a@x.ua", "b@x.ua"])

    def test_lowercases_and_strips(self):
        self.assertEqual(_managers("  A@X.UA \n"), ["a@x.ua"])

    def test_deduplicates_keeping_order(self):
        self.assertEqual(_managers("b@x.ua\na@x.ua\nB@x.ua"), ["b@x.ua", "a@x.ua"])

    def test_empty_cell_gives_empty_list(self):
        self.assertEqual(_managers(None), [])
        self.assertEqual(_managers(""), [])
        self.assertEqual(_managers(" \n ; , "), [])


class TestEmptyCellDoesNotClearManagers(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.a = _ensure_user(MGR_A)
        cls.b = _ensure_user(MGR_B)
        cls.customer = frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": CUSTOMER_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
                "mobile_no": "+380000000778",
                "email_id": "sas-test-cell@example.com",
            }
        ).insert(ignore_permissions=True)
        assign_customer_to_managers(cls.customer.name, [cls.a, cls.b])

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        frappe.delete_doc("Customer", cls.customer.name, force=True, ignore_permissions=True)
        super().tearDownClass()

    def _managers_of(self):
        return sorted(r.user for r in frappe.get_doc("Customer", self.customer.name).managers)

    def test_empty_cell_does_not_clear_assignment(self):
        # Імпорт передає результат парсера порожньої комірки ([]) у призначення.
        with self.assertRaises(frappe.ValidationError):
            assign_customer_to_managers(self.customer.name, _managers(""))
        self.assertEqual(self._managers_of(), sorted([self.a, self.b]))
