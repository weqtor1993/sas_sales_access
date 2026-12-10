import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.install import OVERVIEW_MOVED_FIELDS, ensure_customer_overview_order


class TestCustomerLayout(IntegrationTestCase):
    """TZ-04 Q-1 (варіант А) і v1.2: порядок вкладок і полів картки Customer."""

    def _names(self):
        return [f.fieldname for f in frappe.get_meta("Customer", cached=False).fields]

    def test_order_of_overview_blocks(self):
        names = self._names()
        order = ["overview_tab", "call_history_html", "call_block_html", "overview_html", "managers_tab"]
        positions = [names.index(n) for n in order]
        self.assertEqual(positions, sorted(positions))

    def test_moved_fields_are_in_overview(self):
        names = self._names()
        overview_end = names.index("managers_tab")
        for field in OVERVIEW_MOVED_FIELDS:
            self.assertIn(field, names)
            self.assertLess(names.index("overview_html"), names.index(field))
            self.assertLess(names.index(field), overview_end)

    def test_details_tab_keeps_erpnext_fields(self):
        names = self._names()
        details = names.index("details_tab")
        self.assertGreater(names.index("default_currency"), details)
        self.assertGreater(names.index("loyalty_program"), details)

    def test_overview_order_is_idempotent(self):
        before = self._names()
        ensure_customer_overview_order()
        frappe.clear_cache(doctype="Customer")
        self.assertEqual(self._names(), before)

    def test_account_manager_is_hidden(self):
        self.assertTrue(frappe.get_meta("Customer", cached=False).get_field("account_manager").hidden)
