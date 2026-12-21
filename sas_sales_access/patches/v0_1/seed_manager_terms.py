"""TZ-07 T3.3 (R-42): початкові умови ЗП менеджерів — 40 % власний продаж, 20 % реклама, усі напрямки.

Діє з 2020-01-01 (історичні замовлення беруться з таблиць як є, ця дата їх не перераховує).
Лише для користувачів, у яких умов ще немає; далі власник змінює їх у картці користувача.
"""

import frappe

MANAGERS = ["okt1ua.manager@gmail.com", "okt1ua.manager2@gmail.com", "natalia.manager@example.com", "kapeliukh.aleksandr@gmail.com"]


def execute():
	# Патчі йдуть до after_migrate, тож поле «Умови ЗП» на User створюємо тут (ідемпотентно).
	from sas_sales_access.install import ensure_salary_base

	ensure_salary_base()
	for email in MANAGERS:
		if not frappe.db.exists("User", email):
			continue
		user = frappe.get_doc("User", email)
		if user.get("sas_manager_terms"):
			continue
		user.append("sas_manager_terms", {"valid_from": "2020-01-01", "own_pct": 40, "ad_pct": 20})
		user.flags.ignore_permissions = True
		user.save()
