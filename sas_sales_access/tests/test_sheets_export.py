"""TZ-02 T06: експорт ERP → Google-таблиці export_sheets (§5).

Google-таблицю емулює FakeSheet: жодного звернення до Google API в тестах немає.
Перевіряються правила §5.1: оновлення за ID, нові клієнти в кінець, персональні
колонки не експортуються, мітка «Синхронізовано з ERP», dry-run без запису.
"""

from unittest.mock import patch

import gspread as gs

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import sheets_export
from sas_sales_access.sheets_export import (
    CLIENT_COLUMNS,
    CONTACT_COLUMNS,
    export_ids,
    export_sheets,
)

CUSTOMER_NAME = "SAS Test Sheets Export"
EXTRA_NAME = "SAS Test Sheets Export Extra"
CONTACT_ID = f"{CUSTOMER_NAME}-1"
EXTRA_CONTACT_ID = f"{EXTRA_NAME}-1"


class FakeWS:
    def __init__(self, values):
        self.values = values
        self.updates = []
        self.appends = []

    def get_all_values(self):
        return self.values

    @property
    def row_count(self):
        return len(self.values)

    def batch_update(self, updates, value_input_option=None):
        self.updates.extend(updates)

    def update(self, values, range_name=None):
        self.appends.append({"range": range_name, "values": values})


class FakeSheet:
    def __init__(self, sheets):
        self.sheets = sheets

    def worksheet(self, title):
        return self.sheets[title]


def _rows(columns, dicts):
    titles = [t for _, t in columns]
    return [titles] + [[d.get(t, "") for t in titles] for d in dicts]


def _client_row(cid, **overrides):
    row = {
        "ID": cid,
        "ПІБ / назва": f"Клієнт {cid}",
        "ЄДРПОУ / ІПН": "",
        "Група": "",
        "Територія": "",
        "Менеджер": "",
        "Дата знайомства": "",
        "Сфера діяльності": "",
        "Синхронізовано з ERP": "",
    }
    row.update(overrides)
    return row


def _contact_row(cid, contact_id, **overrides):
    row = {
        "ID клієнта": cid,
        "ID контакту": contact_id,
        "Ім'я": "Тест",
        "Прізвище": "",
        "По батькові": "",
        "Примітка": "",
        "Телефон": "",
        "Email": "",
        "Основний номер": "",
        "День народження": "",
    }
    row.update(overrides)
    return row


def _fake_sheet(clients, contacts):
    return FakeSheet(
        {
            "BRAIN-клієнти": FakeWS(_rows(CLIENT_COLUMNS, clients)),
            "BRAIN-контакти": FakeWS(_rows(CONTACT_COLUMNS, contacts)),
        }
    )


class TestExportSheets(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        for dt, name in (
            ("Contact", CONTACT_ID),
            ("Contact", EXTRA_CONTACT_ID),
            ("Customer", CUSTOMER_NAME),
            ("Customer", EXTRA_NAME),
        ):
            if frappe.db.exists(dt, name):
                frappe.delete_doc(dt, name, force=True, ignore_permissions=True)
        cls.customer = frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": CUSTOMER_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
                "tax_id": "1234567890",
            }
        ).insert(ignore_permissions=True)
        cls.contact = frappe.get_doc(
            {
                "doctype": "Contact",
                "first_name": "Тест",
                "links": [{"link_doctype": "Customer", "link_name": cls.customer.name}],
                "phone_nos": [{"phone": "+380000000780", "is_primary_phone": 1, "is_primary_mobile_no": 1}],
            }
        ).insert(ignore_permissions=True, set_name=CONTACT_ID)
        cls._orig_get_client = sheets_export._get_client

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        sheets_export._get_client = cls._orig_get_client
        for dt, name in (
            ("Contact", CONTACT_ID),
            ("Contact", EXTRA_CONTACT_ID),
            ("Customer", CUSTOMER_NAME),
            ("Customer", EXTRA_NAME),
        ):
            if frappe.db.exists(dt, name):
                frappe.delete_doc(dt, name, force=True, ignore_permissions=True)
        super().tearDownClass()

    def setUp(self):
        # export_sheets робить frappe.db.commit() — у тестах це закомітило б
        # фікстури в бойову базу (регресія 2026-12-11). Commit вимикаємо.
        self._commit_patch = patch.object(frappe.db, "commit")
        self._commit_patch.start()
        self.addCleanup(self._commit_patch.stop)
        self._sheet = None
        sheets_export._get_client = lambda: self

    def open_by_key(self, key):
        return self._sheet

    def _install(self, clients, contacts=None):
        self._sheet = _fake_sheet(clients, contacts if contacts is not None else [])
        return self._sheet

    def test_dry_run_does_not_write_to_sheet(self):
        # Лист містить стару назву; dry-run рахує зміни, але лист і ERP лишаються без змін.
        self._install([_client_row(CUSTOMER_NAME, **{"ПІБ / назва": "Стара Назва"})])
        report = export_sheets("fake-key", dry_run=True, customer_ids=[CUSTOMER_NAME])
        self.assertEqual(report["rows_updated"], 1)
        self.assertGreaterEqual(report["cells_changed"], 1)
        self.assertEqual(report["dry_run"], True)
        ws = self._sheet.sheets["BRAIN-клієнти"]
        self.assertEqual(ws.updates, [])
        self.assertEqual(ws.appends, [])

    def test_new_customer_added_at_end(self):
        # Клієнта немає в листі → додається в кінець (§5.1).
        frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": EXTRA_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
            }
        ).insert(ignore_permissions=True)
        self._install([_client_row(CUSTOMER_NAME)])
        report = export_sheets("fake-key", dry_run=False, customer_ids=[CUSTOMER_NAME, EXTRA_NAME])
        self.assertEqual(report["rows_added"], 1)
        ws = self._sheet.sheets["BRAIN-клієнти"]
        self.assertEqual(len(ws.appends), 1)
        added = ws.appends[0]["values"]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0][0], EXTRA_NAME)
        # Новий рядок — після існуючих (кінець листа).
        self.assertIn(f"A{ws.row_count + 1}", ws.appends[0]["range"])

    def test_real_run_updates_row_and_marks_synced(self):
        # Рядок оновлюється за ID; «Синхронізовано з ERP» отримує поточну мітку (§5.1).
        self._install([_client_row(CUSTOMER_NAME, **{"ПІБ / назва": "Стара Назва"})])
        report = export_sheets("fake-key", dry_run=False, customer_ids=[CUSTOMER_NAME])
        self.assertEqual(report["rows_updated"], 1)
        ws = self._sheet.sheets["BRAIN-клієнти"]
        self.assertTrue(ws.updates)
        # Серед оновлених комірок є комірка мітки (остання колонка «Синхронізовано з ERP»).
        from gspread.utils import rowcol_to_a1

        sync_col = [t for _, t in CLIENT_COLUMNS].index("Синхронізовано з ERP") + 1
        stamp_cells = [u for u in ws.updates if u["range"] == rowcol_to_a1(2, sync_col)]
        self.assertTrue(stamp_cells, f"Мітка не записана: {ws.updates}")

    def test_unchanged_customer_not_updated(self):
        # Лист відповідає ERP → жодного запису (крім мітки не буває змін).
        row = sheets_export._client_sheet_row(frappe.get_doc("Customer", CUSTOMER_NAME))
        self._install([row])
        report = export_sheets("fake-key", dry_run=False, customer_ids=[CUSTOMER_NAME])
        self.assertEqual(report["rows_updated"], 0)
        self.assertEqual(report["rows_added"], 0)
        self.assertEqual(report["cells_changed"], 0)

    def test_personal_fields_not_exported(self):
        # Персональні поля (рк тощо) не мають потрапляти в рядок листа — лише колонки обміну.
        doc = frappe.get_doc("Customer", CUSTOMER_NAME)
        row = sheets_export._client_sheet_row(doc)
        self.assertEqual(sorted(row), sorted(t for _, t in CLIENT_COLUMNS))

    def test_contact_updated_by_id_and_new_added(self):
        # Контакт з іншим телефоном оновлюється за ID; нового контакту немає в листі → в кінець.
        frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": EXTRA_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
            }
        ).insert(ignore_permissions=True)
        frappe.get_doc(
            {
                "doctype": "Contact",
                "first_name": "Додатковий",
                "links": [{"link_doctype": "Customer", "link_name": EXTRA_NAME}],
                "phone_nos": [{"phone": "+380000000781", "is_primary_phone": 1, "is_primary_mobile_no": 1}],
            }
        ).insert(ignore_permissions=True, set_name=EXTRA_CONTACT_ID)
        self._install(
            [_client_row(CUSTOMER_NAME), _client_row(EXTRA_NAME)],
            [_contact_row(CUSTOMER_NAME, CONTACT_ID, **{"Телефон": "+380000000000"})],
        )
        report = export_sheets("fake-key", dry_run=False, customer_ids=[CUSTOMER_NAME, EXTRA_NAME])
        self.assertEqual(report["contacts_updated"], 1)
        self.assertEqual(report["contacts_added"], 1)
        ws = self._sheet.sheets["BRAIN-контакти"]
        self.assertTrue(ws.updates)
        self.assertEqual(len(ws.appends), 1)
        self.assertEqual(ws.appends[0]["values"][0][1], EXTRA_CONTACT_ID)


class FakeIdsWS:
    """Лист-заглушка для export_ids: перезапис через _write_sheet (clear/resize/update)."""

    def __init__(self):
        self.cleared = False
        self.resized = None
        self.written = None
        self.row_count = 0

    def clear(self):
        self.cleared = True

    def resize(self, rows=None):
        self.resized = rows

    def update(self, values, range_name=None):
        self.written = {"values": values, "range": range_name}


class FakeIdsSheet:
    """Таблиця-заглушка: існування листа перевіряє gs.exceptions.WorksheetNotFound."""

    def __init__(self, sheets=None):
        self.sheets = sheets or {}

    def worksheet(self, title):
        if title not in self.sheets:
            raise gs.exceptions.WorksheetNotFound(title)
        return self.sheets[title]

    def add_worksheet(self, title, rows=None, cols=None):
        ws = FakeIdsWS()
        self.sheets[title] = ws
        return ws


class TestExportIds(IntegrationTestCase):
    """Експорт лише ID клієнтів в окремий лист (одна колонка «ID», повний перезапис)."""

    def setUp(self):
        self._sheet = FakeIdsSheet()
        self._orig_get_client = sheets_export._get_client
        sheets_export._get_client = lambda: self

    def tearDown(self):
        sheets_export._get_client = self._orig_get_client

    def open_by_key(self, key):
        return self._sheet

    def test_dry_run_does_not_write(self):
        report = export_ids("fake-key", dry_run=True)
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["sheet"], "BRAIN-ID")
        # Лист не створений і не змінений.
        self.assertEqual(self._sheet.sheets, {})

    def test_write_header_and_all_ids_sorted(self):
        expected = frappe.db.sql("select name from `tabCustomer` order by name", pluck=True)
        report = export_ids("fake-key", dry_run=False)
        self.assertFalse(report["dry_run"])
        self.assertEqual(report["rows"], len(expected))
        ws = self._sheet.sheets["BRAIN-ID"]
        values = ws.written["values"]
        self.assertEqual(values[0], ["ID"])
        self.assertEqual([r[0] for r in values[1:]], expected)
        self.assertEqual(len(values), len(expected) + 1)

    def test_overwrites_existing_sheet(self):
        # Якщо лист уже існує — повний перезапис (clear), а не дописування знизу.
        old = FakeIdsWS()
        old.written = {"values": [["ID"], ["старий-id"]], "range": None}
        self._sheet.sheets["BRAIN-ID"] = old
        export_ids("fake-key", dry_run=False)
        self.assertTrue(old.cleared)
        self.assertEqual(old.written["values"][0], ["ID"])

    def test_custom_sheet_title(self):
        report = export_ids("fake-key", dry_run=False, sheet_title="Мій ID-лист")
        self.assertEqual(report["sheet"], "Мій ID-лист")
        self.assertIn("Мій ID-лист", self._sheet.sheets)

    def test_manager_filter_only_assigned_customers(self):
        # manager_email — лише клієнти, призначені менеджеру (рядки Customer Manager).
        import uuid

        cid = f"SAS Test Ids {uuid.uuid4().hex[:8]}"
        email = f"sas-test-ids-{uuid.uuid4().hex[:8]}@example.com"
        # Customer Manager.user — Link на User: створюємо тестового користувача.
        frappe.get_doc(
            {
                "doctype": "User",
                "email": email,
                "first_name": "SAS Test Ids",
                "send_welcome_email": 0,
            }
        ).insert(ignore_permissions=True)
        frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": cid,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
            }
        ).insert(ignore_permissions=True)
        # Customer Manager — дитяча таблиця Customer.managers.
        doc = frappe.get_doc("Customer", cid)
        doc.append("managers", {"user": email})
        doc.save(ignore_permissions=True)
        try:
            report = export_ids("fake-key", dry_run=False, manager_email=email)
            self.assertEqual(report["rows"], 1)
            self.assertEqual(report["manager_email"], email)
            values = self._sheet.sheets["BRAIN-ID"].written["values"]
            self.assertEqual([r[0] for r in values], ["ID", cid])
        finally:
            # Без commit(): фікстури прибираються відкатом тестової транзакції
            # (регресія 2026-12-11 — commit у тестах зачищував би бойову базу).
            frappe.db.delete("Customer Manager", {"user": email})
            frappe.delete_doc("Customer", cid, force=True, ignore_permissions=True)
            frappe.delete_doc("User", email, force=True, ignore_permissions=True)