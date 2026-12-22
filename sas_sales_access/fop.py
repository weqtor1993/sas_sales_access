"""TZ-07 R-43 (T3.6): нумерація рахунків по ФОПах і правила документів та чеків.

Правила — чисті функції без прив'язки до полів `Sales Order`: поля з'являються в T4.2,
тоді `validate_order_documents` підключається до `validate` замовлення. Правила жорсткі —
блокують збереження (рішення власника 2026-12-21).
"""

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

from .dictionaries import (
	BUYER_TYPE_FO,
	BUYER_TYPE_FOP,
	DOCS_NOT_NEEDED,
	PAY_CARD_KEY,
	PAY_COD,
	PAY_PP,
	PAY_STATUS_WARRANTY,
	PAYMENT_METHODS,
	PAYMENT_METHODS_CASH_FOP,
	PAYMENT_METHODS_REAL_FOP,
	PAYMENT_METHODS_VAT,
	RECEIPT_DEFERRED,
	RECEIPT_DONE,
	RECEIPT_FAILED,
)

# ФО: чек обов'язковий, якщо гроші пройшли через касу нашого ФОПа (накладний платіж, картка ФОПа).
RECEIPT_METHODS = (PAY_COD, PAY_CARD_KEY)


def next_invoice_number(fop, on_date=None):
	"""Наступний номер рахунку (= номер видаткової) ФОПа: `РРРРММДД-N`.

	N — порядковий номер за день, окремий лічильник у кожного ФОПа. Рядок ФОПа блокується
	на час видачі, тому два одночасні рахунки не отримають однаковий номер. Дата раніше
	за останній виданий рахунок не дозволена (інакше лічильник дня збився б).
	"""
	day = getdate(on_date or nowdate())
	row = frappe.db.get_value(
		"SAS FOP", fop, ["is_cash", "enabled", "last_invoice_date", "last_invoice_seq"], as_dict=True, for_update=True
	)
	if not row:
		frappe.throw(_("ФОП {0} не знайдено").format(fop))
	if row.is_cash:
		frappe.throw(_("«Готівка» — не ФОП, рахунки для нього не виписуються"))
	if not row.enabled:
		frappe.throw(_("ФОП {0} вимкнено").format(fop))
	last = getdate(row.last_invoice_date) if row.last_invoice_date else None
	if last and day < last:
		frappe.throw(_("Дата рахунку {0} раніше за останній виданий ({1})").format(day, last))
	seq = (row.last_invoice_seq or 0) + 1 if last == day else 1
	frappe.db.set_value(
		"SAS FOP", fop, {"last_invoice_date": day, "last_invoice_seq": seq}, update_modified=False
	)
	return f"{day:%Y%m%d}-{seq}"


def document_requirements(buyer_type, method):
	"""Що вимагає пара «тип покупця + спосіб оплати» (Додаток Б.6, R-43).

	Повертає dict: `fop` — "real" (реальний ФОП) / "cash" («💰») / None (будь-який),
	`invoice` — потрібен рахунок із видатковою, `receipt` — потрібен чек.
	"""
	if method in PAYMENT_METHODS_CASH_FOP:
		fop = "cash"
	elif method in PAYMENT_METHODS_REAL_FOP:
		fop = "real"
	else:
		fop = None
	return {
		"fop": fop,
		"invoice": buyer_type == BUYER_TYPE_FOP and method == PAY_PP,
		"receipt": buyer_type == BUYER_TYPE_FO and method in RECEIPT_METHODS,
	}


def validate_order_documents(order, check_invoice=True, check_receipt=True):
	"""Перевіряє ФОП, спосіб оплати, рахунок і чек замовлення; при порушенні — `ValidationError`.

	`order` — dict або Document з полями: buyer_type, fop, method, payment_status, docs_status,
	invoice_no, receipt_status, receipt_no, receipt_url. Для замовлень «по гарантії»
	(нульові, сума може з'явитися пізніше) перевіряється тільки наявність ФОПа.
	"""
	get = order.get if hasattr(order, "get") else (lambda k: getattr(order, k, None))
	fop = get("fop")
	if not fop:
		frappe.throw(_("Оберіть ФОП (для готівки — «💰 Готівка»)"))
	if get("payment_status") == PAY_STATUS_WARRANTY:
		return
	buyer_type, method = get("buyer_type"), get("method")
	if buyer_type not in (BUYER_TYPE_FO, BUYER_TYPE_FOP):
		frappe.throw(_("Вкажіть тип покупця: ФО або ФОП"))
	if method not in PAYMENT_METHODS:
		frappe.throw(_("Вкажіть спосіб оплати"))
	if buyer_type == BUYER_TYPE_FOP and method != PAY_PP and method not in PAYMENT_METHODS_VAT:
		frappe.throw(_("Покупець ФОП може платити лише способом «ПП» або «ПДВ…»"))

	need = document_requirements(buyer_type, method)
	is_cash = frappe.db.get_value("SAS FOP", fop, "is_cash")
	if need["fop"] == "cash" and not is_cash:
		frappe.throw(_("Спосіб «{0}» можливий лише з ФОПом «💰 Готівка»").format(method))
	if need["fop"] == "real" and is_cash:
		frappe.throw(_("Спосіб «{0}» потребує реального ФОПа, а не «💰 Готівка»").format(method))

	if need["invoice"] and check_invoice:
		if not get("invoice_no"):
			frappe.throw(_("Для покупця ФОП з оплатою «ПП» обов'язковий номер рахунку (виписати рахунок)"))
		if get("docs_status") in (None, "", DOCS_NOT_NEEDED):
			frappe.throw(_("Для покупця ФОП документи не можуть мати статус «{0}»").format(DOCS_NOT_NEEDED))
	if need["receipt"] and check_receipt:
		status = get("receipt_status")
		if status not in (RECEIPT_DEFERRED, RECEIPT_DONE, RECEIPT_FAILED):
			frappe.throw(_("Для оплати «{0}» чек обов'язковий: статус чека «відкладено», «проведено» або «не проведено»").format(method))
		if status == RECEIPT_DONE and not (get("receipt_no") or get("receipt_url")):
			frappe.throw(_("Чек проведено — вкажіть номер чека або посилання"))
