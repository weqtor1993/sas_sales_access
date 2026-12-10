import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.install import MANAGERS_LAYOUT, OVERVIEW_LAYOUT, ensure_customer_overview_order


class TestCustomerLayout(IntegrationTestCase):
    """TZ-04 v1.3: порядок блоків «Огляду» і вкладки «По менеджерах» картки Customer."""

    def _names(self):
        return [f.fieldname for f in frappe.get_meta("Customer", cached=False).fields]

    def _pos(self, names, field):
        return names.index(field)

    def test_layout_fields_exist(self):
        names = self._names()
        for field in [*OVERVIEW_LAYOUT, *MANAGERS_LAYOUT]:
            self.assertIn(field, names, field)

    def test_overview_blocks_in_order(self):
        names = self._names()
        # Порядок — як налаштовано власником в адмінці (знімок 2026-12-10). ov_sec_2 і ov_sec_6 не в розкладці.
        order = [
            "overview_tab", "ov_sec_1", "customer_name", "ov_col_1", "acquired_date",
            "customer_primary_contact", "mobile_no", "email_id",
            "ov_sec_3", "call_fields_html", "call_funnel_html", "call_competitor_html",
            "custom_column_break_pmpte", "call_ad_channel_html", "sphere",
            "ov_sec_4", "call_history_html", "ov_col_3", "call_block_html", "call_task_html",
            "ov_sec_5", "overview_html",
            "section_break_hwkr", "default_currency", "loyalty_points_tab", "loyalty_program_tier",
            "managers_tab",
        ]
        positions = [self._pos(names, n) for n in order]
        self.assertEqual(positions, sorted(positions))

    def test_block_one_columns(self):
        names = self._names()
        # Ліва колонка блоку 1 — назва, тип, група; права — територія, псевдонім, дата знайомства.
        self.assertLess(self._pos(names, "customer_group"), self._pos(names, "ov_col_1"))
        self.assertLess(self._pos(names, "ov_col_1"), self._pos(names, "territory"))
        self.assertLess(self._pos(names, "acquired_date"), self._pos(names, "ov_sec_3"))

    def test_contacts_are_in_overview_and_tab_hidden(self):
        names = self._names()
        # телефон і email — у «Огляді» (блок 1 після адреси), вкладка «Address & Contact» вже не показується
        self.assertLess(self._pos(names, "acquired_date"), self._pos(names, "mobile_no"))
        self.assertLess(self._pos(names, "mobile_no"), self._pos(names, "ov_sec_3"))
        self.assertTrue(frappe.get_meta("Customer", cached=False).get_field("contact_and_address_tab").hidden)

    def test_managers_table_first_in_tab(self):
        names = self._names()
        self.assertLess(self._pos(names, "managers_tab"), self._pos(names, "managers"))
        self.assertLess(self._pos(names, "managers"), self._pos(names, "managers_by_manager"))

    def test_details_keeps_fields_not_moved(self):
        names = self._names()
        details = self._pos(names, "details_tab")
        for field in ["gender", "accounting_tab"]:
            self.assertGreater(self._pos(names, field), details, field)

    def test_overview_order_is_idempotent(self):
        before = self._names()
        ensure_customer_overview_order()
        frappe.clear_cache(doctype="Customer")
        self.assertEqual(self._names(), before)

    def test_account_manager_is_hidden(self):
        self.assertTrue(frappe.get_meta("Customer", cached=False).get_field("account_manager").hidden)
