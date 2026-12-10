import datetime

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from sas_sales_access import call_workflow as cw
from sas_sales_access.customer_assignment import assign_customer_to_managers

MGR_A = "sas-calls-a@example.com"
MGR_B = "sas-calls-b@example.com"
CUST_NAME = "SAS Test Calls Customer"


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


class TestCallWorkflow(IntegrationTestCase):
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
        assign_customer_to_managers(cls.customer.name, [cls.a])

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        frappe.db.delete("SAS Call Log Entry", {"customer": cls.customer.name})
        frappe.delete_doc("Customer", cls.customer.name, force=1, ignore_permissions=True)
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        self._reset_row()
        frappe.set_user(self.a)

    def tearDown(self):
        frappe.set_user("Administrator")

    def _reset_row(self):
        row = cw.row_name(self.customer.name, self.a)
        frappe.db.set_value(
            "Customer Manager",
            row,
            {
                "customer_journey": None, "next_call_date": None, "last_contact_date": None,
                "removal_reason": None, "funnel_stage": None, "competitor": None, "cluster": None,
                "retention": 0, "abc": None, "acquired_date": None, "last_purchase_date": None,
            },
        )
        frappe.db.delete("SAS Call Log Entry", {"customer": self.customer.name})

    def _row(self, user=None):
        row = cw.row_name(self.customer.name, user or self.a)
        return frappe.db.get_value(
            "Customer Manager", row,
            ["customer_journey", "next_call_date", "last_contact_date", "removal_reason", "funnel_stage", "cluster"],
            as_dict=True,
        )

    def _future(self, days=7):
        return add_days(nowdate(), days)

    # ---- дзвінок ----

    def test_talk_sets_last_contact_and_next_date(self):
        cw.record_call(self.customer.name, "розмова", text="Цікавився пилкою", next_call_date=self._future())
        row = self._row()
        self.assertEqual(getdate(row.last_contact_date), getdate(nowdate()))
        self.assertEqual(getdate(row.next_call_date), getdate(self._future()))
        self.assertEqual(len(frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name})), 1)

    def test_no_answer_keeps_last_contact(self):
        cw.record_call(self.customer.name, "розмова", text="Перша розмова", next_call_date=self._future())
        before = self._row().last_contact_date
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future(1))
        self.assertEqual(self._row().last_contact_date, before)

    def test_quick_buttons_create_entry_without_text(self):
        # TZ-01 §6.4: НБ / поза зоною / збив створюють запис без тексту, дата обов'язкова.
        self.assertEqual(cw.get_call_dictionaries()["quick_results"], ["НБ", "поза зоною", "збив"])
        for result in cw.d.QUICK_RESULTS:
            cw.record_call(self.customer.name, result, next_call_date=self._future())
        entries = frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}, ["result", "text"])
        self.assertEqual(sorted(e.result for e in entries), sorted(cw.d.QUICK_RESULTS))
        self.assertTrue(all(not e.text for e in entries))

    def test_talk_requires_text(self):
        with self.assertRaises(frappe.ValidationError):
            cw.record_call(self.customer.name, "розмова", next_call_date=self._future())

    def test_next_date_is_required(self):
        with self.assertRaises(frappe.ValidationError):
            cw.record_call(self.customer.name, "НБ")

    def test_talk_next_date_must_be_future(self):
        with self.assertRaises(frappe.ValidationError):
            cw.record_call(self.customer.name, "розмова", text="x", next_call_date=nowdate())

    def test_direct_release_status_is_rejected(self):
        with self.assertRaises(frappe.ValidationError):
            cw.record_call(self.customer.name, "НБ", next_call_date=self._future(), customer_journey="УВ")

    def test_funnel_is_auto_from_journey(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future(), customer_journey="6")
        self.assertEqual(self._row().funnel_stage, "лояльний клієнт")

    def test_competitor_must_match_sphere(self):
        with self.assertRaises(frappe.ValidationError):
            cw.record_call(self.customer.name, "НБ", next_call_date=self._future(), competitor="макіта")
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future(), competitor="fenes")
        self.assertEqual(frappe.db.get_value("Customer Manager", cw.row_name(self.customer.name, self.a), "competitor"), "fenes")

    def test_competitors_for_electrotool_sphere(self):
        allowed = cw.competitors_for_spheres(["електроінструмент"])
        self.assertEqual(sorted(allowed), ["бош", "макіта"])
        self.assertNotIn("fenes", allowed)

    def test_unassigned_manager_is_refused(self):
        frappe.set_user(self.b)
        with self.assertRaises(frappe.PermissionError):
            cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        self.assertFalse(frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}))

    # ---- TZ-04 T01: автор і запис без рядка призначення ----

    def test_manager_entry_has_author_and_manager(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        entry = frappe.get_doc("SAS Call Log Entry", frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}, pluck="name")[0])
        self.assertEqual(entry.author, self.a)
        self.assertEqual(entry.manager, self.a)

    def test_admin_records_without_row(self):
        frappe.set_user("Administrator")
        result = cw.record_call(self.customer.name, "розмова", text="Дзвонив від свого імені")
        self.assertIsNone(result["row"])
        entries = frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}, ["author", "manager", "text"])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].author, "Administrator")
        self.assertFalse(entries[0].manager)
        # рядок менеджера не змінено і рядок призначення адміну не створено
        self.assertIsNone(self._row().last_contact_date)
        self.assertFalse(frappe.db.exists("Customer Manager", {"parent": self.customer.name, "user": "Administrator"}))

    def test_admin_without_row_cannot_change_status(self):
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.ValidationError):
            cw.record_call(self.customer.name, "НБ", customer_journey="1")
        with self.assertRaises(frappe.ValidationError):
            cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        self.assertFalse(frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}))

    def test_admin_without_row_talk_needs_text(self):
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.ValidationError):
            cw.record_call(self.customer.name, "розмова")

    def test_visibility_manager_sees_only_own_entries(self):
        # R-7 (рішення власника): менеджер бачить лише записи, які створив сам
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        frappe.set_user("Administrator")
        cw._log(self.customer.name, "інше", "від адміна", manager=self.a)  # на рядку менеджера, але від адміна
        cw._log(self.customer.name, "інше", "адмін без рядка")
        entries = frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}, ["name", "author", "manager", "text"])
        mine = [e.name for e in entries if e.author == self.a]
        self.assertEqual(len(mine), 1)
        self.assertEqual(len(entries) - len(mine), 2)
        self.assertEqual(cw.call_log_conditions(self.a), f"`tabSAS Call Log Entry`.`author` = '{self.a}'")
        self.assertEqual(cw.call_log_conditions("Administrator"), "")
        self.assertTrue(cw.call_log_has_permission(frappe.get_doc("SAS Call Log Entry", mine[0]), user=self.a))
        admin_entry = [e.name for e in entries if e.author != self.a][0]
        self.assertFalse(cw.call_log_has_permission(frappe.get_doc("SAS Call Log Entry", admin_entry), user=self.a))

    # ---- зняття і УВ ----

    def test_release_clears_date_and_sets_status(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        cw.release_from_calls(self.customer.name, "closed")
        row = self._row()
        self.assertEqual(row.customer_journey, "закрилися")
        self.assertIsNone(row.next_call_date)

    def test_uv_requires_reason(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        with self.assertRaises(frappe.ValidationError):
            cw.release_from_calls(self.customer.name, "uv")
        cw.release_from_calls(self.customer.name, "uv", removal_reason="ціна")
        row = self._row()
        self.assertEqual(row.customer_journey, "УВ")
        self.assertEqual(row.removal_reason, "ціна")

    def test_review_is_admin_only(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        cw.release_from_calls(self.customer.name, "uv", removal_reason="ціна")
        with self.assertRaises(frappe.PermissionError):
            cw.review_uv(self.customer.name, self.a, "confirm")

    def test_admin_confirm_sets_zero(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        cw.release_from_calls(self.customer.name, "uv", removal_reason="ціна")
        frappe.set_user("Administrator")
        cw.review_uv(self.customer.name, self.a, "confirm")
        self.assertEqual(self._row().customer_journey, "0")

    def test_admin_return_needs_date_and_clears_reason(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        cw.release_from_calls(self.customer.name, "uv", removal_reason="ціна")
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.ValidationError):
            cw.review_uv(self.customer.name, self.a, "return", new_cj="0.5")
        cw.review_uv(self.customer.name, self.a, "return", new_cj="0.5", next_call_date=self._future(3))
        row = self._row()
        self.assertEqual(row.customer_journey, "0.5")
        self.assertIsNone(row.removal_reason)
        self.assertIsNotNone(row.next_call_date)

    # ---- валідація рядка (T06) ----

    def test_manager_cannot_edit_release_status_directly(self):
        frappe.set_user(self.a)
        row = frappe.get_doc("Customer Manager", cw.row_name(self.customer.name, self.a))
        row.customer_journey = "УВ"
        row.removal_reason = "ціна"
        with self.assertRaises(frappe.ValidationError):
            row.validate()

    def test_admin_may_edit_release_status(self):
        frappe.set_user("Administrator")
        row = frappe.get_doc("Customer Manager", cw.row_name(self.customer.name, self.a))
        row.customer_journey = "УВ"
        row.removal_reason = "ціна"
        row.validate()

    # ---- кластер (T13) ----

    def test_cluster_branches(self):
        today = getdate("2026-12-10")
        old = "2025-01-01"  # більше 360 днів тому
        recent = add_days(today, -10)
        mid = add_days(today, -200)
        cases = [
            (3, recent, "A+", "1", None, today, "1-активний"),
            (3, recent, "C", "1", None, today, "4-потенційний"),
            (3, mid, "A", "1", None, today, "2-ризик"),
            (3, old, "A", "1", None, today, "3-втрачений"),
            (0, None, "", "закрилися", None, today, "архівний"),
            (0, None, "", "-1 недоступний", None, today, "архівний"),
            (0, None, "", "1", add_days(today, -10), today, "5-в розробці"),
            (0, None, "", "1", add_days(today, -200), today, "6-лежачий"),
            (0, None, "", "1", None, today, ""),
        ]
        for retention, last, abc, cj, acquired, t, expected in cases:
            with self.subTest(expected=expected, cj=cj, retention=retention):
                self.assertEqual(
                    cw.compute_cluster(retention, last, abc, cj, acquired, t), expected
                )

    # ---- черга (T14) ----

    def test_queue_excludes_release_statuses_and_sorts_oldest_first(self):
        row = cw.row_name(self.customer.name, self.a)
        today = nowdate()
        frappe.db.set_value("Customer Manager", row, {"next_call_date": add_days(today, -3), "customer_journey": "1"})
        queue = [r for r in cw.get_queue(manager=self.a) if r.row == row]
        self.assertEqual(len(queue), 1)

        for cj in ["УВ", "0", "закрилися", "недоступний", "-1 недоступний"]:
            frappe.db.set_value("Customer Manager", row, "customer_journey", cj)
            self.assertFalse([r for r in cw.get_queue(manager=self.a) if r.row == row], cj)

        frappe.db.set_value("Customer Manager", row, {"customer_journey": "2", "cluster": "архівний"})
        self.assertFalse([r for r in cw.get_queue(manager=self.a) if r.row == row])

    # ---- УВ-черга і звіти (T19, T15) ----

    def test_uv_queue_is_admin_only_and_lists_uv_rows(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        cw.release_from_calls(self.customer.name, "uv", removal_reason="ціна")
        with self.assertRaises(frappe.PermissionError):
            cw.get_uv_queue()
        frappe.set_user("Administrator")
        rows = [r for r in cw.get_uv_queue(manager=self.a) if r.customer == self.customer.name]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].removal_reason, "ціна")

    def test_reports_execute(self):
        from sas_sales_access.sas_sales_access.report.продзвін.продзвін import execute as queue_report
        from sas_sales_access.sas_sales_access.report.ув_черга.ув_черга import execute as uv_report

        frappe.set_user("Administrator")
        columns, rows = queue_report({"manager": self.a})
        self.assertTrue(columns)
        self.assertIsInstance(rows, list)
        columns, rows = uv_report({})
        self.assertTrue(columns)

    # ---- видимість історії (T07) ----

    def test_call_log_visible_only_to_owner_and_admin(self):
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        entry = frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}, pluck="name")[0]
        doc = frappe.get_doc("SAS Call Log Entry", entry)
        self.assertTrue(cw.call_log_has_permission(doc, user=self.a))
        self.assertFalse(cw.call_log_has_permission(doc, user=self.b))
        self.assertTrue(cw.call_log_has_permission(doc, user="Administrator"))
        self.assertIn(self.a, cw.call_log_conditions(self.a))
        self.assertEqual(cw.call_log_conditions("Administrator"), "")
