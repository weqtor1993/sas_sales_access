"""Одноразово: sort_date для наявних записів історії (TZ-06 §4.3, рішення 2026-12-18).

Для записів без sort_date ставимо sort_date = entry_date (записи без дати лишаються без sort_date —
вони отримають дату сусіда при наступному імпорті комірки). sheet_order лишається порожнім: ці
записи створені вручну або до появи позицій у комірці.
"""

import frappe


def execute():
    frappe.db.sql(
        """
        update `tabSAS Call Log Entry`
        set sort_date = entry_date
        where sort_date is null and entry_date is not null
        """
    )
