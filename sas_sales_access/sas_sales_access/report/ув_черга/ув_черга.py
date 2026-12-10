from frappe import _

from sas_sales_access.call_workflow import get_uv_queue


def execute(filters=None):
    filters = filters or {}
    columns = [
        {"label": _("Клієнт"), "fieldname": "customer", "fieldtype": "Link", "options": "Customer", "width": 150},
        {"label": _("ПІБ / назва"), "fieldname": "customer_name", "fieldtype": "Data", "width": 240},
        {"label": _("Менеджер"), "fieldname": "manager", "fieldtype": "Link", "options": "User", "width": 180},
        {"label": _("Причина"), "fieldname": "removal_reason", "fieldtype": "Data", "width": 180},
        {"label": _("Останній контакт"), "fieldname": "last_contact_date", "fieldtype": "Date", "width": 110},
        {"label": _("Завдання (було)"), "fieldname": "next_call_date", "fieldtype": "Date", "width": 110},
        # Колонка-дія: клітинка малюється в ув_черга.js (кнопка «Погодити»), даних із SQL не бере.
        {"label": _("Дія"), "fieldname": "review_action", "fieldtype": "Data", "width": 110},
    ]
    return columns, get_uv_queue(manager=filters.get("manager"))
