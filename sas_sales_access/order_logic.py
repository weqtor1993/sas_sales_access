"""TZ-07 T4.2 (R-44): логіка полів замовлення.

- ФОП, тип покупця, спосіб оплати — правила R-43 (блокують збереження). Рахунок вимагається лише при «передоплаті»
  і «оплачено» (його виписують кнопкою після збереження); чек збереження не блокує (його проводять пізніше);
- відділення, населений пункт і область обов'язкові, якщо перевізник не «Самовивіз»;
- аванс, внесений директором чи бухгалтером, сам ставить статус «передоплата»;
- номер покупки клієнта (LTV) — порядковий номер замовлення цього клієнта;
- прибуток поставки (віконка) — сума прибутку замовлень з одним номером партії;
- кнопка «Виписати рахунок» (номер рахунку = номер видаткової, `fop.next_invoice_number`);
- тип розрахунку напрямку (`Cost Center.sas_calc_type`): стандартний / пили / віконка — від нього залежить вигляд форми.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from . import dictionaries as d
from . import fop
from .order_access import has_full_access

CALC_STANDARD = "стандартний"
CALC_SAW = "пили"
CALC_WINDOW = "віконка"
CALC_TYPES = [CALC_STANDARD, CALC_SAW, CALC_WINDOW]
DEFAULT_CALC_TYPES = (("Первинка", CALC_SAW), ("Віконка", CALC_WINDOW), ("Вторинка", CALC_STANDARD))

SELF_PICKUP = "Самовивіз"


def calc_type(cost_center):
	"""Тип розрахунку напрямку; порожній напрямок чи значення — «стандартний»."""
	if not cost_center:
		return CALC_STANDARD
	return frappe.db.get_value("Cost Center", cost_center, "sas_calc_type") or CALC_STANDARD


def seed_calc_types():
	"""Початкові типи за назвою напрямку; уже вибране власником не чіпаємо."""
	for name, current in frappe.get_all("Cost Center", fields=["name", "sas_calc_type"], as_list=True):
		if current:
			continue
		for needle, kind in DEFAULT_CALC_TYPES:
			if needle in name:
				frappe.db.set_value("Cost Center", name, "sas_calc_type", kind, update_modified=False)
				break


def validate_order_logic(doc, method=None):
	before = doc.get_doc_before_save()
	_check_documents(doc)
	_check_delivery_address(doc)
	_auto_advance_status(doc)
	_set_purchase_no(doc)
	_clear_foreign_direction_fields(doc)


def _check_documents(doc):
	if doc.get("sas_payment_status") == d.PAY_STATUS_WARRANTY and not doc.get("sas_fop"):
		frappe.throw(_("Оберіть ФОП (для готівки — «💰 Готівка»)"))
	needs_invoice = doc.get("sas_payment_status") in (d.PAY_STATUS_ADVANCE, d.PAY_STATUS_PAID)
	fop.validate_order_documents(
		{
			"buyer_type": doc.get("sas_buyer_type"), "fop": doc.get("sas_fop"), "method": doc.get("sas_payment_method"),
			"payment_status": doc.get("sas_payment_status"), "docs_status": doc.get("sas_docs_status"),
			"invoice_no": doc.get("sas_invoice_no"), "receipt_status": doc.get("sas_receipt_status"),
			"receipt_no": doc.get("sas_receipt_no"), "receipt_url": doc.get("sas_receipt_url"),
		},
		check_invoice=needs_invoice,
		check_receipt=False,
	)


def _check_delivery_address(doc):
	if doc.get("sas_carrier") in (None, "", SELF_PICKUP):
		return
	missing = [
		label
		for field, label in (
			("sas_recipient_city", "населений пункт"),
			("sas_recipient_region", "область"),
			("sas_recipient_branch", "відділення"),
		)
		if not (doc.get(field) or "").strip()
	]
	if missing:
		frappe.throw(_("Для доставки перевізником вкажіть: {0} (для самовивозу не потрібно)").format(", ".join(missing)))


def _auto_advance_status(doc):
	"""Аванс вносить директор чи бухгалтер → «передоплата». Менеджер статус не ставить."""
	if (
		has_full_access()
		and flt(doc.get("sas_advance")) > 0
		and doc.get("sas_payment_status") in (None, "", d.PAY_STATUS_UNPAID)
	):
		doc.sas_payment_status = d.PAY_STATUS_ADVANCE


def _set_purchase_no(doc):
	"""Номер покупки клієнта: скільки замовлень у нього вже було + 1; не змінюється після створення."""
	if doc.get("sas_purchase_no") or not doc.get("customer"):
		return
	previous = frappe.db.count(
		"Sales Order", {"customer": doc.customer, "docstatus": ["<", 2], "name": ["!=", doc.name or ""]}
	)
	doc.sas_purchase_no = previous + 1


def _clear_foreign_direction_fields(doc):
	"""Поля пил у «стандартному» напрямку і коефіцієнт віконки в інших напрямках не зберігаються."""
	kind = calc_type(doc.get("cost_center"))
	if kind != CALC_SAW:
		for row in doc.get("items") or []:
			row.sas_length_m = 0
			row.sas_total_m = 0
	if kind != CALC_WINDOW:
		doc.sas_eur_usd = 0
	elif not doc.get("sas_eur_usd"):
		_fill_window_coefficient(doc)


def _fill_window_coefficient(doc):
	"""Віконка: коефіцієнт € → $ із запасом — з правил курсів (T3.1), якщо його не вказали вручну."""
	from . import rates

	supplier = next((r.get("supplier") for r in doc.get("items") or [] if r.get("supplier")), None)
	result = rates.resolve(rates.COEF, supplier, doc.get("cost_center"), doc.get("transaction_date"))
	if result and result.get("manager"):
		doc.sas_eur_usd = result["manager"]


def update_batch_profit(doc, method=None):
	"""on_update: прибуток поставки = сума прибутку всіх замовлень з цим номером партії."""
	batch = doc.get("sas_batch_no")
	if not batch:
		return
	total = frappe.db.sql(
		"select coalesce(sum(sas_profit), 0) from `tabSales Order` where sas_batch_no = %s and docstatus < 2", batch
	)[0][0]
	frappe.db.sql("update `tabSales Order` set sas_batch_profit = %s where sas_batch_no = %s", (total, batch))
	doc.sas_batch_profit = total


@frappe.whitelist()
def issue_invoice(order):
	"""Кнопка «Виписати рахунок»: присвоює номер рахунку (= видаткової) за ФОПом і датою замовлення."""
	doc = frappe.get_doc("Sales Order", order)
	doc.check_permission("write")
	if doc.get("sas_invoice_no"):
		return doc.sas_invoice_no
	if not has_full_access() and doc.get("sas_payment_status") == d.PAY_STATUS_PAID:
		frappe.throw(_("Замовлення оплачене"), frappe.PermissionError)
	if not doc.get("sas_fop"):
		frappe.throw(_("Спочатку оберіть ФОП і збережіть замовлення"))
	number = fop.next_invoice_number(doc.sas_fop, doc.transaction_date)
	doc.db_set("sas_invoice_no", number, update_modified=True)
	if doc.get("sas_docs_status") in (None, "", d.DOCS_NOT_NEEDED):
		doc.db_set("sas_docs_status", d.DOCS_ISSUED)
	return number
