"""Події документів, що тримають DocShare у відповідності з власником і призначеннями.

Чому це потрібно: CRM створює DocShare для власника угоди при створенні. Frappe
додає документи з DocShare в запит через OR, тобто DocShare обходить правила фільтрації.
Якщо угоду передали іншому менеджеру, старий DocShare лишався б і давав колишньому
власнику доступ. Тут після кожної зміни власника або призначення DocShare для цього
документа приводиться до стану: зберігаються лише власник і користувачі з відкритим ToDo.
"""

import frappe

from .permissions import DEAL, LEAD, OWNER_FIELD


def on_todo_change(doc, method=None):
    if doc.reference_type in OWNER_FIELD and doc.reference_name:
        reconcile_shares(doc.reference_type, doc.reference_name)


def on_parent_change(doc, method=None):
    reconcile_shares(doc.doctype, doc.name)


def reconcile_shares(doctype, name):
    if doctype not in (DEAL, LEAD) or not frappe.db.exists(doctype, name):
        return

    keep = set()
    owner = frappe.db.get_value(doctype, name, OWNER_FIELD[doctype])
    if owner:
        keep.add(owner)
    keep.update(
        frappe.get_all(
            "ToDo",
            filters={
                "reference_type": doctype,
                "reference_name": name,
                "status": ("!=", "Cancelled"),
            },
            pluck="allocated_to",
        )
    )

    shares = frappe.get_all(
        "DocShare",
        filters={"share_doctype": doctype, "share_name": name},
        fields=["name", "user"],
    )
    for share in shares:
        if share.user not in keep:
            frappe.delete_doc("DocShare", share.name, force=True, ignore_permissions=True)
