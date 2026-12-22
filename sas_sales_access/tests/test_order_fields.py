"""TZ-07 T4.1а: поля замовлення і права доступу до них (директор, бухгалтер, менеджер)."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import dictionaries as d
from sas_sales_access import order_access, order_fields as of

DIRECTOR = ["System Manager"]
ACCOUNTANT = ["SAS Accountant"]
MANAGER = ["SAS Sales Manager"]


def _field(doctype, fieldname):
	return frappe.get_meta(doctype).get_field(fieldname)


def _levels(role, ptype):
	"""Рівні Sales Order, на яких роль має дозвіл ptype (за Custom DocPerm)."""
	rows = frappe.get_all(
		"Custom DocPerm", filters={"parent": "Sales Order", "role": role, ptype: 1}, fields=["permlevel"]
	)
	return {r.permlevel for r in rows}


class TestOrderFields(IntegrationTestCase):
	# --- поля ---

	def test_all_fields_exist(self):
		for row in of.ORDER_ROWS:
			if row[2] not in ("Section Break", "Column Break", "Tab Break"):
				self.assertIsNotNone(_field("Sales Order", row[0]), row[0])
		for row in of.ITEM_ROWS:
			if row[2] not in ("Section Break", "Column Break"):
				self.assertIsNotNone(_field("Sales Order Item", row[0]), row[0])

	def test_direction_and_supplier_block_is_before_items(self):
		fields = [f.fieldname for f in frappe.get_meta("Sales Order").fields]
		self.assertLess(fields.index("sas_direction"), fields.index("sec_warehouse"))
		self.assertLess(fields.index("sas_supplier"), fields.index("items"))
		self.assertEqual(_field("Sales Order", "sas_supplier").options, "Supplier")

	def test_reconcile_tab_is_second_and_for_director_and_accountant(self):
		fields = frappe.get_meta("Sales Order").fields
		tabs = [f.fieldname for f in fields if f.fieldtype == "Tab Break"]
		self.assertEqual(tabs[:2], ["contact_info", "sas_order_tab"])  # «Деталі» (без Tab Break), «Адреса та контакт», «Звірки»
		self.assertEqual(_field("Sales Order", "sas_order_tab").label, "Звірки")
		self.assertEqual(_field("Sales Order", "sas_order_tab").permlevel, of.LVL_DIR_ACC)
		self.assertEqual(set(of.ORDER_PERMS[of.LVL_DIR_ACC]), {of.DIRECTOR_ROLE, of.ACCOUNTANT_ROLE})

	def test_unused_fields_hidden_and_payment_method_in_statuses(self):
		for name in ("is_subcontracted", "delivery_date", "scan_barcode"):
			self.assertEqual(_field("Sales Order", name).hidden, 1, name)
		names = [f.fieldname for f in frappe.get_meta("Sales Order").fields]
		self.assertGreater(names.index("sas_payment_method"), names.index("sas_status_sec"))
		self.assertLess(names.index("sas_payment_method"), names.index("sas_pay_sec"))

	def test_totals_are_one_block_and_payment_status_before_advance(self):
		fields = frappe.get_meta("Sales Order").fields
		visible_sections = [f.label for f in fields if f.fieldtype == "Section Break" and not f.hidden and f.fieldname in ("section_break_31", "totals_section", "base_totals_section")]
		self.assertEqual(visible_sections, ["Підсумки"])
		names = [f.fieldname for f in fields]
		self.assertLess(names.index("sas_payment_status"), names.index("sas_advance"))
		self.assertGreater(names.index("sas_payment_status"), names.index("sas_pay_sec"))
		self.assertLess(names.index("sas_cost_total"), names.index("sas_status_sec"))

	def test_taxes_are_one_block(self):
		names = [f.fieldname for f in frappe.get_meta("Sales Order").fields]
		self.assertLess(names.index("taxes_section"), names.index("taxes"))
		self.assertLess(names.index("total_taxes_and_charges"), names.index("column_break_38"))
		self.assertEqual(_field("Sales Order", "taxes_section").label, "Податки")
		self.assertEqual(_field("Sales Order", "section_break_40").hidden, 1)

	def test_sales_source_is_mandatory_without_blank_choice(self):
		f = _field("Sales Order", "sas_sales_source")
		self.assertEqual(f.reqd, 1)
		values = f.options.split("\n")[1:]
		self.assertEqual(values[0], "База")
		self.assertNotIn("", values)

	def test_lists_match_dictionaries(self):
		self.assertEqual(_field("Sales Order", "sas_payment_status").options.split("\n"), d.PAYMENT_STATUSES)
		self.assertEqual(_field("Sales Order", "sas_delivery_status").options.split("\n"), d.DELIVERY_STATUSES)
		self.assertEqual(_field("Sales Order", "sas_docs_status").options.split("\n")[1:], d.DOCS_STATUSES)
		self.assertEqual(_field("Sales Order", "sas_receipt_status").options.split("\n")[1:], d.RECEIPT_STATUSES)
		self.assertEqual(_field("Sales Order", "sas_buyer_type").options.split("\n")[1:], d.BUYER_TYPES)
		self.assertEqual(_field("Sales Order", "sas_carrier").options.split("\n")[1:], d.CARRIERS)
		self.assertIn("Самовивіз", d.CARRIERS)

	def test_defaults(self):
		self.assertEqual(_field("Sales Order", "sas_payment_status").default, d.PAY_STATUS_UNPAID)
		self.assertEqual(_field("Sales Order", "sas_delivery_status").default, "в роботі")

	def test_permlevels_of_fields(self):
		expected = {
			"sas_manager": of.LVL_DIR_WRITE,
			"sas_payment_status": of.LVL_PAY,
			"sas_receipt_status": of.LVL_PAY,
			"sas_receipt_no": of.LVL_PAY,
			"sas_receipt_url": of.LVL_PAY,
			"sas_cost_total": of.LVL_COST,
			"sas_profit": of.LVL_COST,
			"sas_margin": of.LVL_COST,
			"sas_batch_profit": of.LVL_COST,
			"sas_cost_lines": of.LVL_COST,
			"sas_salary_percent": of.LVL_DIR_WRITE,
			"sas_eur_usd": of.LVL_DIR_ACC,
			"sas_eur_usd_actual": of.LVL_DIR_ONLY,
			"sas_transfer_pct_actual": of.LVL_DIR_ONLY,
			"sas_salary_paid": of.LVL_DIR_WRITE,
			"sas_reconcile_status": of.LVL_DIR_ACC,
			"sas_reconcile_period": of.LVL_DIR_ACC,
			"sas_reconcile_date": of.LVL_DIR_ACC,
			"sas_delivery_status": 0,
			"sas_ttn": 0,
			"shipping_address_name": 0,
		}
		for name, level in expected.items():
			self.assertEqual(int(_field("Sales Order", name).permlevel or 0), level, name)

	def test_item_fields_permlevels_and_hidden_standard_profit(self):
		for name in ("sas_price_supplier", "sas_price_currency", "sas_extra_cost", "sas_price_in_usd"):
			self.assertEqual(int(_field("Sales Order Item", name).permlevel or 0), of.LVL_COST, name)
		for name in ("sas_delivery_amount", "sas_price_client"):
			self.assertEqual(int(_field("Sales Order Item", name).permlevel or 0), 0, name)
		for name in of.HIDDEN_STANDARD_ITEM_FIELDS:
			self.assertEqual(int(_field("Sales Order Item", name).permlevel or 0), of.LVL_COST, name)

	def test_removed_fields_are_gone(self):
		for name in of.REMOVED_ORDER_FIELDS:
			self.assertFalse(frappe.db.exists("Custom Field", f"Sales Order-{name}"), name)
		for name in of.REMOVED_ITEM_FIELDS:
			self.assertFalse(frappe.db.exists("Custom Field", f"Sales Order Item-{name}"), name)

	def test_supplier_label_is_warehouse(self):
		self.assertEqual(_field("Sales Order Item", "supplier").label, "Постачальник (склад)")

	def test_changes_are_tracked(self):
		self.assertEqual(frappe.get_meta("Sales Order").track_changes, 1)

	# --- права ролей на рівнях ---

	def test_permission_matrix_matches_plan(self):
		for level, roles in of.ORDER_PERMS.items():
			for role in of.ORDER_ROLES:
				for ptype in of.PTYPES:
					want = ptype in roles.get(role, set())
					self.assertEqual(level in _levels(role, ptype), want, f"{role} L{level} {ptype}")

	def test_accountant_does_not_see_costs_or_profit(self):
		self.assertNotIn(of.LVL_COST, _levels(of.ACCOUNTANT_ROLE, "read"))
		self.assertIn(of.LVL_COST, _levels(of.MANAGER_ROLE, "read"))
		self.assertIn(of.LVL_COST, _levels(of.DIRECTOR_ROLE, "read"))

	def test_manager_does_not_see_reconcile_or_rates_with_margin(self):
		self.assertNotIn(of.LVL_DIR_ACC, _levels(of.MANAGER_ROLE, "read"))
		self.assertNotIn(of.LVL_DIR_ONLY, _levels(of.MANAGER_ROLE, "read"))
		self.assertNotIn(of.LVL_DIR_ONLY, _levels(of.ACCOUNTANT_ROLE, "read"))

	def test_payment_status_and_receipt_not_writable_by_manager(self):
		self.assertIn(of.LVL_PAY, _levels(of.MANAGER_ROLE, "read"))
		self.assertNotIn(of.LVL_PAY, _levels(of.MANAGER_ROLE, "write"))
		self.assertIn(of.LVL_PAY, _levels(of.ACCOUNTANT_ROLE, "write"))
		self.assertIn(of.LVL_PAY, _levels(of.DIRECTOR_ROLE, "write"))

	def test_only_director_changes_manager_and_salary(self):
		self.assertEqual(
			{r for r in of.ORDER_ROLES if of.LVL_DIR_WRITE in _levels(r, "write")}, {of.DIRECTOR_ROLE}
		)

	def test_only_director_deletes_and_manager_cannot_submit(self):
		self.assertEqual({r for r in of.ORDER_ROLES if 0 in _levels(r, "delete")}, {of.DIRECTOR_ROLE})
		self.assertNotIn(0, _levels(of.MANAGER_ROLE, "submit"))
		self.assertIn(0, _levels(of.MANAGER_ROLE, "create"))
		self.assertNotIn(0, _levels(of.ACCOUNTANT_ROLE, "create"))

	def test_ensure_is_idempotent(self):
		before = frappe.db.count("Custom DocPerm", {"parent": "Sales Order"})
		fields = frappe.db.count("Custom Field", {"dt": "Sales Order", "fieldname": ["like", "sas_%"]})
		of.ensure_order_base()
		self.assertEqual(frappe.db.count("Custom DocPerm", {"parent": "Sales Order"}), before)
		self.assertEqual(frappe.db.count("Custom Field", {"dt": "Sales Order", "fieldname": ["like", "sas_%"]}), fields)


def _order(**kw):
	values = {
		"doctype": "Sales Order",
		"sas_manager": "mgr@example.com",
		"sas_payment_status": d.PAY_STATUS_UNPAID,
		"sas_delivery_status": "в роботі",
		"sas_docs_status": d.DOCS_NOT_NEEDED,
		"items": [{"doctype": "Sales Order Item", "name": "row1", "item_code": "X", "qty": 1, "rate": 10}],
	}
	values.update(kw)
	return frappe.get_doc(values)


class TestOrderAccess(IntegrationTestCase):
	def _validate(self, before, after, roles):
		after._doc_before_save = before
		with patch.object(frappe, "get_roles", return_value=roles):
			order_access.validate_order(after)

	def test_list_filter_for_manager_only(self):
		with patch.object(frappe, "get_roles", return_value=MANAGER):
			self.assertIn("sas_manager", order_access.order_conditions("mgr@example.com"))
		for roles in (DIRECTOR, ACCOUNTANT):
			with patch.object(frappe, "get_roles", return_value=roles):
				self.assertEqual(order_access.order_conditions("x@example.com"), "")

	def test_manager_opens_only_own_order(self):
		with patch.object(frappe, "get_roles", return_value=MANAGER):
			self.assertTrue(order_access.order_permission(_order(), "read", "mgr@example.com"))
			self.assertFalse(order_access.order_permission(_order(), "read", "other@example.com"))
			self.assertFalse(order_access.order_permission(_order(), "write", "other@example.com"))
			self.assertTrue(order_access.order_permission(frappe.new_doc("Sales Order"), "create", "other@example.com"))
		with patch.object(frappe, "get_roles", return_value=ACCOUNTANT):
			self.assertTrue(order_access.order_permission(_order(), "read", "acc@example.com"))

	def test_manager_is_assigned_to_creator_and_cannot_be_changed_by_manager(self):
		new = _order(sas_manager=None)
		with patch.object(frappe, "get_roles", return_value=MANAGER), patch.dict(frappe.session, {"user": "mgr@example.com"}):
			new._doc_before_save = None
			order_access.validate_order(new)
		self.assertEqual(new.sas_manager, "mgr@example.com")
		after = _order(sas_manager="other@example.com")
		self._validate(_order(), after, MANAGER)
		self.assertEqual(after.sas_manager, "mgr@example.com")

	def test_director_can_set_manager(self):
		after = _order(sas_manager="other@example.com")
		self._validate(_order(), after, DIRECTOR)
		self.assertEqual(after.sas_manager, "other@example.com")

	def test_paid_order_locked_for_manager_except_delivery_status(self):
		before = _order(sas_payment_status=d.PAY_STATUS_PAID)
		after = _order(sas_payment_status=d.PAY_STATUS_PAID, sas_delivery_status="в дорозі")
		self._validate(before, after, MANAGER)  # лише статус доставки — можна
		for change in ({"sas_carrier": "Нова пошта"}, {"sas_ttn": "123"}, {"sas_advance": 5}):
			with self.assertRaises(frappe.PermissionError, msg=str(change)):
				self._validate(_order(sas_payment_status=d.PAY_STATUS_PAID), _order(sas_payment_status=d.PAY_STATUS_PAID, **change), MANAGER)

	def test_paid_order_locked_for_manager_rows(self):
		before = _order(sas_payment_status=d.PAY_STATUS_PAID)
		after = _order(
			sas_payment_status=d.PAY_STATUS_PAID,
			items=[{"doctype": "Sales Order Item", "name": "row1", "item_code": "X", "qty": 2, "rate": 10}],
		)
		with self.assertRaises(frappe.PermissionError):
			self._validate(before, after, MANAGER)

	def test_paid_order_editable_by_director_and_accountant(self):
		for roles in (DIRECTOR, ACCOUNTANT):
			before = _order(sas_payment_status=d.PAY_STATUS_PAID)
			after = _order(sas_payment_status=d.PAY_STATUS_PAID, sas_ttn="Петро")
			self._validate(before, after, roles)

	def test_unpaid_order_editable_by_manager(self):
		self._validate(_order(), _order(sas_ttn="1"), MANAGER)

	def test_manager_cannot_set_signed_docs_status(self):
		for status in (d.DOCS_ISSUED, d.DOCS_SENT):
			self._validate(_order(), _order(sas_docs_status=status), MANAGER)
		with self.assertRaises(frappe.PermissionError):
			self._validate(_order(), _order(sas_docs_status=d.DOCS_SIGNED), MANAGER)
		with self.assertRaises(frappe.PermissionError):
			self._validate(_order(sas_docs_status=d.DOCS_SIGNED), _order(sas_docs_status=d.DOCS_SENT), MANAGER)

	def test_accountant_and_director_set_signed_docs_status(self):
		for roles in (ACCOUNTANT, DIRECTOR):
			self._validate(_order(), _order(sas_docs_status=d.DOCS_SIGNED), roles)
