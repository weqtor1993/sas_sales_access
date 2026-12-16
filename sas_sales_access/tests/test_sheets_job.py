"""TZ-05: фонова синхронізація Google-таблиць (варіант Б).

Перевіряються §3.2–§3.3.1: старт задачі (черга), опитування статусу, блокування
конкурентних задач, помилка → status=Error + error_message, dry-run не пише в ERP.
Google-таблицю емулює FakeSheet (як у test_sheets_buttons.py): жодного звернення
до Google API в тестах немає.
"""

import json
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import api
from sas_sales_access.brain_sheets_import import import_sheets
from sas_sales_access.sheets_export import CLIENT_COLUMNS, CONTACT_COLUMNS

MGR = "sas-test-job-mgr@example.com"
CUSTOMER_NAME = "SAS Test Sheets Job"
CONTACT_ID = f"{CUSTOMER_NAME}-1"


class FakeWS:
    def __init__(self, values):
        self.values = values
        self.updates = []

    def get_all_values(self):
        return self.values

    def batch_update(self, updates, value_input_option=None):
        # Запис у лист (мітка «Синхронізовано з ERP» тощо) — лише фіксуємо.
        self.updates.extend(updates)


class FakeSheet:
    def __init__(self, sheets):
        self.sheets = sheets

    def worksheet(self, title):
        return self.sheets[title]


def _rows(columns, dicts):
    titles = [t for _, t in columns]
    return [titles] + [[d.get(t, "") for t in titles] for d in dicts]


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
        "Телефон": "+380000000781",
        "Email": "",
        "Основний номер": "так",
        "День народження": "",
    }
    row.update(overrides)
    return [row]


def _fake_sheet(clients=None, contacts=None):
    clients = clients if clients is not None else _client_rows()
    contacts = contacts if contacts is not None else _contact_rows()
    return FakeSheet(
        {
            "BRAIN-клієнти": FakeWS(_rows(CLIENT_COLUMNS, clients)),
            "BRAIN-контакти": FakeWS(_rows(CONTACT_COLUMNS, contacts)),
        }
    )


def _ensure_manager():
    if not frappe.db.exists("User", MGR):
        frappe.get_doc(
            {
                "doctype": "User",
                "email": MGR,
                "first_name": "SAS Test Job Mgr",
                "send_welcome_email": 0,
                "roles": [{"role": "Sales User"}, {"role": "SAS Sales Manager"}],
            }
        ).insert(ignore_permissions=True)
    return MGR


class TestSheetsJob(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.mgr = _ensure_manager()
        cls._cleanup_data()
        # Тестова база може мати клієнта з іншим ім'ям після попередніх тестів —
        # гарантовано створюємо з потрібним ім'ям.
        if not frappe.db.exists("Customer", CUSTOMER_NAME):
            frappe.get_doc(
                {
                    "doctype": "Customer",
                    "customer_name": CUSTOMER_NAME,
                    "customer_type": "Individual",
                    "customer_group": "ФО",
                    "territory": "All Territories",
                    "mobile_no": "+380000000781",
                }
            ).insert(ignore_permissions=True)
        if not frappe.db.exists("Contact", CONTACT_ID):
            frappe.get_doc(
                {
                    "doctype": "Contact",
                    "first_name": "Старе Ім'я",
                    "links": [{"link_doctype": "Customer", "link_name": CUSTOMER_NAME}],
                    "phone_nos": [
                        {"phone": "+380000000781", "is_primary_phone": 1, "is_primary_mobile_no": 1}
                    ],
                }
            ).insert(ignore_permissions=True, set_name=CONTACT_ID)
        # БЕЗ frappe.db.commit() тут: commit у тестах закомітив би фікстури
        # в бойову базу (регресія 2026-12-11).

    @classmethod
    def tearDownClass(cls):
        frappe.set_user("Administrator")
        cls._cleanup_data()
        super().tearDownClass()

    @classmethod
    def _cleanup_data(cls):
        for name in frappe.get_all("SAS Sheets Sync Job", pluck="name"):
            frappe.delete_doc("SAS Sheets Sync Job", name, force=True, ignore_permissions=True)
        for dt, name in (("Contact", CONTACT_ID), ("Customer", CUSTOMER_NAME)):
            if frappe.db.exists(dt, name):
                frappe.delete_doc(dt, name, force=True, ignore_permissions=True)

    def setUp(self):
        # Прибрати активні задачі попередніх тестів (§3.3.1).
        for name in frappe.get_all("SAS Sheets Sync Job", pluck="name"):
            frappe.delete_doc("SAS Sheets Sync Job", name, force=True, ignore_permissions=True)
        # run_sheets_job робить frappe.db.commit() — у тестах це закомітило б
        # фікстури в бойову базу (регресія 2026-12-11). Commit вимикаємо;
        # без нього статуси лишаються видимими всередині тестової транзакції.
        self._commit_patch = patch.object(frappe.db, "commit")
        self._commit_patch.start()
        self.addCleanup(self._commit_patch.stop)
        self._sheet = None

    def open_by_key(self, key):
        return self._sheet

    def _reload_customer(self):
        frappe.clear_cache(doctype="Customer")
        return frappe.get_doc("Customer", CUSTOMER_NAME)

    # --- T03: ролі ---

    def test_manager_denied_start(self):
        frappe.set_user(self.mgr)
        with self.assertRaises(frappe.PermissionError):
            api.start_sheets_job("import", "dummy-sheet-id", dry_run=True)

    def test_manager_denied_status(self):
        frappe.set_user(self.mgr)
        with self.assertRaises(frappe.PermissionError):
            api.get_sheets_job_status("dummy-job")

    def test_methods_are_whitelisted(self):
        self.assertIn(api.start_sheets_job, frappe.whitelisted)
        self.assertIn(api.get_sheets_job_status, frappe.whitelisted)

    # --- T01: старт задачі, конкурентність, статуси ---

    def test_start_creates_job_and_enqueues(self):
        frappe.set_user("Administrator")
        with patch.object(api.frappe, "enqueue") as enqueue:
            result = api.start_sheets_job("import", "fake-sheet-id", dry_run=True)
        job = frappe.get_doc("SAS Sheets Sync Job", result["job"])
        self.assertEqual(job.mode, "import")
        self.assertEqual(job.sheet_id, "fake-sheet-id")
        self.assertEqual(job.dry_run, 1)
        self.assertEqual(job.status, "Queued")
        enqueue.assert_called_once()
        self.assertEqual(enqueue.call_args.kwargs.get("queue"), "long")

    def test_enqueue_kwargs_reach_run_sheets_job(self):
        # Регресія 2026-12-11: `job_name` — зарезервований параметр frappe.enqueue,
        # метод його не отримує (execute_job падає з TypeError, Job лишається Queued).
        # Перевіряємо, що kwargs для execute_job сумісні із сигнатурою run_sheets_job.
        import inspect

        frappe.set_user("Administrator")
        with patch.object(api.frappe, "enqueue") as enqueue:
            result = api.start_sheets_job("import", "fake-sheet-id", dry_run=True)
        kwargs = dict(enqueue.call_args.kwargs)
        # params, які frappe.enqueue перехоплює сам (не передаються методу):
        reserved = set(inspect.signature(api.frappe.enqueue).parameters) - {"kwargs"}
        method_kwargs = {k: v for k, v in kwargs.items() if k not in reserved}
        self.assertEqual(method_kwargs.get("job_doc"), result["job"])
        params = inspect.signature(api.run_sheets_job).parameters
        self.assertIn("job_doc", params)
        # кожен kwarg методу має відповідний параметр у run_sheets_job:
        for key in method_kwargs:
            self.assertIn(key, params)

    def test_concurrent_job_blocked(self):
        # §3.3.1: поки є задача Queued/Running — нова кидає ValidationError.
        frappe.set_user("Administrator")
        with patch.object(api.frappe, "enqueue"):
            api.start_sheets_job("import", "fake-sheet-id", dry_run=True)
            with self.assertRaises(frappe.ValidationError):
                api.start_sheets_job("export", "fake-sheet-id", dry_run=True)

    def test_stale_running_job_is_released(self):
        # Баг 2026-12-16: Job лишається Running після вбивства воркера/контейнера.
        # Нова задача має розблокувати завислу (старшу за grace-період) і запуститись.
        frappe.set_user("Administrator")
        # Прибрати свіжі Queued/Running задачі від попередніх тестів (вони б
        # блокували старт, бо ще не «зависли»).
        for name in frappe.get_all(
            "SAS Sheets Sync Job",
            filters={"status": ["in", ["Queued", "Running"]]},
            pluck="name",
        ):
            frappe.db.set_value("SAS Sheets Sync Job", name, "status", "Error")
        frappe.db.commit()
        stale = frappe.get_doc(
            {
                "doctype": "SAS Sheets Sync Job",
                "mode": "import",
                "sheet_id": "fake-sheet-id",
                "status": "Running",
            }
        ).insert(ignore_permissions=True)
        old = (frappe.utils.now_datetime() - timedelta(minutes=120)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        frappe.db.set_value("SAS Sheets Sync Job", stale.name, "started_on", old)
        frappe.db.commit()
        with patch.object(api.frappe, "enqueue"):
            result = api.start_sheets_job("import", "fake-sheet-id", dry_run=True)
        self.assertNotEqual(result["job"], stale.name)
        self.assertEqual(
            frappe.db.get_value("SAS Sheets Sync Job", stale.name, "status"), "Error"
        )

    def test_fresh_running_job_still_blocks(self):
        # Свіжа задача (< grace-період) не розблоковується — конкурентність §3.3.1.
        frappe.set_user("Administrator")
        fresh = frappe.get_doc(
            {
                "doctype": "SAS Sheets Sync Job",
                "mode": "import",
                "sheet_id": "fake-sheet-id",
                "status": "Running",
            }
        ).insert(ignore_permissions=True)
        with patch.object(api.frappe, "enqueue"):
            with self.assertRaises(frappe.ValidationError):
                api.start_sheets_job("export", "fake-sheet-id", dry_run=True)

    def test_error_google_failure_sets_error_status(self):
        # ТЗ T01: при помилці Google (немає доступу до таблиці) статус Error,
        # error_message заповнений, трейсбек у UI не потрапляє.
        frappe.set_user("Administrator")

        class BrokenClient:
            def open_by_key(self, key):
                raise Exception("Spreadsheet not found: fake-sheet-id")

        with patch.object(api.frappe, "enqueue"):
            result = api.start_sheets_job("import", "fake-sheet-id", dry_run=True)
        with patch("sas_sales_access.brain_sheets_import._get_client", return_value=BrokenClient()):
            api.run_sheets_job(result["job"])
        job = frappe.get_doc("SAS Sheets Sync Job", result["job"])
        self.assertEqual(job.status, "Error")
        self.assertIn("Spreadsheet not found", job.error_message)
        self.assertNotIn("Traceback", job.error_message)
        self.assertTrue(job.finished_on)

    def test_status_returns_report_json(self):
        frappe.set_user("Administrator")
        self._sheet = _fake_sheet(clients=_client_rows(**{"ПІБ / назва": "Нова Назва"}))
        with patch.object(api.frappe, "enqueue"):
            result = api.start_sheets_job("import", "fake-sheet-id", dry_run=True)
        with patch("sas_sales_access.brain_sheets_import._get_client", return_value=self):
            api.run_sheets_job(result["job"])
        status = api.get_sheets_job_status(result["job"])
        self.assertEqual(status["status"], "Done")
        self.assertEqual(status["error_message"], "")
        self.assertEqual(status["report"]["updated"], 1)
        self.assertEqual(status["report"]["dry_run"], True)

    # --- T03: dry-run job не пише в ERP ---

    def test_dry_run_job_does_not_write_to_erp(self):
        frappe.set_user("Administrator")
        self._sheet = _fake_sheet(clients=_client_rows(**{"ПІБ / назва": "Нова Назва"}))
        with patch.object(api.frappe, "enqueue"):
            result = api.start_sheets_job("import", "fake-sheet-id", dry_run=True)
        with patch("sas_sales_access.brain_sheets_import._get_client", return_value=self):
            api.run_sheets_job(result["job"])
        job = frappe.get_doc("SAS Sheets Sync Job", result["job"])
        self.assertEqual(job.status, "Done")
        self.assertEqual(self._reload_customer().customer_name, CUSTOMER_NAME)

    def test_write_job_updates_erp(self):
        # Запис (dry_run=0) після dry-run: назва клієнта оновлюється з листа.
        frappe.set_user("Administrator")
        self._sheet = _fake_sheet(clients=_client_rows(**{"ПІБ / назва": "Нова Назва Job"}))
        with patch.object(api.frappe, "enqueue"):
            result = api.start_sheets_job("import", "fake-sheet-id", dry_run=False)
        with patch("sas_sales_access.brain_sheets_import._get_client", return_value=self):
            api.run_sheets_job(result["job"])
        job = frappe.get_doc("SAS Sheets Sync Job", result["job"])
        self.assertEqual(job.status, "Done")
        self.assertEqual(self._reload_customer().customer_name, "Нова Назва Job")
        # Повернути значення, щоб не зачепити інші тести.
        cust = self._reload_customer()
        cust.customer_name = CUSTOMER_NAME
        cust.save(ignore_permissions=True)

    # --- Існуючий сценарій import_sheets не зламаний (T03) ---

    def test_sync_import_sheets_still_works(self):
        frappe.set_user("Administrator")
        self._sheet = _fake_sheet(clients=_client_rows(**{"ПІБ / назва": "Нова Назва"}))
        with patch("sas_sales_access.brain_sheets_import._get_client", return_value=self):
            report = import_sheets("fake-sheet-id", dry_run=True)
        self.assertEqual(report["updated"], 1)
        self.assertEqual(self._reload_customer().customer_name, CUSTOMER_NAME)