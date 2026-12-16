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
from sas_sales_access.personal_sync import PERSONAL_TITLES, _from_sheet_date, _parse_resume_line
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


class TestResumeParsing(unittest.TestCase):
    """Чисті функції парсингу — без бази."""

    def test_full_date_with_year(self):
        # дд.мм.рррр: 6.05.2026 — 6 травня 2026.
        self.assertEqual(_parse_resume_line("6.05.2026 я тим не займаюсь"), ("2026-05-06", "я тим не займаюсь"))

    def test_glued_text_no_separator(self):
        self.assertEqual(_parse_resume_line("28.02.2023блок"), ("2023-02-28", "блок"))

    def test_two_digit_year(self):
        self.assertEqual(_parse_resume_line("10.04.25 нб"), ("2025-04-10", "нб"))

    def test_date_without_year_keeps_whole_line(self):
        # Рік не вигадуємо: entry_date=None, рядок цілком текстом.
        self.assertEqual(_parse_resume_line("11.04 Зараз не пиляє"), (None, "11.04 Зараз не пиляє"))

    def test_unknown_placeholder(self):
        self.assertEqual(_parse_resume_line("невідомо - інша робота"), (None, "невідомо - інша робота"))

    def test_line_without_date(self):
        self.assertEqual(_parse_resume_line("ічого"), (None, "ічого"))

    def test_invalid_date_as_text(self):
        self.assertEqual(_parse_resume_line("32.13 хабар"), (None, "32.13 хабар"))

    def test_empty_line(self):
        self.assertIsNone(_parse_resume_line("   "))

    def test_dash_separator_without_year(self):
        # Тире як роздільник, року немає → entry_date=None, рядок цілком текстом.
        self.assertEqual(_parse_resume_line("07.03 - Сказав, передзвонить"), (None, "07.03 - Сказав, передзвонить"))

    def test_dash_separator_with_year(self):
        self.assertEqual(_parse_resume_line("07.03.2024 - Сказав, передзвонить"), ("2024-03-07", "Сказав, передзвонить"))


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
        frappe.delete_doc("Customer", CUST_NAME, force=1, ignore_permissions=True)
        super().tearDownClass()

    def setUp(self):
        frappe.set_user("Administrator")
        self._commit_patch.start()
        self.addCleanup(self._commit_patch.stop)
        frappe.db.delete("SAS Call Log Entry", {"customer": self.customer.name})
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
        self.assertEqual(dated, {"я тим не займаюсь": "2026-05-06", "блок": "2023-02-28"})
        undated_texts = {e.text for e in entries if not e.entry_date}
        # Рядок із датою без року — текст цілком, рік не вигадуємо.
        self.assertIn("11.04 Зараз не пиляє, записав номер", undated_texts)
        # Рядок із вже стоючою заглушкою — текст без змін (без подвійної заглушки).
        self.assertIn("невідомо - інша робота", undated_texts)
        # Рядок зовсім без дати — заглушка «невідомо» (рішення власника 2026-12-17).
        self.assertIn("невідомо — ічого", undated_texts)

    def test_resume_dedup_on_second_import(self):
        resume = "6.05.2026 привіт\nічого"
        self._import([_row(CUST_NAME, **{"Резюме": resume})], dry_run=False)
        report = self._import([_row(CUST_NAME, **{"Резюме": resume})], dry_run=False)
        self.assertEqual(report["resume"]["created"], 0)
        self.assertEqual(report["resume"]["existing"], 2)
        self.assertEqual(frappe.db.count("SAS Call Log Entry", {"customer": self.customer.name}), 2)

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
