import json

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.install import CALLS_CARD, CALLS_REPORT, ensure_selling_calls_menu


class TestSellingCallsMenu(IntegrationTestCase):
    def setUp(self):
        frappe.set_user("Administrator")

    def _card_breaks(self):
        return [
            l.label
            for l in frappe.get_doc("Workspace", "Selling").links
            if l.type == "Card Break" and l.label == CALLS_CARD
        ]

    def test_menu_has_calls_card_and_report_once(self):
        ensure_selling_calls_menu()
        ensure_selling_calls_menu()  # повторний migrate нічого не дублює
        ws = frappe.get_doc("Workspace", "Selling")
        self.assertEqual(self._card_breaks(), [CALLS_CARD])
        reports = [l.link_to for l in ws.links if l.type == "Link" and l.link_to == CALLS_REPORT]
        self.assertEqual(reports, [CALLS_REPORT])
        blocks = json.loads(ws.content)
        cards = [b["data"]["card_name"] for b in blocks if b.get("type") == "card"]
        self.assertEqual(cards.count(CALLS_CARD), 1)
