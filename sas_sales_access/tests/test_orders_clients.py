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


class TestFuzzy(IntegrationTestCase):
	def setUp(self):
		self.customers = {"1": "Михаил Михайленко", "2": "Абрамов Олег", "3": "ТОВ КРУГ ЕКСПЕДІШН ТРАКС", "4": "Лід"}
		self.aliases = {k: [(oc.name_tokens(v), v)] for k, v in self.customers.items()}
		self.prefix = {}
		for cid, items in self.aliases.items():
			for tokens, _ in items:
				for t in tokens:
					self.prefix.setdefault(oc._prefix(t), set()).add(cid)

	def find(self, name, phone="", by_phone=None, tail=None):
		return oc.fuzzy_candidates([(1.0, name)], phone, self.aliases, self.prefix, by_phone or {}, tail or {})

	def test_tokens_drop_legal_forms_and_unify_letters(self):
		self.assertEqual(oc.name_tokens("ТОВ «Круг»"), ["круг"])
		self.assertEqual(oc.name_tokens("Ковалёв"), oc.name_tokens("Ковалев"))

	def test_word_order_and_spelling_variants(self):
		self.assertEqual(self.find("Михайленко Михайло")[0][0], "1")
		self.assertEqual(self.find("Абрамоч Олег")[0][0], "2")

	def test_unrelated_name_gives_nothing(self):
		self.assertEqual(self.find("Зубрицький Геннадій"), [])

	def test_phone_adds_confidence_and_tail_is_weaker(self):
		c = self.find("Михайленко Михайло", "0501112233", {"501112233": {"1"}})
		self.assertGreater(c[0][1], 0.9)
		self.assertIn("телефон збігається", c[0][2])
		t = self.find("Хтось", "0501112233", {}, {"1112233": {"4"}})
		self.assertEqual(t[0][0], "4")
		self.assertLess(t[0][1], 0.7)

	def test_same_first_name_and_patronymic_but_other_surname_is_rejected(self):
		self.customers["5"] = "Боднарук Тарас Васильович"
		self.aliases["5"] = [(oc.name_tokens(self.customers["5"]), self.customers["5"])]
		for t in self.aliases["5"][0][0]:
			self.prefix.setdefault(oc._prefix(t), set()).add("5")
		self.assertEqual(self.find("Морозов Тарас Васильович"), [])


class TestPlaceholderCell(IntegrationTestCase):
	def test_template_formula_is_placeholder_other_formula_is_not(self):
		self.assertTrue(oc.is_placeholder_cell("ЗАПОВНИТИ", '=if(istext(B1085);"ЗАПОВНИТИ";)'))
		self.assertTrue(oc.is_placeholder_cell("ЗАПОВНИТИ", ""))
		self.assertFalse(oc.is_placeholder_cell("ЗАПОВНИТИ", "=VLOOKUP(B2;Sheet2!A:B;2;0)"))
		self.assertFalse(oc.is_placeholder_cell("3162", ""))
