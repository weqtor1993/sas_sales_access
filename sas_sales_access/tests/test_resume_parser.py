"""TZ-06 §4.3 (рішення 2026-12-18): розбір комірки «Резюме» — чиста логіка, без бази.

Запуск локально (без frappe): python -m unittest sas_sales_access/tests/test_resume_parser.py
"""

import importlib.util
import os
import unittest
from datetime import date

_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "resume_parser", os.path.join(_HERE, os.pardir, "resume_parser.py")
)
rp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rp)

TODAY = date(2026, 12, 20)


def dates(cell, today=TODAY):
    records, _ = rp.parse_resume_cell(cell, today)
    return [(r.entry_date.isoformat() if r.entry_date else None, r.text) for r in records]


class TestExplicitDates(unittest.TestCase):
    def test_full_year_and_space(self):
        self.assertEqual(dates("07.04.2025 нічого"), [("2025-04-07", "нічого")])

    def test_two_digit_year(self):
        self.assertEqual(dates("20.08.19 стандарт 4х35х1.1"), [("2019-08-20", "стандарт 4х35х1.1")])

    def test_glued_text(self):
        self.assertEqual(dates("24.02.2023нб"), [("2023-02-24", "нб")])

    def test_glued_without_separator_in_date(self):
        self.assertEqual(dates("09.082023 нб"), [("2023-08-09", "нб")])

    def test_glued_year_and_quantity(self):
        self.assertEqual(dates("02.12.20245 шт ножі"), [("2024-12-02", "5 шт ножі")])

    def test_dash_separator(self):
        self.assertEqual(dates("07.03.2024 - Сказав, передзвонить"), [("2024-03-07", "Сказав, передзвонить")])

    def test_typo_year_3024_fixed_to_2024(self):
        records, stats = rp.parse_resume_cell("23.01.3024 нб", TODAY)
        self.assertEqual(records[0].entry_date, date(2024, 1, 23))
        self.assertEqual(stats["year_fixed"], 1)

    def test_invalid_explicit_date_is_text(self):
        self.assertEqual(dates("31.02.2024 хабар"), [(None, "31.02.2024 хабар")])


class TestNotDates(unittest.TestCase):
    def test_product_size_is_not_date(self):
        self.assertEqual(dates("4.27х35х1.1 25шт"), [(None, "4.27х35х1.1 25шт")])

    def test_quantity_is_not_date(self):
        self.assertEqual(dates("30шт"), [(None, "30шт")])

    def test_plain_text(self):
        self.assertEqual(dates("все ок"), [(None, "все ок")])

    def test_truncation_marker_skipped(self):
        records, stats = rp.parse_resume_cell("16.11 а\n…і ще 5 старих записів (див. ERP)", TODAY)
        self.assertEqual(len(records), 1)
        self.assertEqual(stats["truncation_skipped"], 1)


class TestYearInference(unittest.TestCase):
    def test_no_years_anchor_is_today(self):
        # Жодного року в комірці: відлік від сьогодні, найновіший зверху.
        self.assertEqual(
            dates("16.11 a\n12.10 b\n3.08 c"),
            [("2026-11-16", "a"), ("2026-10-12", "b"), ("2026-08-03", "c")],
        )

    def test_years_below_anchor_go_back(self):
        # Якір 02.12.2023: рядки вище новіші за нього — найближчий рік після 2023-12-02.
        self.assertEqual(
            dates("16.11 a\n15.10 b\n14.08 c\n10.08 d\n23.03 e\n2.12.2023 f\n8.11 g"),
            [
                ("2024-11-16", "a"),
                ("2024-10-15", "b"),
                ("2024-08-14", "c"),
                ("2024-08-10", "d"),
                ("2024-03-23", "e"),
                ("2023-12-02", "f"),
                ("2023-11-08", "g"),
            ],
        )

    def test_year_rollover_inside_one_year(self):
        # 1.12 → 2.11 → 15.09: рік не змінюється; 3.01 після 5.12 — перехід через рік назад.
        got = dates("3.01 a\n5.12 b")
        self.assertEqual(got, [("2026-01-03", "a"), ("2025-12-05", "b")])

    def test_anchor_in_middle_resolves_upwards(self):
        # Рядки вище першої дати з роком — новіші; вище 02.12.2024 лишається 2025.
        got = dates("16.11 a\n02.12.2024 b\n10.10 c")
        self.assertEqual(got, [("2025-11-16", "a"), ("2024-12-02", "b"), ("2024-10-10", "c")])

    def test_oldest_first_block_read_bottom_up(self):
        # Блок 2017→2018 (найстаріші зверху): дати без року не переплутуються з роками.
        cell = "19.06.2017 STANDART 5шт\n24.04.2018 Champion 5шт\n12.11 нб"
        got = dates(cell)
        self.assertEqual(got[0], ("2017-06-19", "STANDART 5шт"))
        self.assertEqual(got[1], ("2018-04-24", "Champion 5шт"))

    def test_uninferable_yearless_keeps_full_text(self):
        # Якір 01.01.2026, «25.12» вище нього і не може бути ні в 2025, ні в 2026 (після сьогодні).
        records, stats = rp.parse_resume_cell("25.12 a\n01.01.2026 b", date(2026, 1, 1))
        self.assertEqual(stats["year_unresolved"], 1)
        self.assertIsNone(records[0].entry_date)
        self.assertEqual(records[0].text, "25.12 a")


class TestOrderAndSort(unittest.TestCase):
    def test_sheet_order_is_position(self):
        records, _ = rp.parse_resume_cell("16.11 a\nнб\n15.10 b", TODAY)
        self.assertEqual([r.sheet_order for r in records], [1, 2, 3])

    def test_undated_sorts_with_neighbour_above(self):
        records, _ = rp.parse_resume_cell("16.11 a\nнб\n15.10 b", TODAY)
        self.assertEqual(records[1].entry_date, None)
        self.assertEqual(records[1].sort_date, date(2026, 11, 16))

    def test_undated_at_top_uses_neighbour_below(self):
        records, _ = rp.parse_resume_cell("нб\n15.10 b", TODAY)
        self.assertEqual(records[0].sort_date, date(2026, 10, 15))

    def test_order_warnings_counted(self):
        # 2025-01-01 стоїть вище 2025-06-01 — порушення порядку.
        _, stats = rp.parse_resume_cell("01.01.2025 a\n01.06.2025 b", TODAY)
        self.assertEqual(stats["order_warnings"], 1)

    def test_empty_cell(self):
        records, stats = rp.parse_resume_cell("", TODAY)
        self.assertEqual(records, [])
        self.assertEqual(stats["lines"], 0)


class TestRoundTrip(unittest.TestCase):
    def test_export_then_parse_keeps_dates_and_order(self):
        cell = "16.11 a\n15.10.2024 b\nнб"
        records, _ = rp.parse_resume_cell(cell, TODAY)
        exported = "\n".join(rp.format_resume_line(r.entry_date, r.text) for r in records)
        again, _ = rp.parse_resume_cell(exported, TODAY)
        self.assertEqual([(r.entry_date, r.text) for r in records], [(r.entry_date, r.text) for r in again])

    def test_format_dated_and_undated(self):
        self.assertEqual(rp.format_resume_line(date(2026, 5, 6), "я тим"), "06.05.2026 - я тим")
        self.assertEqual(rp.format_resume_line(None, "нб"), "нб")


if __name__ == "__main__":
    unittest.main()
