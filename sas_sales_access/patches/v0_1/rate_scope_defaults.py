"""TZ-07 T3.1b: рядки курсів, створені в T3.1a (без області), стають рядками «Усі»."""

import frappe


def execute():
	frappe.db.sql(
		"update `tabSAS Daily Rate` set scope_type='Усі', scope_key='all' where ifnull(scope_key,'')=''"
	)
