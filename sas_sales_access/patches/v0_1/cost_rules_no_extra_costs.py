"""TZ-07 R-63 (рішення власника 2026-12-23): поле «Дод. витрати» і змінна `дод_витрати` прибрані — усе (у т. ч. доставка з Туреччини
для Кьоніга) вписується в «Доставку» рядка. Оновлює формулу правила «Усі». Поле видаляє `ensure_order_fields` (REMOVED_ITEM_FIELDS).
Ідемпотентно."""

import frappe

from sas_sales_access.patches.v0_1.cost_rules_all_directions import NOTE
from sas_sales_access.patches.v0_1.cost_rules_primary1_single import COMPONENT, FORMULA


def execute():
	for name in frappe.get_all("SAS Cost Rule", filters={"component": COMPONENT, "level": "Позиція", "scope_type": "Усі"}, pluck="name"):
		frappe.db.set_value("SAS Cost Rule", name, {"formula": FORMULA, "note": NOTE})
