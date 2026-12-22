"""TZ-07 R-44: початкові правила витрат за формулами таблиць (Додаток В.4). Ідемпотентно.

Правила нових замовлень; історичні замовлення переносяться фіксованими сумами. Відсотки закладених витрат і
ПДВ беруться з умов постачальника (`SAS Supplier Terms`), тут їх не дублюємо. Комісію за переказ (віконка)
власник додає сам правилом з відсотком від закупівлі.
"""

import frappe

VALID_FROM = "2020-01-01"

# (складова, порядок, режим, відсоток/формула, база, опис)
RULES = [
	("Закупівля", 10, "Формула", "purchase", None, "Вхідна ціна × метраж (кількість) × курс менеджера; віконка: × коефіцієнт € → $ × курс USD"),
	("Спайка", 20, "Формула", "weld", None, "Ціна спайки з прайсу позиції (сума в рядку)"),
	("Доставка", 30, "Формула", "delivery", None, "Доставка з рядка"),
	("Додаткові витрати", 40, "Формула", "extra", None, "Додаткові витрати з рядка"),
	("Закладений % постачальника", 50, "Формула", "reserve_pct * row_total", None, "% з умов постачальника від суми клієнта"),
	("NovaPay 1,5 %", 60, "Відсоток від бази", 1.5, "Сума клієнта (рядка)", "Лише накладний платіж (R-26)"),
	("ПДВ: допомога з чужим товаром (метод 1)", 80, "Формула", "vat_helper_pct * row_total", None, "Способи «ПДВ Омікс» і «ПДВ Аллтех»; % з умов цього постачальника"),
	(
		"ПДВ: свій товар (метод 2)", 90, "Формула",
		"(vat_own_mode == 1) * vat_own_pct * row_total"
		" + (vat_own_mode == 2) * ((1 - vat_own_pct) * row_total - cost_so_far)"
		" + (vat_own_mode == 3) * vat_own_pct * max(row_total - cost_so_far, 0)",
		None, "Спосіб «ПДВ»; режим і % з умов постачальника (знімає % / зараховує % як прибуток / зменшує чистий прибуток)",
	),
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
