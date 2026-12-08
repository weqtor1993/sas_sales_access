"""Правила видимості для менеджерів з роллю SAS Sales Manager.

Модель:
- Обмежуються лише користувачі з роллю RESTRICTED_ROLE і без System Manager / Administrator.
  Для всіх інших діють стандартні правила Frappe та CRM.
- Угода (CRM Deal) і Lead видимі, якщо користувач є власником (deal_owner / lead_owner)
  або має активне призначення ToDo. У CRM призначення змінює власника, тож передача угоди
  колезі = її призначення. Спільної співвласності в списках немає (це свідомо).
  DocShare, який CRM створює власнику, приводиться до стану в handlers.py.
- Нотатки, дзвінки, задачі й листи видимі, лише якщо прив'язані до видимої угоди або видимого Lead.
  Усе, що прив'язане до Organization / Contact, для обмежених менеджерів закрите.

Правила додаються до правил CRM через AND, тому вони можуть тільки звужувати доступ.
"""

import frappe

RESTRICTED_ROLE = "SAS Sales Manager"

DEAL = "CRM Deal"
LEAD = "CRM Lead"

OWNER_FIELD = {DEAL: "deal_owner", LEAD: "lead_owner"}

# Для кожного типу активності: (поле типу посилання, поле імені посилання).
# FCRM Note, CRM Call Log, CRM Task використовують reference_docname;
# Communication — стандартне reference_name.
ACTIVITY_REF_FIELDS = {
    "FCRM Note": ("reference_doctype", "reference_docname"),
    "CRM Call Log": ("reference_doctype", "reference_docname"),
    "CRM Task": ("reference_doctype", "reference_docname"),
    "Communication": ("reference_doctype", "reference_name"),
}

ACTIVITY_DOCTYPES = tuple(ACTIVITY_REF_FIELDS)


def is_restricted(user=None):
    user = user or frappe.session.user
    if not user or user == "Administrator":
        return False
    roles = frappe.get_roles(user)
    return RESTRICTED_ROLE in roles and "System Manager" not in roles


def _visible_names_sql(doctype, user):
    """SQL-підзапит: імена документів doctype (Deal або Lead), видимих користувачу."""
    u = frappe.db.escape(user)
    owner = OWNER_FIELD[doctype]
    dt = frappe.db.escape(doctype)
    return f"""
        SELECT name FROM `tab{doctype}` WHERE `{owner}` = {u}
        UNION
        SELECT reference_name FROM `tabToDo`
        WHERE reference_type = {dt} AND allocated_to = {u} AND status != 'Cancelled'
    """


def _activity_conditions(doctype, user=None):
    user = user or frappe.session.user
    if not is_restricted(user):
        return ""

    type_field, name_field = ACTIVITY_REF_FIELDS[doctype]
    t = f"`tab{doctype}`"
    deal_ok = (
        f"({t}.`{type_field}` = '{DEAL}' "
        f"AND {t}.`{name_field}` IN ({_visible_names_sql(DEAL, user)}))"
    )
    lead_ok = (
        f"({t}.`{type_field}` = '{LEAD}' "
        f"AND {t}.`{name_field}` IN ({_visible_names_sql(LEAD, user)}))"
    )
    return f"({deal_ok} OR {lead_ok})"


# ---- get_list фільтри (hooks.permission_query_conditions) ----

def deal_conditions(user=None):
    user = user or frappe.session.user
    if not is_restricted(user):
        return ""
    return f"`tab{DEAL}`.`name` IN ({_visible_names_sql(DEAL, user)})"


def lead_conditions(user=None):
    user = user or frappe.session.user
    if not is_restricted(user):
        return ""
    return f"`tab{LEAD}`.`name` IN ({_visible_names_sql(LEAD, user)})"


def note_conditions(user=None):
    return _activity_conditions("FCRM Note", user)


def call_log_conditions(user=None):
    return _activity_conditions("CRM Call Log", user)


def task_conditions(user=None):
    return _activity_conditions("CRM Task", user)


def communication_conditions(user=None):
    return _activity_conditions("Communication", user)


# ---- перевірка доступу до одного документа (hooks.has_permission) ----

def _is_owner_or_assigned(doctype, doc, user):
    if doc.get(OWNER_FIELD[doctype]) == user:
        return True
    return bool(
        frappe.db.exists(
            "ToDo",
            {
                "reference_type": doctype,
                "reference_name": doc.name,
                "allocated_to": user,
                "status": ("!=", "Cancelled"),
            },
        )
    )


def _check_parent(doctype, doc, user):
    """Повертає None, якщо доступ дозволено далі стандартними правилами, інакше False."""
    if not is_restricted(user):
        return None
    if doc.is_new():
        return None
    return None if _is_owner_or_assigned(doctype, doc, user) else False


def has_deal_permission(doc, ptype=None, user=None):
    user = user or frappe.session.user
    return _check_parent(DEAL, doc, user)


def has_lead_permission(doc, ptype=None, user=None):
    user = user or frappe.session.user
    return _check_parent(LEAD, doc, user)


def has_activity_permission(doc, ptype=None, user=None):
    user = user or frappe.session.user
    if not is_restricted(user):
        return None

    type_field, name_field = ACTIVITY_REF_FIELDS[doc.doctype]
    ref_doctype = doc.get(type_field)
    ref_name = doc.get(name_field)

    if ref_doctype not in (DEAL, LEAD) or not ref_name:
        return False  # активності поза угодами/лідами для обмежених менеджерів закриті

    if not frappe.db.exists(ref_doctype, ref_name):
        return False

    parent = frappe.get_doc(ref_doctype, ref_name)
    return None if _is_owner_or_assigned(ref_doctype, parent, user) else False
