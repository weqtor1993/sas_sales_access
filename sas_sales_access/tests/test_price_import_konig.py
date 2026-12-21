"""TZ-07 етап 2: імпорт прайсу Кьоніга (євро, артикул на сайті, статуси, групи)."""

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.price_import import import_price_rows, item_key
from sas_sales_access.price_import_konig import parse_konig

HEAD = [
	["", "АРТИКУЛ: для замовлень", "АРТИКУЛ: на сайті+каталог", "Вихідна ціна", "Вхідна ціна", "Заробіток", "Ціна каталог", "%", "Ціна нам", "Ціна клієнту", "АКТУАЛЬНІСТЬ", "Нова ціна", ""],
	["", "", "", "КУРС:", "52,50 € ", "", "", "", "", "", "", "", ""],
	["Пилы по ПВХ и АЛЮМИНИЮ", "", "", "", "", "", "", "", "", "", "FALSE", "", ""],
]
NOW = date(2026, 12, 21)


def parse(rows):
	return parse_konig(HEAD + rows, NOW)


def row(cat, art, site="", g="", i="", j="", k="FALSE", note=""):
	return [cat, art, site, "", "", "", g, "", i, j, k, note, ""]


class TestKonigParser(IntegrationTestCase):
	def test_priced_row_euro_in_and_out_with_site_sku(self):
		res = parse([row("Пили дискові (пластик)", "ALM-115х4х22х20", "ALM-115-01", "66", "42,90 € ", "66,00 € ", "TRUE", "66")])
		p = res["prices"][0]
		self.assertEqual((p["supplier"], p["in"], p["in_cur"], p["rrp"], p["rrp_cur"]), ("Konig", 42.9, "EUR", 66.0, "EUR"))
		self.assertEqual(p["confirmed_on"], NOW)
		it = res["items"][item_key("ALM-115х4х22х20")]
		self.assertEqual((it["site_sku"], it["group"], it["availability"]), ("ALM-115-01", "Пили дискові (пластик)", ""))
		self.assertEqual(res["groups"]["Пили дискові (пластик)"], ("Віконка", False))

	def test_not_updated_price_is_imported_without_confirmation(self):
		res = parse([row("Ножі", "N1", "N1", "21 €", "21,00 € ", "29,40 € ", "FALSE", "не оновлено")])
		self.assertEqual(res["prices"][0]["confirmed_on"], None)

	def test_unclear_price_is_on_request_item_without_price(self):
		res = parse([row("Пили дискові (пластик)", "CNC-250-01", "CNC-250-01", "уточнити", "уточнити", "", "FALSE", "не оновлено")])
		self.assertEqual(res["prices"], [])
		self.assertEqual(res["items"][item_key("CNC-250-01")]["availability"], "по запиту")

	def test_absent_in_price_is_archival_without_price(self):
		res = parse([row("Ножі", "N2", "N2", "21 €", "21,00 € ", "29,40 € ", "FALSE", "відсутня ціна в прайсі")])
		self.assertEqual(res["prices"], [])
		self.assertEqual(res["items"][item_key("N2")]["availability"], "архівна")

	def test_in_price_only_is_imported_without_rrp(self):
		res = parse([row("інше", "Щітка", "", "", "8,00 € ", "")])
		p = res["prices"][0]
		self.assertEqual((p["in"], p["rrp"]), (8.0, None))

	def test_headings_and_empty_rows_are_skipped_but_unpriced_without_site_sku_with_unclear_kept(self):
		res = parse([
			row("Пили дискові (пластик)", "Пильные диски для резки профиля из алюминия и ПВХ"),
			row("Пили дискові", ""),
			row("інше", "Нагрівач до екструдера", "", "уточнити", "уточнити"),
			row("інше", "Документи", "Документи"),
		])
		self.assertEqual(res["prices"], [])
		self.assertEqual(set(res["items"]), {item_key("Нагрівач до екструдера")})
		self.assertEqual(len(res["skipped"]), 3)

	def test_russian_category_variant_is_merged(self):
		res = parse([row("Сверла для копірувально-фрезерного", "D1", "D1", "5 €", "5,00 € ", "7,00 € ", "TRUE", "5")])
		self.assertEqual(res["items"][item_key("D1")]["group"], "Свердла для копірувально-фрезерного")

	def test_conflicting_duplicates_go_to_report(self):
		res = parse([
			row("Ножі", "X1", "X1", "5 €", "5,00 € ", "7,00 € "),
			row("Ножі", "X1", "X1", "6 €", "6,00 € ", "8,00 € "),
		])
		self.assertEqual(res["prices"], [])
		self.assertEqual(len(res["conflicts"]), 1)


class TestKonigImportToDb(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.tag = "SAS Test " + frappe.generate_hash(length=6)

	def test_creates_group_item_with_site_sku_status_and_confirmed_price(self):
		cat = self.tag + " категорія"
		rows = HEAD + [
			row(cat, self.tag + " A", "SITE-1", "66", "42,90 € ", "66,00 € ", "TRUE", "66"),
			row(cat, self.tag + " B", "SITE-2", "уточнити", "уточнити"),
		]
		rep = import_price_rows(rows, dry_run=False, current_from="2026-12-21", parser=parse_konig)
		self.assertEqual(rep["errors"], [])
		self.assertEqual(frappe.db.get_value("Item Group", cat, "parent_item_group"), "Віконка")
		a = frappe.get_doc("Item", self.tag + " A")
		self.assertEqual((a.sas_site_sku, a.item_group, a.sas_availability or ""), ("SITE-1", cat, ""))
		b = frappe.get_doc("Item", self.tag + " B")
		self.assertEqual(b.sas_availability, "по запиту")
		price = frappe.get_all("Item Price", filters={"item_code": a.name}, fields=["supplier", "price_list_rate", "sas_rrp", "sas_confirmed_on"])
		self.assertEqual((price[0].supplier, price[0].price_list_rate, price[0].sas_rrp, str(price[0].sas_confirmed_on)), ("Konig", 42.9, 66.0, "2026-12-21"))
		# повтор: нічого не дублюється, артикул на сайті не затирається
		frappe.db.set_value("Item", a.name, "sas_site_sku", "MANUAL")
		rep2 = import_price_rows(rows, dry_run=False, current_from="2026-12-21", parser=parse_konig)
		self.assertEqual((rep2["items_new"], rep2["prices_new"], rep2["prices_updated"]), (0, 0, 1))
		self.assertEqual(frappe.db.get_value("Item", a.name, "sas_site_sku"), "MANUAL")
