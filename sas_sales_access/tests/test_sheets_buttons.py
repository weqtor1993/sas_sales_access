"""TZ-02 T05: оновлювальний імпорт import_sheets (dry-run, not_found, правила §4.3).

Google-таблицю емулює FakeSheet: жодного звернення до Google API в тестах немає.
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import brain_sheets_import
from sas_sales_access.brain_sheets_import import import_sheets
from sas_sales_access.sheets_export import CLIENT_COLUMNS, CONTACT_COLUMNS

MGR_A = "sas-test-btn-a@example.com"
MGR_UNKNOWN = "sas-test-btn-unknown@example.com"
CUSTOMER_NAME = "SAS Test Sheets Button"
CONTACT_ID = "SAS Test Sheets Button-1"


class FakeWS:
    def __init__(self, values):
        self.values = values
        self.updates = []

    def get_all_values(self):
        return self.values

    def batch_update(self, updates, value_input_option=None):
        self.updates.extend(updates)


class FakeSheet:
    def __init__(self, sheets):
        self.sheets = sheets

    def worksheet(self, title):
        return self.sheets[title]


def _client_rows(**overrides):
    row = {
        "ID": CUSTOMER_NAME,
        "ПІБ / назва": CUSTOMER_NAME,
        "ЄДРПОУ / ІПН": "",
        "Група": "",
        "Територія": "Ukraine",
        "Менеджер": "",
        "Дата знайомства": "",
        "Сфера діяльності": "",
        "Синхронізовано з ERP": "",
    }
    row.update(overrides)
    return [row]


def _contact_rows(**overrides):
    row = {
        "ID клієнта": CUSTOMER_NAME,
        "ID контакту": CONTACT_ID,
        "Ім'я": "Тест",
        "Прізвище": "",
        "По батькові": "",
        "Примітка": "",
        "Телефон": "+380000000779",
        "Email": "",
        "Основний номер": "так",
        "День народження": "",
    }
    row.update(overrides)
    return [row]


def _rows(columns, dicts):
    """Словники рядків → списки значень у порядку колонок (як get_all_values)."""
    titles = [t for _, t in columns]
    return [titles] + [[d.get(t, "") for t in titles] for d in dicts]


def _fake_sheet(clients=None, contacts=None):
    clients = clients if clients is not None else _client_rows()
    contacts = contacts if contacts is not None else _contact_rows()
    sheets = {
        "BRAIN-клієнти": FakeWS(_rows(CLIENT_COLUMNS, clients)),
        "BRAIN-контакти": FakeWS(_rows(CONTACT_COLUMNS, contacts)),
    }
    return FakeSheet(sheets)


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


class TestImportSheets(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        # Прибрати залишки попередніх падінь, щоб setUpClass був ідемпотентним.
        for dt, name in (("Contact", CONTACT_ID), ("Customer", CUSTOMER_NAME)):
            if frappe.db.exists(dt, name):
                frappe.delete_doc(dt, name, force=True, ignore_permissions=True)
        cls.mgr = _ensure_user(MGR_A)
        cls.customer = frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": CUSTOMER_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
                "mobile_no": "+380000000779",
            }
        ).insert(ignore_permissions=True)
        cls.contact = frappe.get_doc(
            {
                "doctype": "Contact",
                "first_name": "Старе Ім'я",
                "links": [{"link_doctype": "Customer", "link_name": cls.customer.name}],
                "phone_nos": [{"phone": "+380000000779", "is_primary_phone": 1, "is_primary_mobile_no": 1}],
            }
        ).insert(ignore_permissions=True, set_name=CONTACT_ID)
        # Захоплюємо оригінальний _get_client, щоб тести не йшли до Google API.
        cls._orig_get_client = brain_sheets_import._get_client

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        brain_sheets_import._get_client = cls._orig_get_client
        for name in (CONTACT_ID, CUSTOMER_NAME):
            if frappe.db.exists("Contact", name):
                frappe.delete_doc("Contact", name, force=True, ignore_permissions=True)
        if frappe.db.exists("Customer", CUSTOMER_NAME):
            frappe.delete_doc("Customer", CUSTOMER_NAME, force=True, ignore_permissions=True)
        super().tearDownClass()

    def setUp(self):
        # import_sheets робить frappe.db.commit() — у тестах це закомітило б
        # фікстури в бойову базу (регресія 2026-12-11). Commit вимикаємо;
        # без нього зміни лишаються видимими всередині тестової транзакції.
        self._commit_patch = patch.object(frappe.db, "commit")
        self._commit_patch.start()
        self.addCleanup(self._commit_patch.stop)
        self._sheet = None
        brain_sheets_import._get_client = lambda: self

    def _install_sheet(self, sheet):
        self._sheet = sheet
        return sheet

    def open_by_key(self, key):
        return self._sheet

    def _reload_customer(self):
        frappe.clear_cache(doctype="Customer")
        return frappe.get_doc("Customer", CUSTOMER_NAME)

    def test_dry_run_does_not_write_to_erp(self):
        # Лист має нову назву клієнта; dry-run повертає звіт, але ERP лишається без змін.
        self._install_sheet(_fake_sheet(clients=_client_rows(**{"ПІБ / назва": "Нова Назва"})))
        report = import_sheets("fake-key", dry_run=True)
        self.assertEqual(report["updated"], 1)
        self.assertEqual(report["dry_run"], True)
        self.assertIn("customer_name", report["by_field"])
        self.assertEqual(self._reload_customer().customer_name, CUSTOMER_NAME)

    def test_unknown_id_goes_to_not_found_and_is_not_created(self):
        rows = _client_rows(**{"ID": "SAS Test Missing ID"})
        self._install_sheet(_fake_sheet(clients=rows, contacts=[]))
        report = import_sheets("fake-key", dry_run=True)
        self.assertIn("SAS Test Missing ID", report["not_found"])
        self.assertFalse(frappe.db.exists("Customer", "SAS Test Missing ID"))

    def test_empty_cells_do_not_clear_fields(self):
        # Усі колонки порожні крім ID: жодне поле не очищується, клієнт unchanged.
        cust = self._reload_customer()
        cust.set("territory", "All Territories")
        cust.save(ignore_permissions=True)
        rows = _client_rows(**{"ПІБ / назва": "", "Територія": "", "ЄДРПОУ / ІПН": ""})
        self._install_sheet(_fake_sheet(clients=rows, contacts=[]))
        report = import_sheets("fake-key", dry_run=False)
        self.assertEqual(report["updated"], 0)
        self.assertEqual(report["unchanged"], 1)
        cust = self._reload_customer()
        self.assertEqual(cust.customer_name, CUSTOMER_NAME)
        self.assertEqual(cust.territory, "All Territories")

    def test_unknown_manager_email_is_skipped_and_rest_updated(self):
        # Комірка «Менеджер» з відомим і невідомим email: невідомий — skipped, призначення оновлюється.
        # Початок з порожнього списку: попередній тест міг призначити MGR_A.
        cust = self._reload_customer()
        cust.set("managers", [])
        cust.save(ignore_permissions=True)
        rows = _client_rows(**{"Менеджер": f"{self.mgr}\n{MGR_UNKNOWN}"})
        self._install_sheet(_fake_sheet(clients=rows, contacts=[]))
        report = import_sheets("fake-key", dry_run=False)
        self.assertEqual(report["assignments_changed"], 1)
        skipped = [s for s in report["skipped_values"] if s == MGR_UNKNOWN or s.get("value") == MGR_UNKNOWN]
        self.assertTrue(skipped, f"Невідомий email не потрапив у skipped_values: {report['skipped_values']}")
        users = [r.user for r in self._reload_customer().managers]
        self.assertEqual(users, [self.mgr])

    def test_empty_manager_cell_does_not_clear_assignment(self):
        from sas_sales_access.customer_assignment import assign_customer_to_managers

        assign_customer_to_managers(CUSTOMER_NAME, [self.mgr])
        self._install_sheet(_fake_sheet(clients=_client_rows(**{"Менеджер": ""}), contacts=[]))
        report = import_sheets("fake-key", dry_run=False)
        self.assertEqual(report["assignments_changed"], 0)
        self.assertEqual([r.user for r in self._reload_customer().managers], [self.mgr])

    def test_contact_updated_only_when_different(self):
        # Контакт існує, ім'я в листі інше → оновлюється; телефон той самий → без змін.
        self._install_sheet(_fake_sheet(clients=_client_rows(), contacts=_contact_rows(**{"Ім'я": "Нове Ім'я"})))
        report = import_sheets("fake-key", dry_run=False)
        self.assertEqual(report["contacts_updated"], 1)
        frappe.clear_cache(doctype="Contact")
        self.assertEqual(frappe.get_doc("Contact", CONTACT_ID).first_name, "Нове Ім'я")

    def test_missing_contact_is_not_created(self):
        # §4.3: контакт, якого немає в ERP, не створюється — лише skipped.
        rows = _contact_rows(**{"ID контакту": "SAS Test Missing Contact"})
        self._install_sheet(_fake_sheet(clients=_client_rows(), contacts=rows))
        report = import_sheets("fake-key", dry_run=False)
        self.assertFalse(frappe.db.exists("Contact", "SAS Test Missing Contact"))
        self.assertTrue(
            any(s.get("contact") == "SAS Test Missing Contact" for s in report["skipped_values"])
        )

    def test_dry_run_does_not_touch_sheet(self):
        # dry-run не пише мітку «Синхронізовано з ERP» у лист.
        self._install_sheet(_fake_sheet(clients=_client_rows(**{"ПІБ / назва": "Ще Назва"})))
        import_sheets("fake-key", dry_run=True)
        ws = self._sheet.sheets["BRAIN-клієнти"]
        self.assertEqual(ws.updates, [])

    def test_real_run_marks_synced(self):
        self._install_sheet(_fake_sheet(clients=_client_rows(**{"ПІБ / назва": "Мітка Назва"})))
        report = import_sheets("fake-key", dry_run=False)
        self.assertEqual(report["synced_in_sheet"], 1)
        ws = self._sheet.sheets["BRAIN-клієнти"]
        self.assertTrue(ws.updates)