import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from sas_sales_access.customer_assignment import assign_customer_to_managers
from sas_sales_access.manager_rows import PERSONAL_FIELDS, get_manager_rows, update_manager_row

MGR_A = "sas-mr-a@example.com"
MGR_B = "sas-mr-b@example.com"
CUST_NAME = "SAS Test Manager Rows"

VALUES = {
    MGR_A: {"abc": "A", "retention": 3, "customer_journey": "1"},
    MGR_B: {"abc": "B", "retention": 5, "customer_journey": "2"},
}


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


def _row_name(customer, user):
    return frappe.db.get_value("Customer Manager", {"parent": customer, "parenttype": "Customer", "user": user}, "name")


class TestManagerRows(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.a = _ensure_user(MGR_A)
        cls.b = _ensure_user(MGR_B)
        cls.customer = frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": CUST_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
                "sphere": [{"sphere": "деревообробка: первинна"}],
            }
        ).insert(ignore_permissions=True)
        assign_customer_to_managers(cls.customer.name, [cls.a, cls.b])

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        frappe.delete_doc("Customer", cls.customer.name, force=1, ignore_permissions=True)
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        for user, values in VALUES.items():
            frappe.db.set_value("Customer Manager", _row_name(self.customer.name, user), values, update_modified=False)
        frappe.set_user(self.a)

    def tearDown(self):
        frappe.set_user("Administrator")

    def test_personal_fields_match_install_list(self):
        self.assertIn("abc", PERSONAL_FIELDS)
        self.assertIn("removal_reason", PERSONAL_FIELDS)
        self.assertNotIn("user", PERSONAL_FIELDS)

    def test_admin_api_returns_all_rows(self):
        frappe.set_user("Administrator")
        rows = {r.user: r for r in get_manager_rows(self.customer.name)}
        self.assertEqual(set(rows), {self.a, self.b})
        self.assertEqual(rows[self.b].abc, "B")

    def test_manager_api_is_refused(self):
        # TZ-04 T06: вкладка «По менеджерах» — тільки адміну, менеджер не отримує ані вкладки, ані даних
        with self.assertRaises(frappe.PermissionError):
            get_manager_rows(self.customer.name)

    def test_onload_strips_foreign_personal_values(self):
        doc = frappe.get_doc("Customer", self.customer.name)
        doc.run_method("onload")
        by_user = {r.user: r for r in doc.managers}
        self.assertEqual(by_user[self.a].abc, "A")
        self.assertIsNone(by_user[self.b].abc)
        self.assertIsNone(by_user[self.b].retention)

    def test_save_as_manager_keeps_foreign_rows(self):
        doc = frappe.get_doc("Customer", self.customer.name)
        doc.run_method("onload")
        for row in doc.managers:
            if row.user == self.a:
                row.abc = "C"
        doc.save()

        self.assertEqual(frappe.db.get_value("Customer Manager", _row_name(self.customer.name, self.a), "abc"), "C")
        self.assertEqual(frappe.db.get_value("Customer Manager", _row_name(self.customer.name, self.b), "abc"), "B")
        self.assertEqual(frappe.db.get_value("Customer Manager", _row_name(self.customer.name, self.b), "retention"), 5)

    def test_manager_cannot_change_manager_list(self):
        doc = frappe.get_doc("Customer", self.customer.name)
        doc.run_method("onload")
        doc.managers = [r for r in doc.managers if r.user == self.a]
        with self.assertRaises(frappe.PermissionError):
            doc.save()
        self.assertEqual(frappe.db.count("Customer Manager", {"parent": self.customer.name, "parenttype": "Customer"}), 2)

    # ---- TZ-04 R-11: адмін редагує будь-яке поле рядка менеджера ----

    def test_admin_edits_any_field_of_any_row(self):
        frappe.set_user("Administrator")
        b_row = _row_name(self.customer.name, self.b)
        update_manager_row(b_row, "abc", "C")
        update_manager_row(b_row, "retention", "7")
        # «Знайомство (текст)» вилучено з ERP (рішення власника 2026-12-16) — беремо інше поле.
        update_manager_row(b_row, "next_call_date", nowdate())
        row = frappe.db.get_value("Customer Manager", b_row, ["abc", "retention", "next_call_date"], as_dict=True)
        self.assertEqual((row.abc, row.retention, str(row.next_call_date)), ("C", 7, nowdate()))

    def test_admin_edit_refreshes_cluster(self):
        frappe.set_user("Administrator")
        b_row = _row_name(self.customer.name, self.b)
        frappe.db.set_value("Customer Manager", b_row, {"retention": 0, "acquired_date": add_days(nowdate(), -30)})
        update_manager_row(b_row, "retention", "3")
        update_manager_row(b_row, "last_purchase_date", nowdate())
        update_manager_row(b_row, "abc", "A")
        self.assertEqual(frappe.db.get_value("Customer Manager", b_row, "cluster"), "1-активний")

    def test_empty_value_clears_field(self):
        frappe.set_user("Administrator")
        b_row = _row_name(self.customer.name, self.b)
        update_manager_row(b_row, "abc", "")
        self.assertIsNone(frappe.db.get_value("Customer Manager", b_row, "abc"))

    def test_cluster_is_not_editable(self):
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.ValidationError):
            update_manager_row(_row_name(self.customer.name, self.b), "cluster", "1-активний")

    def test_invalid_choice_is_rejected(self):
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.ValidationError):
            update_manager_row(_row_name(self.customer.name, self.b), "customer_journey", "неіснуючий")

    def test_manager_cannot_edit_rows(self):
        frappe.set_user(self.a)
        with self.assertRaises(frappe.PermissionError):
            update_manager_row(_row_name(self.customer.name, self.a), "abc", "C")
        frappe.set_user("Administrator")
        self.assertEqual(frappe.db.get_value("Customer Manager", _row_name(self.customer.name, self.a), "abc"), "A")
