# Whitelisted-методи для кнопок імпорту/експорту Google-таблиць (TZ-02 §7, T07).
#
# Обидві функції доступні ТІЛЬКИ ролі System Manager (захист від прямого
# виклику API; UI-видимість кнопок — T08). Менеджер (SAS Sales Manager,
# Sales User) отримує frappe.PermissionError.
#
# wipe з кнопки недоступний — лише в run() для CLI (brain_sheets_import.run).

import frappe

from .brain_sheets_import import import_sheets as _import_sheets
from .sheets_export import export_sheets as _export_sheets


def _require_system_manager():
    # У цьому frappe немає frappe.has_role — перевіряємо роль через Has Role.
    roles = frappe.get_all(
        "Has Role", filters={"parent": frappe.session.user, "role": "System Manager"},
        pluck="name", limit=1,
    )
    if not roles:
        frappe.throw(
            "Ця дія доступна лише адміністратору (System Manager).",
            frappe.PermissionError,
        )


@frappe.whitelist(methods=["POST"])
def import_sheets(sheet_id, dry_run=True, limit=None, offset=None):
    """Кнопка «Імпорт з Google-таблиць в ERP» (TZ-02 §4).

    Тонка обгортка над brain_sheets_import.import_sheets з перевіркою ролі.
    dry_run=True (за замовчуванням) — звіт без запису.
    """
    _require_system_manager()
    return _import_sheets(sheet_id, dry_run=dry_run, limit=limit, offset=offset)


@frappe.whitelist(methods=["POST"])
def export_sheets(sheet_id, dry_run=True, limit=None, offset=None):
    """Кнопка «Експорт з ERP в Google-таблиці» (TZ-02 §5).

    Тонка обгортка над sheets_export.export_sheets з перевіркою ролі.
    dry_run=True (за замовчуванням) — звіт §5.2 без запису в лист.
    """
    _require_system_manager()
    return _export_sheets(sheet_id, dry_run=dry_run, limit=limit, offset=offset)