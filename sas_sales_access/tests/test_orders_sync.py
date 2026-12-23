"""TZ-07 T5.3: лист замовлення_erp (склад колонок і правила створення)."""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import orders_sync as o


class TestOrdersSheet(IntegrationTestCase):
	def test_columns_unique_and_id_first(self):
		self.assertEqual(o.ORDER_TITLES[0], "ID замовлення")
		self.assertEqual(len(set(o.ORDER_TITLES)), len(o.ORDER_TITLES))
		self.assertEqual(len({c[0] for c in o.ORDER_COLUMNS}), len(o.ORDER_COLUMNS))
		self.assertEqual(o.ORDERS_SHEET, "замовлення_erp")

	def test_direction_columns(self):
		saw, std, win = o.titles_for("пили"), o.titles_for("стандартний"), o.titles_for("віконка")
		self.assertIn("Довжина пили", saw)
		self.assertNotIn("Довжина пили", std + win)
		self.assertIn("Поставка (партія)", win)
		self.assertNotIn("Поставка (партія)", saw + std)
		self.assertEqual(saw[:3], ["ID замовлення", "Дата", "Рекламний канал (рк)"])

	def test_plan_new_sheet(self):
		self.assertEqual(o.plan_orders_sheet([], []), "create")
		self.assertEqual(o.plan_orders_sheet(["", ""], []), "create")

	def test_plan_same_header_is_noop(self):
		self.assertEqual(o.plan_orders_sheet(o.titles_for("пили") + ["", ""], [["x"]], o.titles_for("пили")), "ok")

	def test_plan_header_only_can_be_rewritten(self):
		self.assertEqual(o.plan_orders_sheet(["дата", "інше"], []), "rewrite_header")

	def test_plan_data_with_foreign_header_is_error(self):
		self.assertEqual(o.plan_orders_sheet(["дата", "інше"], [["1", "2"]]), "error")

	def test_dry_run_does_not_write(self):
		import gspread as gs

		ws_missing = MagicMock()
		spreadsheet = MagicMock(title="T")
		spreadsheet.worksheet.side_effect = gs.exceptions.WorksheetNotFound("x")
		client = MagicMock()
		client.open_by_key.return_value = spreadsheet
		with patch.object(o, "_get_client", return_value=client):
			report = o.create_orders_sheet("sid", dry_run=True)
		self.assertEqual(report["action"], "create")
		spreadsheet.add_worksheet.assert_not_called()
		ws_missing.update.assert_not_called()

	def test_create_writes_headers_only(self):
		import gspread as gs

		spreadsheet = MagicMock(title="T")
		spreadsheet.worksheet.side_effect = gs.exceptions.WorksheetNotFound("x")
		ws = spreadsheet.add_worksheet.return_value
		client = MagicMock()
		client.open_by_key.return_value = spreadsheet
		with patch.object(o, "_get_client", return_value=client):
			o.create_orders_sheet("sid", dry_run=False)
		ws.update.assert_called_once_with(values=[o.titles_for("пили")], range_name="A1")
		ws.clear.assert_not_called()

	def test_existing_data_with_other_header_raises(self):
		ws = MagicMock()
		ws.get_all_values.return_value = [["дата"], ["2026-01-01"]]
		spreadsheet = MagicMock(title="T")
		spreadsheet.worksheet.return_value = ws
		client = MagicMock()
		client.open_by_key.return_value = spreadsheet
		with patch.object(o, "_get_client", return_value=client):
			with self.assertRaises(frappe.ValidationError):
				o.create_orders_sheet("sid", dry_run=False)
		ws.update.assert_not_called()

	def test_rewrite_clears_old_header_tail(self):
		ws = MagicMock(col_count=60)
		ws.get_all_values.return_value = [["старий"] * 47]
		spreadsheet = MagicMock(title="T")
		spreadsheet.worksheet.return_value = ws
		client = MagicMock()
		client.open_by_key.return_value = spreadsheet
		with patch.object(o, "_get_client", return_value=client):
			report = o.create_orders_sheet("sid", dry_run=False)
		self.assertEqual(report["action"], "rewrite_header")
		ws.batch_clear.assert_called_once_with(["1:1"])
		ws.update.assert_called_once_with(values=[o.titles_for("пили")], range_name="A1")
