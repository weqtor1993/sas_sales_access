# Whitelisted-методи для кнопок імпорту/експорту Google-таблиць (TZ-02 §7, T07).
#
# Обидві функції доступні ТІЛЬКИ ролі System Manager (захист від прямого
# виклику API; UI-видимість кнопок — T08). Менеджер (SAS Sales Manager,
# Sales User) отримує frappe.PermissionError.
#
# wipe з кнопки недоступний — лише в run() для CLI (brain_sheets_import.run).
#
# TZ-05 (варіант Б): dry-run і запис виконуються у фоновій черзі (frappe.enqueue,
# queue="long"), HTTP-запити миттєві — жодного «зависання» і тайм-ауту nginx.
# Стан задачі — DocType «SAS Sheets Sync Job» (§3.1). Потік «dry-run → звіт →
# Записати» зберігається (рішення власника 2026-12-11).

import json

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


# --- TZ-05: фонова синхронізація (§3.2–§3.3.1) ---

JOB_DOCTYPE = "SAS Sheets Sync Job"


def _has_active_job():
    """§3.3.1: одночасно виконується лише одна задача імпорту/експорту."""
    return frappe.db.exists(
        JOB_DOCTYPE, {"status": ["in", ["Queued", "Running"]]}
    )


@frappe.whitelist(methods=["POST"])
def start_sheets_job(mode, sheet_id, dry_run=True):
    """Запустити фонову задачу імпорту/експорту (§3.2). Повертає {"job": <name>}.

    Миттєвий (<1 с): робота йде у черзі queue="long" (run_sheets_job).
    """
    _require_system_manager()
    mode = (mode or "").strip().lower()
    if mode not in ("import", "export"):
        frappe.throw("Невідомий режим задачі: {0}".format(mode))
    sheet_id = (sheet_id or "").strip()
    if not sheet_id:
        frappe.throw("Не вказано ID таблиці.")
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"
    if _has_active_job():
        frappe.throw("Синхронізація вже виконується, зачекайте завершення.")
    job = frappe.get_doc(
        {
            "doctype": JOB_DOCTYPE,
            "mode": mode,
            "sheet_id": sheet_id,
            "dry_run": 1 if dry_run else 0,
            "status": "Queued",
        }
    )
    job.insert(ignore_permissions=True)
    frappe.db.commit()
    # ВАЖЛИВО: `job_name` — зарезервований параметр frappe.enqueue (ім'я задачі в черзі),
    # він НЕ передається методу. Аргумент задачі — `job_doc` (інакше execute_job падає
    # з «missing 1 required positional argument» і Job залишається Queued назавжди).
    frappe.enqueue(
        "sas_sales_access.api.run_sheets_job",
        queue="long",
        job_doc=job.name,
    )
    return {"job": job.name}


@frappe.whitelist(methods=["POST"])
def get_sheets_job_status(job):
    """Стан фонової задачі для опитування з UI (§3.2): {status, report, error_message}."""
    _require_system_manager()
    if not frappe.db.exists(JOB_DOCTYPE, job):
        frappe.throw("Задачу не знайдено: {0}".format(job))
    doc = frappe.get_doc(JOB_DOCTYPE, job)
    report = None
    if doc.report:
        try:
            report = json.loads(doc.report)
        except ValueError:
            report = {"raw": doc.report}
    return {
        "status": doc.status,
        "report": report,
        "error_message": doc.error_message or "",
    }


def run_sheets_job(job_doc):
    """Фонова функція задачі (§3.3): виконує імпорту/експорту і записує результат.

    Успіх → status=Done, report=JSON звіту. Виняток → status=Error, error_message
    (без трейсбеку). frappe.db.commit() у будь-якому випадку — інакше статус не
    побачить інший процес.

    Ім'я параметра — `job_doc`, а НЕ `job_name`: `job_name` перехоплює сам
    frappe.enqueue і до методу не потрапляє (баг 2026-12-11).
    """
    job = frappe.get_doc(JOB_DOCTYPE, job_doc)
    try:
        job.db_set("status", "Running")
        job.db_set("started_on", frappe.utils.now())
        frappe.db.commit()

        dry_run = bool(job.dry_run)
        if job.mode == "import":
            report = _import_sheets(job.sheet_id, dry_run=dry_run)
        else:
            report = _export_sheets(job.sheet_id, dry_run=dry_run)

        job.db_set("status", "Done")
        job.db_set("report", json.dumps(report, ensure_ascii=False, default=str))
    except Exception as e:
        # Текст помилки — у Job; трейсбек лишається в логах воркера.
        frappe.log_error(frappe.get_traceback(), f"SAS Sheets Sync Job {job_doc}")
        job.db_set("status", "Error")
        job.db_set("error_message", str(e)[:500])
    finally:
        job.db_set("finished_on", frappe.utils.now())
        frappe.db.commit()