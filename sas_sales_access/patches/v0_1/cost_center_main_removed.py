"""Рішення власника 2026-12-23: стандартний центр витрат «Main» (залишок ERPNext, не напрямок) видалено.
Посилання на нього (типові центри компанії, рядки шаблонів податків) знімаються. Ідемпотентно."""

import frappe

NAME = "Main - okt"


def execute():
	if not frappe.db.exists("Cost Center", NAME):
		return
	for doctype in ("Purchase Taxes and Charges", "Sales Taxes and Charges"):
		frappe.db.sql(f"update `tab{doctype}` set cost_center = NULL where cost_center = %s", NAME)
	for company in frappe.get_all("Company", pluck="name"):
		for field in ("cost_center", "round_off_cost_center", "depreciation_cost_center"):
			if frappe.db.get_value("Company", company, field) == NAME:
				frappe.db.set_value("Company", company, field, None)
	frappe.delete_doc("Cost Center", NAME, force=False, ignore_permissions=True)
