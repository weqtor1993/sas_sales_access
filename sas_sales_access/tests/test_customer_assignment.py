import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.customer_assignment import assign_customer_to_managers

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
                "customer_group": "Individual",
                "territory": "All Territories",
                "mobile_no": "+380000000777",
                "email_id": "sas-test-customer@example.com",
            }
        ).insert(ignore_permissions=True)

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        frappe.db.delete("CRM Lead", {"erp_customer": cls.customer.name})
        frappe.delete_doc("Customer", cls.customer.name, force=True, ignore_permissions=True)
        super().tearDownClass()

    def test_assign_creates_one_lead_per_manager(self):
        frappe.set_user("Administrator")
        result = assign_customer_to_managers(self.customer.name, [self.a, self.b])
        self.assertEqual(set(result), {self.a, self.b})
        leads = frappe.get_all(
            "CRM Lead", filters={"erp_customer": self.customer.name}, pluck="lead_owner"
        )
        self.assertEqual(sorted(leads), sorted([self.a, self.b]))

    def test_assign_is_idempotent(self):
        frappe.set_user("Administrator")
        first = assign_customer_to_managers(self.customer.name, [self.a, self.b])
        second = assign_customer_to_managers(self.customer.name, [self.a, self.b])
        self.assertEqual(first, second)
        count = frappe.db.count("CRM Lead", {"erp_customer": self.customer.name})
        self.assertEqual(count, 2)

    def test_manager_sees_only_own_lead(self):
        frappe.set_user("Administrator")
        result = assign_customer_to_managers(self.customer.name, [self.a, self.b])

        frappe.set_user(self.a)
        visible_a = frappe.get_list(
            "CRM Lead", filters={"erp_customer": self.customer.name}, pluck="name"
        )
        self.assertEqual(visible_a, [result[self.a]])

        frappe.set_user(self.b)
        visible_b = frappe.get_list(
            "CRM Lead", filters={"erp_customer": self.customer.name}, pluck="name"
        )
        self.assertEqual(visible_b, [result[self.b]])

        frappe.set_user(self.a)
        other_lead = frappe.get_doc("CRM Lead", result[self.b])
        self.assertFalse(frappe.has_permission("CRM Lead", doc=other_lead, ptype="read"))

        frappe.set_user("Administrator")

    def test_customer_card_is_shared(self):
        frappe.set_user("Administrator")
        assign_customer_to_managers(self.customer.name, [self.a, self.b])
        frappe.set_user(self.a)
        self.assertTrue(frappe.db.exists("Customer", self.customer.name))
        frappe.set_user("Administrator")

    def test_non_manager_cannot_assign(self):
        from sas_sales_access.customer_assignment import assign_customer

        frappe.set_user(self.a)
        with self.assertRaises(frappe.PermissionError):
            assign_customer(self.customer.name, [self.a])
        frappe.set_user("Administrator")
