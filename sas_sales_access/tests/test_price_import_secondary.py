"""TZ-07 етап 2: імпорт прайсу вторинки (валюта з даних, дублі, «відсутні», послуги без постачальника)."""

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.price_import import import_price_rows, item_key
from sas_sales_access.price_import_secondary import detect_currency, money, parse_secondary

HEAD = [
	["", "", "", "КУРС EURO ВИХ", "КУРС EURO ВХ", "", ""],
	["тип товару", "постачальник", "", "52,50", "52,50", "ВХ", "ВИХ"],
	["", "", "Документи", "", "", "", ""],
]
NOW = date(2026, 12, 21)


def parse(rows):
	return parse_secondary(HEAD + rows, NOW)


class TestSecondaryParser(IntegrationTestCase):
	def test_money_parses_suffix_and_spaces(self):
		self.assertEqual(money("97\xa0500 грн"), (97500.0, "UAH"))
		self.assertEqual(money("1 102,74"), (1102.74, None))
		self.assertEqual(money("* відсутні в новому прайсі"), (None, None))
		self.assertEqual(money("#VALUE!"), (None, None))

	def test_currency_from_data_not_from_supplier(self):
		self.assertEqual(detect_currency(518.18, 9.87, set(), 52.5), "EUR")  # D = G × курс
		self.assertEqual(detect_currency(3.70, 3.70, set(), 52.5), "UAH")  # D == G
		self.assertEqual(detect_currency(None, 8835.0, {"UAH"}, 52.5), "UAH")  # суфікс «грн»
		self.assertIsNone(detect_currency(None, 1470.32, set(), 52.5))  # D = «по запиту»

	def test_cmt_row_is_euro_with_group_by_type(self):
		res = parse([["оснащення", "CMT", "791.021.00", "518,18", "130 ₴", "7,40", "9,87"]])
		p = res["prices"][0]
		self.assertEqual((p["supplier"], p["in"], p["in_cur"], p["rrp"], p["rrp_cur"]), ("CMT", 7.4, "EUR", 9.87, "EUR"))
		self.assertEqual(res["items"][item_key("791.021.00")]["group"], "Оснащення")

	def test_own_sharpening_is_service_without_supplier_in_uah(self):
		res = parse([["оснащення", "заточка СМТ", "Заточка: дискова пила", "3,70", "1 ₴", "2,50", "3,70"]])
		p = res["prices"][0]
		self.assertEqual((p["supplier"], p["in"], p["in_cur"], p["rrp"]), (None, 2.5, "UAH", 3.7))
		self.assertEqual(res["items"][item_key("Заточка: дискова пила")]["group"], "Послуги")

	def test_uah_suffix_equipment_and_alias_supplier(self):
		res = parse([["обладнання", "Анатолій Баліцький", "Фрезер ЧПУ", "70000,00", "5 000 ₴", "65\xa0000 грн", "70\xa0000 грн"]])
		p = res["prices"][0]
		self.assertEqual((p["supplier"], p["in"], p["in_cur"], p["rrp"]), ("А. Баліцький", 65000.0, "UAH", 70000.0))

	def test_absent_rows_become_archival_items_without_price_priced_twin_wins(self):
		res = parse([
			["оснащення", "CMT", "104.120.30", "3284,93", "822 ₴", "46,92", "62,57"],
			["оснащення", "CMT", "104.120.30 ", "0,00", "", "* відсутні в новому прайсі", ""],
			["оснащення", "CMT", "9791117", "0,00", "", "* відсутні в новому прайсі", ""],
		])
		self.assertEqual([p["item_code"] for p in res["prices"]], ["104.120.30"])
		self.assertEqual(res["items"][item_key("104.120.30")]["availability"], "")
		self.assertEqual(res["items"][item_key("9791117")]["availability"], "архівна")
		self.assertEqual(res["archival"], 1)

	def test_on_request_rows_keep_item_without_price_and_flag(self):
		res = parse([["обладнання", "CMT", "DV25P", "по запиту", "", "1 102,74", "1 470,32"]])
		self.assertEqual(res["prices"], [])
		self.assertEqual(res["items"][item_key("DV25P")]["availability"], "по запиту")

	def test_unknown_currency_without_words_is_uah(self):
		res = parse([["обладнання", "KMA", "Дровокол Zipper", "", "", "44 050,00", "53 720,00"]])
		p = res["prices"][0]
		self.assertEqual((p["in"], p["in_cur"], p["rrp"], p["rrp_cur"]), (44050.0, "UAH", 53720.0, "UAH"))

	def test_equal_duplicates_merge_conflicting_go_to_report(self):
		res = parse([
			["обладнання", "esco", "DT1", "73,65", "17 ₴", "56,65", "73,65"],
			["обладнання", "esco", "DT1", "73,65", "17 ₴", "56,65", "73,65"],
			["обладнання", "esco", "DT2", "73,65", "17 ₴", "56,65", "73,65"],
			["обладнання", "esco", "DT2", "71,50", "17 ₴", "55,00", "71,50"],
		])
		self.assertEqual([p["item_code"] for p in res["prices"]], ["DT1"])
		self.assertEqual(len(res["conflicts"]), 1)

	def test_item_without_price_is_created_headers_are_skipped(self):
		res = parse([
			["обладнання", "FDB", "Верстат TS600", "", "", "", ""],
			["", "", "Обладнання: інше", "", "", "", ""],
		])
		self.assertEqual(res["prices"], [])
		self.assertIn(item_key("Верстат TS600"), res["items"])
		self.assertEqual([x[0] for x in res["skipped"]], ["рядок-заголовок"])



class TestSecondaryImportToDb(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.tag = "SAS Test " + frappe.generate_hash(length=6)

	def test_service_price_without_supplier_and_new_supplier_by_flag(self):
		rows = HEAD + [
			["оснащення", "заточка СМТ", self.tag + " заточка", "3,70", "1 ₴", "2,50", "3,70"],
			["обладнання", self.tag + " постачальник", self.tag + " станок", "7000,00", "100 ₴", "6 900 грн", "7 000 грн"],
		]
		rep = import_price_rows(rows, dry_run=False, current_from="2026-12-21", parser=parse_secondary)
		self.assertEqual(rep["errors"], [])
		self.assertEqual(rep["unknown_suppliers"], {self.tag + " постачальник": 1})
		own = frappe.get_all("Item Price", filters={"item_code": self.tag + " заточка"}, fields=["supplier", "price_list_rate", "currency", "sas_rrp"])
		self.assertEqual(len(own), 1)
		self.assertEqual((own[0].supplier, own[0].price_list_rate, own[0].currency, own[0].sas_rrp), (None, 2.5, "UAH", 3.7))
		rep2 = import_price_rows(rows, dry_run=False, current_from="2026-12-21", parser=parse_secondary, create_suppliers=True)
		self.assertEqual(rep2["suppliers_created"], [self.tag + " постачальник"])
		self.assertEqual(rep2["prices_updated"], 1)  # без постачальника — оновлення, не дубль
		self.assertEqual(frappe.db.count("Item Price", {"item_code": self.tag + " заточка"}), 1)

	def test_excluded_supplier_is_not_created(self):
		rows = HEAD + [
			["обладнання", self.tag + " A", self.tag + " a1", "70,00", "1 ₴", "60 грн", "70 грн"],
			["обладнання", self.tag + " B", self.tag + " b1", "70,00", "1 ₴", "60 грн", "70 грн"],
		]
		rep = import_price_rows(
			rows, dry_run=False, current_from="2026-12-21", parser=parse_secondary,
			create_suppliers=True, exclude_suppliers=[self.tag + " b"],
		)
		self.assertEqual(rep["suppliers_created"], [self.tag + " A"])
		self.assertEqual(rep["unknown_suppliers"], {self.tag + " B": 1})


class TestConflictResolution(IntegrationTestCase):
	def test_conflict_resolved_only_for_listed_supplier(self):
		rows = [
			["оснащення", "esco", "DT1", "100,00", "1 ₴", "10,00", "12,00"],
			["оснащення", "esco", "DT1", "100,00", "1 ₴", "11,00", "13,00"],
			["оснащення", "other", "DT2", "100,00", "1 ₴", "10,00", "12,00"],
			["оснащення", "other", "DT2", "100,00", "1 ₴", "11,00", "13,00"],
		]
		res = parse_secondary(HEAD + rows, NOW, resolve_conflicts=("esco",))
		self.assertEqual([(p["supplier"], p["in"]) for p in res["prices"]], [("esco", 11.0)])
		self.assertEqual([c[0] for c in res["conflicts"]], ["other"])
