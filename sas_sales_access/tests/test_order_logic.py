"""TZ-07 T4.2 (R-44): логіка полів замовлення (документи, адреса, аванс, LTV, тип розрахунку, рахунок, права напрямків)."""

from unittest.mock import patch

import frappe
from frappe import _dict
from frappe.tests import IntegrationTestCase

from sas_sales_access import dictionaries as d
from sas_sales_access import order_logic as ol


class FakeOrder(_dict):
	def get_doc_before_save(self):
		return None


def _order(**kw):
	base = {
		"name": "SO-X", "customer": None, "cost_center": None, "items": [],
		"sas_buyer_type": d.BUYER_TYPE_FO, "sas_fop": None, "sas_payment_method": d.PAY_PP,
		"sas_payment_status": d.PAY_STATUS_UNPAID, "sas_carrier": ol.SELF_PICKUP,
	}
	base.update(kw)
	return FakeOrder(base)


class TestOrderLogic(IntegrationTestCase):
	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)

	# --- тип розрахунку напрямку ---

	def test_seeded_calc_types(self):
		kinds = {c.name: c.sas_calc_type for c in frappe.get_all("Cost Center", fields=["name", "sas_calc_type"])}
		for name, kind in kinds.items():
			if "Первинка" in name:
				self.assertEqual(kind, ol.CALC_SAW, name)
			if "Віконка" in name:
				self.assertEqual(kind, ol.CALC_WINDOW, name)
			if "Вторинка" in name:
				self.assertEqual(kind, ol.CALC_STANDARD, name)

	def test_saw_fields_cleared_outside_saw_direction(self):
		doc = _order(cost_center=None, sas_eur_usd=1.2, items=[_dict(sas_length_m=3, sas_total_m=6)])
		ol._clear_foreign_direction_fields(doc)
		self.assertEqual(doc["items"][0].sas_length_m, 0)
		self.assertEqual(doc.sas_eur_usd, 0)

	def test_saw_direction_keeps_length(self):
		with patch.object(ol, "calc_type", return_value=ol.CALC_SAW):
			doc = _order(items=[_dict(sas_length_m=3, sas_total_m=6)])
			ol._clear_foreign_direction_fields(doc)
		self.assertEqual(doc["items"][0].sas_length_m, 3)

	# --- адреса ---

	def test_address_required_unless_pickup(self):
		ol._check_delivery_address(_order(sas_carrier=ol.SELF_PICKUP))
		ol._check_delivery_address(_order(sas_carrier=None))
		with self.assertRaises(frappe.ValidationError):
			ol._check_delivery_address(_order(sas_carrier="Нова пошта", sas_recipient_city="Київ"))
		ol._check_delivery_address(
			_order(sas_carrier="Нова пошта", sas_recipient_city="Київ", sas_recipient_region="Київська", sas_recipient_branch="1")
		)

	# --- аванс → статус ---

	def test_advance_sets_prepayment_for_director(self):
		doc = _order(sas_advance=500)
		with patch.object(ol, "has_full_access", return_value=True):
			ol._auto_advance_status(doc)
		self.assertEqual(doc.sas_payment_status, d.PAY_STATUS_ADVANCE)

	def test_advance_by_manager_does_not_change_status(self):
		doc = _order(sas_advance=500)
		with patch.object(ol, "has_full_access", return_value=False):
			ol._auto_advance_status(doc)
		self.assertEqual(doc.sas_payment_status, d.PAY_STATUS_UNPAID)

	def test_advance_does_not_override_paid(self):
		doc = _order(sas_advance=500, sas_payment_status=d.PAY_STATUS_PAID)
		with patch.object(ol, "has_full_access", return_value=True):
			ol._auto_advance_status(doc)
		self.assertEqual(doc.sas_payment_status, d.PAY_STATUS_PAID)

	# --- документи ---

	def _docs(self, **kw):
		code = d.FOP_REAL_CODES[0]
		ol._check_documents(_order(sas_fop=code, **kw))

	def test_receipt_never_blocks_saving(self):
		self._docs(sas_payment_method=d.PAY_COD, sas_receipt_status=None)

	def test_invoice_not_required_until_advance_or_paid(self):
		self._docs(sas_buyer_type=d.BUYER_TYPE_FOP, sas_payment_method=d.PAY_PP)
		with self.assertRaises(frappe.ValidationError):
			self._docs(sas_buyer_type=d.BUYER_TYPE_FOP, sas_payment_method=d.PAY_PP, sas_payment_status=d.PAY_STATUS_PAID)

	def test_cash_method_needs_cash_fop(self):
		with self.assertRaises(frappe.ValidationError):
			self._docs(sas_payment_method=d.PAY_CARD_CASH)

	# --- права напрямків менеджера (User Permission) ---

	def test_user_permission_limits_directions(self):
		centers = frappe.get_all("Cost Center", filters={"is_group": 0}, pluck="name", limit=2)
		self.assertEqual(len(centers), 2)
		email = f"dirtest{frappe.generate_hash(length=5)}@example.com"
		frappe.get_doc({"doctype": "User", "email": email, "first_name": "Т", "send_welcome_email": 0,
			"roles": [{"role": "SAS Sales Manager"}]}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "User Permission", "user": email, "allow": "Cost Center", "for_value": centers[0],
			"apply_to_all_doctypes": 1}).insert(ignore_permissions=True)
		from frappe.permissions import has_user_permission

		own = frappe.new_doc("Sales Order")
		own.cost_center = centers[0]
		foreign = frappe.new_doc("Sales Order")
		foreign.cost_center = centers[1]
		self.assertTrue(has_user_permission(own, email))
		self.assertFalse(has_user_permission(foreign, email))
