"""TZ-07 T4.3а (рішення власника 2026-12-23): формула витрат для постачальника Кьоніг — правило області «Постачальник»
зі складовою «Витрати замовлення» (перекриває загальне правило «Усі», а не додається до нього).

Закупівля Кьоніга — у доларах: к_сть × ціна в € × коефіцієнт € → $ × курс долара менеджера. Комісія за переказ входить у закладений %
постачальника (`комісія_постачальника`, від суми закупівлі, Кьоніг — 4,5 %), окремого доданка немає. Без коефіцієнта (напрямок не «віконка»)
закупівля рахується за ціною входу й курсом євро, як у загальній формулі. Ідемпотентно."""

import frappe

COMPONENT = "Витрати замовлення"
FORMULA = (
	"(к_сть * ціна_входу * коеф_євро_долар * курс_usd if коеф_євро_долар else к_сть * ціна_входу * курс_входу)"
	" + доставка + комісія_новапей + комісія_постачальника + витрати_на_пдв"
)
NOTE = (
	"Кьоніг: закупівля в доларах = к_сть × ціна_входу (€) × коеф_євро_долар × курс_usd; комісія за переказ коштів входить у закладений % "
	"постачальника (комісія_постачальника, від суми закупівлі). Доставка з Туреччини — у «Доставці». Без коефіцієнта € → $ — як у загальній формулі."
)


def find_konig():
	for row in frappe.get_all("Supplier", fields=["name", "supplier_name"]):
		low = f"{row.name} {row.supplier_name}".lower()
		if any(part in low for part in ("konig", "könig", "кьоніг")):
			return row.name
	return None


def execute():
	konig = find_konig()
	if not konig:
		return
	filters = {"component": COMPONENT, "level": "Позиція", "scope_type": "Постачальник", "supplier": konig}
	if frappe.db.exists("SAS Cost Rule", filters):
		for name in frappe.get_all("SAS Cost Rule", filters=filters, pluck="name"):
			frappe.db.set_value("SAS Cost Rule", name, {"formula": FORMULA, "note": NOTE})
		return
	frappe.get_doc({
		"doctype": "SAS Cost Rule", "component": COMPONENT, "level": "Позиція", "enabled": 1, "valid_from": "2020-01-01",
		"priority": 10, "scope_type": "Постачальник", "supplier": konig, "mode": "Формула", "formula": FORMULA, "note": NOTE,
	}).insert(ignore_permissions=True)
