"""Воркфлов обдзвону (TZ-01 §4–§5). Замінює прототип customer_calls.py (поля на Customer).

Персональні дані живуть у рядку Customer.managers (DocType Customer Manager): один рядок на пару
клієнт–менеджер. Рядок замінює колишній CRM Lead. Історія дзвінків — SAS Call Log Entry.

Усе, що міняє стан обдзвону (CJ, дата наступного дзвінка, кластер), іде через функції цього модуля.
Прямі правки рядка менеджером відсікаються в CustomerManager.validate.
"""

import re

import frappe
from frappe import _
from frappe.utils import add_days, getdate, now_datetime, nowdate

from . import dictionaries as d

ADMIN_ROLE = "System Manager"
ROW_DOCTYPE = "Customer Manager"
LOG_DOCTYPE = "SAS Call Log Entry"
# Архів видалених записів історії (рішення власника 2026-12-16, п.3):
# перед видаленням запис копіюється сюди. В UI архів не показується.
ARCHIVE_DOCTYPE = "SAS Call Log Archive"

# Варіанти зняття з продзвону (форма зняття, TZ-01 §4.4).
RELEASE_VARIANTS = {
    "closed": "закрилися",
    "unavailable": "недоступний",
    "uv": "УВ",
}

# ---- права і пошук рядка ----

def is_admin(user=None):
    user = user or frappe.session.user
    return user == "Administrator" or ADMIN_ROLE in frappe.get_roles(user)


def find_row_name(customer, user):
    """Ім'я рядка Customer Manager для пари клієнт–менеджер або None (адмін без призначення)."""
    return frappe.db.get_value(
        ROW_DOCTYPE, {"parent": customer, "parenttype": "Customer", "user": user}, "name"
    )


def row_name(customer, user):
    """Ім'я рядка Customer Manager для пари клієнт–менеджер. Немає рядка — відмова."""
    name = find_row_name(customer, user)
    if not name:
        frappe.throw(_("Клієнт не призначений менеджеру {0}").format(user), frappe.PermissionError)
    return name


def _customer_spheres(customer):
    return frappe.get_all(
        "Customer Sphere", filters={"parent": customer, "parenttype": "Customer"}, pluck="sphere"
    )


def competitors_for_spheres(spheres):
    """Дозволені конкуренти для списку сфер клієнта (dictionaries §3)."""
    allowed = set()
    for sphere in spheres or []:
        group = d.SPHERE_TO_COMPETITOR_GROUP.get(sphere)
        if group:
            allowed.update(d.COMPETITORS_BY_GROUP[group])
    return sorted(allowed)


def _today():
    return getdate(nowdate())


def _ensure_choice(value, allowed, message):
    if value not in allowed:
        frappe.throw(_(message).format(value))


def _log(customer, result, text=None, manager=None, author=None):
    """Запис історії. author — хто зробив (сесія за замовчуванням), manager — власник рядка (може бути порожнім)."""
    return frappe.get_doc(
        {
            "doctype": LOG_DOCTYPE,
            "customer": customer,
            "manager": manager or None,
            "author": author or frappe.session.user,
            "entry_date": _today(),
            "result": result,
            "text": text or None,
        }
    ).insert(ignore_permissions=True)


# ---- кластер (TZ-01 §5.1) ----

def compute_cluster(retention, last_purchase_date, abc, customer_journey, acquired_date, today):
    """Переклад формули з Google-таблиці. Порядок гілок важливий: перший збіг виграє."""
    m = int(retention or 0)
    v = getdate(last_purchase_date) if last_purchase_date else None
    x = getdate(acquired_date) if acquired_date else None
    j = abc or ""
    n = customer_journey or ""
    t100, t180, t360 = add_days(today, -100), add_days(today, -180), add_days(today, -360)

    if m > 0 and v and v >= t180 and re.search(r"\bA\+?\b", j):
        return d.CLUSTER_ACTIVE
    if m > 0 and v and v >= t180 and re.search(r"\b[BC]\b", j):
        return d.CLUSTER_POTENTIAL
    if m > 0 and v and t360 < v < t180:
        return d.CLUSTER_RISK
    if m > 0 and v and v < t360:
        return d.CLUSTER_LOST
    if n in d.CJ_ARCHIVE_FOR_CLUSTER:
        return d.CLUSTER_ARCHIVE
    if m == 0 and x and x >= t100:
        return d.CLUSTER_NEW
    if m == 0 and x and x < t100:
        return d.CLUSTER_SLEEPING
    return ""


def refresh_cluster(row):
    data = frappe.db.get_value(
        ROW_DOCTYPE,
        row,
        ["retention", "last_purchase_date", "abc", "customer_journey", "acquired_date"],
        as_dict=True,
    )
    value = compute_cluster(
        data.retention, data.last_purchase_date, data.abc, data.customer_journey, data.acquired_date, _today()
    )
    frappe.db.set_value(ROW_DOCTYPE, row, "cluster", value or None, update_modified=False)
    return value


# ---- дзвінок (TZ-01 §4.2, §4.3) ----

@frappe.whitelist(methods=["POST"])
def record_call(customer, result, text=None, next_call_date=None, customer_journey=None, funnel_stage=None, competitor=None):
    """Записує дзвінок менеджера, що викликає. Для розмови — last_contact_date = сьогодні."""
    user = frappe.session.user
    row = find_row_name(customer, user)
    if not row and not is_admin(user):
        row_name(customer, user)  # менеджер без призначення: відмова
    text = (text or "").strip()
    today = _today()

    _ensure_choice(result, d.CALL_RESULTS, "Невідомий результат дзвінка: {0}")
    if result in (d.RESULT_TALK, d.RESULT_OTHER) and not text:
        frappe.throw(_("Для результату «{0}» опишіть резюме.").format(result))

    if not row:
        # Адмін дзвонить без призначення (TZ-04 R-2): лише запис історії, черга не керується.
        if any([next_call_date, customer_journey, funnel_stage, competitor]):
            frappe.throw(
                _("Без призначення клієнта можна записати лише результат і резюме. "
                  "Статус, воронка, конкурент і завдання — у призначеного менеджера.")
            )
        _log(customer, result, text, manager=None, author=user)
        return {"customer": customer, "result": result, "row": None}

    next_date = getdate(next_call_date) if next_call_date else None
    if not next_date:
        frappe.throw(_("Вкажіть дату наступного дзвінка (завдання)."))
    if next_date < today:
        frappe.throw(_("Дата наступного дзвінка не може бути в минулому."))
    if result == d.RESULT_TALK and next_date <= today:
        frappe.throw(_("Після розмови дата наступного дзвінка має бути пізніше за сьогодні."))

    current = frappe.db.get_value(ROW_DOCTYPE, row, ["customer_journey", "competitor"], as_dict=True)
    changes = {"next_call_date": next_date}

    new_cj = current.customer_journey
    if customer_journey:
        _ensure_choice(customer_journey, d.CUSTOMER_JOURNEY_VALUES, "Невідомий статус Customer Journey: {0}")
        if customer_journey in d.CJ_DIRECT_FORBIDDEN:
            frappe.throw(_("Статус «{0}» ставиться тільки через форму зняття з продзвону.").format(customer_journey))
        changes["customer_journey"] = customer_journey
        new_cj = customer_journey

    if funnel_stage:
        _ensure_choice(funnel_stage, d.FUNNEL_VALUES, "Невідома воронка: {0}")
        changes["funnel_stage"] = funnel_stage
    elif customer_journey and customer_journey != current.customer_journey:
        # Авто-воронка з CJ (TZ-01 §4.6). Ручне значення не перезаписуємо, якщо CJ не змінився.
        auto = d.FUNNEL_AUTO_BY_CJ.get(new_cj)
        if auto:
            changes["funnel_stage"] = auto

    if competitor:
        allowed = competitors_for_spheres(_customer_spheres(customer))
        if competitor not in allowed:
            frappe.throw(_("Конкурент «{0}» не належить до сфер цього клієнта").format(competitor))
        changes["competitor"] = competitor

    if result == d.RESULT_TALK:
        changes["last_contact_date"] = today

    frappe.db.set_value(ROW_DOCTYPE, row, changes, update_modified=False)
    _log(customer, result, text, manager=user)
    refresh_cluster(row)
    return {"customer": customer, "result": result, "next_call_date": str(next_date), "customer_journey": new_cj, "row": row}


# ---- зняття з продзвону (TZ-01 §4.4) ----

@frappe.whitelist(methods=["POST"])
def release_from_calls(customer, variant, removal_reason=None):
    """Знімає з продзвону: очищає дату і ставить статус варіанта. Без варіанта — відмова."""
    user = frappe.session.user
    row = row_name(customer, user)
    _ensure_choice(variant, list(RELEASE_VARIANTS), "Невідомий варіант зняття: {0}")
    cj = RELEASE_VARIANTS[variant]

    reason = None
    if variant == "uv":
        if not removal_reason:
            frappe.throw(_("Для умовної відмови (УВ) вкажіть причину зі списку."))
        _ensure_choice(removal_reason, d.REMOVAL_REASONS, "Невідома причина зняття: {0}")
        reason = removal_reason

    frappe.db.set_value(
        ROW_DOCTYPE,
        row,
        {"customer_journey": cj, "next_call_date": None, "removal_reason": reason},
        update_modified=False,
    )
    text = f"зняття: {cj}" + (f" ({reason})" if reason else "")
    _log(customer, d.RESULT_OTHER, text, manager=user)
    refresh_cluster(row)
    return {"customer": customer, "customer_journey": cj, "removal_reason": reason}


# ---- погодження УВ адміном (TZ-01 §4.5) ----

@frappe.whitelist(methods=["POST"])
def review_uv(customer, manager, action, new_cj=None, next_call_date=None, comment=None):
    """Адмін: «confirm» → CJ 0 (остаточно); «return» → повернути в продзвін з новою датою."""
    if not is_admin():
        frappe.throw(_("Погоджувати УВ може тільки адміністратор."), frappe.PermissionError)
    row = row_name(customer, manager)
    current_cj = frappe.db.get_value(ROW_DOCTYPE, row, "customer_journey")
    if current_cj != "УВ":
        frappe.throw(_("Клієнт не на погодженні УВ (зараз: {0})").format(current_cj or "—"))
    comment = (comment or "").strip()

    if action == "confirm":
        frappe.db.set_value(
            ROW_DOCTYPE, row, {"customer_journey": "0", "next_call_date": None}, update_modified=False
        )
        text = "погоджено адміном: 0" + (f". {comment}" if comment else "")
    elif action == "return":
        target = new_cj or "0.1"
        _ensure_choice(target, d.CJ_RETURN_TO_QUEUE, "Повернути можна тільки в групу «Холодний старт»: {0}")
        next_date = getdate(next_call_date) if next_call_date else None
        if not next_date:
            frappe.throw(_("Для повернення в продзвін адмін вказує дату наступного дзвінка."))
        if next_date < _today():
            frappe.throw(_("Дата наступного дзвінка не може бути в минулому."))
        frappe.db.set_value(
            ROW_DOCTYPE,
            row,
            {"customer_journey": target, "next_call_date": next_date, "removal_reason": None},
            update_modified=False,
        )
        text = f"повернуто адміном: {target}" + (f". {comment}" if comment else "")
    else:
        frappe.throw(_("Невідома дія: {0}").format(action))

    _log(customer, d.RESULT_OTHER, text, manager=manager)
    refresh_cluster(row)
    return {"customer": customer, "manager": manager, "customer_journey": frappe.db.get_value(ROW_DOCTYPE, row, "customer_journey")}


# ---- черга дзвінків (TZ-01 §4.1) ----

def get_queue(manager=None, today=None, limit=200):
    """Черга: next_call_date ≤ сьогодні, не в статусах зняття, не архівна. Найстаріші першими.

    Менеджер бачить тільки свої рядки. Адмін може обмежити manager або бачить усіх.
    """
    today = getdate(today) if today else _today()
    if not is_admin():
        manager = frappe.session.user
    excluded = d.CJ_EXCLUDED_FROM_QUEUE
    params = {"today": today, "excluded": tuple(excluded), "limit": int(limit)}
    manager_sql = ""
    if manager:
        manager_sql = " and cm.user = %(manager)s"
        params["manager"] = manager
    return frappe.db.sql(
        f"""
        select cm.name as row, cm.parent as customer, c.customer_name, c.mobile_no as phone,
               cm.user as manager, cm.next_call_date, cm.customer_journey, cm.funnel_stage, cm.competitor,
               cm.cluster, cm.abc, cm.last_contact_date, cm.removal_reason, cm.last_purchase_date
        from `tabCustomer Manager` cm
        join `tabCustomer` c on c.name = cm.parent
        where cm.parenttype = 'Customer'
          and cm.next_call_date <= %(today)s
          and (cm.customer_journey is null or cm.customer_journey not in %(excluded)s)
          and (cm.cluster is null or cm.cluster != '{d.CLUSTER_ARCHIVE}')
          {manager_sql}
        order by cm.next_call_date asc, cm.parent asc
        limit %(limit)s
        """,
        params,
        as_dict=True,
    )


@frappe.whitelist()
def get_my_queue(limit=200):
    return get_queue(limit=limit)


QUEUE_EDITABLE_FIELDS = ("next_call_date", "competitor")


@frappe.whitelist(methods=["POST"])
def set_queue_field(row, field, value=None):
    """Inline-редагування в таблиці «Продзвін» (TZ-01 §6.2): лише «завдання» і «конкурент».

    Інші поля — тільки через форму дзвінка / зняття, щоб не обходити логіку.
    Очистити «завдання» тут не можна: зняття з продзвону — тільки через форму (TZ-01 §4.4).
    """
    if field not in QUEUE_EDITABLE_FIELDS:
        frappe.throw(_("Поле «{0}» не редагується в таблиці.").format(field))

    owner = frappe.db.get_value(ROW_DOCTYPE, row, ["parent", "user"], as_dict=True)
    if not owner:
        frappe.throw(_("Рядок клієнта не знайдено."), frappe.DoesNotExistError)
    if not is_admin() and owner.user != frappe.session.user:
        frappe.throw(_("Це не ваш рядок клієнта."), frappe.PermissionError)

    if field == "next_call_date":
        if not value:
            frappe.throw(_("Завдання не можна очистити в таблиці. Зніміть клієнта з продзвону через форму."))
        next_date = getdate(value)
        if next_date < _today():
            frappe.throw(_("Дата наступного дзвінка не може бути в минулому."))
        new_value = next_date
    else:
        new_value = (value or "").strip() or None
        if new_value:
            allowed = competitors_for_spheres(_customer_spheres(owner.parent))
            if new_value not in allowed:
                frappe.throw(_("Конкурент «{0}» не належить до сфер цього клієнта").format(new_value))

    frappe.db.set_value(ROW_DOCTYPE, row, field, new_value, update_modified=False)
    return {"row": row, "field": field, "value": str(new_value) if new_value else None}


# ---- довідники для форм (UI бере їх звідси, не дублює в JS) ----

@frappe.whitelist()
def get_call_dictionaries():
    return {
        "results": d.CALL_RESULTS,
        "quick_results": d.QUICK_RESULTS,
        "journey": [v for v in d.CUSTOMER_JOURNEY_VALUES if v not in d.CJ_DIRECT_FORBIDDEN],
        "funnel": d.FUNNEL_VALUES,
        "competitors": d.COMPETITOR_VALUES,
        "reasons": d.REMOVAL_REASONS,
        "return_journey": d.CJ_RETURN_TO_QUEUE,
        "release_variants": RELEASE_VARIANTS,
    }


@frappe.whitelist()
def get_uv_rows(customer):
    """Адмін: рядки клієнта, що на погодженні УВ (для діалогу погодження)."""
    if not is_admin():
        frappe.throw(_("Погоджувати УВ може тільки адміністратор."), frappe.PermissionError)
    return frappe.get_all(
        ROW_DOCTYPE,
        filters={"parent": customer, "parenttype": "Customer", "customer_journey": "УВ"},
        fields=["user", "removal_reason"],
    )


# ---- звіти: черга і УВ-черга (TZ-01 §6.2, §6.5) ----

def get_uv_queue(manager=None):
    """Адмін: усі рядки з УВ для погодження. Менеджер не бачить цього списку."""
    if not is_admin():
        frappe.throw(_("Список УВ доступний тільки адміністратору."), frappe.PermissionError)
    filters = {"parenttype": "Customer", "customer_journey": "УВ"}
    if manager:
        filters["user"] = manager
    return frappe.db.sql(
        f"""
        select cm.parent as customer, c.customer_name, cm.user as manager, cm.removal_reason,
               cm.last_contact_date, cm.next_call_date
        from `tab{ROW_DOCTYPE}` cm
        join `tabCustomer` c on c.name = cm.parent
        where cm.parenttype = %(pt)s and cm.customer_journey = 'УВ'
          {"and cm.user = %(manager)s" if manager else ""}
        order by cm.modified asc
        """,
        {"pt": "Customer", "manager": manager},
        as_dict=True,
    )


# ---- видимість історії дзвінків (TZ-01 §2.3, T07) ----

def call_log_conditions(user=None):
    """Менеджер бачить лише записи, які зробив сам (TZ-04 R-7, рішення власника 2026-12-10)."""
    user = user or frappe.session.user
    if is_admin(user):
        return ""
    return f"`tab{LOG_DOCTYPE}`.`author` = {frappe.db.escape(user)}"


def call_log_has_permission(doc, ptype=None, user=None):
    user = user or frappe.session.user
    if is_admin(user):
        return True
    return doc.author == user


# ---- історія дзвінків по клієнту (TZ-04 T02, R-7) ----

HISTORY_PAGE_SIZE = 5
HISTORY_MAX_PAGE_SIZE = 50


@frappe.whitelist()
def get_call_history(customer, start=0, page_length=HISTORY_PAGE_SIZE, manager=None):
    """Записи історії по клієнту, найновіші першими. Менеджер — тільки свої (автор), адмін — усі.

    manager: лише записи по рядку цього менеджера (колонка таблиці «По менеджерах», TZ-04 v1.2).
    Сторінка: start і page_length; has_more — чи є ще записи після цієї сторінки.
    """
    frappe.get_doc("Customer", customer).check_permission("read")
    user = frappe.session.user
    start = max(int(start or 0), 0)
    page_length = min(max(int(page_length or HISTORY_PAGE_SIZE), 1), HISTORY_MAX_PAGE_SIZE)

    filters = {"customer": customer}
    if not is_admin(user):
        filters["author"] = user
    if manager:
        filters["manager"] = manager

    rows = frappe.get_all(
        LOG_DOCTYPE,
        filters=filters,
        fields=["name", "entry_date", "creation", "author", "manager", "result", "text"],
        # Сортування за датою розмови (entry_date), а не за часом створення запису:
        # імпортовані записи з історії Google-таблиці мають стояти в порядку розмов
        # (рішення власника 2026-12-17). Записи без дати — в кінці (NULL останній при DESC).
        order_by="entry_date desc, creation desc, name desc",
        offset=start,
        limit=page_length + 1,
    )
    has_more = len(rows) > page_length
    rows = rows[:page_length]
    for row in rows:
        row.author_name = frappe.db.get_value("User", row.author, "full_name") or row.author
    return {"rows": rows, "has_more": has_more, "start": start, "page_length": page_length}


@frappe.whitelist(methods=["POST"])
def admin_add_note(customer, manager, result, text=None):
    """Адмін додає запис в історію по рядку менеджера (резюме «від себе»).

    Автор — адміністратор, власник рядка — менеджер. Статус, завдання і дата контакту не міняються:
    це лише запис історії. Менеджер такого запису не бачить (R-7).
    """
    if not is_admin():
        frappe.throw(_("Додавати запис від імені менеджера може тільки адміністратор."), frappe.PermissionError)
    row_name(customer, manager)  # рядка немає — відмова
    text = (text or "").strip()
    _ensure_choice(result, d.CALL_RESULTS, "Невідомий результат дзвінка: {0}")
    if result in (d.RESULT_TALK, d.RESULT_OTHER) and not text:
        frappe.throw(_("Для результату «{0}» опишіть резюме.").format(result))
    entry = _log(customer, result, text, manager=manager)
    return {"name": entry.name, "customer": customer, "manager": manager, "result": result}


def _check_entry_permission(entry):
    """Варіант А (рішення власника 2026-12-18): адмін — будь-який запис; менеджер — лише свій (автор)."""
    if not is_admin() and entry.author != frappe.session.user:
        frappe.throw(
            _("Можна редагувати й видаляти лише власні записи історії дзвінків."),
            frappe.PermissionError,
        )


@frappe.whitelist(methods=["POST"])
def update_call_log_entry(name, entry_date=None, result=None, text=None):
    """Редагування запису історії дзвінків (рішення власника 2026-12-18).

    З UI міняються дата розмови й резюме; автор, рядок менеджера і результат — лишаються
    (результат у діалозі прибрано: це не поле для редагування). Параметр result лишився
    для серверних викликів/тестів. Права: адмін — будь-який запис, менеджер — лише свій.
    """
    entry = frappe.get_doc(LOG_DOCTYPE, name)
    _check_entry_permission(entry)
    if result is not None:
        _ensure_choice(result, d.CALL_RESULTS, "Невідомий результат дзвінка: {0}")
        if result in (d.RESULT_TALK, d.RESULT_OTHER) and not (text if text is not None else entry.text or "").strip():
            frappe.throw(_("Для результату «{0}» опишіть резюме.").format(result))
    if entry_date is not None:
        entry.entry_date = getdate(entry_date) if str(entry_date).strip() else None
    if result is not None:
        entry.result = result
    if text is not None:
        entry.text = (text or "").strip() or None
    entry.save(ignore_permissions=True)
    return {"name": name}


@frappe.whitelist(methods=["POST"])
def delete_call_log_entry(name):
    """Видалення запису історії дзвінків з архівуванням (рішення власника 2026-12-16).

    Перед видаленням запис копіюється в `SAS Call Log Archive` (з deleted_at/deleted_by),
    потім оригінал видаляється. Архів в UI не показується.
    Права: адмін — будь-який запис, менеджер — лише свій (варіант А, рішення 2026-12-18).
    """
    entry = frappe.get_doc(LOG_DOCTYPE, name)
    _check_entry_permission(entry)
    frappe.get_doc(
        {
            "doctype": ARCHIVE_DOCTYPE,
            "customer": entry.customer,
            "manager": entry.manager,
            "entry_date": entry.entry_date,
            "result": entry.result,
            "text": entry.text,
            "author": entry.author,
            "created_at": entry.created_at or entry.creation,
        }
    ).insert(ignore_permissions=True)
    frappe.delete_doc(LOG_DOCTYPE, name, ignore_permissions=True)
    return {"name": name, "archived_in": ARCHIVE_DOCTYPE}
