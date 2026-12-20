import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from sas_sales_access.dictionaries import CALL_RESULTS


class SASCallLogEntry(Document):
    def validate(self):
        if self.result not in CALL_RESULTS:
            frappe.throw(_("Невідомий результат дзвінка: {0}").format(self.result))
        if not self.author:
            self.author = frappe.session.user
        if not self.created_at:
            self.created_at = now_datetime()
        if not self.sort_date and self.entry_date:
            # Ручні записи: сортування за датою розмови (TZ-06 §4.3, рішення 2026-12-18).
            self.sort_date = self.entry_date
