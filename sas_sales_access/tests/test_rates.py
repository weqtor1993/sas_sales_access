"""TZ-07 T3.1a: курси джерел і середньозважений."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import rates

MINFIN_HTML = """
<table><tr><td type="average"><a href="/ua/currency/eur/">EUR</a></td><td><div type="average">48,20<i></i></div></td><td><div>48,92<i></i></div></td></tr>
<tr><td type="cash"><a href="/ua/currency/usd/">USD</a></td><td><div type="cash">45,12<i></i></div></td><td><div type="cash">45,30<i></i></div></td></tr>
<tr><td type="cash"><a href="/ua/currency/eur/">EUR</a></td><td><div type="cash">48,76<i></i></div></td><td><div type="cash">49,05<i></i></div></td></tr></table>
"""
PRIVAT = [
	{"ccy": "EUR", "base_ccy": "UAH", "buy": "47.9", "sale": "48.9"},
	{"ccy": "USD", "base_ccy": "UAH", "buy": "44.85", "sale": "45.45"},
	{"ccy": "PLN", "base_ccy": "UAH", "buy": "1", "sale": "2"},
]
DAY = "2030-01-15"


class TestRates(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		frappe.db.delete("SAS Daily Rate", {"rate_date": DAY})

	def test_parse_privat_takes_cash_sale_for_eur_usd_only(self):
		self.assertEqual(rates.parse_privat(PRIVAT), {"EUR": 48.9, "USD": 45.45})

	def test_parse_minfin_takes_cash_sale_not_average(self):
		self.assertEqual(rates.parse_minfin(MINFIN_HTML), {"USD": 45.30, "EUR": 49.05})

	def test_weighted_normalizes_missing_sources(self):
		weights = {"privat": 0.4, "minfin": 0.3, "google": 0.3}
		self.assertAlmostEqual(rates.weighted_average({"privat": 50, "minfin": 60, "google": 70}, weights), 0.4 * 50 + 0.3 * 60 + 0.3 * 70)
		# немає Google → ваги Привату і Мінфіну нормуються (0,4 / 0,7 і 0,3 / 0,7)
		self.assertAlmostEqual(rates.weighted_average({"privat": 50, "minfin": 60, "google": None}, weights), (0.4 * 50 + 0.3 * 60) / 0.7)
		self.assertIsNone(rates.weighted_average({"privat": None, "minfin": 0}, weights))

	def test_update_creates_rows_and_survives_failed_source(self):
		def broken():
			raise RuntimeError("Мінфін не відповів")

		report = rates.update_rates(DAY, fetchers={"privat": lambda: {"EUR": 48.9, "USD": 45.45}, "minfin": broken})
		self.assertEqual(report["privat"], "ok")
		self.assertIn("помилка", report["minfin"])
		eur = frappe.get_doc("SAS Daily Rate", {"rate_date": DAY, "currency": "EUR", "scope_key": "all"})
		self.assertEqual(eur.privat, 48.9)
		self.assertEqual(eur.weighted, 48.9)  # єдине наявне джерело

	def test_manual_google_value_is_kept_on_refetch_and_counted(self):
		rates.update_rates(DAY, fetchers={"privat": lambda: {"EUR": 48.0, "USD": 45.0}})
		eur = frappe.get_doc("SAS Daily Rate", {"rate_date": DAY, "currency": "EUR", "scope_key": "all"})
		eur.google = 50.0
		eur.save(ignore_permissions=True)
		rates.update_rates(DAY, fetchers={"privat": lambda: {"EUR": 48.5, "USD": 45.0}})
		eur.reload()
		self.assertEqual((eur.privat, eur.google), (48.5, 50.0))
		w = rates.get_weights()
		self.assertAlmostEqual(eur.weighted, round((48.5 * w["privat"] + 50.0 * w["google"]) / (w["privat"] + w["google"]), 5), places=4)

	def test_all_sources_failed_writes_nothing(self):
		def broken():
			raise RuntimeError("x")

		rates.update_rates(DAY, fetchers={"privat": broken})
		self.assertEqual(frappe.db.count("SAS Daily Rate", {"rate_date": DAY}), 0)

	def test_duplicate_date_currency_is_rejected(self):
		rates.update_rates(DAY, fetchers={"privat": lambda: {"EUR": 48.0, "USD": 45.0}})
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": "SAS Daily Rate", "rate_date": DAY, "currency": "EUR", "privat": 1}).insert(ignore_permissions=True)
