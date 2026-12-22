"""TZ-07 T4.2/T4.3 (R-44): правила витрат, розрахунок рядка і замовлення."""

from unittest.mock import patch

import frappe
from frappe import _dict
from frappe.tests import IntegrationTestCase

from sas_sales_access import cost_rules as cr
from sas_sales_access import dictionaries as d
from sas_sales_access.patches.v0_1 import seed_cost_rules as cr_seed

DATE = "2026-12-22"
MAIN = cr_seed.MAIN
P2 = frappe.db.get_value("Cost Center", {"cost_center_name": ["like", "%Первинка-2%"]}, "name")
P1 = frappe.db.get_value("Cost Center", {"cost_center_name": ["like", "%Первинка-1%"]}, "name")


class FakeOrder(_dict):
	"""Мінімальний Sales Order: .get, .set, .append, get_doc_before_save."""

	def get_doc_before_save(self):
		return self.get("before")

	def set(self, key, value):
		self[key] = value

	def append(self, key, row):
		self.setdefault(key, []).append(_dict(row))


def _row(**kw):
	base = {"item_code": "X", "supplier": None, "cost_center": P1, "qty": 2, "amount": 1000, "sas_price_supplier": 10, "sas_price_currency": "UAH"}
	base.update(kw)
	return _dict(base)


def _order(rows, **kw):
	base = {"transaction_date": DATE, "cost_center": P1, "sas_payment_method": d.PAY_PP, "items": rows}
	base.update(kw)
	return FakeOrder(base)


def _by_component(lines):
	return {c: a for _r, c, a, _t in lines}


class TestCostRules(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)  # тестові правила не лишаються в базі й не впливають на сусідні тести
		self.tag = "T" + frappe.generate_hash(length=5)

	def _rule(self, component=None, **kw):
		values = {
			"doctype": "SAS Cost Rule", "component": component or f"Тест {self.tag}", "valid_from": "2026-01-01",
			"scope_type": "Усі", "mode": "Формула", "formula": "1", "priority": 55,
		}
		values.update(kw)
		return frappe.get_doc(values).insert(ignore_permissions=True)

	def _costs(self, row, **order_kw):
		return _by_component(cr.row_costs(_order([row], **order_kw), row, DATE))

	# --- формули ---

	def test_formula_check(self):
		cr.check_formula("ціна_входу * 0.02 + max(дод_витрати, 1)")
		for bad in ("purchase *", "unknown_var * 2", "__import__('os')", ""):
			with self.assertRaises(frappe.ValidationError, msg=bad):
				cr.check_formula(bad)

	def test_division_by_zero_is_zero(self):
		self.assertEqual(cr.evaluate("1 / сума_клієнта", {**cr.sample_vars(), "сума_клієнта": 0}), 0)

	def test_rule_with_bad_formula_is_not_saved(self):
		with self.assertRaises(frappe.ValidationError):
			self._rule(formula="nope + 1")

	# --- вибір правил ---

	def test_percent_rule_of_row_total(self):
		self._rule(mode="Відсоток від бази", pct=3, base=cr.BASE_SUM, formula=None)
		self.assertEqual(self._costs(_row())[f"Тест {self.tag}"], 30.0)

	def test_narrow_scope_overrides_wide_and_latest_date_wins(self):
		sup = frappe.get_all("Supplier", limit=1, pluck="name")[0]
		self._rule(formula="100")
		self._rule(formula="200", valid_from="2026-06-01")
		self.assertEqual(self._costs(_row())[f"Тест {self.tag}"], 200.0)
		self._rule(formula="300", valid_from="2026-02-01", scope_type="Постачальник", supplier=sup)
		self.assertEqual(self._costs(_row(supplier=sup))[f"Тест {self.tag}"], 300.0)
		self.assertEqual(self._costs(_row())[f"Тест {self.tag}"], 200.0)

	def test_future_and_disabled_rules_do_not_apply(self):
		self._rule(formula="5", valid_from="2027-01-01")
		self.assertNotIn(f"Тест {self.tag}", self._costs(_row()))
		self._rule(component=f"Вимк {self.tag}", formula="5", enabled=0)
		self.assertNotIn(f"Вимк {self.tag}", self._costs(_row()))

	def test_duplicate_rule_rejected(self):
		self._rule()
		with self.assertRaises(frappe.ValidationError):
			self._rule()

	def test_novapay_only_for_cash_on_delivery(self):
		self.assertEqual(self._costs(_row(sas_price_supplier=0))[MAIN], 0.0)
		self.assertEqual(self._costs(_row(sas_price_supplier=0), sas_payment_method=d.PAY_COD)[MAIN], 15.0)  # 1,5 % від 1000

	# --- основна формула «Витрати замовлення» ---

	def test_main_formula_sums_all_parts(self):
		row = _row(qty=6, sas_price_supplier=10, sas_delivery_amount=25, sas_extra_cost=5)
		self.assertEqual(self._costs(row)[MAIN], 90.0)  # 6 м × 10 + 25 + 5

	def test_saw_and_weld_are_separate_rows_with_same_costs_as_before(self):
		# R-49: полотно (штук × довжина = метри) і спайка (штук) — звичайні рядки; сума витрат та сама, що давала стара формула
		# (метраж × ціна_входу + спайка): 3 пили × 2 м × 2,33 € + 3 шви × 1,1 € за курсом 50
		saw = _row(qty=6, sas_price_supplier=2.33, sas_price_currency="EUR", sas_rate_manager=50, amount=0)
		weld = _row(item_code="Спайка звичайна", qty=3, sas_price_supplier=1.1, sas_price_currency="EUR", sas_rate_manager=50, amount=0)
		order = _order([saw, weld])
		cr.apply_costs(order)
		self.assertEqual(order.sas_cost_total, round(6 * 2.33 * 50 + 3 * 1.1 * 50, 2))  # 699 + 165 = 864

	def test_service_without_length_uses_quantity(self):
		self.assertEqual(self._costs(_row(qty=3, sas_price_supplier=10))[MAIN], 30.0)

	def test_foreign_currency_uses_manager_rate(self):
		row = _row(qty=3, sas_price_supplier=10, sas_price_currency="EUR", sas_rate_manager=50)
		self.assertEqual(self._costs(row)[MAIN], 1500.0)

	def test_supplier_commission_from_terms(self):
		terms = _dict(reserve_pct=2, vat_foreign_pct=0, vat_own_pct=0, vat_own_mode=None)
		with patch.object(cr, "_terms", return_value=terms):
			self.assertEqual(self._costs(_row(supplier="S", sas_price_supplier=0))[MAIN], 20.0)  # 2 % від 1000

	# --- ПДВ ---

	def _vat(self, mode, pct=20, method=d.PAY_VAT, cost=800):
		terms = _dict(reserve_pct=0, vat_foreign_pct=0, vat_own_pct=pct, vat_own_mode=mode)
		row = _row(supplier="S", amount=1000, sas_price_supplier=cost / 2, qty=2)
		with patch.object(cr, "_terms", return_value=terms):
			return self._costs(row, sas_payment_method=method)

	def test_vat_own_modes(self):
		# S = 1000, собівартість 800, p = 20 %
		self.assertEqual(self._vat("знімає % від суми клієнта")[MAIN], 1000.0)  # 800 + 200
		self.assertEqual(self._vat("зараховує % від суми клієнта як прибуток")[MAIN], 800.0)  # витрати = (1 − 20 %) × S
		self.assertEqual(self._vat("зменшує чистий прибуток на %")[MAIN], 840.0)  # 800 + 20 % × (1000 − 800)

	def test_primary_2_has_same_formula_as_primary_1(self):
		f = lambda cc: frappe.db.get_value("SAS Cost Rule", {"component": MAIN, "direction": cc}, "formula")
		self.assertTrue(f(P2))
		self.assertEqual(f(P2), f(P1))

	def test_primary_2_allteh_own_vat_credits_percent_as_profit(self):
		# Аллтех приймає ПДВ за свій товар і зараховує 15 % від суми клієнта як прибуток: витрати = 85 % суми (як «пдв: 85 % вартості»)
		terms = _dict(reserve_pct=0.5, vat_foreign_pct=3, vat_own_pct=15, vat_own_mode="зараховує % від суми клієнта як прибуток")
		row = _row(supplier="Аллтех", cost_center=P2, amount=1000, sas_price_supplier=300, qty=2, sas_delivery_amount=50)
		with patch.object(cr, "_terms", return_value=terms):
			costs = self._costs(row, cost_center=P2, sas_payment_method=d.PAY_VAT)
		self.assertEqual(costs[MAIN], 850.0)

	def test_primary_2_without_vat_has_normal_costs(self):
		terms = _dict(reserve_pct=0.5, vat_foreign_pct=3, vat_own_pct=15, vat_own_mode="зараховує % від суми клієнта як прибуток")
		row = _row(supplier="Аллтех", cost_center=P2, amount=1000, sas_price_supplier=300, qty=2, sas_delivery_amount=50)
		with patch.object(cr, "_terms", return_value=terms):
			costs = self._costs(row, cost_center=P2, sas_payment_method=d.PAY_PP)
		self.assertEqual(costs[MAIN], 655.0)  # 600 + 50 + 0,5 % × 1000

	def test_vat_own_only_with_vat_method(self):
		self.assertEqual(self._vat("знімає % від суми клієнта", method=d.PAY_PP)[MAIN], 800.0)

	def test_vat_helper(self):
		with patch.object(cr, "_helper_pct", return_value=0.07):
			self.assertEqual(self._costs(_row(sas_price_supplier=0), sas_payment_method=d.PAY_VAT_OMIKS)[MAIN], 70.0)
		self.assertEqual(self._costs(_row(sas_price_supplier=0))[MAIN], 0.0)

	# --- замовлення ---

	def test_apply_costs_totals_and_lines(self):
		row = _row(qty=2, sas_price_supplier=100, amount=1000, sas_delivery_amount=50)
		order = _order([row], sas_manager=None, sas_sales_source="База")
		cr.apply_costs(order)
		self.assertEqual(order.sas_cost_total, 250.0)  # 200 закупівля + 50 доставка
		self.assertEqual(order.sas_profit, 750.0)
		self.assertEqual(order.sas_margin, 75.0)
		self.assertEqual([l.component for l in order.sas_cost_lines if l.amount], [MAIN])
		self.assertTrue(all(l.rule for l in order.sas_cost_lines))

	def test_fixed_history_is_not_recalculated(self):
		order = _order([_row()], sas_cost_fixed=1, sas_cost_total=123)
		cr.apply_costs(order)
		self.assertEqual(order.sas_cost_total, 123)

	def test_paid_order_is_not_recalculated(self):
		order = _order([_row()], sas_cost_total=123)
		order.before = _dict(sas_payment_status=d.PAY_STATUS_PAID)
		cr.apply_costs(order)
		self.assertEqual(order.sas_cost_total, 123)

	def test_salary_percent_by_channel(self):
		with patch("sas_sales_access.salary.salary_percent", side_effect=lambda u, cc, ch, dt: 40 if ch == "База" else 20):
			order = _order([_row()], sas_manager="u@x", sas_sales_source="База")
			cr.apply_costs(order)
			self.assertEqual(order.sas_salary_percent, 40)
			order = _order([_row()], sas_manager="u@x", sas_sales_source="Google")
			cr.apply_costs(order)
			self.assertEqual(order.sas_salary_percent, 20)

	def test_seeded_rules_exist(self):
		for component in (MAIN,):
			self.assertTrue(frappe.db.exists("SAS Cost Rule", {"component": component}), component)

	def test_explain_shows_formula_and_values(self):
		text = cr.explain("к_сть * ціна_входу", {**cr.sample_vars(), "к_сть": 3, "ціна_входу": 2.5})
		self.assertIn("к_сть * ціна_входу", text)
		self.assertIn("к_сть = 3", text)
		self.assertIn("ціна_входу = 2.5", text)

	def test_cost_lines_explain_how(self):
		order = _order([_row(qty=2, sas_price_supplier=100)])
		cr.apply_costs(order)
		line = next(l for l in order.sas_cost_lines if l.component == MAIN)
		self.assertIn("ціна_входу = 100", line.formula_text)

	def test_describe_formulas_lists_rules_in_order(self):
		self._rule(formula="1", priority=5)
		rows = cr.describe_formulas()
		self.assertEqual(rows[0]["component"], f"Тест {self.tag}")
		self.assertEqual([r["priority"] for r in rows], sorted(r["priority"] for r in rows))

