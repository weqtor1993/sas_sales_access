"""TZ-07 R-59 (2026-12-22, власник): видалення порожньої довідки `SAS FOP` після приймання R-57 (ФОП = склад).
Дані ФОПів уже перенесено на склади; бекап: `_backup/db_before_fop_to_warehouse_20261222.sql.gz`. Ідемпотентно."""

import frappe


def execute():
	if frappe.db.exists("DocType", "SAS FOP"):
		frappe.delete_doc("DocType", "SAS FOP", force=True, ignore_permissions=True)
	frappe.db.sql_ddl("drop table if exists `tabSAS FOP`")
