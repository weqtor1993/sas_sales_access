"""TZ-07 T4.1а: поля замовлення (`Sales Order`) і рядка (`Sales Order Item`) та права доступу до них.

Тільки структура і права, без логіки (формули, підстановки, умовна обов'язковість — T4.2/T4.3).
Перелік полів і рішення власника — docs/reference/order-fields.md, ролі — TZ-07 «Ролі і доступ».

Права по полях — рівні доступу (`permlevel`) на DocType `Sales Order`; рядки замовлення беруть
рівні батька. Ролі: директор = `System Manager`, бухгалтер = `SAS Accountant`, менеджер = `SAS Sales Manager`.

| рівень | константа      | читають            | пишуть           | що там                                          |
|--------|----------------|--------------------|------------------|-------------------------------------------------|
| 0      | —              | директор, бух, мен | директор, бух, мен | основні поля                                    |
| 1      | LVL_DIR_ACC    | директор, бухгалтер | директор, бухгалтер | звірка, коефіцієнт € → $ із запасом             |
| 2      | LVL_COST       | директор, менеджер | директор, менеджер | витрати, прибуток, ціна дилера (бухгалтер — ні) |
| 3      | LVL_DIR_ONLY   | директор           | директор         | фактичні курс і комісія віконки                 |
| 5      | LVL_PAY        | усі три            | директор, бухгалтер | статус оплати, чек                              |
| 6      | LVL_DIR_WRITE  | усі три            | директор         | менеджер замовлення, оплата з-п                 |
"""

import frappe

from .customer_assignment import RESTRICTED_ROLE
from . import dictionaries as d
from .install import AD_CHANNEL_VALUES

DIRECTOR_ROLE = "System Manager"
MANAGER_ROLE = RESTRICTED_ROLE
ACCOUNTANT_ROLE = "SAS Accountant"

LVL_DIR_ACC = 1
LVL_COST = 2
LVL_DIR_ONLY = 3
LVL_PAY = 5
LVL_DIR_WRITE = 6

PTYPES = ("read", "write", "create", "delete", "submit", "cancel", "amend", "print", "email", "report", "export", "share")
_ALL = set(PTYPES)
_RW = {"read", "write"}
_R = {"read"}
_OFFICE = {"print", "email", "report"}

# Рівень → роль → дозволи. Роль, якої в рівні немає, доступу до його полів не має.
ORDER_PERMS = {
	0: {
		DIRECTOR_ROLE: _ALL,
		ACCOUNTANT_ROLE: _RW | {"submit"} | _OFFICE,
		MANAGER_ROLE: _RW | {"create"} | _OFFICE,
	},
	LVL_DIR_ACC: {DIRECTOR_ROLE: _RW, ACCOUNTANT_ROLE: _RW},
	LVL_COST: {DIRECTOR_ROLE: _RW, MANAGER_ROLE: _RW},
	LVL_DIR_ONLY: {DIRECTOR_ROLE: _RW},
	LVL_PAY: {DIRECTOR_ROLE: _RW, ACCOUNTANT_ROLE: _RW, MANAGER_ROLE: _R},
	LVL_DIR_WRITE: {DIRECTOR_ROLE: _RW, ACCOUNTANT_ROLE: _R, MANAGER_ROLE: _R},
}
ORDER_ROLES = (DIRECTOR_ROLE, ACCOUNTANT_ROLE, MANAGER_ROLE)


def _select(values, blank=True):
	return ("\n" if blank else "") + "\n".join(values)


def _chain(anchor, rows):
	"""Розставляє `insert_after` по порядку рядків. Рядок: (fieldname, label, fieldtype, extra dict)."""
	fields, prev = [], anchor
	for fieldname, label, fieldtype, extra in rows:
		field = {"fieldname": fieldname, "fieldtype": fieldtype, "insert_after": prev}
		if label:
			field["label"] = label
		field.update(extra)
		fields.append(field)
		prev = fieldname
	return fields


def _sec(name, label, level=0):
	return (name, label, "Section Break", {"permlevel": level} if level else {})


def _col(name):
	return (name, None, "Column Break", {})


def _f(name, label, fieldtype, level=0, **extra):
	if level:
		extra["permlevel"] = level
	return (name, label, fieldtype, extra)


# --- шапка замовлення --------------------------------------------------------------------------

# Макет вкладки «Деталі» (R-53): один екран за порядком роботи менеджера — клієнт → напрямок/постачальник/ФОП → товари → підсумок →
# статуси (оплата і доставка в одному блоці) → оплата і чек → доставка → ЗП. Блоки розставлено через `insert_after`, див. LAYOUT_*.
# Блок 1: після клієнта. `sas_direction` дублюється в стандартне `cost_center` (на ньому тримаються правила витрат).
PICK_ANCHOR = "amended_from"
PICK_ROWS = [
	_sec("sas_pick_sec", "Напрямок, постачальник, ФОП"),
	_f("sas_direction", "Напрямок", "Link", options="Cost Center", in_standard_filter=1),
	_f("sas_supplier", "Постачальник", "Link", options="Supplier", in_standard_filter=1),
	_col("sas_pick_col"),
	_f("sas_fop", "ФОП (склад-джерело)", "Link", options="Warehouse", reqd=1),
	_f("sas_buyer_type", "Тип покупця", "Select", options=_select(d.BUYER_TYPES)),
	_col("sas_main_col"),
	_f("sas_manager", "Менеджер замовлення", "Link", LVL_DIR_WRITE, options="User", in_standard_filter=1),
	_f("sas_sales_source", "Рекламний канал (рк)", "Select", options=_select(AD_CHANNEL_VALUES), reqd=1, default=AD_CHANNEL_VALUES[0], in_standard_filter=1),
	_f("sas_purchase_no", "Номер покупки клієнта (LTV)", "Int", read_only=1),
]

# Блок 2: одразу після підсумків таблиці товарів (кількість, сума): витрати і прибуток, віконка, статуси, оплата, доставка, ЗП.
FLOW_ANCHOR = "advance_paid"  # кінець єдиного блоку «Підсумки»
FLOW_ROWS = [
	# витрати і прибуток замовлення — четверта колонка блоку «Підсумки» (кількість, суми), деталізація — окремий згорнутий розділ
	_col("sas_money_col"),
	_f("sas_cost_total", "Витрати, грн", "Currency", LVL_COST, read_only=1),
	_f("sas_profit", "Прибуток, грн", "Currency", LVL_COST, read_only=1),
	_f("sas_margin", "Маржа, % (від виручки)", "Percent", LVL_COST, read_only=1),
	_f("sas_cost_fixed", "Витрати зафіксовано (історія, без формул)", "Check", LVL_COST, read_only=1),
	("sas_costlines_sec", "З чого складаються витрати", "Section Break", {"permlevel": LVL_COST, "collapsible": 1}),
	_f("sas_cost_lines", "З чого складаються витрати", "Table", LVL_COST, options="SAS Order Cost Line", read_only=1),

	_sec("sas_window_sec", "Віконка", LVL_COST),
	_f("sas_batch_no", "Поставка (номер партії)", "Data", LVL_COST),
	_f("sas_batch_profit", "Прибуток поставки, грн", "Currency", LVL_COST, read_only=1),
	_col("sas_window_col"),
	_f("sas_eur_usd", "Коефіцієнт € → $ (із запасом)", "Float", LVL_DIR_ACC, precision="4"),
	_f("sas_eur_usd_actual", "Коефіцієнт € → $ (фактичний)", "Float", LVL_DIR_ONLY, precision="4"),
	_f("sas_transfer_pct_actual", "Комісія за переказ (фактична), %", "Percent", LVL_DIR_ONLY),

	# усі статуси — в одному блоці (так звикли в таблицях)
	_sec("sas_status_sec", "Статуси"),
	_f("sas_payment_method", "Спосіб оплати", "Link", options="Mode of Payment"),
	_f("sas_docs_status", "Статус документів", "Select", options=_select(d.DOCS_STATUSES), allow_on_submit=1),
	_col("sas_status_col"),
	_f("sas_delivery_status", "Статус доставки", "Select", options=_select(d.DELIVERY_STATUSES, blank=False), default=d.DELIVERY_STATUSES[0], allow_on_submit=1, in_standard_filter=1),
	_f("sas_receipt_status", "Статус чека", "Select", LVL_PAY, options=_select(d.RECEIPT_STATUSES), allow_on_submit=1),

	_sec("sas_pay_sec", "Оплата і чек"),
	_f("sas_payment_status", "Статус оплати", "Select", LVL_PAY, options=_select(d.PAYMENT_STATUSES, blank=False), default=d.PAY_STATUS_UNPAID, allow_on_submit=1, in_standard_filter=1),
	_f("sas_advance", "Аванс", "Currency"),
	_f("sas_invoice_no", "Номер рахунку (= видаткової)", "Data", read_only=1),
	_col("sas_pay_col"),
	_f("sas_receipt_no", "Номер чека", "Data", LVL_PAY, allow_on_submit=1),
	_f("sas_receipt_url", "Посилання на чек", "Data", LVL_PAY, options="URL", allow_on_submit=1),

	_sec("sas_delivery_sec", "Доставка"),
	_f("sas_carrier", "Перевізник", "Select", options=_select(d.CARRIERS), allow_on_submit=1),
	_col("sas_delivery_col"),
	_f("sas_ttn", "ТТН", "Data", allow_on_submit=1),

	_sec("sas_salary_sec", "ЗП менеджера", LVL_DIR_WRITE),
	_f("sas_salary_percent", "ЗП, % від прибутку", "Percent", LVL_DIR_WRITE, read_only=1, allow_on_submit=1),
	_f("sas_salary_paid", "ЗП виплачено", "Check", LVL_DIR_WRITE, allow_on_submit=1),
	_f("sas_salary_payout", "Виплата ЗП", "Link", LVL_DIR_WRITE, options="SAS Salary Payout", read_only=1, allow_on_submit=1),
]

# Окрема вкладка «Звірки» (бухгалтер) — третя: «Деталі», «Адреса та контакт», «Звірки»; її бачать лише директор і бухгалтер (рівень доступу 1).
TAB_ANCHOR = "company_contact_person"  # останнє поле вкладки «Адреса та контакт»: «Звірки» стоять третьою
TAB_ROWS = [
	("sas_order_tab", "Звірки", "Tab Break", {"permlevel": LVL_DIR_ACC}),
	_sec("sas_reconcile_sec", "Звірка (бухгалтер)", LVL_DIR_ACC),
	_f("sas_reconcile_status", "Статус звірки", "Data", LVL_DIR_ACC, allow_on_submit=1),
	_f("sas_reconcile_period", "Погоджено бухгалтером (період)", "Data", LVL_DIR_ACC, allow_on_submit=1),
	_f("sas_reconcile_date", "Дата проведення", "Date", LVL_DIR_ACC, allow_on_submit=1),
]
ORDER_ROWS = PICK_ROWS + FLOW_ROWS + TAB_ROWS

# --- рядок замовлення --------------------------------------------------------------------------

ITEM_ROWS = [
	_sec("sas_line_sec", "Позиція SAS"),
	_f("sas_price_client", "Ціна клієнта (РРЦ)", "Float", precision="4", in_list_view=1, columns=2),
	_f("sas_price_client_currency", "Валюта РРЦ", "Link", options="Currency", read_only=1, in_list_view=1, columns=1),
	_f("sas_rate_auto", "Остання автоціна, грн (службове)", "Currency", hidden=1, no_copy=1, print_hide=1),
	_col("sas_line_col"),
	_f("sas_delivery_amount", "Доставка, грн", "Currency", in_list_view=1, columns=1),
	_f("sas_pair_key", "Ключ пари полотно — спайка", "Data", hidden=1, no_copy=1, print_hide=1),

	_sec("sas_line_cost_sec", "Витрати позиції", LVL_COST),
	_f("sas_price_supplier", "Ціна входу", "Float", LVL_COST, precision="4", in_list_view=1, columns=2),
	_f("sas_price_currency", "Валюта входу", "Link", LVL_COST, options="Currency", in_list_view=1, columns=1),
	_col("sas_line_cost_col"),
	_f("sas_price_in_usd", "Ціна вх $ (віконка, із запасом)", "Float", LVL_COST, precision="4", read_only=1),

	# підсумок по позиції (рахується при збереженні; лише позиційні витрати, комісії й ПДВ замовлення — у витратах замовлення)
	_f("sas_row_cost", "Витрати", "Currency", LVL_COST, read_only=1, in_list_view=1, columns=2),
	_f("sas_row_profit", "Дохід", "Currency", LVL_COST, read_only=1, in_list_view=1, columns=2),
	_f("sas_row_margin", "Маржа, %", "Percent", LVL_COST, read_only=1, in_list_view=1, columns=1),
]

# Колонки таблиці товарів (R-53), зліва направо: позиція, к-сть, одиниця, вхід + валюта, РРЦ + валюта, курси, ціна/вартість для клієнта,
# витрати, дохід, маржа. Поля стоять у формі поруч з кількістю (`insert_after`), бо порядок колонок = порядок полів.
GRID_AFTER_UOM = [
	"sas_price_supplier", "sas_price_currency", "sas_price_client", "sas_price_client_currency", "sas_rate_manager", "sas_rate_client",
]
GRID_AFTER_AMOUNT = ["sas_delivery_amount", "sas_row_cost", "sas_row_profit", "sas_row_margin"]
# Стандартні поля рядка: (поле) → (у списку, ширина, підпис або None)
GRID_STANDARD = {
	"item_code": (1, 3, "Позиція"), "delivery_date": (0, 2, None), "qty": (1, 1, "К-сть"), "uom": (1, 1, "Од. виміру"),
	"rate": (1, 2, "Ціна для клієнта, грн"), "amount": (1, 2, "Вартість для клієнта, грн"),
}
# Поля з install.py (курси): у списку, ширина.
GRID_RATE_FIELDS = {"sas_rate_manager": (1, 2), "sas_rate_client": (1, 2)}

# Поля, яких більше немає (R-44): пакування і заточка — окремі товари; комісія за переказ — правило витрат.
REMOVED_ORDER_FIELDS = (
	"sas_transfer_pct", "sas_transfer_amount", "sas_main_sec", "sas_money_sec",
	# R-55: одержувач — стандартні «Адреса доставки» і «Контактна особа» замовлення
	"sas_recipient_name", "sas_recipient_phone", "sas_recipient_city", "sas_recipient_region", "sas_recipient_branch",
)
REMOVED_ITEM_FIELDS = (
	"sas_pack_amount", "sas_sharpen", "sas_sharpen_amount",
	"sas_length_m", "sas_total_m", "sas_weld", "sas_weld_amount",  # R-49: спайка і полотно — окремі рядки
	"sas_extra_cost",  # R-63: додаткові витрати прибрано, усе вписується в «Доставку»
)

# Стандартні поля ERPNext із прибутком: від бухгалтера закриваємо (рівень 2).
HIDDEN_STANDARD_ITEM_FIELDS = ("valuation_rate", "gross_profit")

# R-64: чи потребує спосіб оплати чека — галочка в самому способі оплати (керує власник в адмінці).
MODE_OF_PAYMENT_FIELDS = [
	{"fieldname": "sas_needs_receipt", "label": "Потрібен чек", "fieldtype": "Check", "insert_after": "type", "in_list_view": 1,
	 "description": "Замовлення з цим способом оплати отримує статус чека «потрібен» — бухгалтер оформлює чек."},
]

# R-57: ФОП = склад. Реквізити і нумерація рахунків — додаткові поля складу (Warehouse); склад-джерело замовлення і є ФОП.
WAREHOUSE_FIELDS = [
	{"fieldname": "sas_fop_sec", "label": "ФОП", "fieldtype": "Section Break", "insert_after": "company"},
	{"fieldname": "sas_is_fop", "label": "Це ФОП (розрахунковий склад замовлень)", "fieldtype": "Check", "insert_after": "sas_fop_sec", "in_list_view": 1},
	{"fieldname": "sas_is_cash", "label": "Готівка (не справжній ФОП)", "fieldtype": "Check", "insert_after": "sas_is_fop", "depends_on": "eval:doc.sas_is_fop",
	 "description": "Запис «💰»: розрахунок готівкою. Без IBAN і без нумерації рахунків."},
	{"fieldname": "sas_iban", "label": "IBAN", "fieldtype": "Data", "insert_after": "sas_is_cash", "depends_on": "eval:doc.sas_is_fop && !doc.sas_is_cash"},
	{"fieldname": "sas_fop_col", "fieldtype": "Column Break", "insert_after": "sas_iban", "depends_on": "eval:doc.sas_is_fop && !doc.sas_is_cash"},
	{"fieldname": "sas_last_invoice_date", "label": "Дата останнього рахунку", "fieldtype": "Date", "insert_after": "sas_fop_col", "read_only": 1,
	 "depends_on": "eval:doc.sas_is_fop && !doc.sas_is_cash", "description": "Номер рахунку (= видаткової): РРРРММДД-N, N — порядковий номер за день для цього ФОПа."},
	{"fieldname": "sas_last_invoice_seq", "label": "Останній номер за день", "fieldtype": "Int", "insert_after": "sas_last_invoice_date", "read_only": 1,
	 "depends_on": "eval:doc.sas_is_fop && !doc.sas_is_cash"},
]

# Тип розрахунку напрямку (Додаток В.1): від нього залежить вигляд форми замовлення (order_logic.py).
COST_CENTER_FIELDS = [
	{
		"fieldname": "sas_calc_type", "label": "Тип розрахунку замовлень", "fieldtype": "Select",
		"options": "\nстандартний\nпили\nвіконка", "insert_after": "cost_center_name",
		"description": "Стандартний — вторинка; пили — первинка (кнопка «Стрічкове полотно»); віконка — партія, коефіцієнт € → $.",
	},
	{
		"fieldname": "sas_order_prefix", "label": "Префікс замовлення", "fieldtype": "Data", "insert_after": "sas_calc_type",
		"description": "Латиниця і цифри, унікальний (напр. P1). Номер замовлення: префікс-РРРРММДД-NNN, напр. P1-20261223-001. Зміна діє лише на нові замовлення.",
	},
]

# Властивості, які синхронізуються в уже створені Custom Field (create_custom_fields їх не оновлює).
SYNC_PROPS = (
	"label", "fieldtype", "options", "permlevel", "reqd", "default", "read_only", "allow_on_submit",
	"precision", "in_standard_filter", "insert_after", "in_list_view", "columns", "hidden", "collapsible",
)


def order_fields():
	"""Custom Field для Sales Order (рівень шапки)."""
	meta = frappe.get_meta("Sales Order")
	std = [f.fieldname for f in meta.fields if not f.fieldname.startswith("sas_")]
	return _chain(PICK_ANCHOR, PICK_ROWS) + _chain(FLOW_ANCHOR, FLOW_ROWS) + _chain(TAB_ANCHOR, TAB_ROWS)


def item_fields():
	"""Custom Field для Sales Order Item: після курсів (T3.1e); колонки таблиці — поруч з кількістю (R-53)."""
	fields = _chain("sas_rate_date", ITEM_ROWS)
	by_name = {f["fieldname"]: f for f in fields}
	for anchor, names in (("uom", GRID_AFTER_UOM), ("amount", GRID_AFTER_AMOUNT)):
		prev = anchor
		for name in names:
			if name in by_name:
				by_name[name]["insert_after"] = prev
			prev = name
	return fields


def _sync_custom_fields(doctype, fields):
	for f in fields:
		name = f"{doctype}-{f['fieldname']}"
		if not frappe.db.exists("Custom Field", name):
			continue
		current = frappe.db.get_value("Custom Field", name, list(SYNC_PROPS), as_dict=True)
		want = {k: f.get(k) for k in SYNC_PROPS if k in f}
		diff = {}
		for key, value in want.items():
			old = current.get(key)
			if (old or None) != (value or None) and str(old) != str(value):
				diff[key] = value
		# Властивості, яких у списку немає, повертаємо до нейтрального значення (permlevel, reqd...).
		for key in ("permlevel", "reqd", "read_only", "allow_on_submit"):
			if key not in want and current.get(key):
				diff[key] = 0
		if diff:
			frappe.db.set_value("Custom Field", name, diff)


def ensure_form_layout():
	"""R-53: макет форми замовлення — порядок блоків, згорнуті податки, сховане сканування, колонки таблиці товарів."""
	import json

	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	# порядок стандартних полів: «Валюта та прайс-лист» — вниз, перед податки (одразу за підсумками таблиці товарів)
	base = frappe.get_all("DocField", filters={"parent": "Sales Order"}, order_by="idx", pluck="fieldname")
	if "currency_and_price_list" in base and "ignore_pricing_rule" in base and "net_total" in base:
		start, end = base.index("currency_and_price_list"), base.index("ignore_pricing_rule")
		group, rest = base[start : end + 1], base[:start] + base[end + 1 :]
		# єдиний блок «Підсумки»: кількість, суми, підсумок з округленням, оплачене; дубль у валюті компанії (UAH) приховано
		totals = [
			"section_break_31", "total_qty", "total_net_weight", "column_break_33", "base_total", "base_net_total", "column_break_33a",
			"total", "net_total", "column_break_nuxg", "grand_total", "in_words", "disable_rounded_total", "rounding_adjustment",
			"rounded_total", "advance_paid",
			"totals_section", "base_totals_section", "base_grand_total", "base_in_words", "column_break_bgfw",
			"base_rounding_adjustment", "base_rounded_total", "section_break_efew",
		]
		if all(name in rest for name in totals):
			rest = [name for name in rest if name not in totals]
			pos = rest.index("items") + 1
			rest = rest[:pos] + totals + rest[pos:]
		at = rest.index("section_break_efew") + 1 if "section_break_efew" in rest else rest.index("net_total") + 1
		rest = rest[:at] + group + rest[at:]
		# один блок «Податки»: вибір шаблону, таблиця податків і суми; зайві розділи приховано (властивості нижче)
		taxes = [
			"taxes_section", "tax_category", "taxes_and_charges", "base_total_taxes_and_charges", "total_taxes_and_charges",
			"column_break_38", "taxes", "shipping_rule", "column_break_49", "incoterm", "named_place",
			"section_break_40", "section_break_43", "column_break_46",
		]
		if all(name in rest for name in taxes):
			rest = [name for name in rest if name not in taxes]
			pos = rest.index("ignore_pricing_rule") + 1  # податки — одразу після «Валюта та прайс-лист»
			rest = rest[:pos] + taxes + rest[pos:]
		order = json.dumps(rest)
		current = frappe.db.get_value(
			"Property Setter", {"doc_type": "Sales Order", "property": "field_order"}, "value"
		)
		if current != order:
			make_property_setter("Sales Order", None, "field_order", order, "Data", for_doctype=True)
	frappe.clear_cache(doctype="Sales Order")
	for fieldname, prop, value, kind in (
		("scan_barcode", "hidden", 1, "Check"),
		("last_scanned_warehouse", "hidden", 1, "Check"),
		("taxes_section", "label", "Податки", "Data"),
		("taxes_section", "collapsible", 1, "Check"),
		# не використовуємо: субпідряд, дата доставки, правило доставки, Інкотермс; порожні розділи після злиття податків
		("section_break_31", "label", "Підсумки", "Data"),
		("base_total", "hidden", 1, "Check"),
		("base_net_total", "hidden", 1, "Check"),
		("in_words", "hidden", 1, "Check"),
		("totals_section", "hidden", 1, "Check"),
		("base_totals_section", "hidden", 1, "Check"),
		("base_grand_total", "hidden", 1, "Check"),
		("base_in_words", "hidden", 1, "Check"),
		("column_break_bgfw", "hidden", 1, "Check"),
		("base_rounding_adjustment", "hidden", 1, "Check"),
		("base_rounded_total", "hidden", 1, "Check"),
		("section_break_efew", "hidden", 1, "Check"),
		# склад-джерело визначає ФОП (R-56), вручну не вибирається
		("set_warehouse", "hidden", 1, "Check"),
		("reserve_stock", "hidden", 1, "Check"),
		("section_break_31", "collapsible", 1, "Check"),
		# вкладка «Адреса та контакт»: лише адреса клієнта, адреса доставки і контактна особа; склад і чужі адреси не потрібні
		("dispatch_address_name", "hidden", 1, "Check"),
		("dispatch_address", "hidden", 1, "Check"),
		("col_break46", "hidden", 1, "Check"),
		("company_address", "hidden", 1, "Check"),
		("company_address_display", "hidden", 1, "Check"),
		("column_break_92", "hidden", 1, "Check"),
		("company_contact_person", "hidden", 1, "Check"),
		("is_subcontracted", "hidden", 1, "Check"),
		("delivery_date", "hidden", 1, "Check"),
		("delivery_date", "reqd", 0, "Check"),
		# R-64: стандартні статуси ERPNext (складська накладна, платіжні документи) не використовуємо — є наші «Статус доставки» і «Статус оплати».
		# На формі вони й так приховані, але стоять у стандартних фільтрах списку замовлень — прибираємо звідти.
		("delivery_status", "in_standard_filter", 0, "Check"),
		("advance_payment_status", "in_standard_filter", 0, "Check"),
		("shipping_rule", "hidden", 1, "Check"),
		("incoterm", "hidden", 1, "Check"),
		("named_place", "hidden", 1, "Check"),
		("section_break_40", "hidden", 1, "Check"),
		("section_break_43", "hidden", 1, "Check"),
		("column_break_49", "hidden", 1, "Check"),
		("column_break_46", "hidden", 1, "Check"),
	):
		if frappe.get_meta("Sales Order").get_field(fieldname):
			_set_property("Sales Order", fieldname, prop, value, kind)
	for fieldname, (in_list, width, label) in GRID_STANDARD.items():
		if not frappe.get_meta("Sales Order Item").get_field(fieldname):
			continue
		_set_property("Sales Order Item", fieldname, "in_list_view", in_list, "Check")
		_set_property("Sales Order Item", fieldname, "columns", width, "Int")
		if label:
			_set_property("Sales Order Item", fieldname, "label", label, "Data")
	if frappe.get_meta("Sales Order Item").get_field("delivery_date"):
		_set_property("Sales Order Item", "delivery_date", "hidden", 1, "Check")
		_set_property("Sales Order Item", "delivery_date", "reqd", 0, "Check")
	for fieldname, (in_list, width) in GRID_RATE_FIELDS.items():
		name = f"Sales Order Item-{fieldname}"
		if frappe.db.exists("Custom Field", name):
			frappe.db.set_value("Custom Field", name, {"in_list_view": in_list, "columns": width})
	for anchor, names in (("uom", GRID_AFTER_UOM), ("amount", GRID_AFTER_AMOUNT)):
		prev = anchor
		for fieldname in names:
			name = f"Sales Order Item-{fieldname}"
			if frappe.db.exists("Custom Field", name):
				frappe.db.set_value("Custom Field", name, "insert_after", prev)
			prev = fieldname
	for doctype in ("Sales Order", "Sales Order Item"):
		frappe.clear_cache(doctype=doctype)


def ensure_order_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	order, items = order_fields(), item_fields()
	for doctype, names in (("Sales Order", REMOVED_ORDER_FIELDS), ("Sales Order Item", REMOVED_ITEM_FIELDS)):
		for fieldname in names:
			frappe.db.delete("Custom Field", {"name": f"{doctype}-{fieldname}"})
	create_custom_fields(
		{"Sales Order": order, "Sales Order Item": items, "Cost Center": COST_CENTER_FIELDS, "Warehouse": WAREHOUSE_FIELDS, "Mode of Payment": MODE_OF_PAYMENT_FIELDS},
		ignore_validate=True
	)
	_sync_custom_fields("Sales Order", order)
	_sync_custom_fields("Sales Order Item", items)
	# Постачальник у рядку — це і є «склад» з таблиць; менеджер вибирає його постійно.
	_set_property("Sales Order Item", "supplier", "label", "Постачальник (склад)", "Data")
	for fieldname in HIDDEN_STANDARD_ITEM_FIELDS:
		if frappe.get_meta("Sales Order Item").get_field(fieldname):
			_set_property("Sales Order Item", fieldname, "permlevel", LVL_COST, "Int")
	from .order_logic import seed_calc_types

	seed_calc_types()
	from .order_naming import seed_prefixes

	seed_prefixes()
	ensure_form_layout()
	for doctype in ("Sales Order", "Sales Order Item", "Cost Center", "Warehouse"):
		frappe.clear_cache(doctype=doctype)


def _set_property(doctype, fieldname, prop, value, property_type):
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	current = frappe.get_meta(doctype).get_field(fieldname).get(prop)
	if str(current or "") == str(value or ""):
		return
	make_property_setter(doctype, fieldname, prop, value, property_type, validate_fields_for_doctype=False)


def ensure_order_permissions():
	"""Створює Custom DocPerm для трьох ролей за ORDER_PERMS; зайві дозволи ролей прибирає."""
	from frappe.permissions import add_permission, update_permission_property

	existing = {
		(r.role, r.permlevel)
		for r in frappe.get_all("Custom DocPerm", filters={"parent": "Sales Order"}, fields=["role", "permlevel"])
	}
	for level, roles in ORDER_PERMS.items():
		for role in ORDER_ROLES:
			wanted = roles.get(role)
			if wanted is None and (role, level) not in existing:
				continue
			wanted = wanted or set()
			add_permission("Sales Order", role, level)
			for ptype in PTYPES:
				update_permission_property("Sales Order", role, level, ptype, 1 if ptype in wanted else 0)
	frappe.clear_cache(doctype="Sales Order")


def ensure_warehouse_permissions():
	"""R-57: ФОП = склад; менеджер і бухгалтер мають бачити склади, щоб вибрати ФОП у замовленні (лише читання)."""
	from frappe.permissions import add_permission, update_permission_property

	for role in (MANAGER_ROLE, ACCOUNTANT_ROLE):
		add_permission("Warehouse", role, 0)
		for ptype in PTYPES:
			update_permission_property("Warehouse", role, 0, ptype, 1 if ptype == "read" else 0)
	frappe.clear_cache(doctype="Warehouse")


def ensure_order_base():
	ensure_order_fields()
	ensure_order_permissions()
	ensure_warehouse_permissions()
