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
from datetime import timedelta

import frappe

from . import personal_sync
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


# Баг 2026-12-16: при жорсткому вбивстві контейнера/воркера `finally` у
# run_sheets_job не спрацьовує — Job лишається Queued/Running назавжди, і кожен
# новий запуск блокується помилкою «Синхронізація вже виконується».
STALE_GRACE_MINUTES = 30


def _rq_long_job_blob():
    """Тексти задач у черзі та в воркера queue=long — для пошуку задачі за іменем Job.

    RQ 2.6: задачі в черзі — безпосередньо в queue (get_job_ids), задачі у воркера —
    у started_job_registry.get_job_ids(); модель дістаємо через fetch_job.
    """
    from frappe.utils.background_jobs import get_queue

    queue = get_queue("long")
    job_ids = list(queue.get_job_ids()) + list(
        queue.started_job_registry.get_job_ids()
    )
    parts = []
    for jid in job_ids:
        try:
            model = queue.fetch_job(jid)
        except Exception:
            continue
        if model is not None:
            parts.append(
                "{0} {1} {2}".format(
                    getattr(model, "description", ""),
                    getattr(model, "kwargs", ""),
                    getattr(model, "args", ""),
                )
            )
    return " ".join(parts)


def _release_stale_jobs():
    """§3.3.1: розблокувати задачі, завислі після рестарту воркера/контейнера.

    Задача вважається завислою, якщо статус Queued/Running, але її немає в чергах
    RQ (queue=long) і минуло більше STALE_GRACE_MINUTES від старту/створення.
    Якщо чергу перевірити не вдалося — нічого не розблоковуємо (консервативно).
    """
    active = frappe.get_all(
        JOB_DOCTYPE,
        filters={"status": ["in", ["Queued", "Running"]]},
        fields=["name", "started_on", "creation"],
    )
    if not active:
        return
    try:
        rq_blob = _rq_long_job_blob()
    except Exception:
        return
    now = frappe.utils.now_datetime()
    for a in active:
        if a["name"] in rq_blob:
            continue
        ref = a.get("started_on") or a.get("creation")
        if not ref or now - frappe.utils.get_datetime(ref) < timedelta(
            minutes=STALE_GRACE_MINUTES
        ):
            continue
        frappe.db.set_value(
            JOB_DOCTYPE,
            a["name"],
            {
                "status": "Error",
                "error_message": (
                    "Зависла задача: фоновий воркер був перезапустений/зупинений "
                    "під час виконання. Задачу можна запустити повторно."
                ),
                "finished_on": frappe.utils.now(),
            },
        )
    frappe.db.commit()


def _has_active_job():
    """§3.3.1: одночасно виконується лише одна задача імпорту/експорту.

    Спершу звільняємо «завислі» записи (рестарт воркера), потім перевіряємо.
    """
    _release_stale_jobs()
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


# --- Персональна синхронізація менеджерів (TZ-06): кнопки списку клієнтів ---

PERSONAL_MODES = {
    "personal_export_ids": "export_personal_ids",
    "personal_export": "export_personal",
    "personal_import": "import_personal",
}
# Імпорт великої таблиці не вкладається в типовий тайм-аут черги long (25 хв).
PERSONAL_JOB_TIMEOUT = 3 * 60 * 60
REPORT_SAMPLE = 20


def _summarize(report):
    """Довгі списки звіту (тисячі пропусків) — кількість і кілька прикладів."""
    return {
        key: {"кількість": len(value), "приклади": value[:REPORT_SAMPLE]}
        if isinstance(value, list) and len(value) > REPORT_SAMPLE
        else value
        for key, value in report.items()
    }


@frappe.whitelist()
def get_personal_sync_tables():
    """Налаштовані таблиці менеджерів — для випадаючого списку."""
    _require_system_manager()
    return frappe.get_all(
        "SAS Personal Sync Manager",
        fields=["manager_email", "spreadsheet_id", "sheet_name"],
        order_by="idx asc",
    )


@frappe.whitelist(methods=["POST"])
def start_personal_job(mode, manager_email, sheet_id, sheet_name, dry_run=True):
    """Фонова задача персональної синхронізації для одного менеджера. Повертає {"job": name}."""
    _require_system_manager()
    if mode not in PERSONAL_MODES:
        frappe.throw("Невідомий режим задачі: {0}".format(mode))
    manager_email = (manager_email or "").strip().lower()
    sheet_id = (sheet_id or "").strip()
    sheet_name = (sheet_name or "").strip()
    if not manager_email or not sheet_id or not sheet_name:
        frappe.throw("Вкажіть менеджера, ID таблиці та назву листа.")
    owner = frappe.db.get_value("SAS Personal Sync Manager", {"spreadsheet_id": sheet_id}, "manager_email")
    if owner and owner != manager_email:
        frappe.throw("Ця таблиця належить менеджеру {0}.".format(owner))
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"

    # Різні менеджери не заважають один одному; імпорт/експорт BRAIN блокує всіх.
    _release_stale_jobs()
    for active in frappe.get_all(
        JOB_DOCTYPE, filters={"status": ["in", ["Queued", "Running"]]}, fields=["mode", "manager_email"]
    ):
        if active.mode not in PERSONAL_MODES or active.manager_email == manager_email:
            frappe.throw("Синхронізація вже виконується, зачекайте завершення.")

    job = frappe.get_doc(
        {
            "doctype": JOB_DOCTYPE,
            "mode": mode,
            "manager_email": manager_email,
            "sheet_id": sheet_id,
            "sheet_name": sheet_name,
            "dry_run": 1 if dry_run else 0,
            "status": "Queued",
        }
    )
    job.insert(ignore_permissions=True)
    frappe.db.commit()
    frappe.enqueue(
        "sas_sales_access.api.run_sheets_job",
        queue="long",
        timeout=PERSONAL_JOB_TIMEOUT,
        job_doc=job.name,
    )
    return {"job": job.name}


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
        if job.mode in PERSONAL_MODES:
            report = _summarize(
                getattr(personal_sync, PERSONAL_MODES[job.mode])(
                    manager_email=job.manager_email,
                    sheet_id=job.sheet_id,
                    sheet_name=job.sheet_name,
                    dry_run=dry_run,
                )
            )
        elif job.mode == "import":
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