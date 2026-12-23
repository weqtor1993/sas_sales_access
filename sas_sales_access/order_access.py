"""TZ-07 T4.1а: доступ до замовлень на сервері (не лише в формі).

- менеджер бачить і відкриває лише свої замовлення (`sas_manager` = він сам); директор і бухгалтер — усі;
- менеджер замовлення призначається системою (поточний користувач), змінити його може лише директор;
- після статусу «оплачено» менеджер замовлення не редагує — крім статусу доставки;
- статус документів: менеджер ставить лише «не потрібні», «виписано», «надіслано»; «підписано» — бухгалтер і директор.

Права на окремі поля (хто бачить, хто пише) — рівні доступу, див. order_fields.py. Frappe сам
повертає старі значення полів, які користувач не має права писати.
"""

import frappe
from frappe import _
from frappe.model import no_value_fields, numeric_fieldtypes
from frappe.utils import cstr, flt

from . import dictionaries as d

DIRECTOR_ROLE = "System Manager"
ACCOUNTANT_ROLE = "SAS Accountant"

# Поля, які менеджер може змінювати після «оплачено».
EDITABLE_AFTER_PAID = {"sas_delivery_status"}
# Значення статусу документів, які може ставити менеджер.
MANAGER_DOCS_STATUSES = {d.DOCS_NOT_NEEDED, d.DOCS_REQUEST, d.DOCS_ISSUED, d.DOCS_SENT}


def _roles(user=None):
	return set(frappe.get_roles(user or frappe.session.user))


def has_full_access(user=None):
	"""Директор і бухгалтер бачать і редагують замовлення без обмежень менеджера."""
	return bool(_roles(user) & {DIRECTOR_ROLE, ACCOUNTANT_ROLE})


def order_conditions(user=None):
	"""Список замовлень: менеджер — лише свої."""
	user = user or frappe.session.user
	if has_full_access(user):
		return ""
	return "`tabSales Order`.`sas_manager` = {}".format(frappe.db.escape(user))


def order_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if has_full_access(user):
		return True
	if ptype == "create" and not doc.get("sas_manager"):
		return True
	return doc.get("sas_manager") == user


def validate_order(doc, method=None):
	"""validate замовлення: менеджер, замок «оплачено», статус документів."""
	user = frappe.session.user
	full = has_full_access(user)
	before = doc.get_doc_before_save()

	_assign_manager(doc, before, user)
	if full:
		return
	if before and before.get("sas_payment_status") == d.PAY_STATUS_PAID:
		changed = changed_fields(before, doc)
		if changed:
			frappe.throw(
				_("Замовлення оплачене — менеджер може змінювати лише статус доставки. Змінено: {0}").format(
					", ".join(changed)
				),
				frappe.PermissionError,
			)
	_check_docs_status(doc, before)


def _assign_manager(doc, before, user):
	"""Нове замовлення — на поточного користувача; змінювати менеджера може лише директор."""
	if DIRECTOR_ROLE in _roles(user):
		if not doc.get("sas_manager"):
			doc.sas_manager = user
		return
	doc.sas_manager = before.get("sas_manager") if before else user


def _check_docs_status(doc, before):
	new, old = doc.get("sas_docs_status"), before.get("sas_docs_status") if before else None
	if cstr(new) == cstr(old):
		return
	if ACCOUNTANT_ROLE in _roles():
		return
	if old == d.DOCS_SIGNED:
		frappe.throw(_("Документи підписані — статус змінює бухгалтер або директор"), frappe.PermissionError)
	if new and new not in MANAGER_DOCS_STATUSES:
		frappe.throw(
			_("Статус документів «{0}» ставить бухгалтер або директор").format(new), frappe.PermissionError
		)


def _same(fieldtype, a, b):
	if fieldtype in numeric_fieldtypes:
		return flt(a, 6) == flt(b, 6)
	return cstr(a) == cstr(b)


def _editable_fields(meta):
	return [
		df for df in meta.fields
		if df.fieldtype not in no_value_fields and df.fieldtype != "Table" and not df.read_only
	]


def changed_fields(before, doc):
	"""Імена полів (і таблиць), змінених у `doc` порівняно з `before`, крім дозволених після «оплачено»."""
	changed = []
	for df in _editable_fields(doc.meta):
		if df.fieldname in EDITABLE_AFTER_PAID:
			continue
		if not _same(df.fieldtype, before.get(df.fieldname), doc.get(df.fieldname)):
			changed.append(df.label or df.fieldname)
	for table in doc.meta.get_table_fields():
		if _rows_changed(before.get(table.fieldname) or [], doc.get(table.fieldname) or [], table.options):
			changed.append(table.label or table.fieldname)
	return changed


def _rows_changed(old_rows, new_rows, child_doctype):
	if len(old_rows) != len(new_rows):
		return True
	fields = _editable_fields(frappe.get_meta(child_doctype))
	old_by_name = {r.get("name"): r for r in old_rows}
	for row in new_rows:
		old = old_by_name.get(row.get("name"))
		if old is None:
			return True
		for df in fields:
			if not _same(df.fieldtype, old.get(df.fieldname), row.get(df.fieldname)):
				return True
	return False
