"""Тести зіставлення адрес доставки з довідниками НП/УП (TZ-07, T5.3в). Чиста логіка, без Google і без БД."""

import unittest

from sas_sales_access import address_match as am

NP = [
	["Поштове відділення", "1", "Суми", "Сумська"], ["Поштове відділення", "2", "Суми", "Сумська"],
	["Поштомат", "48446", "Хмельницький", "Хмельницька"], ["Поштове відділення", "5", "Хмельницький", "Хмельницька"],
	["Поштове відділення", "1", "Косів", "Івано-Франківська"], ["Поштове відділення", "2", "Косів", "Івано-Франківська"],
	["Поштове відділення", "1", "Косів", "Тернопільська"],
	["Вантажне відділення", "1", "Берегомет", "Чернівецька"], ["Поштове відділення", "1", "Берегомет (Кіцманський р-н)", "Чернівецька"],
	["Поштове відділення", "1", "Кривий Ріг", "Дніпропетровська"], ["Поштове відділення", "3", "Кривий Ріг", "Дніпропетровська"],
	["Поштове відділення", "1", "Шептицький", "Львівська"], ["Поштове відділення", "1", "Старий Угринів", "Івано-Франківська"],
	["Поштове відділення", "1", "Львів", "Львівська"],
	["Поштове відділення", "1", "Баранівка", "Житомирська"], ["Поштове відділення", "1", "Охтирка", "Сумська"],
	["Поштове відділення", "1", "Борове (Лановецький р-н)", "Тернопільська"], ["Поштове відділення", "1", "Борове (Заліщицький р-н)", "Тернопільська"],
]
UP = [
	["12700", "Баранівка", "Житомирська", "Баранівський"], ["21032", "Вінниця", "Вінницька", "Вінницький"], ["99001", "Косів", "Чернівецька", "Вижницький"],
	["84500", "Старобільськ", "Луганська", "Старобільський"],
]


class TestAddressMatch(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.ref = am.Reference(NP, UP)

	def place(self, city, oblast="", dept=None):
		return am.resolve_place(self.ref, city, oblast, dept)

	def test_prefix_does_not_eat_first_letter(self):
		self.assertEqual(am.clean_city("Суми")[0], "Суми")
		self.assertEqual(am.clean_city("смт.Глибока")[0], "Глибока")
		self.assertEqual(am.clean_city("м. Луцьк, вул.Мамсурова 10д"), ("Луцьк", "вул.Мамсурова 10д", ""))
		self.assertEqual(am.clean_city("с Зелено")[0], "Зелено")

	def test_exact_city_fills_oblast(self):
		p = self.place("суми ")
		self.assertEqual((p.city, p.oblast, p.status), ("Суми", "Сумська", "виправлено"))

	def test_ok_when_already_clean(self):
		self.assertEqual(self.place("Суми", "Сумська").status, "ok")

	def test_russian_spelling_and_rename(self):
		self.assertEqual(self.place("Кривой Рог").city, "Кривий Ріг")
		p = self.place("Червоноград", "Львівська")
		self.assertEqual((p.city, p.oblast), ("Шептицький", "Львівська"))

	def test_oblast_typos(self):
		ob = lambda raw: am.parse_oblast(self.ref, raw)[0]
		self.assertEqual(ob("Франківська"), "Івано-Франківська")
		self.assertEqual(ob("львівська обл."), "Львівська")
		self.assertEqual(ob("Сумська область"), "Сумська")

	def test_swapped_city_and_oblast(self):
		p = self.place("Сумська", "Суми")
		self.assertEqual((p.city, p.oblast), ("Суми", "Сумська"))

	def test_ambiguous_city_needs_review(self):
		p = self.place("Косів")
		self.assertEqual(p.status, "перевірити")
		self.assertTrue(p.candidates)

	def test_ambiguous_city_resolved_by_oblast(self):
		self.assertEqual(self.place("Косів", "Тернопільська").oblast, "Тернопільська")

	def test_np_wins_over_up_village_with_same_name(self):
		p = self.place("Косів", "Івано-Франківська")
		self.assertEqual(p.source, "НП")

	def test_plain_name_preferred_over_district_variant(self):
		p = self.place("Берегомет", "Чернівецька")
		self.assertEqual((p.city, p.status), ("Берегомет", "ймовірно"))

	def test_unknown_city_not_guessed(self):
		p = self.place("Невідоме село", "Сумська")
		self.assertEqual(p.status, "перевірити")
		self.assertEqual(p.city, "")

	def test_city_only_in_up(self):
		p = self.place("Старобільськ", "Луганська")
		self.assertEqual((p.city, p.source, p.status), ("Старобільськ", "УП", "ймовірно"))

	def test_empty(self):
		self.assertEqual(self.place("", "").status, "порожньо")

	def test_dept_number_and_text(self):
		self.assertEqual(am.parse_dept(12.0).number, "12")
		d = am.parse_dept("№1: вул. Івана Франка, 76")
		self.assertEqual((d.number, d.hint), ("1", "вул. Івана Франка, 76"))
		self.assertEqual(am.parse_dept("поштомат 4923").point, am.POINT_POSTOMAT)
		self.assertEqual(am.parse_dept("поштомат 4923").number, "4923")

	def test_dept_markers(self):
		self.assertEqual(am.parse_dept("автобус").carrier, "Автобус")
		self.assertEqual(am.parse_dept("Інтайм №1").carrier, "Інтайм")
		self.assertEqual(am.parse_dept("на оміксі").carrier, "Омікс")
		d = am.parse_dept("УП 59126")
		self.assertEqual((d.carrier, d.number), ("Укрпошта", "59126"))
		self.assertEqual(am.parse_dept("адресна доставка: вул.Брацлавська,2").point, am.POINT_ADDRESS)

	def test_verify_dept(self):
		p = self.place("Суми", "Сумська")
		d = am.verify_dept(self.ref, p, am.parse_dept(2), "Нова Пошта")
		self.assertEqual((d.verified, d.point), ("так", am.POINT_BRANCH))
		d = am.verify_dept(self.ref, p, am.parse_dept(77), "Нова Пошта")
		self.assertEqual(d.verified, "ні")

	def test_verify_up_index(self):
		p = self.place("Вінниця")
		d = am.verify_dept(self.ref, p, am.parse_dept("УП 21032"), "")
		self.assertEqual(d.verified, "так")


if __name__ == "__main__":
	unittest.main()

class TestAddressCleanup(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.ref = am.Reference(NP, UP)

	def test_district_abbreviations_and_oblast_prefix(self):
		oblast, district, left = am.parse_oblast(self.ref, "житомир обл баранівськй рй")
		self.assertEqual((oblast, district, left), ("Житомирська", "Баранівський район", ""))
		self.assertEqual(am.parse_oblast(self.ref, "Рівенська обл Варашкий р")[:2], ("Рівненська", "Варашкий район"))
		self.assertEqual(am.parse_oblast(self.ref, "(Сумская обл.)")[0], "Сумська")
		self.assertEqual(am.parse_oblast(self.ref, "Івано Франківська косівський рй")[0], "Івано-Франківська")

	def test_prefix_removed_even_when_unresolved(self):
		p = am.resolve_place(self.ref, "м Бранівка", "житомир обл баранівськй рй", None)
		self.assertEqual(p.oblast, "Житомирська")
		self.assertEqual(p.district, "Баранівський район")
		self.assertEqual(p.city_clean, "Бранівка")
		p = am.resolve_place(self.ref, "с. Борове", "Тернопільська", None)
		self.assertEqual(p.city_clean, "Борове")

	def test_fuzzy_inside_known_oblast(self):
		p = am.resolve_place(self.ref, "Ахтирка", "Сумська", None)
		self.assertEqual((p.city, p.status), ("Охтирка", "ймовірно"))

	def test_district_in_city_cell(self):
		p = am.resolve_place(self.ref, "Борове заліщицький р-н", "Тернопільська", None)
		self.assertEqual((p.city, p.district), ("Борове", "Заліщицький район"))

	def test_district_only_gives_oblast_and_same_check(self):
		oblast, district, _ = am.parse_oblast(self.ref, "баранівський рй")
		self.assertEqual((oblast, district), ("Житомирська", "Баранівський район"))
		p = am.resolve_place(self.ref, "Борове Лановецький р-н", "Тернопільська", None)
		self.assertNotEqual(p.status, "ok")  # у комірці міста було зайве — треба переписати
		self.assertEqual(am.parse_oblast(self.ref, "Лушагська")[0], "Луганська")  # друкарська помилка в назві області

	def test_typo_in_known_oblast_and_same_name_villages(self):
		p = am.resolve_place(self.ref, "Охтирко", "Сумська", None)
		self.assertEqual((p.city, p.status), ("Охтирка", "ймовірно"))
		p = am.resolve_place(self.ref, "Борове", "Тернопільська", None)  # два Борове в області — береться будь-яке, не «перевірити»
		self.assertEqual((p.city, p.status), ("Борове", "ймовірно"))

