from . import __version__

app_name = "sas_sales_access"
app_title = "SAS Sales Access"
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

# Фільтр списку клієнтів: менеджер бачить лише тих, кому призначений (customer_assignment.py).
permission_query_conditions = {
    "Customer": "sas_sales_access.customer_assignment.customer_conditions",
}

# Перевірка доступу до картки клієнта (відкриття за посиланням, API).
has_permission = {
    "Customer": "sas_sales_access.customer_assignment.has_customer_permission",
}
