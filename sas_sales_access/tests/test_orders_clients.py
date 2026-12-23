"""TZ-07 T5.2: зіставлення клієнтів замовлень з ERP."""

from frappe.tests import IntegrationTestCase

from sas_sales_access import orders_clients as oc

BY_NAME = {oc.norm("Калічка Микола Іванович"): {"3162"}, oc.norm("Іванов Іван"): {"1", "2"}}
BY_PHONE = {"676721256": {"3162"}, "505968281": {"77"}, "111111111": {"1", "2"}, "222222222": {"9"}}


class TestClassify(IntegrationTestCase):
	def test_normalization(self):
		self.assertEqual(oc.norm("  Ковалёв  Валерій-Іванович "), "ковалев валерій іванович")
		self.assertEqual(oc.phone_key("+38 (067) 672-12-56"), "676721256")
		self.assertEqual(oc.phone_key("12345"), "")

	def test_confident_by_name_without_phone_hit(self):
		self.assertEqual(oc.classify("калічка  Микола Іванович", "", BY_NAME, BY_PHONE), ("confident", ["3162"]))

	def test_confident_when_phone_agrees(self):
		self.assertEqual(oc.classify("Калічка Микола Іванович", "380676721256", BY_NAME, BY_PHONE)[0], "confident")

	def test_name_and_phone_to_different_clients_is_conflict(self):
		self.assertEqual(oc.classify("Калічка Микола Іванович", "0505968281", BY_NAME, BY_PHONE)[0], "conflict")

	def test_phone_only(self):
		self.assertEqual(oc.classify("Інший Клієнт", "0505968281", BY_NAME, BY_PHONE), ("phone_only", ["77"]))

	def test_ambiguous_name_resolved_by_phone(self):
		self.assertEqual(oc.classify("Іванов Іван", "0111111111", BY_NAME, {"111111111": {"1"}}), ("confident", ["1"]))
		self.assertEqual(oc.classify("Іванов Іван", "", BY_NAME, BY_PHONE)[0], "ambiguous")

	def test_not_found(self):
		self.assertEqual(oc.classify("Невідомий", "", BY_NAME, BY_PHONE), ("none", []))

	def test_cell_id_has_no_decimal_tail(self):
		self.assertEqual(oc.cell_id(3162.0), "3162")
