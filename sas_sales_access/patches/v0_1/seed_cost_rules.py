"""TZ-07 R-44: початкові правила витрат за формулами таблиць (Додаток В.4). Ідемпотентно.

Правила нових замовлень; історичні замовлення переносяться фіксованими сумами. Відсотки закладених витрат і
ПДВ беруться з умов постачальника (`SAS Supplier Terms`), тут їх не дублюємо. Комісію за переказ (віконка)
власник додає сам правилом з відсотком від закупівлі.
"""

import frappe

VALID_FROM = "2020-01-01"

# (складова, порядок, режим, відсоток/формула, база, опис)
RULES = [
	("Закупівля", 10, "Формула", "(метраж if метраж else к_сть) * ціна_входу * курс_входу", None, "Вхід × метраж (для пил) або кількість × курс менеджера. Для напрямку «Віконка» — окреме правило нижче"),
	("Спайка", 20, "Формула", "спайка", None, "Ціна спайки з прайсу позиції (сума в рядку; 0, якщо зварку не обрано)"),
	("Доставка", 30, "Формула", "доставка", None, "Доставка з рядка"),
	("Додаткові витрати", 40, "Формула", "дод_витрати", None, "Додаткові витрати з рядка"),
	("Закладений % постачальника", 50, "Формула", "закладений_відсоток * сума_клієнта", None, "% з умов постачальника від суми клієнта"),
	("NovaPay 1,5 %", 60, "Відсоток від бази", 1.5, "Сума клієнта (рядка)", "Лише накладний платіж (R-26)"),
	("ПДВ: допомога з чужим товаром (метод 1)", 80, "Формула", "пдв_допомога * сума_клієнта", None, "Способи «ПДВ Омікс» і «ПДВ Аллтех»; % з умов цього постачальника"),
	(
		"ПДВ: свій товар (метод 2)", 90, "Формула",
		"(пдв_свій_режим == 1) * пдв_свій * сума_клієнта"
		" + (пдв_свій_режим == 2) * ((1 - пдв_свій) * сума_клієнта - витрати_до_цього)"
		" + (пдв_свій_режим == 3) * пдв_свій * max(сума_клієнта - витрати_до_цього, 0)",
		None, "Спосіб «ПДВ»; режим і % з умов постачальника (знімає % / зараховує % як прибуток / зменшує чистий прибуток)",
	),
]

# Правила на напрямок (за частиною назви напрямку): (частина назви, складова, порядок, формула, опис)
DIRECTION_RULES = [
	("Віконка", "Закупівля", 10, "к_сть * ціна_входу * коеф_євро_долар * курс_usd", "Віконка: вхід у € × к-сть × коефіцієнт € → $ із запасом × курс USD менеджера"),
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
