"""Тести правил імпорту адрес (T5.3г): збіг контактів, вибір «адекватнішого» імені, поля адреси. Без Google і без БД."""

import unittest

from sas_sales_access import address_import as ai


def C(name, first, last, phones, middle=""):
	return {"name": name, "first": first, "middle": middle, "last": last, "phones": phones}


class TestAddressImport(unittest.TestCase):
	def test_phones(self):
		self.assertEqual(ai.phones_of("380677828054"), ["+380677828054"])
		self.assertEqual(ai.phones_of("0677828054"), ["+380677828054"])
		self.assertEqual(ai.phones_of("3809567558062"), [])  # зайва цифра — некоректний номер

	def test_name_score_prefers_full_pib(self):
		self.assertGreater(ai.name_score("Коваль Тарас Іванович"), ai.name_score("Коваль Тарас"))
		self.assertGreater(ai.name_score("Коваль Тарас"), ai.name_score("Олександр (2)"))
		self.assertGreater(ai.name_score("Юрій Вікторович"), ai.name_score("ПрАТ Теофіпільський цукровий завод"))
		self.assertGreater(ai.name_score("Здойма Сергей Николайович"), ai.name_score("Здойма Сергей николайович"))

	def test_word_order_does_not_matter(self):
		self.assertEqual(ai.name_score("Тарас Іванович Коваль"), ai.name_score("Коваль Тарас Іванович"))
		cs = [C("1057-1", "Тарас", "Коваль", ["+380677828054"], "Іванович")]
		self.assertIsNone(ai.decide_recipient(cs, "Коваль Тарас Іванович", ["+380677828054"])["rename"])  # вдруге не переписуємо

	def test_split_pib(self):
		self.assertEqual(ai.split_pib("Стрільчук Сергій Федорович"), {"first_name": "Сергій", "middle_name": "Федорович", "last_name": "Стрільчук"})
		self.assertEqual(ai.split_pib("Коваль Іван")["last_name"], "Коваль")
		self.assertEqual(ai.split_pib("Тарас Іванович Коваль"), {"first_name": "Тарас", "middle_name": "Іванович", "last_name": "Коваль"})
		self.assertEqual(ai.split_pib(" Юрій Вікторович"), {"first_name": "Юрій", "middle_name": "Вікторович", "last_name": ""})
		self.assertEqual(ai.split_pib("Здойма Сергей николайович"), {"first_name": "Сергей", "middle_name": "Николайович", "last_name": "Здойма"})

	def test_phone_match_never_creates_duplicate(self):
		cs = [C("1057-1", "Іван", "Коваль", ["+380677828054"])]
		r = ai.decide_recipient(cs, "Коваль Тарас Іванович", ["+380677828054"])  # інша людина на тому ж номері — все одно без дубля
		self.assertEqual((r["action"], r["contact"]["name"]), ("reuse_phone", "1057-1"))
		self.assertEqual(r["rename"]["middle_name"], "Іванович")  # ім'я з таблиці повніше → оновлюємо автоматично

	def test_keep_better_existing_name(self):
		cs = [C("664-1", "Руслан", "Смичок", ["+380672600935"], "Валентинович")]
		self.assertIsNone(ai.decide_recipient(cs, "Смичок Руслан", ["+380672600935"])["rename"])

	def test_labels_and_org_names_replaced_by_structured_name(self):
		# мітка в дужках — стара домовленість для візуального розрізнення; для API потрібні окремі поля
		cs = [C("438-2", "Олександр (Саша)", "Яцюк", ["+380973652669"])]
		r = ai.decide_recipient(cs, "Яцюк Олександр", ["+380973652669"])
		self.assertEqual(r["rename"], {"first_name": "Олександр", "middle_name": "По батькові", "last_name": "Яцюк"})
		cs = [C("2727-1", "ПрАТ Теофіпільський цукровий завод (ЮрійВікторович)", "", ["+380676734718"])]
		r = ai.decide_recipient(cs, " Юрій Вікторович", ["+380676734718"])
		self.assertEqual(r["rename"], {"first_name": "Юрій", "middle_name": "Вікторович", "last_name": "Прізвище"})

	def test_same_words_keep_fields_only_placeholder(self):
		cs = [C("a", "Коваль", "Іван", ["+380670000001"])]  # прізвище і ім'я переплутані (автоконтакт ERPNext)
		r = ai.decide_recipient(cs, "Коваль Іван", ["+380670000001"])
		self.assertEqual(r["rename"], {"first_name": "Коваль", "middle_name": "По батькові", "last_name": "Іван"})  # поля не перекладаємо, лише заглушка

	def test_duplicate_contacts_pick_most_adequate(self):
		cs = [C("a", "Сергій", "Стрільчук", ["+380673835878"]), C("b", "Сергій", "Стрільчук", ["+380673835878"], "Федорович")]
		self.assertEqual(ai.decide_recipient(cs, "Стрільчук Сергій Федорович", ["+380673835878"])["contact"]["name"], "b")

	def test_name_match_adds_new_phone(self):
		cs = [C("346-1", "Петро", "Кислюк", ["+380679342329"], "Петрович")]
		r = ai.decide_recipient(cs, "Кислюк Петро Петрович", ["+380680317226"])
		self.assertEqual((r["action"], r["add_phones"]), ("reuse_name", ["+380680317226"]))

	def test_new_contact_only_when_nothing_matches(self):
		cs = [C("11-1", "Ананда", "ТОВ", ["+380670000000"])]
		r = ai.decide_recipient(cs, "Євтушенко Константин", ["+380675372308"])
		self.assertEqual(r["action"], "new")
		self.assertEqual(r["new"]["phones"], ["+380675372308"])
		self.assertEqual(ai.decide_recipient(cs, "", [], "X")["action"], "none")

	def test_address_values(self):
		row = {"ID клієнта": 346, "населений пункт": "Кримне", "область": "Волинська", "район": "Старовижівський район", "вибір пошти": "Нова Пошта",
			"спосіб доставки": "відділення-відділення", "відділення": 1, "перевірка адреси": "ймовірно", "коментар до адреси": "район уточнить менеджер"}
		a = ai.address_values(row)
		self.assertEqual((a["line1"], a["branch"], a["carrier"]), ("Відділення №1", "1", "Нова пошта"))
		self.assertIn("ймовірно", a["note"])
		self.assertEqual(ai.address_values(row)["key"], a["key"])  # ключ стабільний — повторний імпорт без дублів
		self.assertIsNone(ai.address_values({"ID клієнта": 1, "населений пункт": "", "область": ""}))
		adr = ai.address_values({**row, "спосіб доставки": "відділення-адреса", "адреса (вулиця)": "вул. Завадка 54", "відділення": ""})
		self.assertEqual(adr["line1"], "вул. Завадка 54")


class TestPlaceholdersAndDedupe(unittest.TestCase):
    def test_placeholders_for_missing_parts(self):
        from sas_sales_access.address_import import with_placeholders, split_pib, contact_full
        f = with_placeholders(split_pib("Юрій Вікторович"))
        self.assertEqual((f["last_name"], f["first_name"], f["middle_name"]), ("Прізвище", "Юрій", "Вікторович"))
        self.assertEqual(contact_full({"first": "Юрій", "middle": "Вікторович", "last": "Прізвище"}), "Юрій Вікторович")

    def test_placeholder_is_filled_on_reuse(self):
        from sas_sales_access.address_import import decide_recipient
        c = {"name": "1-1", "first": "Тарас", "middle": "", "last": "Коваль", "phones": ["+380501112233"]}
        r = decide_recipient([c], "Коваль Тарас Іванович", ["+380501112233"])
        self.assertEqual(r["rename"]["middle_name"], "Іванович")
        c2 = {"name": "1-1", "first": "Тарас", "middle": "", "last": "Коваль", "phones": ["+380501112233"]}
        r2 = decide_recipient([c2], "Коваль Тарас", ["+380501112233"])
        self.assertEqual(r2["rename"]["middle_name"], "По батькові")

    def test_group_duplicates_by_phone_and_name(self):
        from sas_sales_access.address_import import group_duplicates, pick_survivor
        a = {"name": "5-1", "first": "Сергій", "middle": "Федорович", "last": "Стрільчук", "phones": ["+380501112233"]}
        b = {"name": "Стрільчук-5", "first": "Стрільчук Сергій", "middle": "", "last": "", "phones": ["0501112233"]}
        c = {"name": "x", "first": "Інший", "middle": "", "last": "", "phones": ["+380671112233"]}
        o = {"name": "o", "first": "Чужий", "middle": "", "last": "", "phones": ["+380501112233"], "exclusive": False}
        g = group_duplicates([a, b, c, o])
        self.assertEqual(len(g), 1)
        self.assertEqual({x["name"] for x in g[0]}, {"5-1", "Стрільчук-5"})
        self.assertEqual(pick_survivor(g[0])["name"], "5-1")


class TestTidy(unittest.TestCase):
    def test_auto_contact_fields_restructured(self):
        from sas_sales_access.address_import import tidy_fields
        c = {"name": "Джуряк Дмитро Дмитрович-3132", "first": "Джуряк", "middle": "Дмитро", "last": "Дмитрович"}
        self.assertEqual(tidy_fields("3132", c), {"first_name": "Дмитро", "middle_name": "Дмитрович", "last_name": "Джуряк"})
        c = {"name": "Яцюк Олександр-438", "first": "Яцюк", "middle": "", "last": "Олександр"}
        self.assertEqual(tidy_fields("438", c)["first_name"], "Олександр")

    def test_normal_contact_only_gets_placeholders(self):
        from sas_sales_access.address_import import tidy_fields
        c = {"name": "438-3", "first": "Олександр", "middle": "", "last": "Яцюк"}
        self.assertEqual(tidy_fields("438", c), {"first_name": "Олександр", "middle_name": "По батькові", "last_name": "Яцюк"})
        ok = {"name": "1-1", "first": "Тарас", "middle": "Іванович", "last": "Коваль"}
        self.assertIsNone(tidy_fields("1", ok))


class TestTidyIdempotent(unittest.TestCase):
    def test_second_pass_changes_nothing(self):
        from sas_sales_access.address_import import tidy_fields
        c = {"name": "Яцюк Олександр-438", "first": "Яцюк", "middle": "", "last": "Олександр", "note": ""}
        n = tidy_fields("438", c)
        c2 = {**c, "first": n["first_name"], "middle": n["middle_name"], "last": n["last_name"]}
        self.assertIsNone(tidy_fields("438", c2))

    def test_import_contact_swapped_is_fixed_once(self):
        from sas_sales_access.address_import import tidy_fields
        c = {"name": "Олександр По батькові Власюк-3697", "first": "Власюк", "middle": "По батькові", "last": "Олександр", "note": "створено з листа T5.3г"}
        n = tidy_fields("3697", c)
        self.assertEqual((n["first_name"], n["last_name"]), ("Олександр", "Власюк"))
        c2 = {**c, "first": "Олександр", "last": "Власюк"}
        self.assertIsNone(tidy_fields("3697", c2))
