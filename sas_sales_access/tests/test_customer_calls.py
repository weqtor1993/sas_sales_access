import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_months, getdate, nowdate

from sas_sales_access.customer_calls import (
    get_call_counts,
    log_call,
    stamp_customer_comment,
)

CUSTOMER_NAME = "SAS Test Calls Customer"
MANAGER = "sas-test-calls-manager@example.com"


def _stamp(d=None):
    return getdate(d or nowdate()).strftime("%d.%m.%y") + " · "


class TestCustomerCalls(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.customer = frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": CUSTOMER_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
            }
        ).insert(ignore_permissions=True)

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        frappe.db.delete("Comment", {"reference_doctype": "Customer", "reference_name": cls.customer.name})
        frappe.delete_doc("Customer", cls.customer.name, force=True, ignore_permissions=True)
        frappe.db.commit()
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        # Кожен тест починає з чистого стану обдзвону.
        frappe.db.set_value(
            "Customer",
            self.customer.name,
            {
                "next_call_date": None,
                "last_call_date": None,
                "last_call_result": None,
                "call_summary": None,
                "call_removed_reason": None,
            },
        )

    def _fresh(self):
        return frappe.get_doc("Customer", self.customer.name)

    def test_fields_exist_on_customer(self):
        meta = frappe.get_meta("Customer")
        for field in (
            "next_call_date",
            "last_call_date",
            "last_call_result",
            "call_summary",
            "call_removed_reason",
        ):
            self.assertTrue(meta.has_field(field), field)

    def test_talk_sets_last_call_and_next_date(self):
        next_date = add_months(nowdate(), 3)
        log_call(self.customer.name, "Розмова", comment="Хоче прайс на пилу", next_call_date=next_date)

        doc = self._fresh()
        self.assertEqual(str(doc.last_call_date), nowdate())
        self.assertEqual(str(doc.next_call_date), str(getdate(next_date)))
        self.assertEqual(doc.last_call_result, "Розмова")
        self.assertIsNone(doc.call_removed_reason)
        self.assertEqual(doc.call_summary, _stamp() + "Розмова: Хоче прайс на пилу")

    def test_talk_adds_dated_comment_to_timeline(self):
        log_call(self.customer.name, "Розмова", comment="Перезвонить після зарплати", next_call_date=nowdate())

        comments = frappe.get_all(
            "Comment",
            filters={"reference_doctype": "Customer", "reference_name": self.customer.name, "comment_type": "Comment"},
            pluck="content",
        )
        self.assertTrue(any(c.startswith("<p>" + _stamp()) or c.startswith(_stamp()) for c in comments), comments)
        self.assertTrue(any("Перезвонить після зарплати" in c for c in comments), comments)

    def test_no_answer_keeps_last_call_date_but_sets_next(self):
        old = add_days(nowdate(), -10)
        frappe.db.set_value("Customer", self.customer.name, "last_call_date", old)

        log_call(self.customer.name, "НБ", next_call_date=add_days(nowdate(), 7))

        doc = self._fresh()
        self.assertEqual(str(doc.last_call_date), str(getdate(old)))
        self.assertEqual(doc.last_call_result, "НБ")
        self.assertEqual(str(doc.next_call_date), str(getdate(add_days(nowdate(), 7))))
        self.assertEqual(doc.call_summary, _stamp() + "НБ")

    def test_out_of_zone_keeps_last_call_date(self):
        old = add_days(nowdate(), -3)
        frappe.db.set_value("Customer", self.customer.name, "last_call_date", old)

        log_call(self.customer.name, "ПЗ", next_call_date=add_days(nowdate(), 1))

        self.assertEqual(str(self._fresh().last_call_date), str(getdate(old)))

    def test_call_needs_next_date_or_removal_reason(self):
        with self.assertRaises(frappe.ValidationError):
            log_call(self.customer.name, "НБ")

    def test_talk_needs_summary(self):
        with self.assertRaises(frappe.ValidationError):
            log_call(self.customer.name, "Розмова", next_call_date=nowdate())

    def test_unknown_result_and_reason_are_rejected(self):
        with self.assertRaises(frappe.ValidationError):
            log_call(self.customer.name, "Дзвінок-невідомо", next_call_date=nowdate())
        with self.assertRaises(frappe.ValidationError):
            log_call(self.customer.name, "ПЗ", removed_reason="Невідома причина")

    def test_removal_clears_next_date_and_keeps_reason(self):
        log_call(self.customer.name, "ПЗ", removed_reason="Переїхав / закрився")

        doc = self._fresh()
        self.assertIsNone(doc.next_call_date)
        self.assertEqual(doc.call_removed_reason, "Переїхав / закрився")

    def test_next_date_wins_over_removal_reason(self):
        log_call(self.customer.name, "НБ", next_call_date=nowdate(), removed_reason="Інше")

        doc = self._fresh()
        self.assertIsNotNone(doc.next_call_date)
        self.assertIsNone(doc.call_removed_reason)

    def test_comment_stamp_is_not_duplicated(self):
        comment = frappe.get_doc(
            {
                "doctype": "Comment",
                "comment_type": "Comment",
                "reference_doctype": "Customer",
                "reference_name": self.customer.name,
                "content": "<p>Просто нотатка</p>",
            }
        )
        stamp_customer_comment(comment)
        self.assertEqual(comment.content, "<p>" + _stamp() + "Просто нотатка</p>")

        stamp_customer_comment(comment)
        self.assertEqual(comment.content.count(_stamp()), 1)

    def test_comment_on_other_doctype_is_untouched(self):
        comment = frappe._dict(comment_type="Comment", reference_doctype="Sales Order", content="Текст")
        stamp_customer_comment(comment)
        self.assertEqual(comment.content, "Текст")

    def test_counts_reflect_overdue_today_and_no_date(self):
        frappe.db.set_value("Customer", self.customer.name, "next_call_date", None)
        before = get_call_counts()

        frappe.db.set_value("Customer", self.customer.name, "next_call_date", add_days(nowdate(), -2))
        overdue = get_call_counts()
        self.assertEqual(overdue["overdue"], before["overdue"] + 1)
        self.assertEqual(overdue["due"], before["due"] + 1)
        self.assertEqual(overdue["no_date"], before["no_date"] - 1)
        self.assertEqual(overdue["today"], before["today"])

        frappe.db.set_value("Customer", self.customer.name, "next_call_date", nowdate())
        today = get_call_counts()
        self.assertEqual(today["today"], before["today"] + 1)
        self.assertEqual(today["overdue"], before["overdue"])

    def test_manager_without_assignment_cannot_log_call(self):
        if not frappe.db.exists("User", MANAGER):
            frappe.get_doc(
                {
                    "doctype": "User",
                    "email": MANAGER,
                    "first_name": "calls-test",
                    "send_welcome_email": 0,
                    "roles": [{"role": "Sales User"}, {"role": "SAS Sales Manager"}],
                }
            ).insert(ignore_permissions=True)
        frappe.db.delete("Customer Manager", {"parent": self.customer.name})
        frappe.set_user(MANAGER)
        try:
            with self.assertRaises(frappe.PermissionError):
                log_call(self.customer.name, "НБ", next_call_date=nowdate())
        finally:
            frappe.set_user("Administrator")
