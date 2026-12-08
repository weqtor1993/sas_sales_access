from . import __version__

app_name = "sas_sales_access"
app_title = "SAS Sales Access"
app_publisher = "SAS"
app_description = "Per-manager visibility of CRM deals and communication history"
app_version = __version__
app_email = "dev@example.com"  # замініть перед публікацією
app_license = "Proprietary"

# Цей застосунок працює поверх цих застосунків; Frappe не дасть встановити його без них.
required_apps = ["erpnext", "crm"]

# Ролі та налаштування створюються ідемпотентно при install і кожному migrate.
after_install = "sas_sales_access.install.after_install"
after_migrate = ["sas_sales_access.install.after_migrate"]

# Кнопка "Призначити менеджерам" на формі Customer (public/js/customer.js).
doctype_js = {"Customer": "public/js/customer.js"}

# Фільтр списків (get_list). Правила AND-ються з правилами CRM, тобто тільки звужують доступ.
permission_query_conditions = {
    "CRM Deal": "sas_sales_access.permissions.deal_conditions",
    "CRM Lead": "sas_sales_access.permissions.lead_conditions",
    "FCRM Note": "sas_sales_access.permissions.note_conditions",
    "CRM Call Log": "sas_sales_access.permissions.call_log_conditions",
    "CRM Task": "sas_sales_access.permissions.task_conditions",
    "Communication": "sas_sales_access.permissions.communication_conditions",
}

# Тримаємо DocShare у відповідності з власником і призначеннями (див. handlers.py).
doc_events = {
    "ToDo": {
        "after_insert": "sas_sales_access.handlers.on_todo_change",
        "on_update": "sas_sales_access.handlers.on_todo_change",
    },
    "CRM Deal": {"on_update": "sas_sales_access.handlers.on_parent_change"},
    "CRM Lead": {"on_update": "sas_sales_access.handlers.on_parent_change"},
}

# Перевірка доступу до конкретного документа (відкриття за посиланням, API, таймлайн).
has_permission = {
    "CRM Deal": "sas_sales_access.permissions.has_deal_permission",
    "CRM Lead": "sas_sales_access.permissions.has_lead_permission",
    "FCRM Note": "sas_sales_access.permissions.has_activity_permission",
    "CRM Call Log": "sas_sales_access.permissions.has_activity_permission",
    "CRM Task": "sas_sales_access.permissions.has_activity_permission",
    "Communication": "sas_sales_access.permissions.has_activity_permission",
}
