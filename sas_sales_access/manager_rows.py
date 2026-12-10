"""Персональні колонки рядків «Менеджери клієнта» (TZ-01 §6.3, принцип 3 Migration Oktools).

Рядок Customer Manager персональний: менеджер бачить тільки свій рядок, адмін — усі.
Захист у три місця:
- get_manager_rows — API вкладки «По менеджерах» (адмін — усі, менеджер — свій, тільки читання);
- strip_foreign_rows (onload) — з документа Customer для не-адміна йдуть персональні значення тільки його рядка;
- restore_foreign_rows (validate) — збереження форми не затирає чужі значення і не змінює склад менеджерів.
"""

import frappe
from frappe import _

from .call_workflow import is_admin, refresh_cluster
from .install import AD_CHANNEL_VALUES, CUSTOMER_MANAGER_CUSTOM_FIELDS

ROW_DOCTYPE = "Customer Manager"
PERSONAL_FIELDS = tuple(f["fieldname"] for f in CUSTOMER_MANAGER_CUSTOM_FIELDS)


def _rows_from_db(customer):
    return frappe.get_all(
        ROW_DOCTYPE,
        filters={"parent": customer, "parenttype": "Customer"},
        fields=["name", "user", *PERSONAL_FIELDS],
        order_by="creation asc",
    )


@frappe.whitelist()
def get_manager_rows(customer):
    """Рядки клієнта для вкладки «По менеджерах» (TZ-04 R-9): тільки адмін, усі рядки."""
    if not is_admin():
        frappe.throw(_("Вкладка «По менеджерах» доступна тільки адміністратору."), frappe.PermissionError)
    frappe.get_doc("Customer", customer).check_permission("read")
    return _rows_from_db(customer)


def strip_foreign_rows(doc, method=None):
    """onload: не-адмін бачить персональні значення тільки свого рядка."""
    if is_admin():
        return
    me = frappe.session.user
    for row in doc.get("managers") or []:
        if row.user != me:
            for field in PERSONAL_FIELDS:
                row.set(field, None)


def restore_foreign_rows(doc, method=None):
    """validate: не-адмін не змінює склад менеджерів і не править чужі рядки."""
    if doc.is_new() or is_admin():
        return
    saved = {r.user: r for r in _rows_from_db(doc.name)}
    form_users = [r.user for r in doc.get("managers") or []]
    if set(form_users) != set(saved):
        frappe.throw(
            _("Змінювати список менеджерів клієнта може тільки адміністратор."),
            frappe.PermissionError,
        )
    me = frappe.session.user
    for row in doc.get("managers") or []:
        if row.user == me:
            continue
        for field in PERSONAL_FIELDS:
            row.set(field, saved[row.user][field])


# TZ-04 R-11: адмін редагує будь-яке персональне поле рядка менеджера у вкладці «По менеджерах».
# cluster — за формулою (call_workflow.refresh_cluster), не редагується вручну.
EDITABLE_FIELDS = tuple(f for f in PERSONAL_FIELDS if f != "cluster")


@frappe.whitelist(methods=["POST"])
def update_manager_row(row, field, value=None):
    """Адмін: зберігає одне поле рядка Customer Manager. Збереження — через Customer (валідація в одному місці)."""
    if not is_admin():
        frappe.throw(_("Змінювати поля менеджерів може тільки адміністратор."), frappe.PermissionError)
    if field not in EDITABLE_FIELDS:
        frappe.throw(_("Поле «{0}» не редагується вручну.").format(field))
    parent = frappe.db.get_value(ROW_DOCTYPE, row, "parent")
    if not parent:
        frappe.throw(_("Рядок клієнта не знайдено."), frappe.DoesNotExistError)

    doc = frappe.get_doc("Customer", parent)
    child = next((r for r in doc.managers if r.name == row), None)
    if not child:
        frappe.throw(_("Рядок клієнта не знайдено."), frappe.DoesNotExistError)
    child.set(field, value if value not in ("", None) else None)
    doc.save()
    refresh_cluster(row)  # кластер залежить від ABC, retention, покупки і CJ
    return {"row": row, "field": field, "value": frappe.db.get_value(ROW_DOCTYPE, row, field)}


@frappe.whitelist(methods=["POST"])
def set_my_ad_channel(customer, value=None):
    """Менеджер вводить рекламний канал зі свого рядка клієнта (TZ-04 v1.5). Інші рядки не змінюються."""
    doc = frappe.get_doc("Customer", customer)
    doc.check_permission("read")
    me = frappe.session.user
    row = next((r for r in doc.get("managers") or [] if r.user == me), None)
    if not row:
        frappe.throw(_("Клієнт не призначений вам."), frappe.PermissionError)
    if value not in ("", None) and value not in AD_CHANNEL_VALUES:
        frappe.throw(_("Невідомий рекламний канал: {0}").format(value))
    row.ad_channel = value or None
    doc.save()
    return {"ad_channel": row.ad_channel}
