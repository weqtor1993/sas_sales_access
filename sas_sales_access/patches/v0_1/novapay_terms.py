"""TZ-07 R-26 (рішення власника 2026-12-23): комісія NovaPay — довідник «Умови NovaPay» з датою «діє з».

Перший запис — поточне значення з «Налаштувань курсів» (або 1,5), діє з 2020-01-01, тож розрахунки не змінюються.
Поле в «Налаштуваннях курсів» прибрано з форми. Ідемпотентно."""

import frappe


def execute():
	if frappe.db.count("SAS NovaPay Terms"):
		return
	old = frappe.db.sql("select value from `tabSingles` where doctype = 'SAS Rate Settings' and field = 'novapay_pct'")
	pct = float(old[0][0]) if old and old[0][0] not in (None, "") else 1.5
	frappe.get_doc({"doctype": "SAS NovaPay Terms", "valid_from": "2020-01-01", "pct": pct, "note": "Початкове значення (було в «Налаштуваннях курсів»)"}).insert(ignore_permissions=True)
