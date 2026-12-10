"""Зони колонок (TZ-01 §3): спільна → Customer, персональна → Customer Manager.

Перевірка «порожня / заповнена» для зміни зони. Автоматичної міграції даних у v1 немає (ТЗ-01 §3).
"""

import frappe

SCOPE_SHARED = "Спільна"
SCOPE_PERSONAL = "Персональна"
TARGET_BY_SCOPE = {SCOPE_SHARED: "Customer", SCOPE_PERSONAL: "Customer Manager"}


def target_for_scope(scope):
	return TARGET_BY_SCOPE[scope]


def filled_count(doctype, fieldname):
	"""Кількість записів, де поле має значення. Якщо поля немає в DocType, повертає 0."""
	if not frappe.get_meta(doctype).has_field(fieldname):
		return 0
	return frappe.db.count(doctype, {fieldname: ["is", "set"]})
