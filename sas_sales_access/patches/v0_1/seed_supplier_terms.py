"""TZ-07 T1.2: початкові умови постачальників зі слів власника (2026-12-21) + постачальник Konig.

Ідемпотентно і не перезаписує: постачальнику, у якого вже є умови, нічого не додається.
Дата «Діє з» умовна (старі замовлення переносяться як є, умови стосуються нових).
"""

import frappe

VALID_FROM = "2026-08-01"
M1 = "знімає % від суми клієнта"
M2 = "зараховує % від суми клієнта як прибуток"
M3 = "зменшує чистий прибуток на %"

# постачальник: (закладений %, ПДВ метод 1 %, ПДВ метод 2 спосіб, ПДВ метод 2 %)
TERMS = {
	"Римар": (0.5, None, None, None),
	"Техноліс": (0.5, None, M3, 20),
	"Фесюк": (2, None, None, None),  # ПДВ за свій товар — умови невідомі
	"Аллтех": (0.5, 3, M2, 15),
	"Грітул": (0.5, None, None, None),
	"CMT": (0.5, None, M3, 20),
	"К-П": (0.5, None, None, None),
	"Будпостач": (0.5, None, None, None),
	"KMA": (0.5, None, None, None),
	"ukrtool": (0.5, None, None, None),
	"FDB": (0.5, None, None, None),
	"virok": (0.5, None, None, None),
	"vitals": (0.5, None, None, None),
	"esco": (0.5, None, None, None),
	"tekman": (0.5, None, None, None),
	"Konig": (0.5, None, None, None),  # постачальник напрямку «віконка»
}


def _group():
	group = frappe.db.get_single_value("Buying Settings", "supplier_group")
	if not group or frappe.db.get_value("Supplier Group", group, "is_group"):
		group = "Local" if frappe.db.exists("Supplier Group", "Local") else frappe.db.get_value(
			"Supplier Group", {"is_group": 0}, "name"
		)
	return group


def execute():
	for name, (reserve, vat1, mode, vat2) in TERMS.items():
		supplier = frappe.db.get_value("Supplier", {"supplier_name": name}, "name")
		if not supplier:
			supplier = frappe.get_doc(
				{"doctype": "Supplier", "supplier_name": name, "supplier_group": _group(), "supplier_type": "Company"}
			).insert(ignore_permissions=True).name
		if frappe.db.exists("SAS Supplier Terms", {"supplier": supplier}):
			continue
		frappe.get_doc(
			{
				"doctype": "SAS Supplier Terms",
				"supplier": supplier,
				"valid_from": VALID_FROM,
				"reserve_pct": reserve,
				"vat_foreign_pct": vat1,
				"vat_own_mode": mode,
				"vat_own_pct": vat2,
			}
		).insert(ignore_permissions=True)
