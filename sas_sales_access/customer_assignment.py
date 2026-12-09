"""Менеджери клієнта — в самій ERP (Customer), без CRM.

Модель:
- Customer.managers — таблиця «Менеджери клієнта» (Table MultiSelect → Customer Manager.user).
  Менеджери рівноправні, «основного» немає.
- Менеджер з роллю SAS Sales Manager бачить клієнта, якщо його email є в managers.
  Правило додається в list-фільтри і в перевірку доступу до картки (hooks.py).
- Призначати і змінювати може System Manager (у картці клієнта — звичайне поле).
- Імпорт з таблиці BRAIN-клієнти (колонка «Менеджер», email через перенос рядка) пише ту саму таблицю.

Поле account_manager (стандартне, одне посилання) заповнюється першим менеджером для сумісності
зі звітами ERP. Права і видимість його не використовують.
"""

import frappe
from frappe import _

RESTRICTED_ROLE = "SAS Sales Manager"

# Призначати може адміністратор або System Manager.
ASSIGN_ROLES = ("System Manager",)


def is_restricted(user=None):
    """Менеджер з роллю SAS Sales Manager, який не є System Manager або Administrator."""
    user = user or frappe.session.user
    if not user or user == "Administrator":
        return False
    roles = frappe.get_roles(user)
    return RESTRICTED_ROLE in roles and "System Manager" not in roles


def _ensure_can_assign():
    if frappe.session.user == "Administrator":
        return
    if not set(ASSIGN_ROLES) & set(frappe.get_roles()):
        frappe.throw(_("Недостатньо прав для призначення клієнтів"), frappe.PermissionError)


def _ensure_manager(email):
    if not frappe.db.exists("User", email):
        frappe.throw(_("Користувача {0} не знайдено").format(email))
    if RESTRICTED_ROLE not in frappe.get_roles(email):
        frappe.throw(_("{0} не має ролі {1}").format(email, RESTRICTED_ROLE))


def normalize_managers(managers):
    """Список email без порожніх і дублів, у нижньому регістрі."""
    return list(dict.fromkeys(m.strip().lower() for m in (managers or []) if m and m.strip()))


def set_managers(cust_doc, managers):
    """Записує менеджерів у документ Customer (без збереження). Повертає список email."""
    emails = normalize_managers(managers)
    for email in emails:
        _ensure_manager(email)
    cust_doc.set("managers", [{"user": email} for email in emails])
    cust_doc.account_manager = emails[0] if emails else None
    return emails


def assign_customer_to_managers(customer, managers):
    """Замінює список менеджерів клієнта. Ідемпотентно: однаковий список нічого не змінює."""
    _ensure_can_assign()
    if isinstance(managers, str):
        managers = frappe.parse_json(managers)
    if not managers:
        frappe.throw(_("Не вказано жодного менеджера"))

    doc = frappe.get_doc("Customer", customer)
    before = [r.user for r in doc.get("managers") or []]
    emails = set_managers(doc, managers)
    if before != emails:
        doc.save(ignore_permissions=True)
    return emails


@frappe.whitelist()
def assign_customer(customer, managers):
    """API-обгортка: customer — ім'я Customer, managers — JSON-список email менеджерів."""
    return assign_customer_to_managers(customer, managers)


# ---- фільтр списку і перевірка доступу до картки ----

def customer_conditions(user=None):
    user = user or frappe.session.user
    if not is_restricted(user):
        return ""
    u = frappe.db.escape(user)
    return (
        "exists (select 1 from `tabCustomer Manager` cm "
        "where cm.parent = `tabCustomer`.`name` and cm.parenttype = 'Customer' "
        f"and cm.user = {u})"
    )


def has_customer_permission(doc, ptype=None, user=None):
    user = user or frappe.session.user
    # Frappe трактує будь-яке значення, крім True, як відмову (None теж). Для звичайних користувачів — True:
    # це «не заперечую», доступ усе одно визначають ролі.
    if not is_restricted(user):
        return True
    return user in [r.user for r in doc.get("managers") or []]
