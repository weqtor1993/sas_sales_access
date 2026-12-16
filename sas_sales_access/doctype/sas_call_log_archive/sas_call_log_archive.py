import frappe
from frappe.model.document import Document


class SASCallLogArchive(Document):
    """Архів видалених записів історії дзвінків (SAS Call Log Entry).

    Запис туди створює `call_workflow.delete_call_log_entry` перед видаленням
    оригіналу. Кнопок в UI поки немає (рішення власника 2026-12-16).
    """

    def before_insert(self):
        if not self.deleted_at:
            self.deleted_at = frappe.utils.now_datetime()
        if not self.deleted_by:
            self.deleted_by = frappe.session.user