"""TZ-07 T5.3б: конвертер «Замовлення» → «замовлення_erp» (синтетичні дані)."""

from datetime import date

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import orders_convert as c
from sas_sales_access import orders_sync as o

HEADER = ["дата", "рк", "LTV", "id клієнта", "піб", "товар", "довжина пили", "к-сть", "швидше замовлення", "ціна\nклієнт",
	"ціна\nдилер", "52,50", "52,50", "вибір: зварка", "ціна: зварка", "коробка", "доставка", "аванс", "вартість замовлення",
	"витрати", "дохід", "%", "оплата з-п", "менеджер", "оплата доставки", "статус оплати", "статус доставки", "документи",
	"чек", "склад", "вибрі пошти", "телефон", "нас. пункт", "область", "відділення", "піб отримувача", "номер ТТН"]


def raw(**kw):
	row = {h: "" for h in HEADER}
	names = {"receipt": "чек", "date": "дата", "customer": "id клієнта", "item": "товар", "length": "довжина пили", "qty": "к-сть", "choice": "вибір: зварка",
		"weld": "ціна: зварка", "delivery": "доставка", "amount": "вартість замовлення", "cost": "витрати", "profit": "дохід",
		"supplier": "склад", "manager": "менеджер", "ttn": "номер ТТН", "price": "ціна\nклієнт"}
	base = {"date": "03.01.2017", "customer": "243", "item": "Armoth PREMIUM 50X1,0", "length": 5.15, "qty": 2, "amount": 1037, "cost": 810,
		"profit": 227, "supplier": "омікс", "manager": "Олександр", "price": "знято"}
	base.update(kw)
	for k, v in base.items():
		row[names[k]] = v
	return [row[h] for h in HEADER]


def convert(rows, prefix="P1"):
	index = c.map_header(HEADER)
	parsed = [(n, c.parse_source_row(r, index)) for n, r in enumerate(rows, start=2)]
	return c.convert_rows(parsed, prefix, "8498")


def cols():
	return [col[0] for col in o.columns_for("пили")]


def line(rows, i):
	return dict(zip(cols(), rows[i]))


class TestConvertParsing(IntegrationTestCase):
	def test_number_and_date_parsing(self):
		self.assertEqual(c.to_number("1\xa0037 грн. "), 1037.0)
		self.assertEqual(c.to_number("5,15 м"), 5.15)
		self.assertEqual(c.to_number("2 шт"), 2.0)
		self.assertIsNone(c.to_number("знято"))
		self.assertIsNone(c.to_number("#REF!"))
		self.assertEqual(c.to_date("03.01.2017"), date(2017, 1, 3))
		self.assertEqual(c.to_date(42738), date(2017, 1, 3))  # серійне число Google
		self.assertIsNone(c.to_date("2024 рік"))

	def test_header_is_strict(self):
		with self.assertRaises(frappe.ValidationError):
			c.map_header(["дата", "товар"])

	def test_rates_are_taken_by_position(self):
		index = c.map_header(HEADER)
		self.assertEqual((index["rate_client"], index["rate_manager"]), (11, 12))


class TestConvertRows(IntegrationTestCase):
	def test_first_order_no_weld_data_one_line_money_exact(self):
		rows, report, _ = convert([raw()])
		self.assertEqual(len(rows), 1)
		saw = line(rows, 0)
		self.assertEqual(saw["name"], "P1-20170103-001")
		self.assertEqual((saw["saw_length"], saw["qty"], saw["amount"], saw["cost"]), (5.15, 2, 1037.0, 810.0))
		self.assertEqual(saw["price_client"], "")  # цін за одиницю не пишемо
		self.assertIn("даних про зварку немає", saw["result"])
		self.assertEqual(report["lines"], 1)

	def test_weld_becomes_separate_line_and_sum_is_exact(self):
		rows, report, _ = convert([raw(date="12.01.2023", choice=True, weld=100, amount=1506, cost=1145, profit=361, qty=2)])
		self.assertEqual(len(rows), 2)
		saw, weld = line(rows, 0), line(rows, 1)
		self.assertEqual((weld["item"], weld["qty"], weld["amount"]), ("Спайка звичайна", 2, 100.0))
		self.assertEqual(saw["amount"] + weld["amount"], 1506.0)
		self.assertEqual(saw["cost"] + weld["cost"], 1145.0)
		self.assertEqual(report["weld_lines"], 1)

	def test_weld_chosen_without_price_is_zero_line(self):
		rows, _, _ = convert([raw(date="12.01.2023", choice=True, weld="", amount=500, cost=400, profit=100)])
		self.assertEqual(len(rows), 2)
		self.assertEqual(line(rows, 1)["amount"], 0.0)
		self.assertEqual(line(rows, 0)["amount"], 500.0)

	def test_weld_clamped_by_order_amount(self):
		rows, _, _ = convert([raw(date="12.01.2023", choice=True, weld=100, amount=0, cost=0, profit=0)])
		self.assertEqual((line(rows, 0)["amount"], line(rows, 1)["amount"]), (0.0, 0.0))
		self.assertIn("зварку обмежено", line(rows, 0)["result"])

	def test_cost_is_amount_minus_profit_even_if_delivery_separate(self):
		# вартість 1037, витрати 810, дохід 122 (доставка 105 віднімалась окремо): прибуток 122 зберігається
		rows, report, _ = convert([raw(profit=122, delivery=105)])
		self.assertEqual(line(rows, 0)["cost"], 915.0)
		self.assertEqual(round(report["sum_profit"], 2), 122.0)
		self.assertNotIn("≠", line(rows, 0)["result"])  # розбіжність пояснює доставка — без примітки
		rows, _, _ = convert([raw(profit=100)])  # 1037−810−100: нічим не пояснюється
		self.assertIn("вартість−витрати≠дохід", line(rows, 0)["result"])

	def test_profit_missing_uses_cost(self):
		rows, _, _ = convert([raw(profit="")])
		self.assertEqual(line(rows, 0)["cost"], 810.0)

	def test_rows_without_money_are_transferred_as_zero(self):
		rows, report, _ = convert([raw(amount="", cost="", profit="")])
		saw = line(rows, 0)
		self.assertEqual((saw["amount"], saw["cost"]), (0.0, 0.0))
		self.assertEqual(report["rows_without_money"], 1)

	def test_same_client_same_day_is_one_order_numbering_per_day(self):
		rows, report, _ = convert([raw(customer="1"), raw(customer="2"), raw(customer="1", item="інша"), raw(date="04.01.2017", customer="1")])
		ids = [line(rows, i)["name"] for i in range(4)]
		self.assertEqual(ids, ["P1-20170103-001", "P1-20170103-001", "P1-20170103-002", "P1-20170104-001"])
		self.assertEqual(report["orders"], 3)

	def test_unknown_client_gets_placeholder_and_each_row_is_own_order(self):
		rows, report, _ = convert([raw(customer="невідомо"), raw(customer="невідомо"), raw(customer="")])
		self.assertEqual({line(rows, i)["customer_id"] for i in range(3)}, {"8498"})
		self.assertEqual(len({line(rows, i)["name"] for i in range(3)}), 3)
		self.assertEqual(report["unknown_customer_rows"], 3)

	def test_conflict_inside_order_is_reported_not_resolved(self):
		rows, report, _ = convert([raw(manager="Катя"), raw(manager="Надя")])
		self.assertEqual(len(report["conflicts"]), 1)
		self.assertEqual(report["conflicts"][0][1], "manager")
		self.assertEqual({line(rows, 0)["name"], line(rows, 1)["name"]}, {"P1-20170103-001"})

	def test_missing_qty_defaults_to_one_with_note(self):
		rows, _, _ = convert([raw(qty="", length="", item="Ремонт")])
		saw = line(rows, 0)
		self.assertEqual(saw["qty"], 1.0)
		self.assertIn("к-сть не вказана", saw["result"])

	def test_rows_without_date_are_skipped_and_counted(self):
		_, report, _ = convert([raw(date="2024 рік", amount=100)])
		self.assertEqual(report["rows_without_date"], 1)
		self.assertEqual(report["rows_without_date_with_money"], 1)
		self.assertEqual(report.get("lines"), 0)

	def test_ids_and_ttn_from_numeric_cells_have_no_decimal_tail(self):
		rows, _, _ = convert([raw(customer=243.0, ttn=20450124540412.0)])
		self.assertEqual((line(rows, 0)["customer_id"], line(rows, 0)["ttn"]), ("243", "20450124540412"))

	def test_empty_value_is_not_a_conflict_and_error_text_is_blank(self):
		rows, report, _ = convert([raw(ttn=""), raw(ttn="2045")])
		self.assertEqual(report["conflicts"], [])
		self.assertEqual(c._text("#N/A (Did not find value '' in VLOOKUP evaluation.)"), "")

	def test_group_is_split_by_ttn_receipt_and_supplier(self):
		rows, report, _ = convert([
			raw(customer="1", ttn="A1"), raw(customer="1", ttn="A2"),                 # різні ТТН → два замовлення
			raw(customer="2", supplier="омікс"), raw(customer="2", supplier="фесюк"),   # різні постачальники
			raw(customer="3", receipt="https://kasa/x"), raw(customer="3", receipt="https://kasa/y"),  # різні чеки
		])
		ids = [line(rows, i)["name"] for i in range(6)]
		self.assertEqual(len(set(ids)), 6)
		self.assertEqual(report["split_groups"], 3)
		self.assertEqual(report["conflicts"], [])  # після розділення конфліктів немає
		self.assertIn("розділено", line(rows, 0)["result"])

	def test_empty_ttn_row_stays_with_first_order_and_nonreceipt_values_do_not_split(self):
		rows, report, _ = convert([raw(customer="1", ttn=""), raw(customer="1", ttn="A1"), raw(customer="1", receipt="-"), raw(customer="1", receipt="IBAN")])
		self.assertEqual({line(rows, i)["name"] for i in range(4)}, {"P1-20170103-001"})
		self.assertEqual(report.get("split_groups", 0), 0)

	def test_profit_column_per_line(self):
		rows, _, _ = convert([raw(date="12.01.2023", choice=True, weld=100, amount=1506, cost=1145, profit=361)])
		self.assertEqual(line(rows, 0)["profit"] + line(rows, 1)["profit"], 361.0)
