import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from sas_sales_access import call_workflow as cw
from sas_sales_access.customer_assignment import assign_customer_to_managers

MGR_A = "sas-hist-a@example.com"
MGR_B = "sas-hist-b@example.com"
CUST_NAME = "SAS Test Call History"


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


class TestCallHistory(IntegrationTestCase):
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
        frappe.db.delete("SAS Call Log Archive", {"customer": cls.customer.name})
        frappe.delete_doc("Customer", cls.customer.name, force=1, ignore_permissions=True)
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.delete("SAS Call Log Entry", {"customer": self.customer.name})

    def tearDown(self):
        frappe.set_user("Administrator")

    def _future(self):
        return add_days(nowdate(), 7)

    def _seed(self):
        """Менеджер A — два записи, адмін без рядка — один, і в черзі, і без — порядок за creation."""
        frappe.set_user(self.a)
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        cw.record_call(self.customer.name, "збив", next_call_date=self._future())
        frappe.set_user("Administrator")
        cw.record_call(self.customer.name, "розмова", text="від адміна")

    # ---- права ----

    def test_admin_sees_all_entries(self):
        self._seed()
        frappe.set_user("Administrator")
        result = cw.get_call_history(self.customer.name)
        self.assertEqual(len(result["rows"]), 3)
        self.assertFalse(result["has_more"])

    def test_manager_sees_only_own_entries(self):
        self._seed()
        frappe.set_user(self.a)
        rows = cw.get_call_history(self.customer.name)["rows"]
        # адмінський запис без рядка менеджера A не видно
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r.manager == self.a for r in rows))

    def test_manager_does_not_see_admin_entry_on_own_row(self):
        # R-7 (рішення власника): менеджер бачить лише свої записи, навіть на своєму рядку
        frappe.set_user("Administrator")
        cw.admin_add_note(self.customer.name, self.a, "інше", "нотатка адміна")
        frappe.set_user(self.a)
        self.assertEqual(cw.get_call_history(self.customer.name)["rows"], [])

    def test_admin_note_on_manager_row(self):
        frappe.set_user("Administrator")
        result = cw.admin_add_note(self.customer.name, self.a, "розмова", "резюме від адміна")
        entry = frappe.get_doc("SAS Call Log Entry", result["name"])
        self.assertEqual((entry.author, entry.manager), ("Administrator", self.a))
        # адмін не змінює статус і дату контакту рядка
        self.assertIsNone(frappe.db.get_value("Customer Manager", cw.row_name(self.customer.name, self.a), "last_contact_date"))

    def test_admin_note_needs_text_and_row(self):
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.ValidationError):
            cw.admin_add_note(self.customer.name, self.a, "розмова")
        with self.assertRaises(frappe.PermissionError):  # рядка для менеджера B немає
            cw.admin_add_note(self.customer.name, self.b, "інше", "немає рядка")

    def test_manager_cannot_add_note_for_others(self):
        frappe.set_user(self.a)
        with self.assertRaises(frappe.PermissionError):
            cw.admin_add_note(self.customer.name, self.a, "інше", "спроба")

    def test_unassigned_manager_is_refused(self):
        self._seed()
        frappe.set_user(self.b)
        with self.assertRaises(frappe.PermissionError):
            cw.get_call_history(self.customer.name)

    def test_author_name_is_shown(self):
        frappe.set_user(self.a)
        cw.record_call(self.customer.name, "НБ", next_call_date=self._future())
        rows = cw.get_call_history(self.customer.name)["rows"]
        self.assertEqual(rows[0].author, self.a)
        self.assertTrue(rows[0].author_name)

    # ---- порядок і пагінація ----

    def test_newest_first(self):
        frappe.set_user("Administrator")
        for text in ["перший", "другий", "третій"]:
            cw._log(self.customer.name, "інше", text)
        texts = [r.text for r in cw.get_call_history(self.customer.name)["rows"]]
        self.assertEqual(texts, ["третій", "другий", "перший"])

    def test_pagination_by_five(self):
        frappe.set_user("Administrator")
        for i in range(7):
            cw._log(self.customer.name, "інше", f"запис {i}")
        first = cw.get_call_history(self.customer.name)
        self.assertEqual(len(first["rows"]), 5)
        self.assertTrue(first["has_more"])
        second = cw.get_call_history(self.customer.name, start=5)
        self.assertEqual(len(second["rows"]), 2)
        self.assertFalse(second["has_more"])
        ids = [r.name for r in first["rows"]] + [r.name for r in second["rows"]]
        self.assertEqual(len(set(ids)), 7)

    def test_manager_filter_for_column(self):
        # колонка менеджера в «По менеджерах»: лише записи по його рядку
        self._seed()
        frappe.set_user("Administrator")
        cw.admin_add_note(self.customer.name, self.a, "інше", "нотатка на рядок A")
        rows = cw.get_call_history(self.customer.name, manager=self.a)["rows"]
        self.assertTrue(rows)
        self.assertTrue(all(r.manager == self.a for r in rows))
        self.assertEqual(len(rows), 3)  # два записи менеджера A + нотатка адміна на його рядок

    # ---- редагування і видалення з архівуванням (рішення власника 2026-12-18, варіант А) ----

    def _entry(self, author=None):
        frappe.set_user(author or "Administrator")
        result = cw._log(self.customer.name, "НБ", "старий текст")
        return result.name

    def test_update_entry_fields(self):
        name = self._entry()
        cw.update_call_log_entry(name, entry_date="2026-12-01", result="розмова", text="новий текст")
        entry = frappe.get_doc("SAS Call Log Entry", name)
        self.assertEqual(str(entry.entry_date), "2026-12-01")
        self.assertEqual((entry.result, entry.text), ("розмова", "новий текст"))

    def test_update_requires_text_for_talk(self):
        # запис без тексту (НБ) → результат «розмова» без резюме заборонений
        name = self._entry()
        frappe.db.set_value("SAS Call Log Entry", name, "text", None)
        with self.assertRaises(frappe.ValidationError):
            cw.update_call_log_entry(name, result="розмова")
        # якщо текст уже є — змінювати результат можна без нового тексту
        cw.update_call_log_entry(name, text="було резюме", result=None)
        cw.update_call_log_entry(name, result="розмова")
        self.assertEqual(frappe.db.get_value("SAS Call Log Entry", name, "result"), "розмова")

    def test_update_rejects_unknown_result(self):
        name = self._entry()
        with self.assertRaises(frappe.ValidationError):
            cw.update_call_log_entry(name, result="неіснуючий")

    def test_manager_can_edit_own_entry(self):
        frappe.set_user(self.a)
        entry = cw._log(self.customer.name, "НБ", "текст менеджера")
        cw.update_call_log_entry(entry.name, text="виправлено менеджером")
        self.assertEqual(frappe.db.get_value("SAS Call Log Entry", entry.name, "text"), "виправлено менеджером")

    def test_manager_cannot_edit_others_entry(self):
        admin_entry = self._entry()  # запис адміна
        frappe.set_user(self.a)
        with self.assertRaises(frappe.PermissionError):
            cw.update_call_log_entry(admin_entry, text="спроба")

    def test_manager_cannot_delete_others_entry(self):
        admin_entry = self._entry()
        frappe.set_user(self.a)
        with self.assertRaises(frappe.PermissionError):
            cw.delete_call_log_entry(admin_entry)
        self.assertTrue(frappe.db.exists("SAS Call Log Entry", admin_entry))

    def test_delete_archives_before_removing(self):
        frappe.db.delete("SAS Call Log Archive", {"customer": self.customer.name})
        name = self._entry()
        cw.delete_call_log_entry(name)
        self.assertFalse(frappe.db.exists("SAS Call Log Entry", name))
        archived = frappe.get_all(
            "SAS Call Log Archive",
            filters={"customer": self.customer.name, "text": "старий текст"},
            fields=["name", "deleted_by", "result"],
        )
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0].deleted_by, "Administrator")

    def test_page_size_is_capped(self):
        frappe.set_user("Administrator")
        result = cw.get_call_history(self.customer.name, page_length=10_000)
        self.assertEqual(result["page_length"], cw.HISTORY_MAX_PAGE_SIZE)
