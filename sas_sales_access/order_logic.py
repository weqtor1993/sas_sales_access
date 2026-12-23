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


def prepare_order(doc, method=None):
	"""before_validate (R-53): напрямок і постачальник замовлення — у нові рядки, потім курси і ціни клієнта (до розрахунку сум ERPNext)."""
	from . import cost_rules, rates

	supplier, direction = doc.get("sas_supplier"), doc.get("sas_direction")
	if supplier or direction:
		known = {r.get("name") for r in (doc.get_doc_before_save().get("items") if doc.get_doc_before_save() else None) or []}
		for row in doc.get("items") or []:
			if row.get("name") in known:
				continue
			if supplier and not row.get("supplier"):
				row.supplier = supplier
			if direction:
				row.cost_center = direction
	_set_fop_warehouse(doc)
	_set_uses_batches(doc)
	# дата доставки не використовується, але ERPNext її вимагає
	# (порожня або раніша за дату замовлення дата ERPNext не пропустить — ставимо дату замовлення; менеджер її не бачить і не вводить)
	date = frappe.utils.getdate(doc.get("transaction_date") or frappe.utils.nowdate())
	if not doc.get("delivery_date") or frappe.utils.getdate(doc.delivery_date) < date:
		doc.delivery_date = date
	for row in doc.get("items") or []:
		if not row.get("delivery_date") or frappe.utils.getdate(row.delivery_date) < date:
			row.delivery_date = doc.delivery_date
	rates.fill_order_rates(doc)
	cost_rules.fill_client_prices(doc)


def _set_uses_batches(doc):
	"""R-60: чи постачає постачальник замовлення партіями (перемикач на картці постачальника). Оплачені не чіпаємо."""
	if doc.get("sas_payment_status") == d.PAY_STATUS_PAID:
		return
	doc.sas_uses_batches = 1 if supplier_uses_batches(doc.get("sas_supplier")) else 0


@frappe.whitelist()
def supplier_uses_batches(supplier=None):
	"""Постачальник привозить товар партіями: в замовленні обов'язковий номер партії. Читання не потребує права на Supplier
	(менеджер його не має), повертається лише ознака."""
	return bool(supplier) and bool(frappe.db.get_value("Supplier", supplier, "sas_uses_batches"))


def _check_batch(doc):
	"""R-60: для постачальника з партіями номер партії обов'язковий; для решти — не зберігається."""
	if doc.get("sas_uses_batches"):
		if not (doc.get("sas_batch_no") or "").strip():
			frappe.throw(_("Постачальник {0} постачає партіями — вкажіть номер партії (поле «Поставка (номер партії)»)").format(doc.get("sas_supplier")))
		doc.sas_batch_no = doc.sas_batch_no.strip()
	elif doc.get("sas_batch_no") and doc.get("sas_supplier"):
		doc.sas_batch_no = None
		doc.sas_batch_profit = 0


def _set_fop_warehouse(doc):
	"""R-56/R-57: ФОП і є склад-джерело (товар куплено на ФОПа, продається з його складу): склад замовлення і рядків = ФОП.
	Оплачені замовлення не чіпаємо."""
	if doc.get("sas_payment_status") == d.PAY_STATUS_PAID or not doc.get("sas_fop"):
		return
	warehouse = doc.sas_fop
	doc.set_warehouse = warehouse
	for row in doc.get("items") or []:
		row.warehouse = warehouse


def validate_order_logic(doc, method=None):
	before = doc.get_doc_before_save()
	_check_direction_supplier(doc, before)
	_check_batch(doc)
	_check_documents(doc)
	_check_delivery_address(doc)
	_auto_advance_status(doc)
	_set_purchase_no(doc)
	_clear_foreign_direction_fields(doc)


def _check_direction_supplier(doc, before):
	"""R-51: замовлення = один напрямок + один постачальник; позиції мають їм відповідати.

	Нове замовлення без напрямку чи постачальника не зберігається. Старі замовлення без постачальника (тестові, історія)
	не перевіряються. `sas_direction` дублюється в `cost_center` — на ньому тримаються правила витрат."""
	legacy = bool(before) and not before.get("sas_supplier")
	if not doc.get("sas_direction") and doc.get("cost_center") and before and not before.get("sas_direction"):
		doc.sas_direction = doc.cost_center  # старе замовлення: напрямок був у стандартному полі
	if legacy:
		if doc.get("sas_direction"):
			doc.cost_center = doc.sas_direction
		return
	missing = []
	if not doc.get("sas_direction"):
		missing.append(_("напрямок"))
	if not doc.get("sas_supplier"):
		missing.append(_("постачальника"))
	if missing:
		frappe.throw(_("Оберіть {0} замовлення — без цього не можна додавати і зберігати товари").format(" і ".join(missing)))
	doc.cost_center = doc.sas_direction
	known = {r.get("name") for r in (before.get("items") if before else None) or []}
	bad_dir, bad_sup = [], []
	for idx, row in enumerate(doc.get("items") or [], 1):
		if known and row.get("name") in known:  # збережений рядок: перевіряємо те, що в ньому записано
			if row.get("supplier") and row.supplier != doc.sas_supplier:
				bad_sup.append(idx)
			if row.get("cost_center") and row.cost_center != doc.sas_direction:
				bad_dir.append(idx)
			continue
		if row.get("supplier") and row.supplier != doc.sas_supplier:  # новий рядок: вручну вибрано чужого постачальника
			bad_sup.append(idx)
		row.supplier = doc.sas_supplier
		row.cost_center = doc.sas_direction
	if before and known and before.get("sas_direction") != doc.sas_direction:
		bad_dir = sorted({*bad_dir, *(i for i, r in enumerate(doc.get("items") or [], 1) if r.get("name") in known)})
	if before and known and before.get("sas_supplier") != doc.sas_supplier:
		bad_sup = sorted({*bad_sup, *(i for i, r in enumerate(doc.get("items") or [], 1) if r.get("name") in known)})
	if not (bad_dir or bad_sup):
		return
	parts = []
	if bad_dir:
		parts.append(_("напрямку «{0}» (рядки {1})").format(doc.sas_direction, ", ".join(map(str, bad_dir))))
	if bad_sup:
		parts.append(_("постачальнику «{0}» (рядки {1})").format(doc.sas_supplier, ", ".join(map(str, bad_sup))))
	frappe.throw(
		_("Додані позиції не відповідають {0}. Видаліть ці позиції або поверніть попередній вибір.").format(
			_(" і ").join(parts)
		)
	)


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
	"""R-55: одержувач — стандартні адреса доставки і контактна особа (вкладка «Адреса та контакт»); для самовивозу не потрібні."""
	if doc.get("sas_carrier") in (None, "", SELF_PICKUP):
		return
	missing = [
		label
		for field, label in (("shipping_address_name", "адресу доставки"), ("contact_person", "контактну особу"))
		if not doc.get(field)
	]
	if missing:
		frappe.throw(_("Для доставки перевізником оберіть: {0} (вкладка «Адреса та контакт»; для самовивозу не потрібно)").format(", ".join(missing)))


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
	"""Коефіцієнт віконки в інших напрямках не зберігається."""
	kind = calc_type(doc.get("cost_center"))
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


# --- вибір стрічкового полотна (кнопка «Додати стрічкове полотно», R-49) ------------------------

SAW_GROUP = "Стрічкові пили"


def _saw_prices_sql(extra=""):
	return f"""from `tabItem Price` ip join `tabItem` i on i.name = ip.item_code
		where ip.buying = 1 and ifnull(ip.supplier, '') != '' and i.item_group = %(group)s
		and (ip.valid_from is null or ip.valid_from <= %(today)s) and (ip.valid_upto is null or ip.valid_upto >= %(today)s) {extra}"""


def _supplier_limits(user=None):
	"""None — без обмеження (адміністратор, або в картці користувача постачальників не вказано, R-46);
	інакше множина дозволених постачальників. Права читання Supplier менеджеру не потрібні."""
	user = user or frappe.session.user
	if user == "Administrator" or "System Manager" in frappe.get_roles(user):
		return None
	from frappe.core.doctype.user_permission.user_permission import get_user_permissions

	allowed = {p.get("doc") for p in (get_user_permissions(user).get("Supplier") or [])}
	return allowed or None


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def supplier_item_query(doctype, txt, searchfield, start, page_len, filters):
	"""Позиції замовлення (R-53): лише ті, що є в прайсі вибраного постачальника (filters.supplier, поточні ціни закупівлі)."""
	supplier = (filters or {}).get("supplier") if isinstance(filters, dict) else None
	limits = _supplier_limits()
	if not supplier or (limits is not None and supplier not in limits):
		return []
	like = f"%{txt}%"
	return frappe.db.sql(
		"""select distinct i.name, i.item_name from `tabItem Price` ip join `tabItem` i on i.name = ip.item_code
		where ip.buying = 1 and ip.supplier = %(supplier)s and i.disabled = 0
		and (ip.valid_from is null or ip.valid_from <= %(today)s) and (ip.valid_upto is null or ip.valid_upto >= %(today)s)
		and (i.name like %(like)s or i.item_name like %(like)s or ifnull(i.sas_site_sku, '') like %(like)s)
		order by i.name limit %(start)s, %(len)s""",
		{"supplier": supplier, "today": frappe.utils.nowdate(), "like": like, "start": cint(start), "len": cint(page_len) or 20},
	)


@frappe.whitelist()
def preview_costs(doc):
	"""Витрати, дохід і маржа по рядках та підсумок замовлення «на льоту» (R-55): без збереження, ті самі правила, що при збереженні.

	Бачать лише директор і менеджер (бухгалтеру витрати недоступні)."""
	from . import cost_rules
	from .order_fields import DIRECTOR_ROLE, MANAGER_ROLE

	if not ({DIRECTOR_ROLE, MANAGER_ROLE} & set(frappe.get_roles())):
		return {}
	order = frappe.get_doc(frappe.parse_json(doc))
	prior = frappe.flags.mute_messages
	frappe.flags.mute_messages = True  # попередження про збиток покаже збереження, а не кожен перерахунок
	try:
		cost_rules.apply_costs(order)
	finally:
		frappe.flags.mute_messages = prior
	return {
		"rows": [
			{"name": r.name, "sas_row_cost": r.get("sas_row_cost"), "sas_row_profit": r.get("sas_row_profit"), "sas_row_margin": r.get("sas_row_margin")}
			for r in order.get("items") or []
		],
		"sas_cost_total": order.get("sas_cost_total"), "sas_profit": order.get("sas_profit"), "sas_margin": order.get("sas_margin"),
	}


@frappe.whitelist()
def row_defaults(item_code, supplier, direction=None, on_date=None):
	"""Дані нового рядка одразу після вибору позиції (R-53): ціна входу, РРЦ, валюти, курси, ціна для клієнта в гривнях.

	Те саме при збереженні рахує сервер (`prepare_order`); тут — щоб менеджер бачив числа одразу і міг їх підправити.
	Ціну входу бачить лише той, хто має на неї право (директор, менеджер)."""
	from . import cost_rules, rates
	from .order_fields import DIRECTOR_ROLE, MANAGER_ROLE

	limits = _supplier_limits()
	if not (item_code and supplier) or (limits is not None and supplier not in limits):
		return {}
	on_date = on_date or frappe.utils.nowdate()
	price = cost_rules._price_for(item_code, supplier, on_date)
	if not price:
		return {}
	out = {}
	if {DIRECTOR_ROLE, MANAGER_ROLE} & set(frappe.get_roles()):
		out["sas_price_supplier"] = price.price_list_rate
		out["sas_price_currency"] = price.currency
	out["sas_price_client"] = flt(price.sas_rrp)
	out["sas_price_client_currency"] = price.sas_rrp_currency or price.currency
	try:
		result = rates.resolve("EUR", supplier, direction, on_date) or {}
	except Exception:
		result = {}
	out.update(sas_rate_currency="EUR", sas_rate_manager=result.get("manager"), sas_rate_client=result.get("client"))
	if out["sas_price_client"]:
		factor = flt(result.get("client")) if out["sas_price_client_currency"] in cost_rules.CLIENT_FX_CURRENCIES else 1
		if factor:
			out["rate"] = out["sas_rate_auto"] = round(out["sas_price_client"] * factor, 2)
	return out


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def order_supplier_query(doctype, txt, searchfield, start, page_len, filters):
	"""Постачальники для замовлення (R-51): у напрямку «пили» — ті, що мають ціни на стрічкові пили; в інших — усі з поточними
	закупівельними цінами. Менеджер бачить лише своїх (R-46), адміністратор — усіх."""
	direction = (filters or {}).get("direction") if isinstance(filters, dict) else None
	if direction and calc_type(direction) == CALC_SAW:
		return saw_supplier_query(doctype, txt, searchfield, start, page_len, filters)
	names = set(frappe.db.sql_list(
		"""select distinct supplier from `tabItem Price` where buying = 1 and ifnull(supplier, '') != ''
		and (valid_from is null or valid_from <= %(today)s) and (valid_upto is null or valid_upto >= %(today)s)""",
		{"today": frappe.utils.nowdate()},
	))
	limits = _supplier_limits()
	if limits is not None:
		names &= limits
	if not names:
		return []
	like = f"%{txt}%"
	return frappe.db.sql(
		"""select name, supplier_name from `tabSupplier` where name in %(names)s and disabled = 0
		and (name like %(like)s or supplier_name like %(like)s) order by supplier_name limit %(start)s, %(len)s""",
		{"names": tuple(names), "like": like, "start": cint(start), "len": cint(page_len) or 20},
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def saw_supplier_query(doctype, txt, searchfield, start, page_len, filters):
	"""Постачальники, у яких є поточні ціни на стрічкові пили. Менеджер бачить лише своїх (User Permission на
	постачальника, R-46); адміністратор — усіх."""
	names = set(frappe.db.sql_list(
		"select distinct ip.supplier " + _saw_prices_sql(), {"group": SAW_GROUP, "today": frappe.utils.nowdate()}
	))
	limits = _supplier_limits()
	if limits is not None:
		names &= limits
	if not names:
		return []
	like = f"%{txt}%"
	return frappe.db.sql(
		"""select name, supplier_name from `tabSupplier` where name in %(names)s and disabled = 0
		and (name like %(like)s or supplier_name like %(like)s) order by supplier_name limit %(start)s, %(len)s""",
		{"names": tuple(names), "like": like, "start": cint(start), "len": cint(page_len) or 20},
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def saw_item_query(doctype, txt, searchfield, start, page_len, filters):
	"""Полотна, які є в прайсі вибраного постачальника (filters.supplier). Без постачальника або без доступу до нього — порожньо."""
	supplier = (filters or {}).get("supplier") if isinstance(filters, dict) else None
	limits = _supplier_limits()
	if not supplier or (limits is not None and supplier not in limits):
		return []
	like = f"%{txt}%"
	return frappe.db.sql(
		"select distinct i.name, i.item_name " + _saw_prices_sql(
			"and ip.supplier = %(supplier)s and (i.name like %(like)s or i.item_name like %(like)s)"
		) + " order by i.name limit %(start)s, %(len)s",
		{"group": SAW_GROUP, "today": frappe.utils.nowdate(), "supplier": supplier, "like": like,
			"start": cint(start), "len": cint(page_len) or 20},
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def saw_weld_query(doctype, txt, searchfield, start, page_len, filters):
	"""Спайки (група «Спайка»), які мають поточну ціну у вибраного постачальника (filters.supplier)."""
	supplier = (filters or {}).get("supplier") if isinstance(filters, dict) else None
	if not supplier:
		return []
	like = f"%{txt}%"
	return frappe.db.sql(
		"""select distinct i.name, i.item_name from `tabItem Price` ip join `tabItem` i on i.name = ip.item_code
		where ip.buying = 1 and ip.supplier = %(supplier)s and i.item_group = 'Спайка'
		and (ip.valid_from is null or ip.valid_from <= %(today)s) and (ip.valid_upto is null or ip.valid_upto >= %(today)s)
		and (i.name like %(like)s or i.item_name like %(like)s) order by i.name limit %(start)s, %(len)s""",
		{"supplier": supplier, "today": frappe.utils.nowdate(), "like": like, "start": cint(start), "len": cint(page_len) or 20},
	)


@frappe.whitelist()
def get_saw_weld(item_code, supplier):
	"""Спайка, пов'язана з поточною ціною полотна у постачальника (порожньо, якщо не задано або постачальник недоступний)."""
	limits = _supplier_limits()
	if not item_code or not supplier or (limits is not None and supplier not in limits):
		return ""
	today = frappe.utils.nowdate()
	rows = frappe.db.sql(
		"""select sas_weld_item from `tabItem Price` where item_code = %s and supplier = %s and buying = 1
		and (valid_from is null or valid_from <= %s) and (valid_upto is null or valid_upto >= %s)
		order by valid_from desc limit 1""",
		(item_code, supplier, today, today),
	)
	return (rows[0][0] if rows else "") or ""
