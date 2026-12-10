import frappe
from frappe import _
from frappe.model.document import Document

from sas_sales_access import dictionaries as d
from sas_sales_access.call_workflow import is_admin


class CustomerManager(Document):
    """Рядок клієнта–менеджера: персональні дані обдзвону (TZ-01 §2.2).

    Менеджер не може обійти воркфлов: статуси зняття і УВ ставляться тільки через call_workflow.
    Адмін (System Manager) править без обмежень.
    """

    def validate(self):
        if is_admin():
            return
        self._validate_direct_status_change()
        if self.customer_journey == "УВ" and not self.removal_reason:
            frappe.throw(_("Для умовної відмови (УВ) вкажіть причину зі списку."))

    def _validate_direct_status_change(self):
        old = None
        if self.name and not self.is_new():
            old = frappe.db.get_value("Customer Manager", self.name, "customer_journey")
        new = self.customer_journey
        if new == old:
            return
        if new in d.CJ_DIRECT_FORBIDDEN:
            frappe.throw(_("Статус «{0}» ставиться тільки через форму зняття з продзвону.").format(new))
        if old in d.CJ_DIRECT_FORBIDDEN:
            frappe.throw(_("Статус «{0}» змінює тільки адміністратор через погодження.").format(old))
