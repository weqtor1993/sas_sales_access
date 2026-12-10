"""Одноразово: прибираємо залишок CRM Frappe на Customer.

Поле Customer.crm_deal (Data) лишилось від CRM. Перевірено 2026-12-10: 0 непорожніх значень.
CRM Lead і CRM Deal у базі вже відсутні (CRM видалено). Перед видаленням поля — перевірка даних.
"""

import frappe

LEFTOVER_CUSTOM_FIELDS = ["Customer-crm_deal"]


def execute():
    for name in LEFTOVER_CUSTOM_FIELDS:
        if not frappe.db.exists("Custom Field", name):
            continue
        dt, fieldname = name.split("-", 1)
        if frappe.db.table_exists(dt) and frappe.db.has_column(dt, fieldname):
            filled = frappe.db.sql(
                f"select count(*) from `tab{dt}` where `{fieldname}` is not null and `{fieldname}` != ''"
            )[0][0]
            if filled:
                # Не видаляємо поле з даними без окремого рішення.
                print(f"Пропущено {name}: є {filled} непорожніх значень")
                continue
        frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=1)
        frappe.clear_cache(doctype=dt)
        print(f"Видалено залишок CRM: {name}")
