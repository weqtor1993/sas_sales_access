"""Призначення клієнта менеджерам (етап міграції бази клієнтів, див. Migration Octools.md).

Модель:
- Customer — одна картка на клієнта, спільна для всіх.
- Призначення = CRM Lead з lead_owner = менеджер і erp_customer = Customer.
  Один клієнт може мати по одному Lead у кожного менеджера, який з ним працює.
- Приватні дані (розмови, дзвінки, нотатки) живуть на Lead/Deal менеджера,
  тож інший менеджер їх не бачить (правила в permissions.py).

Функція ідемпотентна: повторний виклик для тієї самої пари не створює дубля.
"""

import frappe
from frappe import _

from .permissions import RESTRICTED_ROLE

# Призначати може адміністратор або System Manager.
ASSIGN_ROLES = ("System Manager",)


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


def assign_customer_to_managers(customer, managers):
    """Створює по одному CRM Lead на кожного менеджера. Повертає {менеджер: lead_name}."""
    _ensure_can_assign()
    if isinstance(managers, str):
        managers = frappe.parse_json(managers)
    if not managers:
        frappe.throw(_("Не вказано жодного менеджера"))

    cust = frappe.get_doc("Customer", customer)
    result = {}

    for manager in managers:
        _ensure_manager(manager)

        existing = frappe.db.get_value(
            "CRM Lead", {"erp_customer": cust.name, "lead_owner": manager}, "name"
        )
        if existing:
            result[manager] = existing
            continue

        lead = frappe.get_doc(
            {
                "doctype": "CRM Lead",
                "first_name": cust.customer_name,
                "organization": cust.customer_name if cust.customer_type == "Company" else None,
                "mobile_no": cust.mobile_no,
                "email": cust.email_id,
                "lead_owner": manager,
                "erp_customer": cust.name,
            }
        ).insert(ignore_permissions=True)
        result[manager] = lead.name

    return result


@frappe.whitelist()
def assign_customer(customer, managers):
    """API-обгортка: customer — ім'я Customer, managers — JSON-список email менеджерів."""
    return assign_customer_to_managers(customer, managers)


@frappe.whitelist()
def get_managers():
    """Список менеджерів для діалогу призначення: [{value, description}]."""
    _ensure_can_assign()
    users = frappe.get_all(
        "Has Role",
        filters={"role": RESTRICTED_ROLE, "parenttype": "User"},
        pluck="parent",
    )
    rows = frappe.get_all(
        "User",
        filters={"name": ["in", users], "enabled": 1},
        fields=["name", "full_name"],
        order_by="full_name asc",
    )
    return [{"value": r.name, "description": r.full_name or r.name} for r in rows]


@frappe.whitelist()
def get_assignments(customer):
    """Менеджери, яким призначено клієнта. Видно лише тим, хто може призначати."""
    _ensure_can_assign()
    return frappe.get_all(
        "CRM Lead",
        filters={"erp_customer": customer},
        fields=["lead_owner", "name"],
        order_by="lead_owner asc",
    )
