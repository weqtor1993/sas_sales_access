"""TZ-07 T4.2/T4.3 (R-44): правила витрат, розрахунок рядка і замовлення."""

from unittest.mock import patch

import frappe
from frappe import _dict
from frappe.tests import IntegrationTestCase

from sas_sales_access import cost_rules as cr
from sas_sales_access import dictionaries as d
from sas_sales_access.patches.v0_1 import seed_cost_rules as cr_seed

DATE = "2026-12-22"
POS, COMM, VAT = "Витрати замовлення", "Комісії", "ПДВ"  # POS — єдине правило Первинки-1 (R-61)
P2 = frappe.db.get_value("Cost Center", {"cost_center_name": ["like", "%Первинка-2%"]}, "name")
P1 = frappe.db.get_value("Cost Center", {"cost_center_name": ["like", "%Первинка-1%"]}, "name")
SEC_CC = frappe.db.get_value("Cost Center", {"cost_center_name": ["like", "%Вторинка%"]}, "name")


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
		"""Усі складові замовлення з одного рядка: позиція, потім замовлення (як apply_costs)."""
		order = _order([row], **order_kw)
		lines = cr.row_costs(order, row, DATE)
		rows_cost = sum(a for _r, _c, a, _t in lines)
		lines += cr.order_costs(order, DATE, row.get("amount") or 0, rows_cost)
		return _by_component(lines)

	def _sum(self, row, **order_kw):
		return round(sum(self._costs(row, **order_kw).values()), 2)

	# --- формули ---

	def test_formula_check(self):
		cr.check_formula("ціна_входу * 0.02 + max(доставка, 1)")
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
		self.assertEqual(self._sum(_row(sas_price_supplier=0)), 0.0)
		self.assertEqual(self._sum(_row(sas_price_supplier=0), sas_payment_method=d.PAY_COD), 15.0)  # 1,5 % від 1000

	# --- основна формула «Витрати замовлення» ---

	def test_main_formula_sums_all_parts(self):
		row = _row(qty=6, sas_price_supplier=10, sas_delivery_amount=30)
		self.assertEqual(self._sum(row), 90.0)  # 6 м × 10 + доставка 30

	def test_saw_and_weld_are_separate_rows_with_same_costs_as_before(self):
		# R-49: полотно (штук × довжина = метри) і спайка (штук) — звичайні рядки; сума витрат та сама, що давала стара формула
		# (метраж × ціна_входу + спайка): 3 пили × 2 м × 2,33 € + 3 шви × 1,1 € за курсом 50
		saw = _row(qty=6, sas_price_supplier=2.33, sas_price_currency="EUR", sas_rate_manager=50, amount=0)
		weld = _row(item_code="Спайка звичайна", qty=3, sas_price_supplier=1.1, sas_price_currency="EUR", sas_rate_manager=50, amount=0)
		order = _order([saw, weld])
		cr.apply_costs(order)
		self.assertEqual(order.sas_cost_total, round(6 * 2.33 * 50 + 3 * 1.1 * 50, 2))  # 699 + 165 = 864

	def test_service_without_length_uses_quantity(self):
		self.assertEqual(self._sum(_row(qty=3, sas_price_supplier=10)), 30.0)

	def test_foreign_currency_uses_manager_rate(self):
		row = _row(qty=3, sas_price_supplier=10, sas_price_currency="EUR", sas_rate_manager=50)
		self.assertEqual(self._sum(row), 1500.0)

	def test_supplier_commission_from_terms(self):
		terms = _dict(reserve_pct=2, vat_foreign_pct=0, vat_own_pct=0, vat_own_mode=None)
		with patch.object(cr, "_terms", return_value=terms):
			# закупівля 2 × 100 = 200, комісія 2 % від закупівлі = 4 (доставка в базу не входить)
			self.assertEqual(self._sum(_row(supplier="S", sas_price_supplier=100)), 204.0)
			self.assertEqual(self._sum(_row(supplier="S", sas_price_supplier=100, sas_delivery_amount=50)), 254.0)

	# --- ПДВ ---

	def _vat(self, mode, pct=20, method=d.PAY_VAT, cost=800):
		terms = _dict(reserve_pct=0, vat_foreign_pct=0, vat_own_pct=pct, vat_own_mode=mode)
		row = _row(supplier="S", amount=1000, sas_price_supplier=cost / 2, qty=2)
		with patch.object(cr, "_terms", return_value=terms):
			return self._sum(row, sas_payment_method=method)

	def test_vat_own_modes(self):
		# S = 1000, собівартість 800, p = 20 %
		self.assertEqual(self._vat("знімає % від суми клієнта"), 1000.0)  # 800 + 200
		self.assertEqual(self._vat("зараховує % від суми клієнта як прибуток"), 800.0)  # витрати = (1 − 20 %) × S
		self.assertEqual(self._vat("зменшує чистий прибуток на %"), 840.0)  # 800 + 20 % × (1000 − 800)

	def test_allteh_own_vat_credits_percent_as_profit(self):
		# Аллтех приймає ПДВ за свій товар і зараховує 15 % від суми клієнта як прибуток: витрати = 85 % суми (як «пдв: 85 % вартості»)
		terms = _dict(reserve_pct=0.5, vat_foreign_pct=3, vat_own_pct=15, vat_own_mode="зараховує % від суми клієнта як прибуток")
		row = _row(supplier="Аллтех", cost_center=P1, amount=1000, sas_price_supplier=300, qty=2, sas_delivery_amount=50)
		with patch.object(cr, "_terms", return_value=terms):
			costs = self._sum(row, cost_center=P1, sas_payment_method=d.PAY_VAT)
		self.assertEqual(costs, 850.0)

	def test_without_vat_has_normal_costs(self):
		terms = _dict(reserve_pct=0.5, vat_foreign_pct=3, vat_own_pct=15, vat_own_mode="зараховує % від суми клієнта як прибуток")
		row = _row(supplier="Аллтех", cost_center=P1, amount=1000, sas_price_supplier=300, qty=2, sas_delivery_amount=50)
		with patch.object(cr, "_terms", return_value=terms):
			costs = self._sum(row, cost_center=P1, sas_payment_method=d.PAY_PP)
		self.assertEqual(costs, 653.0)  # 600 + 50 + 0,5 % × 600 (закупівля)

	def test_vat_own_only_with_vat_method(self):
		self.assertEqual(self._vat("знімає % від суми клієнта", method=d.PAY_PP), 800.0)

	def test_vat_helper(self):
		with patch.object(cr, "_helper_pct", return_value=0.07):
			self.assertEqual(self._sum(_row(sas_price_supplier=0), sas_payment_method=d.PAY_VAT_OMIKS), 70.0)
		self.assertEqual(self._sum(_row(sas_price_supplier=0)), 0.0)

	# --- замовлення ---

	def test_apply_costs_totals_and_lines(self):
		row = _row(qty=2, sas_price_supplier=100, amount=1000, sas_delivery_amount=50)
		order = _order([row], sas_manager=None, sas_sales_source="База")
		cr.apply_costs(order)
		self.assertEqual(order.sas_cost_total, 250.0)  # 200 закупівля + 50 доставка
		self.assertEqual(order.sas_profit, 750.0)
		self.assertEqual(order.sas_margin, 75.0)
		self.assertEqual([l.component for l in order.sas_cost_lines if l.amount], [POS])  # одне правило — один рядок на позицію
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

	def test_one_rule_for_all_directions(self):
		rules = frappe.get_all("SAS Cost Rule", filters={"scope_type": "Усі"}, fields=["component", "level", "scope_type", "direction", "supplier", "formula"])
		self.assertEqual(len(rules), 1)
		rule = rules[0]
		self.assertEqual((rule.component, rule.level, rule.scope_type), (POS, "Позиція", "Усі"))
		self.assertFalse(rule.direction or rule.supplier)
		for part in ("к_сть", "ціна_входу", "курс_входу", "доставка", "комісія_новапей", "комісія_постачальника", "витрати_на_пдв"):
			self.assertIn(part, rule.formula)

	def test_new_direction_gets_the_same_formula(self):
		self.assertEqual(self._sum(_row(cost_center="Новий напрямок", qty=2, sas_price_supplier=100), cost_center="Новий напрямок"), 200.0)

	def test_supplier_rule_with_same_component_overrides_general_one(self):
		# так працюватиме формула постачальника (Кьоніг): та сама складова — замінює, а не додається
		sup = frappe.get_all("Supplier", limit=1, pluck="name")[0]
		frappe.get_doc({"doctype": "SAS Cost Rule", "component": POS, "level": "Позиція", "valid_from": "2020-01-01", "scope_type": "Постачальник",
			"supplier": sup, "mode": "Формула", "formula": "к_сть * ціна_входу * 2", "priority": 10}).insert(ignore_permissions=True)
		self.assertEqual(self._sum(_row(supplier=sup, qty=2, sas_price_supplier=100)), 400.0)
		self.assertEqual(self._sum(_row(qty=2, sas_price_supplier=100)), 200.0)

	def test_primary_2_costs_equal_primary_1(self):
		kw = dict(qty=6, sas_price_supplier=10, sas_delivery_amount=30)
		self.assertEqual(self._sum(_row(cost_center=P2, **kw), cost_center=P2), self._sum(_row(**kw)))
		self.assertEqual(self._sum(_row(cost_center=P2, **kw), cost_center=P2), 90.0)

	def test_secondary_costs_equal_primary_1(self):
		kw = dict(qty=3, sas_price_supplier=100, sas_delivery_amount=30)
		self.assertEqual(self._sum(_row(cost_center=SEC_CC, **kw), cost_center=SEC_CC), self._sum(_row(**kw)))
		self.assertEqual(self._sum(_row(cost_center=SEC_CC, **kw), cost_center=SEC_CC), 330.0)

	def test_secondary_price_in_euro_uses_manager_rate(self):
		row = _row(cost_center=SEC_CC, qty=2, sas_price_supplier=10, sas_price_currency="EUR", sas_rate_manager=50)
		self.assertEqual(self._sum(row, cost_center=SEC_CC), 1000.0)

	# --- ціна для клієнта (R-53) ---

	def test_client_rate_is_price_times_client_rate_and_manual_is_kept(self):
		price = _dict(sas_rrp=2, sas_rrp_currency="EUR", currency="EUR")
		row = _row(amount=0, sas_rate_client=50, qty=3, supplier="S")
		order = _order([row])
		with patch.object(cr, "_price_for", return_value=price):
			cr.fill_client_prices(order)
			self.assertEqual((row.sas_price_client, row.sas_price_client_currency, row.rate), (2, "EUR", 100.0))
			row.sas_rate_client = 40  # автоціна оновлюється за новим курсом
			cr.fill_client_prices(order)
			self.assertEqual(row.rate, 80.0)
			row.rate = 123  # ручна ціна не перезаписується
			cr.fill_client_prices(order)
			self.assertEqual(row.rate, 123)

	def test_uah_client_price_is_not_multiplied_by_rate(self):
		row = _row(amount=0, sas_rate_client=50, sas_price_client=70, sas_price_client_currency="UAH")
		cr.fill_client_prices(_order([row]))
		self.assertEqual(row.rate, 70.0)

	def test_row_cost_profit_margin(self):
		row = _row(qty=2, sas_price_supplier=100, amount=1000)
		cr.apply_costs(_order([row]))
		self.assertEqual((row.sas_row_cost, row.sas_row_profit, row.sas_row_margin), (200.0, 800.0, 80.0))

	# --- два рівні (R-51) ---

	def test_order_level_rule_counts_once_per_order_not_per_row(self):
		# max(5 грн; 1,5 % від суми замовлення) — один раз на замовлення з 4 позицій
		self._rule(level="Замовлення", formula="max(5, 0.015 * сума_замовлення)")
		rows = [_row(amount=100, qty=1, sas_price_supplier=0) for _ in range(4)]
		order = _order(rows)
		cr.apply_costs(order)
		lines = [l for l in order.sas_cost_lines if l.component == f"Тест {self.tag}"]
		self.assertEqual(len(lines), 1)
		self.assertEqual(lines[0].amount, 6.0)  # 1,5 % від 400 = 6 > 5
		self.assertFalse(lines[0].item_code)
		rows = [_row(amount=10, qty=1, sas_price_supplier=0) for _ in range(4)]
		order = _order(rows)
		cr.apply_costs(order)
		self.assertEqual([l.amount for l in order.sas_cost_lines if l.component == f"Тест {self.tag}"], [5.0])

	def test_row_rule_counts_per_row(self):
		self._rule(formula="5")
		order = _order([_row(), _row(), _row()])
		cr.apply_costs(order)
		self.assertEqual(len([l for l in order.sas_cost_lines if l.component == f"Тест {self.tag}"]), 3)

	def test_order_variables_not_allowed_in_row_rule_and_vice_versa(self):
		with self.assertRaises(frappe.ValidationError):
			self._rule(formula="сума_замовлення * 2")  # рівень «Позиція»
		with self.assertRaises(frappe.ValidationError):
			self._rule(level="Замовлення", formula="к_сть * 2")

	def test_disabled_order_rule_does_not_apply(self):
		self._rule(level="Замовлення", formula="7", enabled=0)
		order = _order([_row()])
		cr.apply_costs(order)
		self.assertNotIn(f"Тест {self.tag}", [l.component for l in order.sas_cost_lines])

	def test_loss_warning_is_per_order(self):
		with patch.object(frappe, "msgprint") as msg:
			order = _order([_row(qty=1, sas_price_supplier=2000, amount=1000)])
			cr.apply_costs(order)
		self.assertTrue(msg.called)
		self.assertLess(order.sas_profit, 0)

	def test_describe_formulas_has_both_levels(self):
		self._rule(level="Замовлення", formula="1")
		levels = {r["level"] for r in cr.describe_formulas(cost_center=P1)}
		self.assertEqual(levels, {"Позиція", "Замовлення"})

	def test_explain_shows_formula_and_values(self):
		text = cr.explain("к_сть * ціна_входу", {**cr.sample_vars(), "к_сть": 3, "ціна_входу": 2.5})
		self.assertIn("к_сть * ціна_входу", text)
		self.assertIn("к_сть = 3", text)
		self.assertIn("ціна_входу = 2.5", text)

	def test_cost_lines_explain_how(self):
		order = _order([_row(qty=2, sas_price_supplier=100)])
		cr.apply_costs(order)
		line = next(l for l in order.sas_cost_lines if l.component == POS)
		self.assertIn("ціна_входу = 100", line.formula_text)

	def test_describe_formulas_lists_rules_in_order(self):
		self._rule(formula="1", priority=5)
		rows = cr.describe_formulas()
		self.assertEqual(rows[0]["component"], f"Тест {self.tag}")
		self.assertEqual([r["priority"] for r in rows], sorted(r["priority"] for r in rows))



class TestPrimary1SingleRule(IntegrationTestCase):
	"""R-61: одне правило Первинки-1 з усім (закупівля, доставка, NovaPay, закладений %, ПДВ) на позицію."""

	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)

	def _sum(self, row, terms=None, **order_kw):
		order = _order([row], **order_kw)
		with patch.object(cr, "_terms", return_value=terms or _dict(reserve_pct=0, vat_foreign_pct=0, vat_own_pct=0, vat_own_mode=None)):
			return round(sum(a for _r, _c, a, _t in cr.row_costs(order, row, DATE)), 2)

	def test_row_variables_have_ready_made_commissions_and_vat(self):
		for name in ("комісія_новапей", "комісія_постачальника", "витрати_на_пдв"):
			self.assertIn(name, cr.ROW_VARIABLES)
		for gone in ("курс_менеджера", "витрати_до_цього", "новапей_відсоток", "з_пдв(база)"):
			self.assertNotIn(gone, cr.ROW_VARIABLES)
		cr.check_formula("комісія_новапей + комісія_постачальника + витрати_на_пдв", "Позиція")

	def test_everything_in_one_rule(self):
		# 6 м × 10 = 60 + доставка 30 = 90; закладений 0,5 % від закупівлі 60 = 0,3; PP — без NovaPay і ПДВ
		row = _row(qty=6, sas_price_supplier=10, sas_delivery_amount=30, amount=1000)
		terms = _dict(reserve_pct=0.5, vat_foreign_pct=0, vat_own_pct=0, vat_own_mode=None)
		self.assertEqual(self._sum(row, terms), 90.3)

	def test_novapay_cash_on_delivery_uses_dated_rate(self):
		frappe.db.delete("SAS NovaPay Terms")
		frappe.get_doc({"doctype": "SAS NovaPay Terms", "valid_from": "2020-01-01", "pct": 2}).insert(ignore_permissions=True)
		row = _row(qty=1, sas_price_supplier=0, amount=1000)
		self.assertEqual(self._sum(row, sas_payment_method=d.PAY_COD), 20.0)
		self.assertEqual(self._sum(row), 0.0)

	def test_helper_vat_is_added_on_top_of_all_costs(self):
		row = _row(qty=1, sas_price_supplier=100, amount=1000)
		with patch.object(cr, "_helper_pct", return_value=0.07):
			self.assertEqual(self._sum(row, sas_payment_method=d.PAY_VAT_OMIKS), 170.0)  # 100 + 7 % × 1000

	def test_explain_names_the_vat_variable(self):
		row = _row(qty=1, sas_price_supplier=100, amount=1000)
		order = _order([row])
		lines = cr.row_costs(order, row, DATE)
		self.assertEqual(len(lines), 1)
		self.assertIn("витрати_на_пдв", lines[0][3])

	def test_vat_variable_includes_commissions_in_base(self):
		# режим «зараховує % як прибуток»: витрати = (1 − 15 %) × сума клієнта, незалежно від решти складових
		terms = _dict(reserve_pct=0.5, vat_foreign_pct=0, vat_own_pct=15, vat_own_mode="зараховує % від суми клієнта як прибуток")
		row = _row(qty=2, sas_price_supplier=300, amount=1000, sas_delivery_amount=50)
		self.assertEqual(self._sum(row, terms, sas_payment_method=d.PAY_VAT), 850.0)

	def test_ready_made_amounts_are_in_money(self):
		row = _row(qty=1, sas_price_supplier=500, amount=1000)
		terms = _dict(reserve_pct=2, vat_foreign_pct=0, vat_own_pct=0, vat_own_mode=None)
		with patch.object(cr, "_terms", return_value=terms):
			vals = cr.row_variables(_order([row], sas_payment_method=d.PAY_COD), row, DATE)
		self.assertEqual(vals["комісія_постачальника"], 10.0)  # 2 % від закупівлі 500, не від суми клієнта 1000
		self.assertEqual(vals["комісія_новапей"], 15.0)  # 1,5 % від 1000 (довідник «Умови NovaPay»)
		self.assertEqual(vals["витрати_на_пдв"], 0.0)


class TestKonigRule(IntegrationTestCase):
	"""T4.3а: правило постачальника Кьоніг перекриває загальне — закупівля в доларах, комісія переказу в закладеному %."""

	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)
		from sas_sales_access.patches.v0_1.cost_rules_konig import find_konig

		self.konig = find_konig()
		if not self.konig:
			self.skipTest("на стенді немає постачальника Кьоніг")

	def _sum(self, row, **order_kw):
		order = _order([row], **order_kw)
		terms = _dict(reserve_pct=4.5, vat_foreign_pct=0, vat_own_pct=0, vat_own_mode=None)
		with patch.object(cr, "_terms", return_value=terms), patch("sas_sales_access.rates.resolve", return_value={"manager": 44}):
			return round(sum(a for _r, _c, a, _t in cr.row_costs(order, row, DATE)), 2)

	def test_rule_exists_for_konig_only(self):
		self.assertTrue(frappe.db.exists("SAS Cost Rule", {"component": POS, "scope_type": "Постачальник", "supplier": self.konig}))
		self.assertEqual(frappe.db.count("SAS Cost Rule", {"scope_type": "Усі"}), 1)

	def test_purchase_in_dollars_with_transfer_commission(self):
		# 2 × 10 € × 1,2 × 44 = 1056; комісія 4,5 % від закупівлі = 47,52; доставка 50
		row = _row(supplier=self.konig, qty=2, sas_price_supplier=10, sas_price_currency="EUR", sas_rate_manager=50, sas_delivery_amount=50)
		self.assertEqual(self._sum(row, sas_eur_usd=1.2), 1153.52)

	def test_without_coefficient_falls_back_to_euro_rate(self):
		# 2 × 10 € × 50 = 1000; 4,5 % = 45; доставка 50
		row = _row(supplier=self.konig, qty=2, sas_price_supplier=10, sas_price_currency="EUR", sas_rate_manager=50, sas_delivery_amount=50)
		self.assertEqual(self._sum(row), 1095.0)
