"""Ідемпотентна настройка. Викликається з after_install і after_migrate.

Правило: усе, що має існувати в системі, створюється тут, а не вручну в адмінці.
Так після переустановки або переносу на сервер стан буде однаковим.
"""

import json

import frappe

from .customer_assignment import RESTRICTED_ROLE
from .dictionaries import (
    CLIENT_TYPE_VALUES,
    CLUSTER_VALUES,
    COMPETITOR_VALUES,
    CUSTOMER_JOURNEY_VALUES,
    FUNNEL_VALUES,
    REMOVAL_REASONS,
)


def after_install():
    ensure_roles()
    ensure_customer_base()
    ensure_contact_base()
    ensure_customer_manager_base()


def after_migrate():
    ensure_roles()
    ensure_customer_base()
    ensure_customer_overview_order()
    ensure_contact_base()
    ensure_customer_manager_base()
    ensure_spheres()
    ensure_customer_groups()
    ensure_selling_calls_menu()


# Поля з вкладки «Деталі» ERPNext, потрібні при дзвінку, — переносимо в «Огляд» (TZ-04 Q-1, варіант А).
# Механізм той самий, що в Customize Form: Property Setter DocType.field_order (повний список полів).
# Ідемпотентно: повторний migrate нічого не змінює. Решта «Деталі» (валюта, прайс, лояльність) лишається як є.
# Розкладка вкладок (TZ-04 v1.3, порядок власника). Блоки «Огляду» — по порядку зверху вниз.
# Адреса та контакти (вкладка «Address & Contact» ERPNext), переносяться в «Огляд» блоком 2 (TZ-04 v1.4).
# Телефон і email — тут, менеджер бачить їх на сторінці дзвінка.
ADDRESS_CONTACT_FIELDS = [
    "address_contacts", "address_html", "column_break1", "contact_html",
    "primary_address_and_contact_detail", "column_break_26", "customer_primary_address", "primary_address",
    "column_break_nwor", "customer_primary_contact", "mobile_no", "email_id", "first_name", "last_name",
]
OVERVIEW_LAYOUT = [
    # Блок 1: дві колонки. Ліворуч назва, тип, група; праворуч територія, псевдонім, дата знайомства.
    "ov_sec_1", "customer_name", "customer_type", "customer_group", "ov_col_1",
    "territory", "alias", "acquired_date", "call_ad_channel_html",
    # Блок 2: адреса та контакти (ERPNext, перенесено з вкладки «Address & Contact»).
    "ov_sec_2", *ADDRESS_CONTACT_FIELDS,
    # Блок 3 (TZ-04 v1.5): без колонок. CJ, воронка, конкурент — кожне окремим рядком на всю ширину; далі сфера.
    "ov_sec_3", "call_fields_html", "call_funnel_html", "call_competitor_html", "sphere",
    # Блок 4: дві колонки. Ліворуч історія; праворуч резюме (TZ-04 v1.5).
    "ov_sec_4", "call_history_html", "ov_col_3", "call_block_html",
    # Блок 4б: завдання (наступний дзвінок) — окремий блок на всю ширину (TZ-04 v1.5).
    "ov_sec_6", "call_task_html",
    # Блок 5: активності (огляд продажів ERPNext).
    "ov_sec_5", "overview_html",
    # Блок 5: значення за замовчуванням (ERPNext, Деталі → Огляд).
    "section_break_hwkr", "default_currency", "default_bank_account", "column_break_yvyu",
    "default_price_list", "payment_terms",
    # Блок 6: бали лояльності (ERPNext, Деталі → Огляд).
    "loyalty_points_tab", "loyalty_program", "column_break_54", "loyalty_program_tier",
    # Колонка блоку 3 більше не потрібна: приховано, щоб не ділила блоки навпіл (TZ-04 v1.5).
    "ov_col_2",
]
# Вкладка «По менеджерах»: таблиця «Менеджери клієнта» — на початку (власник).
MANAGERS_LAYOUT = ["managers_tab", "managers", "managers_by_manager"]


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
    {"fieldname": "acquired_note", "label": "Знайомство (текст)", "fieldtype": "Small Text", "insert_after": "acquired_date"},
    {"fieldname": "client_type", "label": "Тип клієнта", "fieldtype": "Select", "options": _select(CLIENT_TYPE_VALUES), "insert_after": "acquired_note"},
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


def ensure_roles():
    if not frappe.db.exists("Role", RESTRICTED_ROLE):
        frappe.get_doc(
            {
                "doctype": "Role",
                "role_name": RESTRICTED_ROLE,
                "desk_access": 1,
            }
        ).insert(ignore_permissions=True)
