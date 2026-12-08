import frappe
from frappe.tests import IntegrationTestCase

from frappe.desk.form.assign_to import add as assign_add
from frappe.desk.form.assign_to import remove as assign_remove

from sas_sales_access.permissions import RESTRICTED_ROLE

MGR_A = "sas-test-a@example.com"
MGR_B = "sas-test-b@example.com"


def _ensure_user(email):
    if not frappe.db.exists("User", email):
        frappe.get_doc(
            {
                "doctype": "User",
                "email": email,
                "first_name": email.split("@")[0],
                "send_welcome_email": 0,
                "roles": [{"role": "Sales User"}, {"role": RESTRICTED_ROLE}],
            }
        ).insert(ignore_permissions=True)
    return email


def _make_lead(owner, phone):
    return frappe.get_doc(
        {"doctype": "CRM Lead", "first_name": "Client", "lead_owner": owner, "mobile_no": phone}
    ).insert(ignore_permissions=True)


def _make_deal(lead, owner, organization):
    return frappe.get_doc(
        {
            "doctype": "CRM Deal",
            "lead": lead.name,
            "deal_owner": owner,
            "organization": organization,
        }
    ).insert(ignore_permissions=True)


class TestManagerVisibility(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.a = _ensure_user(MGR_A)
        cls.b = _ensure_user(MGR_B)

        cls.org = frappe.get_doc(
            {"doctype": "CRM Organization", "organization_name": "SAS Test Org"}
        ).insert(ignore_permissions=True)

        cls.lead_a = _make_lead(cls.a, "+380000000001")
        cls.lead_b = _make_lead(cls.b, "+380000000002")
        cls.deal_a = _make_deal(cls.lead_a, cls.a, cls.org.name)
        cls.deal_b = _make_deal(cls.lead_b, cls.b, cls.org.name)

        cls.note_a = frappe.get_doc(
            {
                "doctype": "FCRM Note",
                "title": "A note",
                "reference_doctype": "CRM Deal",
                "reference_docname": cls.deal_a.name,
            }
        ).insert(ignore_permissions=True)
        cls.note_b = frappe.get_doc(
            {
                "doctype": "FCRM Note",
                "title": "B note",
                "reference_doctype": "CRM Deal",
                "reference_docname": cls.deal_b.name,
            }
        ).insert(ignore_permissions=True)

    def tearDown(self):
        frappe.set_user("Administrator")

    def _visible(self, doctype, user):
        frappe.set_user(user)
        try:
            return set(frappe.get_list(doctype, pluck="name", limit=0))
        finally:
            frappe.set_user("Administrator")

    def test_manager_sees_only_own_deals(self):
        visible = self._visible("CRM Deal", self.a)
        self.assertIn(self.deal_a.name, visible)
        self.assertNotIn(self.deal_b.name, visible)

    def test_manager_sees_only_own_leads(self):
        visible = self._visible("CRM Lead", self.a)
        self.assertIn(self.lead_a.name, visible)
        self.assertNotIn(self.lead_b.name, visible)

    def test_manager_sees_only_own_notes(self):
        visible = self._visible("FCRM Note", self.a)
        self.assertIn(self.note_a.name, visible)
        self.assertNotIn(self.note_b.name, visible)

    def test_direct_access_to_foreign_deal_denied(self):
        frappe.set_user(self.a)
        try:
            self.assertFalse(frappe.has_permission("CRM Deal", "read", self.deal_b.name))
            self.assertTrue(frappe.has_permission("CRM Deal", "read", self.deal_a.name))
        finally:
            frappe.set_user("Administrator")

    def test_direct_access_to_foreign_note_denied(self):
        frappe.set_user(self.a)
        try:
            doc = frappe.get_doc("FCRM Note", self.note_b.name)
            self.assertFalse(frappe.has_permission("FCRM Note", "read", doc))
        finally:
            frappe.set_user("Administrator")

    def test_assignment_transfers_deal_and_grants_access(self):
        # CRM semantics: assigning a deal makes the assignee its owner (deal_owner).
        # So handing a deal to a colleague = reassigning it. The test uses its own deal.
        lead = _make_lead(self.b, "+380000000003")
        deal = _make_deal(lead, self.b, self.org.name)
        self.assertNotIn(deal.name, self._visible("CRM Deal", self.a))

        # Same path the CRM UI uses: add the new assignee, then remove the old one.
        assign_add(
            {"doctype": "CRM Deal", "name": deal.name, "assign_to": [self.a], "description": "handover"}
        )
        assign_remove("CRM Deal", deal.name, self.b)

        self.assertIn(deal.name, self._visible("CRM Deal", self.a))
        self.assertNotIn(deal.name, self._visible("CRM Deal", self.b))

    def test_timeline_denied_for_foreign_deal(self):
        from crm.api.activities import get_activities

        frappe.set_user(self.a)
        try:
            with self.assertRaises(frappe.PermissionError):
                get_activities(self.deal_b.name)
            self.assertIsNotNone(get_activities(self.deal_a.name))
        finally:
            frappe.set_user("Administrator")

    def test_administrator_sees_everything(self):
        visible = self._visible("CRM Deal", "Administrator")
        self.assertIn(self.deal_a.name, visible)
        self.assertIn(self.deal_b.name, visible)
