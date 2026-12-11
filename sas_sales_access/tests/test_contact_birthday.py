import datetime
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.patches.v0_1.birthday_to_contact import move_birthdays

CUSTOMER_NAME = "SAS Test Birthday Customer"
BIRTHDAY = datetime.date(1980, 5, 17)


class TestContactBirthday(IntegrationTestCase):
    def setUp(self):
        # move_birthdays робить frappe.db.commit() — у тестах це закомітило б
        # фікстури в бойову базу (регресія 2026-12-11). Commit вимикаємо.
        self._commit_patch = patch.object(frappe.db, "commit")
        self._commit_patch.start()
        self.addCleanup(self._commit_patch.stop)

    def test_contact_has_birthday_field(self):
        self.assertTrue(frappe.get_meta("Contact").has_field("birthday"))

    def test_move_copies_to_primary_contact_and_keeps_customer(self):
        frappe.set_user("Administrator")
        customer = frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": CUSTOMER_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
                "birthday": BIRTHDAY,
            }
        ).insert(ignore_permissions=True)
        contact = frappe.get_doc(
            {
                "doctype": "Contact",
                "first_name": "SAS Test Birthday Contact",
                "links": [{"link_doctype": "Customer", "link_name": customer.name}],
            }
        ).insert(ignore_permissions=True)
        try:
            report = move_birthdays([customer.name])

            self.assertEqual(report["moved"], 1)
            self.assertEqual(str(frappe.db.get_value("Contact", contact.name, "birthday")), str(BIRTHDAY))
            # Customer.birthday не видаляємо (legacy).
            self.assertEqual(str(frappe.db.get_value("Customer", customer.name, "birthday")), str(BIRTHDAY))
        finally:
            frappe.delete_doc("Contact", contact.name, force=1, ignore_permissions=True)
            frappe.delete_doc("Customer", customer.name, force=1, ignore_permissions=True)

    def test_move_does_not_overwrite_existing_contact_birthday(self):
        frappe.set_user("Administrator")
        customer = frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": CUSTOMER_NAME + " 2",
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
                "birthday": BIRTHDAY,
            }
        ).insert(ignore_permissions=True)
        other = datetime.date(1990, 1, 1)
        contact = frappe.get_doc(
            {
                "doctype": "Contact",
                "first_name": "SAS Test Birthday Contact 2",
                "birthday": other,
                "links": [{"link_doctype": "Customer", "link_name": customer.name}],
            }
        ).insert(ignore_permissions=True)
        try:
            report = move_birthdays([customer.name])

            self.assertEqual(report["moved"], 0)
            self.assertEqual(report["contact_already_set"], 1)
            self.assertEqual(str(frappe.db.get_value("Contact", contact.name, "birthday")), str(other))
        finally:
            frappe.delete_doc("Contact", contact.name, force=1, ignore_permissions=True)
            frappe.delete_doc("Customer", customer.name, force=1, ignore_permissions=True)
