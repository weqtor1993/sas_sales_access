# Кнопки персональної синхронізації (TZ-06): старт фонової задачі й безпечний експорт ID.

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import api
from sas_sales_access import personal_sync as ps

JOB = "SAS Sheets Sync Job"
MGR = "sas-buttons-a@example.com"
OTHER = "sas-buttons-b@example.com"


class TestPersonalButtons(IntegrationTestCase):
    def setUp(self):
        self.jobs = []
        # Задачі не комітимо й не ставимо в чергу: відкат після тесту прибирає все.
        for target in (patch.object(frappe.db, "commit"), patch.object(api.frappe, "enqueue")):
            target.start()
            self.addCleanup(target.stop)
        self.addCleanup(frappe.db.rollback)

    def _start(self, manager, mode="personal_import"):
        return api.start_personal_job(mode, manager, "sheet-" + manager, "personal")["job"]

    def test_job_keeps_parameters(self):
        job = frappe.get_doc(JOB, self._start(MGR))
        self.assertEqual(
            (job.mode, job.manager_email, job.sheet_id, job.sheet_name, job.dry_run),
            ("personal_import", MGR, "sheet-" + MGR, "personal", 1),
        )

    def test_same_manager_blocked_other_allowed(self):
        self._start(MGR)
        self._start(OTHER)
        with self.assertRaises(frappe.ValidationError):
            self._start(MGR, "personal_export")

    def test_run_job_calls_script_and_shortens_report(self):
        name = self._start(MGR, "personal_export_ids")
        report = {"skipped_values": list(range(100)), "rows_total": 100}
        with patch.object(ps, "export_personal_ids", return_value=report) as script:
            api.run_sheets_job(name)
        script.assert_called_once_with(
            manager_email=MGR, sheet_id="sheet-" + MGR, sheet_name="personal", dry_run=True
        )
        status = api.get_sheets_job_status(name)
        self.assertEqual(status["status"], "Done")
        self.assertEqual(status["report"]["skipped_values"]["кількість"], 100)

    def _export_ids(self, rows):
        ws = MagicMock(row_count=100)
        ws.get_all_values.return_value = [list(ps.PERSONAL_TITLES)] + rows
        client = MagicMock()
        client.open_by_key.return_value.worksheet.return_value = ws
        with patch.object(ps, "_get_client", return_value=client), patch.object(
            ps, "get_manager_customers", return_value=[{"parent": "1"}, {"parent": "2"}, {"parent": "3"}]
        ):
            ps.export_personal_ids(manager_email=MGR, sheet_id="x", sheet_name="p", dry_run=False)
        return ws

    def test_ids_export_appends_when_rows_have_data(self):
        ws = self._export_ids([["1", "дані"], ["3", "дані"]])
        ws.update.assert_called_once_with(values=[["2"]], range_name="A4")

    def test_ids_export_rewrites_column_without_data(self):
        ws = self._export_ids([["3"]])
        ws.update.assert_called_once_with(values=[["1"], ["2"], ["3"]], range_name="A2")
