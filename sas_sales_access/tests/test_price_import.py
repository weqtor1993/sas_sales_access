"""TZ-07 етап 2: імпорт прайсів (парсер без БД + запис у Item / Item Price)."""

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.price_import import (
	classify,
	import_price_rows,
	item_key,
	num,
	parse_rows,
)

HEAD = ["Постачальник", "Артикул (база + сайт)", "вихідна", "вхідна", "Послуги: (євро)", "Послуги: (гривня)", ""]
NOW = date(2026, 12, 21)


def prices(rows, head=HEAD):
	return parse_rows([head] + rows, NOW)["prices"]


class TestParser(IntegrationTestCase):
	def test_number_formats(self):
		self.assertEqual(num("3,45"), 3.45)
		self.assertEqual(num("5\xa0700,00"), 5700.0)
		self.assertEqual(num(3.5), 3.5)
		self.assertIsNone(num("знято"))
		self.assertIsNone(num(""))

	def test_item_key_ignores_case_spaces_and_cyrillic_lookalikes(self):
		self.assertEqual(item_key("ALM-115х4х22х20"), item_key(" alm-115x4x22x20 "))

	def test_classify(self):
		self.assertEqual(classify("Заточка"), ("Послуги", "Nos"))
		self.assertEqual(classify("коробка: велика"), ("Пакування", "Nos"))
		self.assertEqual(classify("Канів Круг борозоновий 150")[0], "Розхідники і комплектуючі")
		self.assertEqual(classify("Armoth GTS 35x1,0 roh"), ("Стрічкові пили", "Meter"))

	def test_saw_row_takes_weld_with_supplier_currency(self):
		p = prices([["омікс", "Armoth GTS 35x1,0 roh", "3,08", "2,33", "1,10", "70,00", ""]])[0]
		self.assertEqual((p["rrp"], p["in"], p["in_cur"], p["rrp_cur"]), (3.08, 2.33, "EUR", "EUR"))
		self.assertEqual((p["weld_in"], p["weld_in_cur"], p["weld_out"], p["weld_out_cur"]), (1.1, "EUR", 70.0, "UAH"))
		q = prices([["римар", "Wood-Mizer Starcut 35x1 roh", "3,45", "2,45", "45,00", "55,00", ""]])[0]
		self.assertEqual((q["weld_in_cur"], q["weld_out_cur"]), ("UAH", "UAH"))

	def test_service_uses_columns_c_d_with_in_currency_by_supplier(self):
		# омікс: вихід 20 грн, вхід 0,48 € (колонки 3–4, рішення власника)
		p = prices([["омікс", "Заточка", "20,00", "0,48", "0,35", "18,38", ""]])[0]
		self.assertEqual((p["rrp"], p["rrp_cur"], p["in"], p["in_cur"]), (20.0, "UAH", 0.48, "EUR"))
		r = prices([["римар", "Заточка", "50,00", "50,00", "55,00", "55,00", ""]])[0]
		self.assertEqual((r["in"], r["in_cur"]), (50.0, "UAH"))

	def test_service_falls_back_to_service_columns_when_c_d_empty(self):
		p = prices([["аллтех", "Заточка", "", "", "0,35", "18,00", ""]])[0]
		self.assertEqual((p["in"], p["in_cur"], p["rrp"], p["rrp_cur"]), (0.35, "EUR", 18.0, "UAH"))

	def test_no_price_words_make_no_price_but_keep_item(self):
		res = parse_rows([HEAD, ["омікс", "Armoth Master 35x1,0 roh", "знято", "знято", "1,10", "70,00", ""],
			["аллтех", "Wood-Mizer MaxFlex 35x1 roh", "по запиту", "по запиту", "2,00", "150,00", ""],
			["фесюк", "Перепрофілювання", "заборонено", "заборонено", "заборонено", "заборонено", ""]], NOW)
		self.assertEqual(res["prices"], [])
		self.assertEqual(len(res["items"]), 3)
		self.assertEqual(len(res["skipped"]), 3)

	def test_zero_prices_are_not_prices(self):
		self.assertEqual(prices([["фесюк", "Заточка", "0,00", "0,00", "0,00", "0,00", ""]]), [])

	def test_history_columns_chain_dates_and_collapse_equal_steps(self):
		head = HEAD[:6] + ["Ціни 26.11.2024", "Ціни 01.08.2021", "", "Ціни 01.12.2021", "", "Ціни 01.06.2022", ""]
		row = ["аллтех", "GreaTools POWER 50x1,15 roh", "4,73", "3,73", "1,50", "85,00", "", "4,61", "3,29", "4,61", "3,29", "5,04", "3,60"]
		ps = prices([row], head)
		self.assertEqual([(p["valid_from"], p["valid_upto"], p["in"]) for p in ps], [
			(date(2021, 8, 1), date(2022, 5, 31), 3.29),
			(date(2022, 6, 1), date(2026, 12, 20), 3.6),
			(date(2026, 12, 21), None, 3.73),
		])
		self.assertEqual([p["source"] for p in ps], ["імпорт історії", "імпорт історії", "прайс"])
		self.assertIsNone(ps[0]["weld_in"])  # спайка — лише в поточній ціні
		self.assertEqual(ps[2]["weld_in"], 1.5)

	def test_duplicate_supplier_article_is_reported_not_imported(self):
		res = parse_rows([HEAD, ["аллтех", "Круг 150", "8,00", "6,00", "", "", ""], ["аллтех", "Круг 150", "9,00", "7,00", "", "", ""]], NOW)
		self.assertEqual(len(res["prices"]), 1)
		self.assertEqual(len(res["duplicates"]), 1)


class TestImportToDb(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.tag = "SAS Test " + frappe.generate_hash(length=6)

	def test_import_creates_item_and_price_and_rerun_does_not_duplicate(self):
		rows = [HEAD, ["омікс", self.tag + " 35x1 roh", "3,08", "2,33", "1,10", "70,00", ""]]
		rep = import_price_rows(rows, dry_run=False, current_from="2026-12-21")
		self.assertEqual((rep["items_new"], rep["prices_new"], rep["errors"]), (1, 1, []))
		item = frappe.get_doc("Item", self.tag + " 35x1 roh")
		self.assertEqual((item.item_group, item.stock_uom), ("Стрічкові пили", "Meter"))
		price = frappe.get_all(
			"Item Price", filters={"item_code": item.name},
			fields=["supplier", "price_list", "price_list_rate", "sas_rrp", "sas_weld_out", "valid_from"],
		)
		self.assertEqual(len(price), 1)
		self.assertEqual((price[0].price_list, price[0].price_list_rate, price[0].sas_rrp, price[0].sas_weld_out), ("Закупівля EUR", 2.33, 3.08, 70.0))
		rep2 = import_price_rows(rows, dry_run=False, current_from="2026-12-21")
		self.assertEqual((rep2["items_new"], rep2["prices_new"], rep2["prices_updated"]), (0, 0, 1))

	def test_dry_run_writes_nothing(self):
		rows = [HEAD, ["омікс", self.tag + " dry 35x1 roh", "3,08", "2,33", "", "", ""]]
		rep = import_price_rows(rows, dry_run=True)
		self.assertEqual((rep["items_new"], rep["prices_new"]), (1, 1))
		self.assertFalse(frappe.db.exists("Item", self.tag + " dry 35x1 roh"))
