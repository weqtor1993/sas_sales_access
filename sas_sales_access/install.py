"""Ідемпотентна настройка. Викликається з after_install і after_migrate.

Правило: усе, що має існувати в системі, створюється тут, а не вручну в адмінці.
Так після переустановки або переносу на сервер стан буде однаковим.
"""

import frappe

from .permissions import RESTRICTED_ROLE


def after_install():
    ensure_roles()
    ensure_customer_base()


def after_migrate():
    ensure_roles()
    ensure_customer_base()


# Поля для бази клієнтів (етап міграції з Google-таблиць, див. Migration Octools.md).
CUSTOMER_CUSTOM_FIELDS = [
    {
        "fieldname": "birthday",
        "label": "День народження",
        "fieldtype": "Date",
        "insert_after": "tax_id",
    },
]

LEAD_CUSTOM_FIELDS = [
    {
        "fieldname": "erp_customer",
        "label": "Клієнт (ERPNext)",
        "fieldtype": "Link",
        "options": "Customer",
        "insert_after": "organization",
    },
]

# Пошук клієнта (форма замовлення / ручне створення) за телефоном і ЄДРПОУ/ІПН.
CUSTOMER_SEARCH_FIELDS = "mobile_no,tax_id,email_id"


def ensure_customer_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields(
        {"Customer": CUSTOMER_CUSTOM_FIELDS, "CRM Lead": LEAD_CUSTOM_FIELDS},
        ignore_validate=True,
    )
    if frappe.db.get_value("DocType", "Customer", "search_fields") != CUSTOMER_SEARCH_FIELDS:
        frappe.db.set_value("DocType", "Customer", "search_fields", CUSTOMER_SEARCH_FIELDS)
        frappe.clear_cache(doctype="Customer")


def ensure_roles():
    if not frappe.db.exists("Role", RESTRICTED_ROLE):
        frappe.get_doc(
            {
                "doctype": "Role",
                "role_name": RESTRICTED_ROLE,
                "desk_access": 1,
            }
        ).insert(ignore_permissions=True)
