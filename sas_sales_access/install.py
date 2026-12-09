"""Ідемпотентна настройка. Викликається з after_install і after_migrate.

Правило: усе, що має існувати в системі, створюється тут, а не вручну в адмінці.
Так після переустановки або переносу на сервер стан буде однаковим.
"""

import frappe

from .customer_assignment import RESTRICTED_ROLE


def after_install():
    ensure_roles()
    ensure_customer_base()


def after_migrate():
    ensure_roles()
    ensure_customer_base()
    ensure_spheres()
    ensure_customer_groups()


# Групи клієнтів: ТОВ — юрособа, ФОП — підприємець, ФО — фізична особа.
CUSTOMER_GROUP_VALUES = ["ТОВ", "ФОП", "ФО"]


def ensure_customer_groups():
    parent = frappe.db.get_value("Customer Group", {"is_group": 1}, "name", order_by="lft asc") or "All Customer Groups"
    for value in CUSTOMER_GROUP_VALUES:
        if not frappe.db.exists("Customer Group", value):
            frappe.get_doc(
                {
                    "doctype": "Customer Group",
                    "customer_group_name": value,
                    "parent_customer_group": parent,
                    "is_group": 0,
                }
            ).insert(ignore_permissions=True)


# Фіксовані значення сфери діяльності (множинний вибір у картці клієнта).
SPHERE_VALUES = [
    "деревообробка: первинна",
    "деревообробка: вторинна",
    "віконка",
    "обробка м'яса",
    "металообробка",
    "інше",
    "невідомо",
]


def ensure_spheres():
    for value in SPHERE_VALUES:
        if not frappe.db.exists("Sphere Of Activity", value):
            frappe.get_doc({"doctype": "Sphere Of Activity", "sphere_name": value}).insert(ignore_permissions=True)


# Поля для бази клієнтів (етап міграції з Google-таблиць, див. Migration Octools.md).
CUSTOMER_CUSTOM_FIELDS = [
    {
        "fieldname": "birthday",
        "label": "День народження",
        "fieldtype": "Date",
        # Вкладка «Details», після сфери діяльності.
        "insert_after": "sphere",
    },
    {
        # Дата знайомства («Дата створення» в Brain): від неї рахується LTV клієнта.
        "fieldname": "acquired_date",
        "label": "Дата знайомства",
        "fieldtype": "Date",
        "insert_after": "birthday",
    },
    {
        # Сфера діяльності клієнта: множинний вибір з довідника «Sphere Of Activity».
        "fieldname": "sphere",
        "label": "Сфера діяльності",
        "fieldtype": "Table MultiSelect",
        "options": "Customer Sphere",
        # Вкладка «Details» (поруч із групою і територією), не «Tax».
        "insert_after": "territory",
    },
    {
        # Менеджери клієнта: рівноправні, кілька. Видимість для SAS Sales Manager — customer_assignment.py.
        "fieldname": "managers",
        "label": "Менеджери клієнта",
        "fieldtype": "Table MultiSelect",
        "options": "Customer Manager",
        "insert_after": "account_manager",
    },
]

# ERPNext ховає mobile_no/email_id і секцію «Primary Address and Contact».
# Показуємо їх, щоб телефон і email були видні в картці клієнта.
CUSTOMER_PROPERTY_SETTERS = [
    ("primary_address_and_contact_detail", "hidden", "0", "Check"),
    ("mobile_no", "hidden", "0", "Check"),
    ("email_id", "hidden", "0", "Check"),
]

# Пошук клієнта (форма замовлення / ручне створення) за телефоном і ЄДРПОУ/ІПН.
CUSTOMER_SEARCH_FIELDS = "mobile_no,tax_id,email_id"


def ensure_customer_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields(
        {"Customer": CUSTOMER_CUSTOM_FIELDS},
        ignore_validate=True,
    )
    # create_custom_fields не оновлює вже створені поля: синхронізуємо місце розташування.
    for f in CUSTOMER_CUSTOM_FIELDS:
        cf = f"Customer-{f['fieldname']}"
        if frappe.db.exists("Custom Field", cf) and frappe.db.get_value("Custom Field", cf, "insert_after") != f["insert_after"]:
            frappe.db.set_value("Custom Field", cf, "insert_after", f["insert_after"])
            frappe.clear_cache(doctype="Customer")

    from frappe.custom.doctype.property_setter.property_setter import make_property_setter

    for fieldname, prop, value, ptype in CUSTOMER_PROPERTY_SETTERS:
        make_property_setter(
            "Customer", fieldname, prop, value, ptype, validate_fields_for_doctype=False
        )
    frappe.clear_cache(doctype="Customer")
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
