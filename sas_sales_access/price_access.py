"""TZ-07 T2.3b / T2.6 (R-39, R-37): права менеджера на позиції і ціни за перемикачем на постачальнику;
прапорець застарілих цін.

Менеджер = користувач без ролі System Manager. Адміністратор (будь-який System Manager) може все.
Менеджер: бачить Item Price лише постачальників з увімкненим перемикачем, створює/змінює їх, видаляти не може.
Item: створює/змінює, якщо серед постачальників позиції (Item Supplier) є постачальник з перемикачем.
"""

import frappe
from frappe import _
from frappe.utils import add_days, getdate, nowdate

FLAG = "sas_managers_edit_prices"


def _is_admin(user):
	return "System Manager" in frappe.get_roles(user)


def _flagged_suppliers():
	return frappe.get_all("Supplier", filters={FLAG: 1}, pluck="name")


def _supplier_allowed(supplier):
	return bool(supplier) and bool(frappe.db.get_value("Supplier", supplier, FLAG))


def item_price_conditions(user=None):
	user = user or frappe.session.user
	if _is_admin(user):
		return ""
	names = _flagged_suppliers()
	if not names:
		return "1=0"
	return "`tabItem Price`.`supplier` in ({})".format(", ".join(frappe.db.escape(n) for n in names))


def item_price_permission(doc, ptype=None, user=None, debug=False):
	"""Frappe: будь-що, крім True, — відмова. True означає «не заперечую» (ролі вирішують решту)."""
	user = user or frappe.session.user
	if _is_admin(user):
		return True
	if ptype == "delete":
		return False
	if ptype in ("create", "write", "submit", "cancel", "amend"):
		return _supplier_allowed(doc.get("supplier"))
	if ptype in ("read", "select", None):
		return _supplier_allowed(doc.get("supplier"))
	return True


def item_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if _is_admin(user):
		return True
	if ptype == "delete":
		return False
	if ptype in ("create", "write"):
		return any(_supplier_allowed(r.supplier) for r in doc.get("supplier_items") or [])
	return True


def supplier_validate(doc, method=None):
	"""Перемикачі змінює лише адміністратор."""
	if _is_admin(frappe.session.user):
		return
	before = doc.get_doc_before_save()
	if before is None:
		changed = bool(doc.get(FLAG) or doc.get("sas_stale_highlight") or doc.get("sas_uses_batches"))
	else:
		changed = any(
			(before.get(f) or 0) != (doc.get(f) or 0) for f in (FLAG, "sas_stale_highlight", "sas_stale_days", "sas_uses_batches")
		)
	if changed:
		frappe.throw(frappe._("Перемикачі прайсу змінює лише адміністратор."), frappe.PermissionError)


def supplier_on_update(doc, method=None):
	refresh_stale(doc.name)


def item_price_validate(doc, method=None):
	doc.sas_is_stale = 1 if is_stale(doc) else 0
	check_weld_link(doc)


def check_weld_link(doc):
	"""R-50: спайка до полотна — лише товар групи «Спайка», що має поточну ціну в цього ж постачальника."""
	weld = doc.get("sas_weld_item")
	if not weld:
		return
	if frappe.db.get_value("Item", weld, "item_group") != "Спайка":
		frappe.throw(_("«{0}» не належить до групи «Спайка»").format(weld))
	today = nowdate()
	if not frappe.db.sql(
		"""select 1 from `tabItem Price` where item_code = %s and supplier = %s and buying = 1
		and (valid_from is null or valid_from <= %s) and (valid_upto is null or valid_upto >= %s) limit 1""",
		(weld, doc.get("supplier"), today, today),
	):
		frappe.throw(_("У постачальника {0} немає ціни на «{1}» — спершу додайте її").format(doc.get("supplier"), weld))


def is_stale(price, today=None):
	"""Ціна застаріла: у постачальника увімкнено підсвічування, ціна чинна, а від дати підтвердження
	(або «Діє з») минуло більше за задане число днів."""
	supplier = price.get("supplier")
	if not supplier:
		return False
	flag, days = frappe.db.get_value("Supplier", supplier, ["sas_stale_highlight", "sas_stale_days"]) or (0, 0)
	if not flag:
		return False
	today = getdate(today or nowdate())
	if price.get("valid_upto") and getdate(price.valid_upto) < today:
		return False
	base = price.get("sas_confirmed_on") or price.get("valid_from")
	if not base or getdate(base) > today:
		return False
	return getdate(base) < getdate(add_days(today, -(days if days is not None else 30)))


def refresh_stale(supplier=None):
	"""Перераховує прапорець для всіх цін постачальника (або всіх постачальників). Щоденно і при зміні постачальника."""
	filters = {"name": supplier} if supplier else {}
	for s in frappe.get_all("Supplier", filters=filters, fields=["name", "sas_stale_highlight", "sas_stale_days"]):
		if not s.sas_stale_highlight:
			frappe.db.sql("update `tabItem Price` set sas_is_stale = 0 where supplier = %s and sas_is_stale = 1", s.name)
			continue
		days = 30 if s.sas_stale_days is None else s.sas_stale_days
		limit = add_days(nowdate(), -days)
		frappe.db.sql(
			"""update `tabItem Price` set sas_is_stale = (
				coalesce(sas_confirmed_on, valid_from) < %(limit)s
				and (valid_upto is null or valid_upto >= %(today)s)
				and coalesce(sas_confirmed_on, valid_from) <= %(today)s
			) where supplier = %(supplier)s""",
			{"limit": limit, "today": nowdate(), "supplier": s.name},
		)


def daily():
	refresh_stale()
