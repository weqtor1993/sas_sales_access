"""Ідемпотентна настройка. Викликається з after_install і after_migrate.

Правило: усе, що має існувати в системі, створюється тут, а не вручну в адмінці.
Так після переустановки або переносу на сервер стан буде однаковим.
"""

import frappe

from .permissions import RESTRICTED_ROLE


def after_install():
    ensure_roles()


def after_migrate():
    ensure_roles()


def ensure_roles():
    if not frappe.db.exists("Role", RESTRICTED_ROLE):
        frappe.get_doc(
            {
                "doctype": "Role",
                "role_name": RESTRICTED_ROLE,
                "desk_access": 1,
            }
        ).insert(ignore_permissions=True)
