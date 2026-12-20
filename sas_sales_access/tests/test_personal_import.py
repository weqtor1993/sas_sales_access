"""TZ-06 T11/T13: імпорт персональної таблиці менеджера в ERP (import_personal).

Google-таблицю емулює FakeSheet (як у test_sheets_export) — жодного звернення
до Google API. Перевіряються: парсинг «Резюме» (дати з роком/без року, заглушка
«невідомо», рядки без дати, невалідні дати), строга перевірка заголовків,
порожні комірки не очищують, read-only колонки не імпортуються, заборонені CJ
не застосовуються напряму (T12), дедуплікація історії (§4.3), dry-run без запису.
"""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import personal_sync as ps
from sas_sales_access import dictionaries as d
from sas_sales_access.personal_sync import PERSONAL_TITLES, RESUME_ORDER, _from_sheet_date, resume_text
from sas_sales_access.tests.test_call_workflow import _ensure_user

MGR_IMPORT = "sas-import-a@example.com"
CUST_NAME = "SAS Test Personal Import"


class FakeWS:
    def __init__(self, values):
        self.values = values

    def get_all_values(self):
        return self.values


class FakeSheet:
    def __init__(self, sheets):
        self.sheets = sheets

    def worksheet(self, title):
        if title not in self.sheets:
            import gspread as gs

            raise gs.exceptions.WorksheetNotFound(title)
        return self.sheets[title]


class FakeClient:
    """ емує gspread client: open_by_key(id) → FakeSheet."""

    def __init__(self, sheet):
        self._sheet = sheet

    def open_by_key(self, key):
        return self._sheet


def _row(cid, **overrides):
    row = {t: "" for t in PERSONAL_TITLES}
    row["ID клієнта"] = cid
    row.update(overrides)
    return [row[t] for t in PERSONAL_TITLES]


class TestSheetDateParsing(unittest.TestCase):
    def test_full_and_short_years(self):
        self.assertEqual(_from_sheet_date("01.01.2017"), "2017-01-01")
        self.assertEqual(_from_sheet_date("27.10.22"), "2022-10-27")

    def test_empty_and_invalid(self):
        self.assertIsNone(_from_sheet_date(""))
        self.assertIsNone(_from_sheet_date("32.13.2026"))
        self.assertIsNone(_from_sheet_date("11.04"))  # без року — не дата


class TestImportPersonal(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.mgr = _ensure_user(MGR_IMPORT)
        if frappe.db.exists("Customer", CUST_NAME):
            frappe.delete_doc("Customer", CUST_NAME, force=1, ignore_permissions=True)
        cls.customer = frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": CUST_NAME,
                "customer_type": "Individual",
                "customer_group": "ФО",
                "territory": "All Territories",
            }
        ).insert(ignore_permissions=True)
        from sas_sales_access.customer_assignment import assign_customer_to_managers

        assign_customer_to_managers(cls.customer.name, [cls.mgr])
        cls._orig_get_client = ps._get_client
        # commit у тестах вимикаємо (регресія 2026-12-11).
        cls._commit_patch = patch.object(frappe.db, "commit")

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        ps._get_client = cls._orig_get_client
        frappe.db.delete("SAS Call Log Entry", {"customer": cls.customer.name})
        frappe.db.delete("SAS Call Log Archive", {"customer": cls.customer.name})
        frappe.delete_doc("Customer", CUST_NAME, force=1, ignore_permissions=True)
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit_patch.start()
        self.addCleanup(self._commit_patch.stop)
        frappe.db.delete("SAS Call Log Entry", {"customer": self.customer.name})
        frappe.db.delete("SAS Call Log Archive", {"customer": self.customer.name})
        row = frappe.db.get_value("Customer Manager", {"parent": self.customer.name, "user": self.mgr}, "name")
        frappe.db.set_value(
            "Customer Manager",
            row,
            {
                "ad_channel": None, "acquired_date": None, "last_purchase_date": None,
                "client_type": None, "abc": None, "ltv": 0.0, "retention": 0,
                "customer_journey": None, "funnel_stage": None, "competitor": None,
                "next_call_date": None, "removal_reason": None,
            },
        )

    def _sheet(self, rows):
        return FakeSheet({"personal": FakeWS([list(PERSONAL_TITLES)] + rows)})

    def _import(self, rows, dry_run=True):
        ps._get_client = lambda: FakeClient(self._sheet(rows))
        return ps.import_personal(manager_email=self.mgr, sheet_id="x", sheet_name="personal", dry_run=dry_run)

    def test_dry_run_writes_nothing(self):
        report = self._import(
            [_row(CUST_NAME, **{"Рекламний канал": "База", "Дата знайомства": "01.01.2017", "Остання покупка": "11.12.2019"})],
            dry_run=True,
        )
        self.assertEqual(report["rows_total"], 1)
        self.assertEqual(report["cells_changed"], 3)
        self.assertIsNone(frappe.db.get_value("Customer Manager", {"parent": self.customer.name, "user": self.mgr}, "ad_channel"))

    def test_real_import_updates_fields_and_resume(self):
        resume = "\n".join(
            [
                "6.05.2026 я тим не займаюсь",  # дата з роком
                "11.04 Зараз не пиляє, записав номер",  # без року — текст цілком
                "невідомо - інша робота",  # заглушка
                "28.02.2023блок",  # приклеєний текст
                "ічого",  # без дати
            ]
        )
        report = self._import(
            [
                _row(
                    CUST_NAME,
                    **{
                        "Рекламний канал": "База",
                        "Дата знайомства": "01.01.2017",
                        "Остання покупка": "11.12.2019",
                        "Тип клієнта": "B2B+",
                        "ABC": "C",
                        "LTV": "1,5",
                        "Retention (покупок)": "3",
                        "Customer Journey": "1",
                        "Воронка": "клієнт",
                        "Завдання (дата дзвінка)": "27.10.22",
                        "Останній контакт": "06.05.26",  # read-only — не імпортується
                        "Кластер": "хтось",  # read-only
                        "Резюме": resume,
                    },
                )
            ],
            dry_run=False,
        )
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["cells_changed"], 10)  # без name/resume/synced/cluster/last_contact_date
        row = frappe.db.get_value(
            "Customer Manager", {"parent": self.customer.name, "user": self.mgr},
            ["ad_channel", "acquired_date", "last_purchase_date", "client_type", "abc", "ltv", "retention",
             "customer_journey", "funnel_stage", "next_call_date", "cluster", "last_contact_date"],
            as_dict=True,
        )
        self.assertEqual(row.ad_channel, "База")
        self.assertEqual(str(row.acquired_date), "2017-01-01")
        self.assertEqual(str(row.last_purchase_date), "2019-12-11")
        self.assertEqual(str(row.next_call_date), "2022-10-27")  # дд.мм.рр
        self.assertEqual(row.ltv, 1.5)
        self.assertEqual(row.retention, 3)
        self.assertIsNone(row.last_contact_date)  # read-only не зачеплено
        entries = frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}, ["entry_date", "text"])
        self.assertEqual(len(entries), 5)
        dated = {e.text: str(e.entry_date) for e in entries if e.entry_date}
        # «11.04» без року виводиться з послідовності: нижче 06.05.2026 → 11.04.2026.
        self.assertEqual(
            dated,
            {"я тим не займаюсь": "2026-05-06", "Зараз не пиляє, записав номер": "2026-04-11", "блок": "2023-02-28"},
        )
        undated_texts = {e.text for e in entries if not e.entry_date}
        # Рядки без дати — текст як написано (рішення 2026-12-18, без заглушки).
        self.assertEqual(undated_texts, {"невідомо - інша робота", "ічого"})

    def test_resume_second_import_matches_not_duplicates(self):
        resume = "6.05.2026 привіт\nічого"
        self._import([_row(CUST_NAME, **{"Резюме": resume})], dry_run=False)
        report = self._import([_row(CUST_NAME, **{"Резюме": resume})], dry_run=False)
        self.assertEqual(report["resume"]["created"], 0)
        self.assertEqual(report["resume"]["matched"], 2)
        self.assertEqual(report["resume"]["archived"], 0)
        self.assertEqual(frappe.db.count("SAS Call Log Entry", {"customer": self.customer.name}), 2)

    def test_duplicate_sheet_rows_do_not_duplicate_entries(self):
        row = _row(CUST_NAME, **{"Резюме": "6.05.2026 привіт\nічого"})
        report = self._import([row, row], dry_run=False)
        self.assertEqual(report["resume"]["created"], 2)
        self.assertEqual(report["resume"]["matched"], 2)
        self.assertEqual(frappe.db.count("SAS Call Log Entry", {"customer": self.customer.name}), 2)

    def test_call_log_has_customer_manager_index(self):
        columns = {}
        for i in frappe.db.sql("show index from `tabSAS Call Log Entry`", as_dict=True):
            columns.setdefault(i.Key_name, []).append(i.Column_name)
        self.assertIn(["customer", "manager"], columns.values())

    def test_overwrite_archives_entries_removed_from_sheet(self):
        self._import([_row(CUST_NAME, **{"Резюме": "6.05.2026 старе\n10.04.2026 друге"})], dry_run=False)
        report = self._import([_row(CUST_NAME, **{"Резюме": "6.05.2026 старе"})], dry_run=False)
        self.assertEqual(report["resume"]["archived"], 1)
        self.assertEqual(frappe.db.get_all("SAS Call Log Entry", {"customer": self.customer.name}, "text")[0].text, "старе")
        self.assertEqual(frappe.db.count("SAS Call Log Archive", {"customer": self.customer.name}), 1)

    def test_dry_run_overwrite_changes_nothing(self):
        self._import([_row(CUST_NAME, **{"Резюме": "6.05.2026 старе\n10.04.2026 друге"})], dry_run=False)
        report = self._import([_row(CUST_NAME, **{"Резюме": "6.05.2026 старе"})], dry_run=True)
        self.assertEqual(report["resume"]["archived"], 1)
        self.assertEqual(frappe.db.count("SAS Call Log Entry", {"customer": self.customer.name}), 2)
        self.assertEqual(frappe.db.count("SAS Call Log Archive", {"customer": self.customer.name}), 0)

    def test_manual_entries_kept_and_adopted(self):
        # Ручний запис, що є в комірці, — стає записом листа; ручний запис поза коміркою — лишається.
        frappe.get_doc(
            {"doctype": "SAS Call Log Entry", "customer": self.customer.name, "manager": self.mgr,
             "author": self.mgr, "entry_date": "2026-05-06", "result": d.RESULT_OTHER, "text": "ручний"}
        ).insert(ignore_permissions=True)
        frappe.get_doc(
            {"doctype": "SAS Call Log Entry", "customer": self.customer.name, "manager": self.mgr,
             "author": self.mgr, "entry_date": "2020-01-01", "result": d.RESULT_OTHER, "text": "поза коміркою"}
        ).insert(ignore_permissions=True)
        report = self._import([_row(CUST_NAME, **{"Резюме": "6.05.2026 ручний"})], dry_run=False)
        self.assertEqual(report["resume"]["matched"], 1)
        self.assertEqual(report["resume"]["created"], 0)
        self.assertEqual(report["resume"]["archived"], 0)
        self.assertEqual(frappe.db.get_value("SAS Call Log Entry", {"text": "ручний"}, "sheet_order"), 1)
        self.assertEqual(frappe.db.count("SAS Call Log Entry", {"customer": self.customer.name}), 2)

    def test_history_order_follows_sheet(self):
        # Порядок листа: рядок без дати між двома датованими лишається на своєму місці.
        self._import([_row(CUST_NAME, **{"Резюме": "16.11.2025 a\nнб\n15.10.2025 b"})], dry_run=False)
        rows = frappe.get_all("SAS Call Log Entry", {"customer": self.customer.name}, ["text"], order_by=RESUME_ORDER)
        self.assertEqual([r.text for r in rows], ["a", "нб", "b"])

    def test_resume_text_round_trip(self):
        # Експорт комірки з тими самими записами дає ті самі дати і порядок.
        self._import([_row(CUST_NAME, **{"Резюме": "16.11 a\nнб\n15.10.2025 b"})], dry_run=False)
        exported = resume_text(self.customer.name, self.mgr)
        self.assertEqual(exported, "16.11.2025 - a\nнб\n15.10.2025 - b")

    def test_resume_truncation_marker_skipped(self):
        # Помітка обрізки експорту не створює запис у ERP.
        resume = "6.05.2026 привіт\n…і ще 5 старих записів (див. ERP)"
        report = self._import([_row(CUST_NAME, **{"Резюме": resume})], dry_run=False)
        self.assertEqual(report["resume"]["created"], 1)
        self.assertEqual(report["resume"]["truncation_skipped"], 1)
        self.assertEqual(frappe.db.count("SAS Call Log Entry", {"customer": self.customer.name}), 1)

    def test_forbidden_cj_not_applied(self):
        # T12: заборонені значення CJ не застосовуються напряму при імпорті.
        report = self._import([_row(CUST_NAME, **{"Customer Journey": "недоступний"})], dry_run=False)
        self.assertEqual(len(report["workflow_skipped"]), 1)
        self.assertIsNone(frappe.db.get_value("Customer Manager", {"parent": self.customer.name, "user": self.mgr}, "customer_journey"))

    def test_unknown_values_reported_not_written(self):
        report = self._import(
            [_row(CUST_NAME, **{"Рекламний канал": "смт", "Тип клієнта": "X", "LTV": "1,2 т"})],
            dry_run=False,
        )
        fields = {s["field"] for s in report["skipped_values"]}
        self.assertEqual(fields, {"Рекламний канал", "Тип клієнта", "LTV"})
        row = frappe.db.get_value(
            "Customer Manager", {"parent": self.customer.name, "user": self.mgr}, ["ad_channel", "client_type", "ltv"], as_dict=True
        )
        self.assertIsNone(row.ad_channel)

    def test_empty_cells_do_not_clear(self):
        self._import([_row(CUST_NAME, **{"Рекламний канал": "База"})], dry_run=False)
        report = self._import([_row(CUST_NAME)], dry_run=False)  # усі комірки порожні
        self.assertEqual(report["cells_changed"], 0)
        self.assertEqual(frappe.db.get_value("Customer Manager", {"parent": self.customer.name, "user": self.mgr}, "ad_channel"), "База")

    def test_header_mismatch_raises(self):
        bad = FakeSheet({"personal": FakeWS([["ID клієнта", "Безлад"]])})
        ps._get_client = lambda: FakeClient(bad)
        with self.assertRaises(frappe.ValidationError):
            ps.import_personal(manager_email=self.mgr, sheet_id="x", sheet_name="personal")

    def test_unknown_customer_reported(self):
        report = self._import([_row("SAS No Such Customer", **{"Рекламний канал": "База"})], dry_run=False)
        self.assertEqual(report["not_found"], ["SAS No Such Customer"])
