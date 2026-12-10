"""Одноразово: у SAS Call Log Entry заповнюємо author там, де він порожній (TZ-04 T01).

Раніше запис писав лише manager (власник рядка = автор дзвінка). Тепер author — хто зробив запис,
manager — власник рядка (може бути порожнім). Для старих записів автор = manager.
customer уже заповнене в усіх записах, окремої міграції не потрібно.
"""

import frappe


def execute():
    frappe.db.sql(
        """
        update `tabSAS Call Log Entry`
        set author = manager
        where (author is null or author = '') and manager is not null and manager != ''
        """
    )
    frappe.db.commit()
