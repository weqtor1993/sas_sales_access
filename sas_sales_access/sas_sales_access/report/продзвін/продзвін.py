import frappe
from frappe import _

from sas_sales_access.call_workflow import get_queue


def execute(filters=None):
    filters = frappe._dict(filters or {})
    columns = [
        {"label": _("Клієнт"), "fieldname": "customer", "fieldtype": "Link", "options": "Customer", "width": 150},
        {"label": _("ПІБ / назва"), "fieldname": "customer_name", "fieldtype": "Data", "width": 240},
        {"label": _("Телефон"), "fieldname": "phone", "fieldtype": "Data", "width": 130},
        {"label": _("Менеджер"), "fieldname": "manager", "fieldtype": "Link", "options": "User", "width": 180},
        {"label": _("Завдання"), "fieldname": "next_call_date", "fieldtype": "Date", "width": 100},
        {"label": _("Customer Journey"), "fieldname": "customer_journey", "fieldtype": "Data", "width": 110},
        {"label": _("Воронка"), "fieldname": "funnel_stage", "fieldtype": "Data", "width": 130},
        {"label": _("Конкурент"), "fieldname": "competitor", "fieldtype": "Data", "width": 120},
        {"label": _("Кластер"), "fieldname": "cluster", "fieldtype": "Data", "width": 120},
        {"label": _("ABC"), "fieldname": "abc", "fieldtype": "Data", "width": 60},
        {"label": _("Останній контакт"), "fieldname": "last_contact_date", "fieldtype": "Date", "width": 110},
        {"label": _("Причина зняття"), "fieldname": "removal_reason", "fieldtype": "Data", "width": 160},
        {"label": _("Остання покупка"), "fieldname": "last_purchase_date", "fieldtype": "Date", "width": 110},
    ]
    rows = get_queue(manager=filters.get("manager"), today=filters.get("date"), limit=500)
    return columns, rows
