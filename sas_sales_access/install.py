"""Ідемпотентна настройка. Викликається з after_install і after_migrate.

Правило: усе, що має існувати в системі, створюється тут, а не вручну в адмінці.
Так після переустановки або переносу на сервер стан буде однаковим.
"""

import json

import frappe

from . import dictionaries
from .customer_assignment import RESTRICTED_ROLE
from .dictionaries import (
    CLIENT_TYPE_VALUES,
    CLUSTER_VALUES,
    COMPETITOR_VALUES,
    CUSTOMER_JOURNEY_VALUES,
    FUNNEL_VALUES,
    REMOVAL_REASONS,
)


# TZ-06 T01: параметри персональної синхронізації (менеджер → таблиця/лист).
# Менеджер 2 (A-04) сюди не вносимо — підключення ініціює власник (T21).
PERSONAL_SYNC_SEED = [
    {
        "manager_email": "okt1ua.manager@gmail.com",
        "spreadsheet_id": "1UYw_lB0BLgiHMQJJ7CbfyPCwsTp9RoeP2OxfLGROXL4",
        "sheet_name": "база_клієнтів_персонально",
    },
]


def ensure_personal_sync_settings():
    """Ідемпотентно додає відсутні рядки менеджерів у `SAS Personal Sync Settings`.

    Існуючі рядки не чіпаємо (власник міг змінити ID таблиці/назву листа вручну).
    """
    settings = frappe.get_single("SAS Personal Sync Settings")
    existing = {(row.manager_email or "").strip().lower() for row in settings.managers}
    changed = False
    for seed in PERSONAL_SYNC_SEED:
        if seed["manager_email"] in existing:
            continue
        settings.append("managers", dict(seed))
        changed = True
    if changed:
        settings.save(ignore_permissions=True)


def after_install():
    ensure_roles()
    ensure_customer_base()
    ensure_contact_base()
    ensure_address_base()
    ensure_customer_manager_base()
    ensure_personal_sync_settings()
    ensure_price_base()


def after_migrate():
    ensure_roles()
    ensure_workspace()
    ensure_customer_base()
    ensure_customer_overview_order()
    ensure_contact_base()
    ensure_address_base()
    ensure_customer_manager_base()
    ensure_spheres()
    ensure_customer_groups()
    ensure_selling_calls_menu()
    ensure_personal_sync_settings()
    ensure_price_base()
    ensure_rate_base()
    ensure_salary_base()
    ensure_order_base()


def ensure_order_base():
    # Імпорт усередині функції: order_fields сам імпортує AD_CHANNEL_VALUES звідси.
    from .order_fields import ensure_order_base as _ensure

    _ensure()


# Поля з вкладки «Деталі» ERPNext, потрібні при дзвінку, — переносимо в «Огляд» (TZ-04 Q-1, варіант А).
# Механізм той самий, що в Customize Form: Property Setter DocType.field_order (повний список полів).
# Ідемпотентно: повторний migrate нічого не змінює. Решта «Деталі» (валюта, прайс, лояльність) лишається як є.
# Розкладка вкладок (TZ-04 v1.3, порядок власника). Блоки «Огляду» — по порядку зверху вниз.
# Адреса та контакти (вкладка «Address & Contact» ERPNext), переносяться в «Огляд» блоком 2 (TZ-04 v1.4).
# Телефон і email — тут, менеджер бачить їх на сторінці дзвінка.
# Розкладка «Огляду» — ТОЧНО як налаштував власник в адмінці (знімок field_order зі стенду, 2026-12-10).
# Адмін-зміни раніше жили тільки в БД і перезаписувалися б при migrate; тепер вони в коді.
# Розділові секції ov_sec_2 і ov_sec_6 у збереженому порядку відсутні — навмисно (так налаштовано).
OVERVIEW_LAYOUT = [
    "ov_sec_1", "customer_name", "customer_type", "customer_group", "ov_col_1",
    "territory", "alias", "acquired_date",
    "primary_address_and_contact_detail", "column_break_26", "contact_html", "column_break_nwor",
    "customer_primary_contact", "mobile_no", "email_id", "first_name", "last_name",
    "address_contacts", "address_html", "column_break1", "customer_primary_address", "primary_address",
    "ov_sec_3", "call_fields_html", "call_funnel_html", "call_competitor_html", "custom_column_break_pmpte",
    "call_ad_channel_html", "sphere",
    "ov_sec_4", "call_history_html", "ov_col_3", "call_block_html", "call_task_html",
    "ov_sec_5", "overview_html",
    "section_break_hwkr", "default_currency", "default_bank_account", "column_break_yvyu",
    "default_price_list", "payment_terms",
    "loyalty_points_tab", "loyalty_program", "column_break_54", "loyalty_program_tier",
    "ov_col_2",
]
# Вкладка «По менеджерах»: таблиця «Менеджери клієнта» — на початку (власник).
MANAGERS_LAYOUT = ["managers_tab", "column_break0", "managers", "image", "naming_series", "managers_by_manager"]


def ensure_customer_overview_order():
    """Задає повний порядок полів Customer: «Огляд» і «По менеджерах» за OVERVIEW_LAYOUT / MANAGERS_LAYOUT,
    решта полів — у вихідному порядку. Механізм — Property Setter DocType.field_order (як у Customize Form).
    Ідемпотентно: повторний migrate нічого не змінює."""
    names = [f.fieldname for f in frappe.get_meta("Customer").fields]
    managed = {"overview_tab", *OVERVIEW_LAYOUT, *MANAGERS_LAYOUT}
    order = ["overview_tab", *OVERVIEW_LAYOUT, *MANAGERS_LAYOUT, *[n for n in names if n not in managed]]
    value = json.dumps(order)
    current = frappe.db.get_value(
        "Property Setter", {"doc_type": "Customer", "property": "field_order"}, "value"
    )
    if current == value:
        return
    frappe.make_property_setter(
        {"doctype": "Customer", "doctype_or_field": "DocType", "property": "field_order", "value": value},
        is_system_generated=False,
    )
    frappe.clear_cache(doctype="Customer")


# Пункт «Продзвін» у воркспейсі «Selling» (меню «Клієнти», TZ-01 §6.2).
# Картка «Обдзвін» вставляється перед «Sales Team Reports». Ідемпотентно: повторний migrate нічого не дублює.
CALLS_CARD = "Обдзвін"
CALLS_REPORT = "Продзвін"
CALLS_BEFORE_CARD = "Sales Team Reports"


def ensure_selling_calls_menu():
    if not frappe.db.exists("Workspace", "Selling") or not frappe.db.exists("Report", CALLS_REPORT):
        return
    ws = frappe.get_doc("Workspace", "Selling")
    if any(l.type == "Card Break" and l.label == CALLS_CARD for l in ws.links):
        return
    pos = next((i for i, l in enumerate(ws.links) if l.type == "Card Break" and l.label == CALLS_BEFORE_CARD), None)
    if pos is None:
        return

    ws.append("links", {"label": CALLS_CARD, "type": "Card Break"})
    ws.append("links", {"label": CALLS_REPORT, "type": "Link", "link_type": "Report", "link_to": CALLS_REPORT})
    links = list(ws.links)
    new_rows = links[-2:]
    ws.links = links[:pos] + new_rows + links[pos:-2]
    for i, link in enumerate(ws.links, 1):
        link.idx = i

    blocks = json.loads(ws.content or "[]")
    bpos = next(
        (i for i, b in enumerate(blocks) if b.get("type") == "card" and (b.get("data") or {}).get("card_name") == CALLS_BEFORE_CARD),
        None,
    )
    if bpos is not None:
        blocks.insert(bpos, {"id": "sas-calls-card", "type": "card", "data": {"card_name": CALLS_CARD, "col": 4}})
        ws.content = json.dumps(blocks, ensure_ascii=False)

    ws.save(ignore_permissions=True)


# Розділ меню застосунку (R-65): усі довідники, правила і журнали за призначенням. Видимість кожного пункту — за правами ролі на документ.
WORKSPACE = "Oktools"
WORKSPACE_GROUPS = [
    ("Замовлення", [("Sales Order", "Замовлення покупців", "DocType"), ("Customer", "Клієнти", "DocType")]),
    ("Постачальники і ціни", [
        ("SAS Supplier Terms", "Умови постачальників (закладений %, ПДВ)", "DocType"), ("Supplier", "Постачальники", "DocType"),
        ("Item Price", "Ціни постачальників", "DocType"), 
    ]),
    ("Курси", [
        ("SAS Rate Rule", "Правила курсів (надбавки)", "DocType"), ("SAS Daily Rate", "Курси за днями", "DocType"),
        ("SAS Rate Settings", "Налаштування курсів", "DocType"),
    ]),
    ("Витрати і комісії", [
        ("SAS Cost Rule", "Правила витрат (формули)", "DocType"), ("SAS NovaPay Terms", "Умови NovaPay", "DocType"),
        ("Mode of Payment", "Способи оплати (чи потрібен чек)", "DocType"),
    ]),
    ("ЗП менеджерів", [("SAS Salary Payout", "Виплати ЗП", "DocType")]),
    ("Обдзвін клієнтів", [
        ("SAS Call Log Entry", "Журнал дзвінків", "DocType"), ("SAS Call Log Archive", "Архів дзвінків", "DocType"),
        ("Sphere Of Activity", "Сфери діяльності", "DocType"),
    ]),
    ("Синхронізація з таблицями", [
        ("SAS Sheets Sync Job", "Завдання синхронізації", "DocType"), ("SAS Personal Sync Settings", "Особиста синхронізація", "DocType"),
        ("SAS Column Settings", "Колонки листів", "DocType"),
    ]),
    ("Склади і напрямки", [("Warehouse", "Склади і ФОПи", "DocType"), ("Cost Center", "Напрямки", "DocType")]),
]


def ensure_workspace():
    """Розділ «Oktools» у меню і на екрані «Усі застосунки»: картки-групи з посиланнями на наші довідники. Ідемпотентно."""
    if frappe.db.exists("Workspace", WORKSPACE):
        ws = frappe.get_doc("Workspace", WORKSPACE)
        ws.links = []
    else:
        ws = frappe.new_doc("Workspace")
        ws.name = ws.title = ws.label = WORKSPACE
    ws.module, ws.public, ws.is_hidden, ws.icon = "SAS Sales Access", 1, 0, "setting"
    ws.sequence_id = 0.5
    blocks = [{"id": "sas-hdr", "type": "header", "data": {"text": "<span class=\"h4\"><b>Oktools</b></span>", "col": 12}}]
    for i, (group, links) in enumerate(WORKSPACE_GROUPS):
        rows = [(doc, label, kind) for doc, label, kind in links if kind and frappe.db.exists("DocType", doc)]
        if not rows:
            continue
        ws.append("links", {"label": group, "type": "Card Break", "hidden": 0, "link_count": len(rows)})
        for doc, label, kind in rows:
            ws.append("links", {"label": label, "type": "Link", "link_type": kind, "link_to": doc, "hidden": 0})
        blocks.append({"id": f"sas-grp-{i}", "type": "card", "data": {"card_name": group, "col": 4}})
    ws.content = json.dumps(blocks, ensure_ascii=False)
    ws.flags.ignore_permissions = True
    ws.save() if ws.get("modified") else ws.insert()


# Групи клієнтів: ТОВ — юрособа, ФОП — підприємець, ФО — фізична особа.
CUSTOMER_GROUP_VALUES = ["ТОВ", "ФОП", "ФО"]


def ensure_customer_groups():
    parent = frappe.db.get_value("Customer Group", {"is_group": 1}, "name", order_by="lft asc") or "All Customer Groups"
    for value in CUSTOMER_GROUP_VALUES:
        if not frappe.db.exists("Customer Group", value):
            frappe.get_doc(
                {
                    "doctype": "Customer Group",
                    "customer_group_name": value,
                    "parent_customer_group": parent,
                    "is_group": 0,
                }
            ).insert(ignore_permissions=True)


# Фіксовані значення сфери діяльності (множинний вибір у картці клієнта).
SPHERE_VALUES = [
    "деревообробка: первинна",
    "деревообробка: вторинна",
    "віконка",
    "обробка м'яса",
    "металообробка",
    "інше",
    "невідомо",
]


def ensure_spheres():
    for value in SPHERE_VALUES:
        if not frappe.db.exists("Sphere Of Activity", value):
            frappe.get_doc({"doctype": "Sphere Of Activity", "sphere_name": value}).insert(ignore_permissions=True)


# Рекламні канали, з яких прийшов клієнт (випадаючий список у картці клієнта).
AD_CHANNEL_VALUES = [
    "База",
    "База 2024",
    "OLX",
    "Facebook",
    "cmt.okt.in.ua",
    "okt.in.ua - seo",
    "Рекомендація",
    "okt.in.ua - fb",
    "armoth.okt.in.ua",
    "PROM.UA",
    "Google maps",
    "rozetka",
    "instagram",
    "okt.in.ua - google ads",
    "ekatalog",
    "hotline",
]

# Поля для бази клієнтів (етап міграції з Google-таблиць, див. Migration Oktools.md).
CUSTOMER_CUSTOM_FIELDS = [
    {
        # Спільне поле (не персональне). Легасі: значення перенесено в Contact.birthday (patches/v0_1/birthday_to_contact).
        # Дані не видаляємо; на картці приховано (рішення 2026-12-10).
        "fieldname": "birthday",
        "label": "День народження (застаріле, див. контакт)",
        "fieldtype": "Date",
        "hidden": 1,
        "read_only": 1,
        "insert_after": "sphere",
    },
    {
        # Дата знайомства («Дата створення» в Brain): від неї рахується LTV клієнта.
        "fieldname": "acquired_date",
        "label": "Дата знайомства",
        "fieldtype": "Date",
        "insert_after": "sphere",
    },
    {
        # Сфера діяльності клієнта: множинний вибір з довідника «Sphere Of Activity».
        "fieldname": "sphere",
        "label": "Сфера діяльності",
        "fieldtype": "Table MultiSelect",
        "options": "Customer Sphere",
        # Вкладка «Details» (поруч із групою і територією), не «Tax».
        "insert_after": "territory",
    },
    # Розкладка «Огляду» (TZ-04 v1.3). Порядок полів задає OVERVIEW_LAYOUT (field_order), тут лише створення полів.
    {
        # Рекламний канал менеджера (персональний, рядок Customer Manager) — блок 1, права колонка (TZ-04 v1.5).
        "fieldname": "call_ad_channel_html",
        "label": "Рекламний канал",
        "fieldtype": "HTML",
        "insert_after": "overview_tab",
    },
    # Статуси дзвінка — блок 3, кожен окремим полем на всю ширину; рендер у public/js/customer.js (TZ-04 v1.5).
    {
        "fieldname": "call_fields_html",
        "label": "Customer Journey",
        "fieldtype": "HTML",
        "insert_after": "overview_tab",
    },
    {
        "fieldname": "call_funnel_html",
        "label": "Воронка",
        "fieldtype": "HTML",
        "insert_after": "overview_tab",
    },
    {
        "fieldname": "call_competitor_html",
        "label": "Конкурент",
        "fieldtype": "HTML",
        "insert_after": "overview_tab",
    },
    {
        # Розрив колонки в блоці 3 (створено в адмінці; тепер у коді): праворуч рекламний канал і сфера.
        "fieldname": "custom_column_break_pmpte",
        "fieldtype": "Column Break",
        "insert_after": "call_competitor_html",
    },
    {
        # Історія дзвінків — блок 3, ліва колонка.
        "fieldname": "call_history_html",
        "label": "Історія дзвінків",
        "fieldtype": "HTML",
        "insert_after": "overview_tab",
    },
    {
        # Резюме (швидкі фрази) — блок 4, права колонка. «Зберегти» — у блоці завдання.
        "fieldname": "call_block_html",
        "label": "Резюме дзвінка",
        "fieldtype": "HTML",
        "insert_after": "overview_tab",
    },
    {
        # Завдання (наступний дзвінок) і «Зберегти» — окремий блок 4б, на всю ширину.
        "fieldname": "call_task_html",
        "label": "Завдання (наступний дзвінок)",
        "fieldtype": "HTML",
        "insert_after": "overview_tab",
    },
    # Блоки без заголовка (власник): лише розділювачі, без підпису.
    {"fieldname": "ov_sec_1", "fieldtype": "Section Break", "insert_after": "overview_tab"},
    {"fieldname": "ov_sec_2", "fieldtype": "Section Break", "insert_after": "overview_tab"},
    {"fieldname": "ov_sec_3", "fieldtype": "Section Break", "insert_after": "overview_tab"},
    {"fieldname": "ov_sec_4", "fieldtype": "Section Break", "insert_after": "overview_tab"},
    {"fieldname": "ov_sec_5", "fieldtype": "Section Break", "insert_after": "overview_tab"},
    {"fieldname": "ov_sec_6", "fieldtype": "Section Break", "insert_after": "overview_tab"},
    {"fieldname": "ov_col_1", "fieldtype": "Column Break", "insert_after": "overview_tab"},
    {"fieldname": "ov_col_2", "fieldtype": "Column Break", "insert_after": "overview_tab", "hidden": 1},
    {"fieldname": "ov_col_3", "fieldtype": "Column Break", "insert_after": "overview_tab"},
    {
        # Вкладка «По менеджерах» (TZ-04 R-9): тільки System Manager, другою за порядком.
        # Стоїть після «Огляд» (overview_html = «Активності» ERPNext).
        "fieldname": "managers_tab",
        "label": "По менеджерах",
        "fieldtype": "Tab Break",
        "insert_after": "overview_html",
        "depends_on": "eval:frappe.user.has_role('System Manager')",
    },
    {
        "fieldname": "managers_by_manager",
        "label": "По менеджерах",
        "fieldtype": "HTML",
        "insert_after": "managers_tab",
    },
    {
        # Менеджери клієнта: рівноправні, кілька. Видимість для SAS Sales Manager — customer_assignment.py.
        # v1.2: у вкладці «По менеджерах» (не в «Огляді»).
        "fieldname": "managers",
        "label": "Менеджери клієнта",
        "fieldtype": "Table MultiSelect",
        "options": "Customer Manager",
        "insert_after": "managers_by_manager",
    },
]

# День народження — на рівні контакту (рішення 2026-12-10). Поле Customer.birthday лишається як legacy.
CONTACT_CUSTOM_FIELDS = [
    {
        "fieldname": "birthday",
        "label": "День народження",
        "fieldtype": "Date",
        "insert_after": "last_name",
    },
    {
        # Колонка «Примітка» листа BRAIN-контакти (TZ-02 T02). У Contact немає колонки note —
        # створюємо custom-поле, інакше імпорт контактів падає на записі.
        "fieldname": "note",
        "label": "Примітка",
        "fieldtype": "Small Text",
        "insert_after": "birthday",
    },
]

# ERPNext ховає mobile_no/email_id і секцію «Primary Address and Contact».
# Показуємо їх, щоб телефон і email були видні в картці клієнта.
CUSTOMER_PROPERTY_SETTERS = [
    ("primary_address_and_contact_detail", "hidden", "0", "Check"),
    ("mobile_no", "hidden", "0", "Check"),
    ("email_id", "hidden", "0", "Check"),
    ("acquired_date", "read_only", "1", "Check"),
    ("acquired_date", "label", "Дата знайомства (застаріле, див. менеджера)", "Data"),
    # «Менеджер клієнта» (account_manager) — дублює «Менеджери клієнта». Приховано, дані не видаляємо (TZ-04 v1.2).
    ("account_manager", "hidden", "1", "Check"),
    # Вкладка «Address & Contact» порожня після переносу в «Огляд» (TZ-04 v1.4). Поля не видаляємо.
    ("contact_and_address_tab", "hidden", "1", "Check"),
    # Ручні налаштування адмінки (знімок зі стенду 2026-12-10): назви блоків, згортання, колонки списку.
    ("ov_sec_1", "label", "Основна інформація", "Data"),
    ("ov_sec_1", "collapsible", "1", "Check"),
    ("ov_sec_3", "label", "Статуси", "Data"),
    ("ov_sec_4", "label", "Дзвінки", "Data"),
    ("ov_sec_5", "label", "Активності", "Data"),
    ("ov_sec_5", "collapsible", "1", "Check"),
    ("section_break_hwkr", "label", "Налаштування клієнта", "Data"),
    ("section_break_hwkr", "collapsible", "1", "Check"),
    ("address_contacts", "label", "Адреса", "Data"),
    ("address_contacts", "collapsible", "1", "Check"),
    ("primary_address_and_contact_detail", "label", "Контакти", "Data"),
    ("primary_address_and_contact_detail", "collapsible", "1", "Check"),
    ("primary_address_and_contact_detail", "in_preview", "1", "Check"),
    ("call_fields_html", "label", "Статус дзвінка", "Data"),
    ("call_fields_html", "allow_in_quick_entry", "0", "Check"),
    ("call_fields_html", "in_preview", "0", "Check"),
    ("call_block_html", "label", "Записати дзвінок", "Data"),
    ("loyalty_points_tab", "label", "Програма лояльності", "Data"),
    ("column_break0", "width", "100%", "Data"),
    ("naming_series", "hidden", "1", "Check"),
    ("naming_series", "reqd", "0", "Check"),
    ("customer_name", "in_list_view", "1", "Check"),
    ("customer_name", "in_preview", "1", "Check"),
    ("customer_type", "in_list_view", "1", "Check"),
    ("customer_group", "in_list_view", "1", "Check"),
    ("territory", "in_list_view", "1", "Check"),
    ("default_currency", "in_list_view", "1", "Check"),
]

# Пошук клієнта (форма замовлення / ручне створення) за телефоном і ЄДРПОУ/ІПН.
CUSTOMER_SEARCH_FIELDS = "mobile_no,tax_id,email_id"


def ensure_customer_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields(
        {"Customer": CUSTOMER_CUSTOM_FIELDS},
        ignore_validate=True,
    )
    # create_custom_fields не оновлює вже створені поля: синхронізуємо місце розташування і видимість.
    for f in CUSTOMER_CUSTOM_FIELDS:
        cf = f"Customer-{f['fieldname']}"
        if not frappe.db.exists("Custom Field", cf):
            continue
        current = frappe.db.get_value("Custom Field", cf, ["insert_after", "depends_on"], as_dict=True)
        wanted = {"insert_after": f["insert_after"], "depends_on": f.get("depends_on") or None}
        if any((current[k] or None) != v for k, v in wanted.items()):
            frappe.db.set_value("Custom Field", cf, wanted)
            frappe.clear_cache(doctype="Customer")

    from frappe.custom.doctype.property_setter.property_setter import make_property_setter

    for fieldname, prop, value, ptype in CUSTOMER_PROPERTY_SETTERS:
        make_property_setter(
            "Customer", fieldname, prop, value, ptype, validate_fields_for_doctype=False
        )
    frappe.clear_cache(doctype="Customer")
    if frappe.db.get_value("DocType", "Customer", "search_fields") != CUSTOMER_SEARCH_FIELDS:
        frappe.db.set_value("DocType", "Customer", "search_fields", CUSTOMER_SEARCH_FIELDS)
        frappe.clear_cache(doctype="Customer")


def _select(values):
    # Перший порожній рядок — щоб поле можна було залишити порожнім.
    return "\n" + "\n".join(values)


# Персональні поля рядка клієнта–менеджера (TZ-01 §2.2). Рядок Customer Manager замінює CRM Lead.
CUSTOMER_MANAGER_CUSTOM_FIELDS = [
    {"fieldname": "ad_channel", "label": "Рекламний канал", "fieldtype": "Select", "options": _select(AD_CHANNEL_VALUES), "insert_after": "user"},
    {"fieldname": "acquired_date", "label": "Дата знайомства", "fieldtype": "Date", "insert_after": "ad_channel"},
    # «Знайомство (текст)» (acquired_note) вилучено рішенням власника 2026-12-16:
    # з ERP і з персональної синхронізації (TZ-06 §4.2).
    {"fieldname": "client_type", "label": "Тип клієнта", "fieldtype": "Select", "options": _select(CLIENT_TYPE_VALUES), "insert_after": "acquired_date"},
    {"fieldname": "abc", "label": "ABC", "fieldtype": "Data", "insert_after": "client_type"},
    {"fieldname": "ltv", "label": "LTV", "fieldtype": "Currency", "insert_after": "abc"},
    {"fieldname": "retention", "label": "Retention (покупок)", "fieldtype": "Int", "insert_after": "ltv"},
    {"fieldname": "last_purchase_date", "label": "Остання покупка", "fieldtype": "Date", "insert_after": "retention"},
    {"fieldname": "cluster", "label": "Кластер", "fieldtype": "Select", "options": _select(CLUSTER_VALUES), "read_only": 1, "insert_after": "last_purchase_date"},
    {"fieldname": "customer_journey", "label": "Customer Journey", "fieldtype": "Select", "options": _select(CUSTOMER_JOURNEY_VALUES), "insert_after": "cluster"},
    {"fieldname": "funnel_stage", "label": "Воронка", "fieldtype": "Select", "options": _select(FUNNEL_VALUES), "insert_after": "customer_journey"},
    {"fieldname": "competitor", "label": "Конкурент", "fieldtype": "Select", "options": _select(COMPETITOR_VALUES), "insert_after": "funnel_stage"},
    {"fieldname": "last_contact_date", "label": "Останній контакт", "fieldtype": "Date", "read_only": 1, "insert_after": "competitor"},
    {"fieldname": "next_call_date", "label": "Завдання (дата дзвінка)", "fieldtype": "Date", "insert_after": "last_contact_date"},
    {"fieldname": "removal_reason", "label": "Причина зняття", "fieldtype": "Select", "options": _select(REMOVAL_REASONS), "insert_after": "next_call_date"},
]

# Колонки таблиці «Менеджери клієнта» в картці Customer (компактний набір; повний — у вкладці «По менеджерах»).
CUSTOMER_MANAGER_LIST_FIELDS = ("customer_journey", "next_call_date", "last_contact_date", "cluster")


def ensure_customer_manager_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields({"Customer Manager": CUSTOMER_MANAGER_CUSTOM_FIELDS}, ignore_validate=True)
    # Вилучення поля «Знайомство (текст)» (рішення власника 2026-12-16):
    # create_custom_fields не видаляє старі поля — чистимо ідемпотентно.
    removed_cf = "Customer Manager-acquired_note"
    if frappe.db.exists("Custom Field", removed_cf):
        frappe.delete_doc("Custom Field", removed_cf, ignore_permissions=True)
        frappe.clear_cache(doctype="Customer Manager")
    # create_custom_fields не оновлює вже створені поля: синхронізуємо видимість у таблиці.
    for f in CUSTOMER_MANAGER_CUSTOM_FIELDS:
        cf = f"Customer Manager-{f['fieldname']}"
        want = 1 if f["fieldname"] in CUSTOMER_MANAGER_LIST_FIELDS else 0
        if frappe.db.exists("Custom Field", cf) and frappe.db.get_value("Custom Field", cf, "in_list_view") != want:
            frappe.db.set_value("Custom Field", cf, "in_list_view", want)
    frappe.clear_cache(doctype="Customer Manager")


def ensure_contact_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields({"Contact": CONTACT_CUSTOM_FIELDS}, ignore_validate=True)
    frappe.clear_cache(doctype="Contact")


# Адреса доставки клієнта (TZ-07 T5.3г, рішення власника 2026-12-24): стандартний Address (Shipping) + власні поля доставки.
ADDRESS_CUSTOM_FIELDS = [
    {"fieldname": "sas_carrier", "label": "Перевізник", "fieldtype": "Select", "options": "\n" + "\n".join(dictionaries.CARRIERS),
     "insert_after": "address_type", "in_list_view": 0},
    {"fieldname": "sas_delivery_method", "label": "Спосіб доставки", "fieldtype": "Select",
     "options": "\n" + "\n".join(dictionaries.DELIVERY_METHODS), "insert_after": "sas_carrier"},
    {"fieldname": "sas_branch_number", "label": "Номер відділення / поштомата", "fieldtype": "Data", "insert_after": "sas_delivery_method"},
    {"fieldname": "sas_recipient", "label": "Одержувач за замовчуванням", "fieldtype": "Link", "options": "Contact", "insert_after": "sas_branch_number"},
    {"fieldname": "sas_check_note", "label": "Примітка до перевірки адреси", "fieldtype": "Small Text", "insert_after": "sas_recipient"},
    {"fieldname": "sas_source_key", "label": "Ключ імпорту", "fieldtype": "Data", "insert_after": "sas_check_note", "hidden": 1, "read_only": 1,
     "no_copy": 1},
]


def ensure_address_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields({"Address": ADDRESS_CUSTOM_FIELDS}, ignore_validate=True)
    # create_custom_fields не оновлює вже створені поля: синхронізуємо список перевізників (додано «Інтайм»).
    cf = "Address-sas_carrier"
    wanted = ADDRESS_CUSTOM_FIELDS[0]["options"]
    if frappe.db.exists("Custom Field", cf) and frappe.db.get_value("Custom Field", cf, "options") != wanted:
        frappe.db.set_value("Custom Field", cf, "options", wanted)
    frappe.clear_cache(doctype="Address")


ACCOUNTANT_ROLE = "SAS Accountant"


def ensure_roles():
    for role in (RESTRICTED_ROLE, ACCOUNTANT_ROLE):
        if not frappe.db.exists("Role", role):
            frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)


# --- TZ-07 етап 2: прайси постачальників ---------------------------------------------------
# Ціна постачальника = Item Price (buying) + поля нижче. Нова ціна додається новим записом
# з «діє з», старі не змінюються. Валюта входу — стандартна `currency` (з прайс-листа),
# валюта виходу (РРЦ) — окреме поле. Спайка — окремі товари «Спайка …» (R-48), не поля ціни пили.
PRICE_SOURCES = "прайс\nз замовлення\nвручну\nімпорт історії"

ITEM_PRICE_CUSTOM_FIELDS = [
    {"fieldname": "sas_price_section", "label": "Прайс SAS", "fieldtype": "Section Break", "insert_after": "valid_upto"},
    {"fieldname": "sas_rrp", "label": "РРЦ (вихід клієнту)", "fieldtype": "Float", "precision": "4", "insert_after": "sas_price_section"},
    {"fieldname": "sas_rrp_currency", "label": "Валюта РРЦ", "fieldtype": "Link", "options": "Currency", "insert_after": "sas_rrp"},
    {"fieldname": "sas_price_col", "fieldtype": "Column Break", "insert_after": "sas_rrp_currency"},
    {"fieldname": "sas_weld_item", "label": "Спайка (додається до полотна)", "fieldtype": "Link", "options": "Item", "insert_after": "sas_price_col"},
    {"fieldname": "sas_source", "label": "Джерело ціни", "fieldtype": "Select", "options": PRICE_SOURCES, "insert_after": "sas_weld_item"},
    {"fieldname": "sas_confirmed_on", "label": "Підтверджено постачальником", "fieldtype": "Date", "insert_after": "sas_source"},
    {"fieldname": "sas_is_stale", "label": "Застаріла", "fieldtype": "Check", "read_only": 1, "default": "0", "insert_after": "sas_confirmed_on", "in_standard_filter": 1},
]

# TZ-07 T2.3b / T2.6 (R-39, R-37): перемикачі на постачальнику; прапорець застарілості на ціні.
SUPPLIER_CUSTOM_FIELDS = [
    {"fieldname": "sas_price_rules_section", "label": "Прайс SAS", "fieldtype": "Tab Break", "insert_after": "dashboard_tab"},
    {"fieldname": "sas_managers_edit_prices", "label": "Менеджерам дозволено створювати позиції і змінювати ціни", "fieldtype": "Check", "default": "0", "insert_after": "sas_price_rules_section", "description": "Увімкнено — менеджер бачить ціни цього постачальника, створює його позиції і додає/змінює ціни (видаляти не може). Адміністратор може завжди."},
    {"fieldname": "sas_price_rules_col", "fieldtype": "Column Break", "insert_after": "sas_managers_edit_prices"},
    {"fieldname": "sas_stale_highlight", "label": "Підсвічувати застарілі ціни", "fieldtype": "Check", "default": "0", "insert_after": "sas_price_rules_col"},
    {"fieldname": "sas_stale_days", "label": "Днів до застарівання", "fieldtype": "Int", "default": "30", "depends_on": "eval:doc.sas_stale_highlight", "insert_after": "sas_stale_highlight", "description": "Рахується від дати підтвердження ціни, а якщо її немає — від «Діє з»."},
]

ITEM_CUSTOM_FIELDS = [
    {"fieldname": "sas_site_sku", "label": "Артикул на сайті", "fieldtype": "Data", "insert_after": "item_name", "search_index": 1},
    # Позиція була в прайсі, але ціни зараз немає: «по запиту» — ціна уточнюється, «архівна» — знята з прайсу.
    # Порожньо — звичайна позиція. Ціни архівних і «по запиту» позицій не імпортуються.
    {"fieldname": "sas_availability", "label": "Статус позиції", "fieldtype": "Select", "options": "\nпо запиту\nархівна", "insert_after": "sas_site_sku", "in_standard_filter": 1},
]

# Мінімальна націнка за одиницю (попередження, не заборона; R-36). У валюті ціни.
ITEM_GROUP_CUSTOM_FIELDS = [
    {"fieldname": "sas_min_markup", "label": "Мінімальна націнка (€ за одиницю)", "fieldtype": "Float", "precision": "4", "insert_after": "parent_item_group"},
]

# (назва, батьківська група, мінімальна націнка)
PRICE_ITEM_GROUPS = [
    ("Стрічкові пили", "All Item Groups", 1),
    ("Розхідники і комплектуючі", "All Item Groups", None),
    ("Оснащення", "All Item Groups", None),
    ("Обладнання", "All Item Groups", None),
    ("Послуги", "All Item Groups", None),
    ("Пакування", "All Item Groups", None),
]

# Прайс-листи закупівлі: валюта ціни в Item Price береться з прайс-листа.
PRICE_LISTS = [("Закупівля EUR", "EUR"), ("Закупівля UAH", "UAH"), ("Закупівля USD", "USD")]


# TZ-07 T3.1e: курси, зафіксовані в рядку замовлення. Редагує лише адміністратор (рядки заповнюються
# автоматично, `rates.fill_order_rates`); менеджер і бухгалтер бачать курс менеджера і курс клієнта.
SALES_ORDER_ITEM_RATE_FIELDS = [
    {"fieldname": "sas_rate_section", "label": "Курси SAS", "fieldtype": "Section Break", "insert_after": "item_name"},
    {"fieldname": "sas_rate_currency", "label": "Валюта курсу", "fieldtype": "Select", "options": "EUR\nUSD", "default": "EUR", "insert_after": "sas_rate_section"},
    {"fieldname": "sas_rate_manager", "label": "Курс менеджера", "fieldtype": "Float", "precision": "4", "read_only": 1, "insert_after": "sas_rate_currency"},
    {"fieldname": "sas_rate_col", "fieldtype": "Column Break", "insert_after": "sas_rate_manager"},
    {"fieldname": "sas_rate_client", "label": "Курс клієнта", "fieldtype": "Float", "precision": "4", "read_only": 1, "insert_after": "sas_rate_col"},
    {"fieldname": "sas_rate_date", "label": "Курс від (дата джерел)", "fieldtype": "Date", "read_only": 1, "insert_after": "sas_rate_client"},
]


def ensure_rate_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    create_custom_fields({"Sales Order Item": SALES_ORDER_ITEM_RATE_FIELDS}, ignore_validate=True)
    frappe.clear_cache(doctype="Sales Order Item")


# TZ-07 T3.3 (R-42): умови ЗП менеджера — вкладка «Умови ЗП» на картці користувача.
# permlevel 1: бачить і змінює лише System Manager (менеджер своїх умов не бачить).
USER_SALARY_FIELDS = [
    {"fieldname": "sas_salary_tab", "label": "Умови ЗП", "fieldtype": "Tab Break", "permlevel": 1, "insert_after": "active_sessions"},
    {"fieldname": "sas_manager_terms", "label": "Умови ЗП менеджера", "fieldtype": "Table", "options": "SAS Manager Terms", "permlevel": 1, "insert_after": "sas_salary_tab"},
]


# TZ-07 R-46: напрямки і постачальники менеджера — у картці користувача, вкладка «Ролі та дозволи»
# (синхронізуються в User Permission, див. user_scope.py). Змінює лише System Manager (permlevel 1).
USER_SCOPE_FIELDS = [
    {"fieldname": "sas_scope_sec", "label": "Напрямки і постачальники менеджера", "fieldtype": "Section Break", "permlevel": 1, "insert_after": "roles", "description": "Порожньо — без обмеження. Заповнено — менеджер бачить замовлення лише цих напрямків і працює лише з цими постачальниками."},
    {"fieldname": "sas_user_directions", "label": "Напрямки", "fieldtype": "Table", "options": "SAS User Direction", "permlevel": 1, "insert_after": "sas_scope_sec"},
    {"fieldname": "sas_scope_col", "fieldtype": "Column Break", "permlevel": 1, "insert_after": "sas_user_directions"},
    {"fieldname": "sas_user_suppliers", "label": "Постачальники", "fieldtype": "Table", "options": "SAS User Supplier", "permlevel": 1, "insert_after": "sas_scope_col"},
]
USER_PERMISSION_FIELDS = [
    {"fieldname": "sas_managed", "label": "Створено з картки користувача", "fieldtype": "Check", "read_only": 1, "default": "0", "insert_after": "for_value"},
]


def ensure_salary_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    from frappe.permissions import add_permission, update_permission_property

    create_custom_fields(
        {"User": USER_SALARY_FIELDS + USER_SCOPE_FIELDS, "User Permission": USER_PERMISSION_FIELDS},
        ignore_validate=True,
    )
    add_permission("User", "System Manager", 1)
    for ptype in ("read", "write"):
        update_permission_property("User", "System Manager", 1, ptype, 1)
    frappe.clear_cache(doctype="User")


def ensure_price_base():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    ensure_item_price_quick_entry()

    create_custom_fields(
        {
            "Supplier": SUPPLIER_CUSTOM_FIELDS,
            "Item Price": ITEM_PRICE_CUSTOM_FIELDS,
            "Item": ITEM_CUSTOM_FIELDS,
            "Item Group": ITEM_GROUP_CUSTOM_FIELDS,
        },
        ignore_validate=True,
    )
    for dt in ("Item Price", "Item", "Item Group", "Supplier"):
        frappe.clear_cache(doctype=dt)
    ensure_price_manager_perms()
    for name, parent, min_markup in PRICE_ITEM_GROUPS:
        if not frappe.db.exists("Item Group", name):
            frappe.get_doc(
                {"doctype": "Item Group", "item_group_name": name, "parent_item_group": parent, "is_group": 0}
            ).insert(ignore_permissions=True)
        # Значення ставимо лише якщо поле порожнє: власник міг змінити його в адмінці.
        if min_markup is not None and not frappe.db.get_value("Item Group", name, "sas_min_markup"):
            frappe.db.set_value("Item Group", name, "sas_min_markup", min_markup)
    for name, currency in PRICE_LISTS:
        if frappe.db.exists("Price List", name):
            continue
        if not frappe.db.exists("Currency", currency):
            continue
        frappe.get_doc(
            {"doctype": "Price List", "price_list_name": name, "currency": currency, "buying": 1, "selling": 0, "enabled": 1}
        ).insert(ignore_permissions=True)


# TZ-07 T2.3 (2026-12-21): поля «Дійсний з» і «Вихідна ціна (РРЦ)» у швидкій формі «Додати ціну» на картці товару.
# ERPNext показує в quick entry лише поля з allow_in_quick_entry; для Item Price це поле було вимкнене.
# Ідемпотентно: Property Setter створюється лише якщо значення ще не стоїть.
ITEM_PRICE_QUICK_ENTRY_FIELDS = ["valid_from", "sas_rrp"]


def ensure_item_price_quick_entry():
    from frappe.custom.doctype.property_setter.property_setter import make_property_setter

    for fieldname in ITEM_PRICE_QUICK_ENTRY_FIELDS:
        # get_meta враховує Property Setter, тому перевіряємо ефективне значення.
        if frappe.get_meta("Item Price").get_field(fieldname).allow_in_quick_entry:
            continue
        make_property_setter(
            "Item Price", fieldname, "allow_in_quick_entry", 1, "Check", validate_fields_for_doctype=False
        )
    frappe.clear_cache(doctype="Item Price")


# TZ-07 T2.3b (R-39): менеджер (роль SAS Sales Manager) може читати/створювати/змінювати Item і Item Price; видаляти — ні.
# Фактичний доступ звужують has_permission і permission_query_conditions (price_access.py): лише постачальники з перемикачем.
PRICE_MANAGER_PERMS = (("Item", ("read", "write", "create")), ("Item Price", ("read", "write", "create")))


def ensure_price_manager_perms():
    from frappe.permissions import add_permission, update_permission_property

    for doctype, ptypes in PRICE_MANAGER_PERMS:
        add_permission(doctype, "SAS Sales Manager", 0)
        for ptype in ("read", "write", "create", "delete"):
            update_permission_property(doctype, "SAS Sales Manager", 0, ptype, 1 if ptype in ptypes else 0)
