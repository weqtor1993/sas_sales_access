import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from sas_sales_access.call_workflow import set_queue_field
from sas_sales_access.customer_assignment import assign_customer_to_managers

MGR_A = "sas-qe-a@example.com"
MGR_B = "sas-qe-b@example.com"
CUST_NAME = "SAS Test Queue Edit"


def _ensure_user(email):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": email.split("@")[0],
				"send_welcome_email": 0,
				"roles": [{"role": "Sales User"}, {"role": "SAS Sales Manager"}],
			}
		).insert(ignore_permissions=True)
	return email


class TestQueueEdit(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.a = _ensure_user(MGR_A)
		cls.b = _ensure_user(MGR_B)
		cls.customer = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": CUST_NAME,
				"customer_type": "Individual",
				"customer_group": "ФО",
				"territory": "All Territories",
				"sphere": [{"sphere": "деревообробка: первинна"}],
			}
		).insert(ignore_permissions=True)
		assign_customer_to_managers(cls.customer.name, [cls.a, cls.b])
		cls.row_a = frappe.db.get_value("Customer Manager", {"parent": cls.customer.name, "user": cls.a}, "name")
		cls.row_b = frappe.db.get_value("Customer Manager", {"parent": cls.customer.name, "user": cls.b}, "name")

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		frappe.delete_doc("Customer", cls.customer.name, force=1, ignore_permissions=True)
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("Customer Manager", self.row_a, {"next_call_date": nowdate(), "competitor": None})
		frappe.db.set_value("Customer Manager", self.row_b, {"next_call_date": nowdate(), "competitor": None})
		frappe.set_user(self.a)

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_manager_moves_own_call_date(self):
		new_date = add_days(nowdate(), 7)
		set_queue_field(self.row_a, "next_call_date", new_date)
		self.assertEqual(str(frappe.db.get_value("Customer Manager", self.row_a, "next_call_date")), new_date)

	def test_empty_call_date_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			set_queue_field(self.row_a, "next_call_date", None)

	def test_past_call_date_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			set_queue_field(self.row_a, "next_call_date", add_days(nowdate(), -1))

	def test_manager_cannot_edit_foreign_row(self):
		with self.assertRaises(frappe.PermissionError):
			set_queue_field(self.row_b, "next_call_date", add_days(nowdate(), 3))

	def test_field_outside_whitelist_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			set_queue_field(self.row_a, "customer_journey", "1")

	def test_competitor_from_customer_sphere_saved(self):
		set_queue_field(self.row_a, "competitor", "fenes")
		self.assertEqual(frappe.db.get_value("Customer Manager", self.row_a, "competitor"), "fenes")

	def test_competitor_from_other_sphere_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			set_queue_field(self.row_a, "competitor", "макіта")

	def test_admin_can_edit_any_row(self):
		frappe.set_user("Administrator")
		set_queue_field(self.row_b, "next_call_date", add_days(nowdate(), 2))
		self.assertEqual(
			str(frappe.db.get_value("Customer Manager", self.row_b, "next_call_date")),
			add_days(nowdate(), 2),
		)
