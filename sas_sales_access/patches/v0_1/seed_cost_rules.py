"""TZ-07 R-44: початкові правила витрат за формулами таблиць (Додаток В.4). Ідемпотентно.

Правила нових замовлень; історичні замовлення переносяться фіксованими сумами. Відсотки закладених витрат і
ПДВ беруться з умов постачальника (`SAS Supplier Terms`), тут їх не дублюємо. Комісію за переказ (віконка)
власник додає сам правилом з відсотком від закупівлі.
"""

import frappe

VALID_FROM = "2020-01-01"

# (складова, порядок, режим, відсоток/формула, база, опис)
MAIN = "Витрати замовлення"
MAIN_FORMULA = (
	"(метраж if метраж else к_сть) * ціна_входу * курс_входу"
	" + спайка + доставка + дод_витрати"
	" + (комісія_новапей + комісія_постачальника + комісія_пдв)"
)
MAIN_NOTE = (
	"Одна формула, як LET у таблиці. (метраж if метраж else к_сть) * ціна_входу * курс_входу = довжина_сталі * вхідна_ціна * вхідний_курс "
	"(для послуг без довжини береться кількість); спайка — шов з прайсу позиції (0, якщо зварку не обрано); доставка + дод_витрати = додаткові_витрати; "
	"комісія_новапей — NovaPay (лише накладний платіж, % у «Налаштуваннях курсів»); комісія_постачальника — закладений % з умов постачальника; "
	"комісія_пдв — ПДВ за способом оплати («ПДВ Омікс/Аллтех» і власний ПДВ, що знімає %)."
)
WINDOW_FORMULA = (
	"к_сть * ціна_входу * коеф_євро_долар * курс_usd + доставка + дод_витрати"
	" + (комісія_новапей + комісія_постачальника + комісія_пдв)"
)
VAT23 = "ПДВ: свій товар (залежить від прибутку)"
VAT23_FORMULA = (
	"(пдв_свій_режим == 2) * ((1 - пдв_свій) * сума_клієнта - витрати_до_цього)"
	" + (пдв_свій_режим == 3) * пдв_свій * max(сума_клієнта - витрати_до_цього, 0)"
)

# (складова, порядок, режим, відсоток/формула, база, опис)
RULES = [
	(MAIN, 10, "Формула", MAIN_FORMULA, None, MAIN_NOTE),
	(VAT23, 90, "Формула", VAT23_FORMULA, None, "Лише для способу «ПДВ» за умовами постачальника: зараховує % як прибуток (2) чи зменшує чистий прибуток на % (3). Рахується після основної формули"),
]

# Правила на напрямок (за частиною назви напрямку): (частина назви, складова, порядок, формула, опис)
DIRECTION_RULES = [
	("Віконка", MAIN, 10, WINDOW_FORMULA, "Віконка: вхід у € × к-сть × коефіцієнт € → $ із запасом × курс USD менеджера + доставка + інше + комісії"),
]


def execute():
	for component, priority, mode, value, base, note in RULES:
		payment_method = "накладний платіж" if component.startswith("NovaPay") else None
		if frappe.db.exists("SAS Cost Rule", {"component": component, "scope_type": "Усі", "valid_from": VALID_FROM}):
			continue
		doc = {
			"doctype": "SAS Cost Rule", "component": component, "enabled": 1, "valid_from": VALID_FROM,
			"priority": priority, "scope_type": "Усі", "mode": mode, "note": note,
			"payment_method": payment_method if payment_method and frappe.db.exists("Mode of Payment", payment_method) else None,
		}
		if mode == "Формула":
			doc["formula"] = value
		else:
			doc["pct"], doc["base"] = value, base
		frappe.get_doc(doc).insert(ignore_permissions=True)
	for needle, component, priority, formula, note in DIRECTION_RULES:
		for direction in frappe.get_all("Cost Center", filters={"cost_center_name": ["like", f"%{needle}%"]}, pluck="name"):
			if frappe.db.exists(
				"SAS Cost Rule", {"component": component, "scope_type": "Напрямок", "direction": direction, "valid_from": VALID_FROM}
			):
				continue
			frappe.get_doc({
				"doctype": "SAS Cost Rule", "component": component, "enabled": 1, "valid_from": VALID_FROM,
				"priority": priority, "scope_type": "Напрямок", "direction": direction, "mode": "Формула",
				"formula": formula, "note": note,
			}).insert(ignore_permissions=True)
