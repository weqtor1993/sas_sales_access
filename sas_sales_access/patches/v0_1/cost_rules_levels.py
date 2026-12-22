"""TZ-07 T4.2б (R-48, R-51): два рівні правил витрат. «Витрати замовлення» (одна формула на кожен рядок) розбивається на:

- «Закупівля позиції» (рівень «Позиція»): к_сть * ціна_входу * курс_входу + доставка + дод_витрати — по кожному рядку;
- «Комісії» (рівень «Замовлення»): NovaPay (накладний платіж) + закладений % постачальника — від суми замовлення, один раз;
- «ПДВ» (рівень «Замовлення»): пдв_від(витрати_до_цього) — за способом оплати й умовами постачальника, після комісій.

Область, «діє з» і спосіб оплати правил зберігаються. Ідемпотентний.
"""

import frappe

OLD = "Витрати замовлення"
POSITION, COMMISSIONS, VAT = "Закупівля позиції", "Комісії", "ПДВ"
POSITION_FORMULA = "к_сть * ціна_входу * курс_входу + доставка + дод_витрати"
COMMISSIONS_FORMULA = (
	"(новапей_відсоток * сума_замовлення if спосіб_оплати == \"накладний платіж\" else 0)"
	" + закладений_відсоток * сума_замовлення"
)
VAT_FORMULA = "пдв_від(витрати_до_цього)"
SCOPE_FIELDS = ("scope_type", "direction", "supplier", "payment_method", "valid_from", "enabled")


def _ensure_order_rule(base, component, formula, priority, note):
	if frappe.db.exists(
		"SAS Cost Rule",
		{
			"component": component, "level": "Замовлення", "scope_type": base.scope_type, "valid_from": base.valid_from,
			"direction": base.direction or ["is", "not set"], "supplier": base.supplier or ["is", "not set"],
			"payment_method": base.payment_method or ["is", "not set"],
		},
	):
		return
	values = {f: base.get(f) for f in SCOPE_FIELDS}
	frappe.get_doc(
		{"doctype": "SAS Cost Rule", "component": component, "level": "Замовлення", "mode": "Формула", "formula": formula,
		 "priority": priority, "note": note, **values}
	).insert(ignore_permissions=True)


def execute():
	frappe.db.sql("update `tabSAS Cost Rule` set level = 'Позиція' where ifnull(level, '') = ''")
	for name in frappe.get_all("SAS Cost Rule", filters={"component": OLD}, pluck="name"):
		base = frappe.get_doc("SAS Cost Rule", name)
		frappe.db.set_value(
			"SAS Cost Rule", name,
			{"component": POSITION, "level": "Позиція", "formula": POSITION_FORMULA, "priority": 10,
			 "note": "Рівень «Позиція»: закупівля, доставка і дод. витрати рядка. Комісії і ПДВ — правила рівня «Замовлення»."},
		)
		_ensure_order_rule(
			base, COMMISSIONS, COMMISSIONS_FORMULA, 50,
			"Рівень «Замовлення»: NovaPay (лише накладний платіж) і закладений % постачальника від суми замовлення — один раз на замовлення.",
		)
		_ensure_order_rule(
			base, VAT, VAT_FORMULA, 60,
			"Рівень «Замовлення»: ПДВ за способом оплати й умовами постачальника від витрат до цього (позиції + комісії).",
		)
