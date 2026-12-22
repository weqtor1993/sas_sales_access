"""TZ-07 R-44: змінні формул — українські назви (як стовпці таблиці); виправляє вже створені правила. Ідемпотентно."""

import re

import frappe

OLD_TO_NEW = {
	"row_total": "сума_клієнта", "qty": "к_сть", "length_m": "довжина", "basis": "метраж",
	"price_supplier": "ціна_входу", "price_client": "ціна_клієнта", "rate_manager": "курс_менеджера",
	"rate_client": "курс_клієнта", "rate_usd": "курс_usd", "eur_usd": "коеф_євро_долар", "weld": "спайка",
	"delivery": "доставка", "extra": "дод_витрати", "reserve_pct": "закладений_відсоток",
	"vat_helper_pct": "пдв_допомога", "vat_own_pct": "пдв_свій", "vat_own_mode": "пдв_свій_режим",
	"payment_method": "спосіб_оплати", "is_cod": "накладний_платіж", "cost_so_far": "витрати_до_цього",
	"fx": "курс_входу",
}
PURCHASE = "(метраж if метраж else к_сть) * ціна_входу * курс_входу"


def execute():
	pattern = re.compile(r"\b(" + "|".join(sorted(OLD_TO_NEW, key=len, reverse=True)) + r")\b")
	for name, formula in frappe.get_all("SAS Cost Rule", filters={"formula": ["is", "set"]}, fields=["name", "formula"], as_list=True):
		if formula.strip() == "purchase":
			new = PURCHASE
		else:
			new = pattern.sub(lambda m: OLD_TO_NEW[m.group(1)], formula)
		if new != formula:
			frappe.db.set_value("SAS Cost Rule", name, "formula", new, update_modified=False)
	from sas_sales_access.patches.v0_1 import seed_cost_rules

	seed_cost_rules.execute()
