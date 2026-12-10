"""TZ-01 T01: звірка dictionaries.py з docs/reference/dictionaries.md (версія 1.0 від 2026-12-10).

Очікувані значення продубльовано літералами, бо dictionaries.md лежить поза репозиторієм
застосунку і в контейнері недоступний. При зміні довідника (рішення власника + журнал) оновити обидва місця.
"""

import unittest

from sas_sales_access import dictionaries as d


class TestDictionariesMatchReference(unittest.TestCase):
    def test_customer_journey_values(self):
        # dictionaries.md §1.1–§1.4
        expected = {
            "0.1", "0.2", "0.5", "0.9", "розсилка",
            "1", "2", "6", "12", "1 (розсилка)",
            "-1", "-6", "-12", "-1 недоступний", "-1 закрилися",
            "УВ", "0", "закрилися", "недоступний", "міський", "війна",
        }
        self.assertEqual(set(d.CUSTOMER_JOURNEY_VALUES), expected)
        self.assertEqual(len(d.CUSTOMER_JOURNEY_VALUES), len(set(d.CUSTOMER_JOURNEY_VALUES)))

    def test_funnel_values(self):
        # dictionaries.md §2.2 (ручні) + §2.1 (авто)
        self.assertEqual(
            set(d.FUNNEL_MANUAL),
            {"визначення ЦА", "презентація", "конкурент", "офер", "підбір товару", "озвучення ціни", "заперечення"},
        )
        self.assertEqual(set(d.FUNNEL_VALUES), set(d.FUNNEL_MANUAL) | {"проба", "клієнт", "лояльний клієнт"})

    def test_funnel_auto_mapping(self):
        # dictionaries.md §2.1
        self.assertEqual(
            d.FUNNEL_AUTO_BY_CJ,
            {"1": "проба", "2": "клієнт", "6": "лояльний клієнт", "12": "лояльний клієнт"},
        )

    def test_competitors_by_group(self):
        # dictionaries.md §3
        self.assertEqual(
            d.COMPETITORS_BY_GROUP["первинна обробка дерева"],
            ["wood mizer", "fenes", "armoth", "koronet", "greatool", "forteh", "lenker", "freud"],
        )
        self.assertEqual(
            d.COMPETITORS_BY_GROUP["вторинна обробка дерева"],
            ["cmt", "камʼянець", "лойко", "лейц", "вальтер", "іберус", "глобус", "лізар"],
        )
        self.assertEqual(d.COMPETITORS_BY_GROUP["електроінструмент"], ["макіта", "бош"])

    def test_every_sphere_maps_to_a_competitor_group(self):
        for sphere, group in d.SPHERE_TO_COMPETITOR_GROUP.items():
            self.assertIn(group, d.COMPETITORS_BY_GROUP, f"сфера «{sphere}» веде в неіснуючу групу")

    def test_removal_reasons(self):
        # dictionaries.md §4, 19 пунктів, порядок важливий (затверджено списком)
        self.assertEqual(
            d.REMOVAL_REASONS,
            [
                "ціна", "комфорт", "якість", "прив'язаний до постачальника", "тимчасово не працюють", "діллери",
                "беруть на пряму", "пдв", "невідомо", "війна", "не вийшли на лпр", "домашні потреби",
                "сайт - кредит", "сайт - терміни", "сайт - комфорт", "сайт - ціна", "сайт - наявність (наша)",
                "сайт - наявність (постачальник)", "сайт - наявність (клієнт)",
            ],
        )
        self.assertEqual(len(d.REMOVAL_REASONS), len(set(d.REMOVAL_REASONS)))

    def test_call_results(self):
        # dictionaries.md §5
        self.assertEqual(d.CALL_RESULTS, ["розмова", "НБ", "поза зоною", "збив", "інше"])
        self.assertEqual(d.QUICK_RESULTS, ["НБ", "поза зоною", "збив"])

    def test_clusters(self):
        # dictionaries.md §6
        self.assertEqual(
            d.CLUSTER_VALUES,
            ["1-активний", "2-ризик", "3-втрачений", "4-потенційний", "5-в розробці", "6-лежачий", "архівний"],
        )

    def test_client_type(self):
        # dictionaries.md §7
        self.assertEqual(d.CLIENT_TYPE_VALUES, ["B2B", "B2B+"])


class TestDictionaryInvariants(unittest.TestCase):
    def test_release_statuses_are_excluded_from_queue(self):
        # TZ-01 §4.1: УВ, 0, закрилися, недоступний, міський, війна, розсилка, 1 (розсилка), -1 закрилися, -1 недоступний
        self.assertEqual(
            set(d.CJ_EXCLUDED_FROM_QUEUE),
            {"УВ", "0", "закрилися", "недоступний", "міський", "війна", "розсилка",
             "1 (розсилка)", "-1 закрилися", "-1 недоступний"},
        )

    def test_direct_forbidden_statuses(self):
        # TZ-01 §2.2: статуси зняття, які не можна поставити напряму
        self.assertEqual(
            set(d.CJ_DIRECT_FORBIDDEN),
            {"УВ", "0", "закрилися", "недоступний", "міський", "війна", "розсилка"},
        )

    def test_archive_for_cluster_includes_minus_one_unavailable(self):
        # TZ-01 §5.1 пункт 5 + Q-05 (підтверджено 2026-12-10)
        self.assertIn("-1 недоступний", d.CJ_ARCHIVE_FOR_CLUSTER)
        self.assertEqual(d.CJ_MANUAL_ONLY, ["-1 недоступний"])

    def test_return_to_queue_values_are_cold_start(self):
        # TZ-01 §4.5: повернення — лише з групи «Холодний старт»
        self.assertTrue(set(d.CJ_RETURN_TO_QUEUE) <= set(d.CJ_COLD_START))


if __name__ == "__main__":
    unittest.main()
