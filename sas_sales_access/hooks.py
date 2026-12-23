from . import __version__

app_name = "sas_sales_access"
app_title = "SAS Sales Access"

# R-65: застосунок на екрані «Усі застосунки» — веде в розділ меню «Oktools» (install.ensure_workspace).
add_to_apps_screen = [
    {"name": app_name, "logo": "/assets/frappe/images/frappe-framework-logo.svg", "title": "Oktools", "route": "/app/oktools", "sequence_id": 2},
]
app_publisher = "SAS"
app_description = "База клієнтів і призначення менеджерів у ERPNext"
app_version = __version__
app_email = "dev@example.com"  # замініть перед публікацією
app_license = "Proprietary"

# Цей застосунок працює поверх ERPNext; Frappe не дасть встановити його без нього.
required_apps = ["erpnext"]

# Ролі та налаштування створюються ідемпотентно при install і кожному migrate.
after_install = "sas_sales_access.install.after_install"
after_migrate = ["sas_sales_access.install.after_migrate"]

# Кнопки обдзвону в картці клієнта (TZ-01 §6.4): див. public/js/customer.js.
doctype_js = {
    "Customer": "public/js/customer.js",
    # TZ-07: кнопка «Умови постачальника» на картці постачальника.
    "Supplier": "public/js/supplier.js",
    # TZ-07 R-44: підказка змінних і кнопка «Перевірити» на правилі витрат.
    "SAS Cost Rule": "public/js/cost_rule.js",
    # TZ-07 T4.2: вигляд за напрямком, кнопка «Виписати рахунок», підстановка одержувача.
    "Sales Order": "public/js/sales_order.js",
    # TZ-07 R-50: застаріла ціна, вибір спайки до полотна.
    "Item Price": "public/js/item_price.js",
}

# Пункти «Імпорт» у меню «Додати клієнта» списку Клієнти (TZ-02 §2, T08):
# public/js/customer_list.js. Файл підключається через doctype_list_js,
# тобто лише на списку Customer.
doctype_list_js = {
    "Customer": "public/js/customer_list.js",
    # TZ-07 T3.1a: кнопка «Оновити зараз» у списку курсів.
    "SAS Daily Rate": "public/js/daily_rate_list.js",
    # TZ-07 R-44: кнопка «Які формули діють» у списку правил витрат.
    "SAS Cost Rule": "public/js/cost_rule_list.js",
}

# Фільтр списку клієнтів: менеджер бачить лише тих, кому призначений (customer_assignment.py).
# Історія дзвінків: менеджер бачить тільки свої записи, адмін — усі (call_workflow.py, TZ-01 T07).
permission_query_conditions = {
    "Customer": "sas_sales_access.customer_assignment.customer_conditions",
    "SAS Call Log Entry": "sas_sales_access.call_workflow.call_log_conditions",
    "Item Price": "sas_sales_access.price_access.item_price_conditions",
    # TZ-07 T3.1d: менеджер і бухгалтер не бачать рядків коефіцієнта € → $.
    "SAS Daily Rate": "sas_sales_access.rates.rate_conditions",
    # TZ-07 T3.3: менеджер бачить лише свої виплати ЗП.
    "SAS Salary Payout": "sas_sales_access.salary.payout_conditions",
    # TZ-07 T4.1а: менеджер бачить лише свої замовлення.
    "Sales Order": "sas_sales_access.order_access.order_conditions",
}

# Персональні колонки рядків менеджерів: не-адмін бачить і зберігає тільки свій рядок (manager_rows.py).
doc_events = {
    "Supplier": {
        "validate": "sas_sales_access.price_access.supplier_validate",
        "on_update": "sas_sales_access.price_access.supplier_on_update",
    },
    "Item Price": {"validate": "sas_sales_access.price_access.item_price_validate"},
    # TZ-07 R-57: ФОП = склад (IBAN, «готівка», лічильник рахунків)
    "Warehouse": {"validate": "sas_sales_access.fop.warehouse_validate"},
    # TZ-07 T3.1e: курси менеджера і клієнта фіксуються в рядку замовлення.
    # TZ-07 T4.1а: менеджер замовлення, замок після «оплачено», статус документів (order_access.py).
    # TZ-07 R-66: префікс напрямку для номера замовлення.
    "Cost Center": {"validate": "sas_sales_access.order_naming.validate_cost_center"},
    "Sales Order": {
        # R-66: номер замовлення префікс-РРРРММДД-NNN (вище за стандартну серію).
        "autoname": "sas_sales_access.order_naming.autoname",
        # R-53: підстановка постачальника/напрямку в рядки, курси і ціни клієнта — до розрахунку сум ERPNext.
        "before_validate": "sas_sales_access.order_logic.prepare_order",
        "validate": [
            "sas_sales_access.order_access.validate_order",
            "sas_sales_access.rates.fill_order_rates",
            # TZ-07 T4.2: документи, адреса, аванс → статус, LTV, тип розрахунку напрямку.
            "sas_sales_access.order_logic.validate_order_logic",
            # TZ-07 T4.2/T4.3 (R-44): витрати, прибуток, маржа, % ЗП за правилами.
            "sas_sales_access.cost_rules.apply_costs",
        ],
        "on_update": "sas_sales_access.order_logic.update_batch_profit",
    },
    # TZ-07 T3.3: перевірка умов ЗП на картці користувача.
    "User": {
        "validate": ["sas_sales_access.salary.validate_user_terms", "sas_sales_access.user_scope.validate_user_scope"],
        # TZ-07 R-46: напрямки і постачальники з картки → User Permission.
        "on_update": "sas_sales_access.user_scope.sync_user_permissions",
    },
    "Customer": {
        "onload": "sas_sales_access.manager_rows.strip_foreign_rows",
        "validate": "sas_sales_access.manager_rows.restore_foreign_rows",
    }
}

# Перевірка доступу до картки клієнта (відкриття за посиланням, API).
has_permission = {
    "Customer": "sas_sales_access.customer_assignment.has_customer_permission",
    "SAS Call Log Entry": "sas_sales_access.call_workflow.call_log_has_permission",
    "Item Price": "sas_sales_access.price_access.item_price_permission",
    "Item": "sas_sales_access.price_access.item_permission",
    "SAS Daily Rate": "sas_sales_access.rates.rate_permission",
    "SAS Salary Payout": "sas_sales_access.salary.payout_permission",
    "Sales Order": "sas_sales_access.order_access.order_permission",
}

scheduler_events = {
    "daily": ["sas_sales_access.price_access.daily"],
    # TZ-07 T3.1a: курси раз на день після заданої години, невдале повторюється щогодини.
    "hourly": ["sas_sales_access.rates.hourly"],
}
