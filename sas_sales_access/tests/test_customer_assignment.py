import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.customer_assignment import (
    assign_customer_to_managers,
    customer_conditions,
    has_customer_permission,
)

MGR_A = "sas-test-a@example.com"
MGR_B = "sas-test-b@example.com"
CUSTOMER_NAME = "SAS Test Customer Assignment"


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


class TestCustomerAssignment(IntegrationTestCase):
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
                "mobile_no": "+380000000777",
                "email_id": "sas-test-customer@example.com",
            }
        ).insert(ignore_permissions=True)

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        frappe.delete_doc("Customer", cls.customer.name, force=True, ignore_permissions=True)
        super().tearDownClass()

    def _managers_of(self):
        return sorted(r.user for r in frappe.get_doc("Customer", self.customer.name).managers)

    def test_assign_sets_all_managers_equal_rights(self):
        assign_customer_to_managers(self.customer.name, [self.a, self.b])
        self.assertEqual(self._managers_of(), sorted([self.a, self.b]))

    def test_assign_is_idempotent(self):
        assign_customer_to_managers(self.customer.name, [self.a, self.b])
        assign_customer_to_managers(self.customer.name, [self.a, self.b])
        self.assertEqual(len(self._managers_of()), 2)

    def test_manager_sees_only_assigned_customer(self):
        assign_customer_to_managers(self.customer.name, [self.a])
        cond_a = customer_conditions(self.a)
        cond_b = customer_conditions(self.b)
        self.assertIn(self.a, cond_a)
        self.assertIn(self.b, cond_b)  # умова для B теж є, але виконується лише для призначених
        doc = frappe.get_doc("Customer", self.customer.name)
        self.assertTrue(has_customer_permission(doc, "read", self.a))
        self.assertFalse(has_customer_permission(doc, "read", self.b))

    def test_non_manager_cannot_assign(self):
        from sas_sales_access.customer_assignment import assign_customer

        frappe.set_user(self.a)
        try:
            with self.assertRaises(frappe.PermissionError):
                assign_customer(self.customer.name, [self.a])
        finally:
            frappe.set_user("Administrator")
