"""TZ-07 T3.1b–e: правила курсів, захисти, права, підстановка в замовлення."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import rates
from sas_sales_access.rates import COEF

DAY = "2031-03-10"
DIRECTION = "1 - Первинка-1 - okt"


class RateCase(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		frappe.db.delete("SAS Daily Rate", {"rate_date": [">=", "2031-01-01"]})
		# Тести рахують курси без чужих правил; зміни відкочуються в кінці класу.
		frappe.db.delete("SAS Rate Rule")
		self.rule_names = []
		self.supplier = frappe.get_doc(
			{"doctype": "Supplier", "supplier_name": "SAS Rate " + frappe.generate_hash(length=8), "supplier_group": "Local"}
		).insert(ignore_permissions=True)

	def market(self, eur=56.0, usd=50.0, day=DAY):
		"""Ринок: тільки Приват, тож середньозважений = його значення."""
		rates.update_rates(day, fetchers={"privat": lambda: {"EUR": eur, "USD": usd}})

	def rule(self, **kw):
		doc = {
			"doctype": "SAS Rate Rule", "scope_type": "Усі", "currency": "EUR", "for_whom": "Менеджер",
			"valid_from": "2031-01-01", "base": "Середньозважений", "mode": "Надбавка", "markup": 0,
		}
		doc.update(kw)
		r = frappe.get_doc(doc).insert(ignore_permissions=True)
		self.rule_names.append(r.name)
		return r


class TestRateRules(RateCase):
	def test_no_rules_gives_weighted_for_both(self):
		self.market(53.0)
		r = rates.resolve("EUR", on_date=DAY)
		self.assertEqual((r["manager"], r["client"]), (53.0, 53.0))

	def test_markup_in_hryvnia_and_per_role(self):
		self.market(53.0)
		self.rule(for_whom="Менеджер", markup=1.5, cap_to_client=0)
		self.rule(for_whom="Клієнт", markup=3)
		r = rates.resolve("EUR", on_date=DAY)
		self.assertEqual((r["manager"], r["client"]), (54.5, 56.0))

	def test_supplier_rule_beats_direction_beats_all(self):
		self.market(53.0)
		self.rule(for_whom="Клієнт", markup=1)
		self.rule(for_whom="Клієнт", scope_type="Напрямок", direction=DIRECTION, markup=2)
		self.rule(for_whom="Клієнт", scope_type="Постачальник", supplier=self.supplier.name, markup=3)
		self.assertEqual(rates.resolve("EUR", self.supplier.name, DIRECTION, DAY)["client"], 56.0)
		self.assertEqual(rates.resolve("EUR", None, DIRECTION, DAY)["client"], 55.0)
		self.assertEqual(rates.resolve("EUR", None, None, DAY)["client"], 54.0)

	def test_future_rule_does_not_change_today(self):
		self.market(53.0)
		self.rule(for_whom="Клієнт", markup=1, valid_from="2031-01-01")
		self.rule(for_whom="Клієнт", markup=5, valid_from="2031-06-01")
		self.assertEqual(rates.resolve("EUR", on_date=DAY)["client"], 54.0)
		self.market(53.0, day="2031-06-01")
		self.assertEqual(rates.resolve("EUR", on_date="2031-06-01")["client"], 58.0)

	def test_single_source_base(self):
		rates.update_rates(DAY, fetchers={"privat": lambda: {"EUR": 50.0, "USD": 40.0}, "minfin": lambda: {"EUR": 60.0, "USD": 50.0}})
		self.rule(for_whom="Клієнт", base="Мінфін", markup=1)
		self.assertEqual(rates.resolve("EUR", on_date=DAY)["client"], 61.0)

	def test_fixed_rate_for_client_and_manager_markup_example(self):
		"""Постачальник каже 55; клієнт — фікс 55, менеджер — середньозважений 53,8 + 1,5 > 55 → 55."""
		self.market(53.8)
		self.rule(for_whom="Клієнт", mode="Фіксований курс", fixed_rate=55)
		self.rule(for_whom="Менеджер", markup=1.5, cap_to_client=1)
		r = rates.resolve("EUR", on_date=DAY)
		self.assertEqual((r["client"], r["manager"]), (55.0, 55.0))
		self.assertIn("взято курс клієнта", r["note"])

	def test_cap_switch_off_keeps_manager_above_client(self):
		self.market(53.8)
		self.rule(for_whom="Клієнт", mode="Фіксований курс", fixed_rate=55)
		self.rule(for_whom="Менеджер", markup=1.5, cap_to_client=0)
		self.assertEqual(rates.resolve("EUR", on_date=DAY)["manager"], 55.3)

	def test_market_above_fixed_uses_market_plus_markup(self):
		"""Постачальник каже 55, а ринок 56: клієнт 56 + надбавка правила, менеджер 56 + 1,5 обмежений клієнтом."""
		self.market(56.0)
		self.rule(for_whom="Клієнт", mode="Фіксований курс", fixed_rate=55, markup=1)
		self.rule(for_whom="Менеджер", markup=1.5, cap_to_client=1)
		r = rates.resolve("EUR", on_date=DAY)
		self.assertEqual(r["client"], 57.0)
		self.assertEqual(r["manager"], 57.0)
		self.assertIn("вищий за фіксований", r["note"])

	def test_coefficient_rule_in_points_and_no_cap(self):
		self.market(57.5, 50.0)  # коефіцієнт 1,15
		self.rule(currency=COEF, for_whom="Менеджер", markup=0.10, cap_to_client=1)
		self.rule(currency=COEF, for_whom="Клієнт", mode="Фіксований курс", fixed_rate=1.2)
		r = rates.resolve(COEF, on_date=DAY)
		self.assertAlmostEqual(r["manager"], 1.25, places=4)
		self.assertEqual(r["client"], 1.2)

	def test_validation(self):
		with self.assertRaises(frappe.ValidationError):
			self.rule(scope_type="Напрямок")
		with self.assertRaises(frappe.ValidationError):
			self.rule(mode="Фіксований курс")
		self.rule(markup=1)
		with self.assertRaises(frappe.ValidationError):
			self.rule(markup=2)  # той самий рівень, валюта, роль і дата

	def test_rows_for_scopes_are_built_and_removed_with_rule(self):
		self.market(53.0)
		self.assertEqual(frappe.db.count("SAS Daily Rate", {"rate_date": DAY}), 3)  # EUR, USD, коефіцієнт
		rule = self.rule(for_whom="Клієнт", scope_type="Постачальник", supplier=self.supplier.name, markup=2)
		rates.build_quotes(DAY)
		row = frappe.get_doc("SAS Daily Rate", {"rate_date": DAY, "currency": "EUR", "scope_key": f"sup:{self.supplier.name}"})
		self.assertEqual(row.client_rate, 55.0)
		self.assertEqual(row.manager_rate, 53.0)
		frappe.delete_doc("SAS Rate Rule", rule.name, ignore_permissions=True, force=True)
		rates.build_quotes(DAY)
		self.assertFalse(frappe.db.exists("SAS Daily Rate", {"rate_date": DAY, "scope_key": f"sup:{self.supplier.name}"}))

	def test_coefficient_row_is_cross_of_sources(self):
		self.market(57.5, 50.0)
		row = frappe.get_doc("SAS Daily Rate", {"rate_date": DAY, "currency": COEF, "scope_key": "all"})
		self.assertAlmostEqual(row.weighted, 1.15, places=4)


class TestRateAccessAndOrder(RateCase):
	def make_user(self, role):
		email = f"rate-{frappe.generate_hash(length=6)}@example.com"
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "T", "send_welcome_email": 0, "roles": [{"role": role}]}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.set_user, "Administrator")
		return user.name

	def test_manager_and_accountant_see_only_two_rates_and_not_coefficient(self):
		self.market(53.0, 50.0)
		for role in ("SAS Sales Manager", "SAS Accountant"):
			frappe.set_user(self.make_user(role))
			rows = frappe.get_list("SAS Daily Rate", filters={"rate_date": DAY}, fields=["currency", "manager_rate", "client_rate"])
			self.assertEqual({r.currency for r in rows}, {"EUR", "USD"})
			self.assertTrue(all(r.manager_rate and r.client_rate for r in rows))
			for hidden in ("privat", "weighted", "minfin", "google"):
				try:
					leaked = frappe.get_list("SAS Daily Rate", fields=[hidden], limit=5)
				except frappe.PermissionError:
					continue
				self.assertFalse(any(r.get(hidden) for r in leaked), hidden)
			doc = frappe.get_doc("SAS Daily Rate", {"rate_date": DAY, "currency": "EUR", "scope_key": "all"})
			doc.apply_fieldlevel_read_permissions()
			self.assertIsNone(doc.get("privat"))
			self.assertIsNone(doc.get("weighted"))
			self.assertFalse(frappe.has_permission("SAS Daily Rate", "write", doc))
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("SAS Daily Rate", {"rate_date": DAY, "currency": COEF, "scope_key": "all"}).check_permission("read")
			with self.assertRaises(frappe.PermissionError):
				frappe.get_list("SAS Rate Rule", limit=1)
			frappe.set_user("Administrator")

	def test_admin_sees_everything(self):
		self.market(53.0, 50.0)
		rows = frappe.get_list("SAS Daily Rate", filters={"rate_date": DAY}, fields=["currency", "privat", "weighted"])
		self.assertEqual(len(rows), 3)
		self.assertTrue(all(r.privat for r in rows))

	def test_order_row_gets_rates_by_supplier_and_keeps_them(self):
		self.market(53.0)
		self.rule(for_whom="Клієнт", scope_type="Постачальник", supplier=self.supplier.name, markup=2)
		row = frappe._dict(supplier=self.supplier.name, cost_center=DIRECTION)
		doc = frappe._dict(transaction_date=DAY, items=[row], get=lambda k, d=None: {"transaction_date": DAY, "items": [row]}.get(k, d), get_doc_before_save=lambda: None)
		rates.fill_order_rates(doc)
		self.assertEqual((row.sas_rate_manager, row.sas_rate_client), (53.0, 55.0))
		# повторне збереження після зміни правила не перераховує зафіксований курс
		self.rule(for_whom="Клієнт", scope_type="Постачальник", supplier=self.supplier.name, markup=9, valid_from="2031-02-01")
		rates.fill_order_rates(doc)
		self.assertEqual(row.sas_rate_client, 55.0)

	def test_get_order_rates_hides_coefficient(self):
		self.market(53.0)
		self.assertEqual(set(rates.get_order_rates(None, None, DAY)), {"manager", "client", "date"})
		with self.assertRaises(frappe.ValidationError):
			rates.get_order_rates(None, None, DAY, currency=COEF)
