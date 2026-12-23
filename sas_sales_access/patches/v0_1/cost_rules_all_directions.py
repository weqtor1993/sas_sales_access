"""TZ-07 R-61 (рішення власника 2026-12-23): одна формула витрат для всіх напрямків замість трьох однакових правил
(Первинка-1, Первинка-2, Вторинка). Новий напрямок отримує її автоматично. Правило постачальника (напр. Кьоніг) її перекриває.
Ідемпотентно."""

import frappe

from sas_sales_access.patches.v0_1.cost_rules_primary1_single import COMPONENT, FORMULA

NOTE = (
	"Одна формула для всіх напрямків (Первинка-1, Первинка-2, Вторинка і нові): довжина_сталі = к_сть (метри, кнопка «Стрічкове полотно»), "
	"вхідна_ціна = ціна_входу, вхідний_курс = курс_входу, додаткові_витрати = доставка + дод_витрати (шов — окремий рядок спайки); "
	"комісія_новапей — лише при накладному платежі; комісія_постачальника — закладений % з умов постачальника; "
	"комісія_переказу — комісія за переказ коштів постачальнику (0, якщо не задана); витрати_на_пдв — за способом оплати й умовами постачальника. Правило постачальника з тією самою складовою її перекриває."
)


def execute():
	for name in frappe.get_all(
		"SAS Cost Rule", filters={"component": COMPONENT, "level": "Позиція", "scope_type": "Напрямок", "formula": FORMULA}, pluck="name"
	):
		frappe.delete_doc("SAS Cost Rule", name, force=True, ignore_permissions=True)
	if frappe.db.exists("SAS Cost Rule", {"component": COMPONENT, "level": "Позиція", "scope_type": "Усі"}):
		return
	frappe.get_doc({
		"doctype": "SAS Cost Rule", "component": COMPONENT, "level": "Позиція", "enabled": 1, "valid_from": "2020-01-01",
		"priority": 10, "scope_type": "Усі", "mode": "Формула", "formula": FORMULA, "note": NOTE,
	}).insert(ignore_permissions=True)
