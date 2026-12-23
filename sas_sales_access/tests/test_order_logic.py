"""TZ-07 T4.2 (R-44): логіка полів замовлення (документи, адреса, аванс, LTV, тип розрахунку, рахунок, права напрямків)."""

from unittest.mock import patch

import frappe
from frappe import _dict
from frappe.tests import IntegrationTestCase

from sas_sales_access import dictionaries as d
from sas_sales_access import fop as fop_mod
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

	def test_window_coefficient_cleared_outside_window_direction(self):
		doc = _order(cost_center=None, sas_eur_usd=1.2, items=[_dict()])
		ol._clear_foreign_direction_fields(doc)
		self.assertEqual(doc.sas_eur_usd, 0)

	# --- адреса ---

	def test_address_required_unless_pickup(self):
		ol._check_delivery_address(_order(sas_carrier=ol.SELF_PICKUP))
		ol._check_delivery_address(_order(sas_carrier=None))
		with self.assertRaises(frappe.ValidationError):
			ol._check_delivery_address(_order(sas_carrier="Нова пошта", shipping_address_name="A-1"))
		ol._check_delivery_address(_order(sas_carrier="Нова пошта", shipping_address_name="A-1", contact_person="C-1"))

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
		code = fop_mod.fop_warehouse(d.FOP_REAL_CODES[0])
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


class TestSawPicker(IntegrationTestCase):
	"""Кнопка «Додати стрічкове полотно»: постачальники і полотна для вибору (R-49)."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		row = frappe.db.sql(
			"""select ip.supplier, ip.item_code from `tabItem Price` ip join `tabItem` i on i.name = ip.item_code
			where i.item_group = %s and ip.buying = 1 and ifnull(ip.supplier, '') != '' limit 1""", ol.SAW_GROUP,
		)
		self.supplier, self.saw = row[0]

	def _suppliers(self):
		return {r[0] for r in ol.saw_supplier_query("Supplier", "", "name", 0, 100, {})}

	def test_only_saw_suppliers_are_offered(self):
		names = self._suppliers()
		self.assertIn(self.supplier, names)
		self.assertNotIn("Konig", names)  # віконка: пил немає

	def test_items_limited_to_supplier(self):
		items = {r[0] for r in ol.saw_item_query("Item", "", "name", 0, 500, {"supplier": self.supplier})}
		self.assertIn(self.saw, items)
		other = next(s for s in self._suppliers() if s != self.supplier)
		self.assertNotIn(self.saw, {r[0] for r in ol.saw_item_query("Item", self.saw, "name", 0, 500, {"supplier": other})}
			if not frappe.db.exists("Item Price", {"item_code": self.saw, "supplier": other}) else set())

	def test_no_items_without_supplier(self):
		self.assertEqual(ol.saw_item_query("Item", "", "name", 0, 20, {"supplier": ""}), [])
		self.assertEqual(ol.saw_item_query("Item", "", "name", 0, 20, {}), [])

	def test_manager_sees_only_own_suppliers(self):
		own, foreign = [s for s in sorted(self._suppliers())][:2]
		email = f"sawtest{frappe.generate_hash(length=5)}@example.com"
		frappe.get_doc({"doctype": "User", "email": email, "first_name": "Т", "send_welcome_email": 0,
			"roles": [{"role": "SAS Sales Manager"}]}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "User Permission", "user": email, "allow": "Supplier", "for_value": own,
			"apply_to_all_doctypes": 1}).insert(ignore_permissions=True)
		frappe.set_user(email)
		self.assertEqual(self._suppliers(), {own})
		self.assertEqual(ol.saw_item_query("Item", "", "name", 0, 20, {"supplier": foreign}), [])


class TestSawWeldLink(IntegrationTestCase):
	"""R-50: зв'язок «полотно → спайка» на ціні полотна у постачальника."""

	def setUp(self):
		self.addCleanup(frappe.db.rollback)

	def test_all_saw_prices_have_a_weld_from_same_supplier(self):
		rows = frappe.db.sql(
			"""select ip.item_code, ip.supplier, ip.sas_weld_item from `tabItem Price` ip join `tabItem` i on i.name = ip.item_code
			where i.item_group = %s and ip.buying = 1 and ip.valid_upto is null and ifnull(ip.supplier, '') != ''""", ol.SAW_GROUP,
			as_dict=True,
		)
		self.assertGreater(len(rows), 300)
		self.assertTrue(all(r.sas_weld_item for r in rows), "є полотна без спайки")
		for supplier in {r.supplier for r in rows}:
			offered = {x[0] for x in ol.saw_weld_query("Item", "", "name", 0, 50, {"supplier": supplier})}
			self.assertTrue({r.sas_weld_item for r in rows if r.supplier == supplier} <= offered, supplier)

	def test_weld_default_for_saw(self):
		self.assertEqual(ol.get_saw_weld("Armoth GTS 35x1,0 roh", "Омікс"), "Спайка звичайна")
		self.assertEqual(ol.get_saw_weld("Armoth GTS 35x1,0 roh", ""), "")

	def test_weld_list_limited_to_supplier(self):
		fesyuk = {x[0] for x in ol.saw_weld_query("Item", "", "name", 0, 50, {"supplier": "Фесюк"})}
		self.assertEqual(fesyuk, {"Спайка звичайна"})
		self.assertEqual(ol.saw_weld_query("Item", "", "name", 0, 50, {"supplier": ""}), [])

	def test_link_must_be_weld_with_price_from_same_supplier(self):
		price = frappe.get_doc("Item Price", {"item_code": "Armoth GTS 35x1,0 roh", "supplier": "Омікс", "valid_upto": ["is", "not set"]})
		price.sas_weld_item = "Armoth GTS 35x1,0 roh"  # не спайка
		with self.assertRaises(frappe.ValidationError):
			price.save()
		price.sas_weld_item = "Спайка Wood-Mizer"  # спайка, але ціни в Омікса немає
		with self.assertRaises(frappe.ValidationError):
			price.save()


class TestDirectionSupplier(IntegrationTestCase):
	"""R-51: замовлення = один напрямок + один постачальник; позиції мають відповідати."""

	def _doc(self, rows, **kw):
		base = {"sas_direction": "D1", "sas_supplier": "S1", "cost_center": None, "items": [_dict(r) for r in rows]}
		base.update(kw)
		return _order(**base)

	def test_new_order_needs_direction_and_supplier(self):
		for kw in ({"sas_direction": None}, {"sas_supplier": None}):
			with self.assertRaises(frappe.ValidationError):
				ol._check_direction_supplier(self._doc([], **kw), None)

	def test_new_rows_get_order_values(self):
		doc = self._doc([{"name": "n1", "supplier": None, "cost_center": "Main - okt"}])
		ol._check_direction_supplier(doc, None)
		self.assertEqual((doc.cost_center, doc["items"][0].supplier, doc["items"][0].cost_center), ("D1", "S1", "D1"))

	def test_new_row_with_foreign_supplier_rejected(self):
		with self.assertRaises(frappe.ValidationError) as cm:
			ol._check_direction_supplier(self._doc([{"name": "n1", "supplier": "S2"}]), None)
		self.assertIn("постачальнику", str(cm.exception))

	def test_changing_supplier_with_saved_rows_rejected_with_reason(self):
		row = {"name": "r1", "supplier": "S1", "cost_center": "D1"}
		before = _dict(sas_direction="D1", sas_supplier="S1", items=[_dict(row)])
		doc = self._doc([row], sas_supplier="S2")
		with self.assertRaises(frappe.ValidationError) as cm:
			ol._check_direction_supplier(doc, before)
		msg = str(cm.exception)
		self.assertIn("постачальнику", msg)
		self.assertNotIn("напрямку", msg)

	def test_changing_direction_and_supplier_reports_both(self):
		row = {"name": "r1", "supplier": "S1", "cost_center": "D1"}
		before = _dict(sas_direction="D1", sas_supplier="S1", items=[_dict(row)])
		doc = self._doc([row], sas_direction="D2", sas_supplier="S2")
		with self.assertRaises(frappe.ValidationError) as cm:
			ol._check_direction_supplier(doc, before)
		self.assertTrue("напрямку" in str(cm.exception) and "постачальнику" in str(cm.exception))

	def test_change_allowed_when_rows_removed(self):
		row = {"name": "r1", "supplier": "S1", "cost_center": "D1"}
		before = _dict(sas_direction="D1", sas_supplier="S1", items=[_dict(row)])
		doc = self._doc([], sas_supplier="S2")
		ol._check_direction_supplier(doc, before)  # без помилки

	def test_legacy_order_without_supplier_is_not_checked(self):
		before = _dict(sas_direction=None, sas_supplier=None, items=[])
		doc = self._doc([{"name": "r1", "supplier": "X"}], sas_supplier=None)
		ol._check_direction_supplier(doc, before)
		self.assertEqual(doc.cost_center, "D1")

	def test_supplier_query_manager_sees_only_allowed(self):
		with patch.object(ol, "_supplier_limits", return_value={"__none__"}):
			self.assertEqual(ol.order_supplier_query("Supplier", "", "name", 0, 20, {"direction": ""}), [])


class TestRowDefaults(IntegrationTestCase):
	"""R-53: позиції лише вибраного постачальника, дані рядка одразу після вибору позиції."""

	def _supplier_with_prices(self):
		row = frappe.db.sql(
			"""select supplier, item_code from `tabItem Price` where buying = 1 and ifnull(supplier, '') != '' and sas_rrp > 0
			and (valid_upto is null or valid_upto >= curdate()) limit 1""", as_dict=True,
		)
		if not row:
			self.skipTest("немає цін із РРЦ")
		return row[0]

	def test_items_limited_to_supplier(self):
		pair = self._supplier_with_prices()
		names = [r[0] for r in ol.supplier_item_query("Item", "", "name", 0, 500, {"supplier": pair.supplier})]
		self.assertIn(pair.item_code, names)
		other = frappe.db.sql_list("select distinct supplier from `tabItem Price` where buying = 1 and supplier != %s limit 1", pair.supplier)
		if other:
			foreign = frappe.db.sql_list(
				"""select distinct item_code from `tabItem Price` where buying = 1 and supplier = %s and item_code not in
				(select item_code from `tabItem Price` where buying = 1 and supplier = %s)""", (other[0], pair.supplier))
			self.assertFalse(set(foreign) & set(names))

	def test_no_items_without_supplier(self):
		self.assertEqual(ol.supplier_item_query("Item", "", "name", 0, 20, {"supplier": ""}), [])

	def test_row_defaults_fill_prices_and_rates(self):
		pair = self._supplier_with_prices()
		out = ol.row_defaults(pair.item_code, pair.supplier)
		self.assertTrue(out.get("sas_price_client"))
		self.assertTrue(out.get("sas_price_client_currency"))
		if out["sas_price_client_currency"] == "EUR" and out.get("sas_rate_client"):
			self.assertEqual(out["rate"], round(out["sas_price_client"] * out["sas_rate_client"], 2))

	def test_row_defaults_hide_dealer_price_from_accountant(self):
		pair = self._supplier_with_prices()
		with patch.object(frappe, "get_roles", return_value=["SAS Accountant"]):
			out = ol.row_defaults(pair.item_code, pair.supplier)
		self.assertNotIn("sas_price_supplier", out)


class TestFopWarehouse(IntegrationTestCase):
	"""R-56/R-57: ФОП = склад; склад-джерело замовлення = ФОП."""

	def test_fops_are_warehouses_and_defaults_removed(self):
		for code in d.FOP_REAL_CODES + [d.FOP_CASH_CODE]:
			self.assertTrue(fop_mod.fop_warehouse(code), code)
		for name in ("Finished Goods", "Goods In Transit", "Work In Progress", "Stores"):
			self.assertFalse(frappe.db.exists("Warehouse", {"warehouse_name": name}), name)

	def test_order_and_rows_get_fop_warehouse(self):
		wh = fop_mod.fop_warehouse(d.FOP_REAL_CODES[0])
		doc = _order(sas_fop=wh, items=[_dict(warehouse="X"), _dict(warehouse=None)])
		ol._set_fop_warehouse(doc)
		self.assertEqual(doc.set_warehouse, wh)
		self.assertEqual([r.warehouse for r in doc["items"]], [wh] * 2)

	def test_paid_order_keeps_its_warehouse(self):
		wh = fop_mod.fop_warehouse(d.FOP_REAL_CODES[0])
		doc = _order(sas_fop=wh, sas_payment_status=d.PAY_STATUS_PAID, set_warehouse="Old", items=[_dict(warehouse="Old")])
		ol._set_fop_warehouse(doc)
		self.assertEqual(doc.set_warehouse, "Old")

	def test_non_fop_warehouse_rejected(self):
		other = frappe.db.get_value("Warehouse", {"sas_is_fop": 0, "is_group": 0})
		if not other:
			self.skipTest("немає складу, що не є ФОПом")
		with self.assertRaises(frappe.ValidationError):
			ol._check_documents(_order(sas_fop=other))

	def test_manager_and_accountant_can_read_warehouses(self):
		for role in ("SAS Sales Manager", "SAS Accountant"):
			self.assertTrue(frappe.db.exists("Custom DocPerm", {"parent": "Warehouse", "role": role, "read": 1}), role)


class TestBatches(IntegrationTestCase):
	"""R-60: номер партії — лише для постачальників з перемикачем «Постачає партіями»."""

	def setUp(self):
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.db.rollback)

	def test_batch_required_for_batch_supplier(self):
		with self.assertRaises(frappe.ValidationError):
			ol._check_batch(_order(sas_supplier="S", sas_uses_batches=1, sas_batch_no=""))
		with self.assertRaises(frappe.ValidationError):
			ol._check_batch(_order(sas_supplier="S", sas_uses_batches=1, sas_batch_no="   "))
		doc = _order(sas_supplier="S", sas_uses_batches=1, sas_batch_no=" П-12 ")
		ol._check_batch(doc)
		self.assertEqual(doc.sas_batch_no, "П-12")

	def test_batch_not_stored_for_ordinary_supplier(self):
		doc = _order(sas_supplier="S", sas_uses_batches=0, sas_batch_no="П-12", sas_batch_profit=5)
		ol._check_batch(doc)
		self.assertFalse(doc.sas_batch_no)
		self.assertEqual(doc.sas_batch_profit, 0)

	def test_legacy_order_without_supplier_untouched(self):
		doc = _order(sas_uses_batches=0, sas_batch_no="СТАРА")
		ol._check_batch(doc)
		self.assertEqual(doc.sas_batch_no, "СТАРА")

	def test_supplier_switch_is_read_without_supplier_permission(self):
		name = frappe.get_all("Supplier", pluck="name", limit=1)[0]
		frappe.db.set_value("Supplier", name, "sas_uses_batches", 1)
		self.assertTrue(ol.supplier_uses_batches(name))
		frappe.db.set_value("Supplier", name, "sas_uses_batches", 0)
		self.assertFalse(ol.supplier_uses_batches(name))
		self.assertFalse(ol.supplier_uses_batches(None))

	def test_flag_follows_supplier_and_paid_order_keeps_it(self):
		name = frappe.get_all("Supplier", pluck="name", limit=1)[0]
		frappe.db.set_value("Supplier", name, "sas_uses_batches", 1)
		doc = _order(sas_supplier=name)
		ol._set_uses_batches(doc)
		self.assertEqual(doc.sas_uses_batches, 1)
		paid = _order(sas_supplier=name, sas_payment_status=d.PAY_STATUS_PAID, sas_uses_batches=0)
		ol._set_uses_batches(paid)
		self.assertEqual(paid.sas_uses_batches, 0)
