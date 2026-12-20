"""Складений індекс (customer, manager) на SAS Call Log Entry для наявних сайтів."""

from sas_sales_access.sas_sales_access.doctype.sas_call_log_entry.sas_call_log_entry import on_doctype_update


def execute():
    on_doctype_update()
