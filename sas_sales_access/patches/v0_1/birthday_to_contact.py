"""Одноразово: День народження з Customer переносимо на основний контакт клієнта.

Правила (TZ-02 §4.4):
- Customer.birthday НЕ видаляємо і не змінюємо: лишається legacy.
- Контакт отримує значення, тільки якщо його birthday порожній (нічого не перезаписуємо).
- Клієнт без контакту — пропускаємо і рахуємо в звіті.

Основний контакт: is_primary_contact, інакше перший за іменем.
"""

import frappe

from sas_sales_access.install import ensure_contact_base


def execute():
    ensure_contact_base()
    customers = frappe.get_all("Customer", filters={"birthday": ["is", "set"]}, pluck="name")
    report = move_birthdays(customers)
    print(report)


def primary_contact(customer):
    return frappe.db.sql(
        """
        select c.name
        from `tabContact` c
        join `tabDynamic Link` dl
          on dl.parent = c.name and dl.parenttype = 'Contact'
        where dl.link_doctype = 'Customer' and dl.link_name = %s
        order by c.is_primary_contact desc, c.name
        limit 1
        """,
        (customer,),
    )


def move_birthdays(customers):
    """Копіює Customer.birthday на основний контакт. Повертає лічильники."""
    report = {"checked": 0, "moved": 0, "contact_already_set": 0, "no_contact": 0}
    for customer in customers:
        report["checked"] += 1
        birthday = frappe.db.get_value("Customer", customer, "birthday")
        if not birthday:
            continue
        found = primary_contact(customer)
        if not found:
            report["no_contact"] += 1
            continue
        contact = found[0][0]
        if frappe.db.get_value("Contact", contact, "birthday"):
            report["contact_already_set"] += 1
            continue
        frappe.db.set_value("Contact", contact, "birthday", birthday, update_modified=False)
        report["moved"] += 1
    frappe.db.commit()
    return report
