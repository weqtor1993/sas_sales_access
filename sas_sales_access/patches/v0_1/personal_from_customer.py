"""Одноразово: персональні колонки з Customer переносимо в рядки менеджерів (TZ-01 T05, M5).

Рк (ad_channel) і дата знайомства (acquired_date) — персональні. Значення з Customer копіюємо
в кожен рядок Customer Manager, якщо там порожньо. Поля на Customer НЕ видаляємо: вони стають legacy.
"""

import frappe

from sas_sales_access.install import ensure_customer_base, ensure_customer_manager_base


def execute():
    # Патчі виконуються до after_migrate, тому створюємо поля тут.
    ensure_customer_base()
    ensure_customer_manager_base()
    # acquired_date: якщо в рядку менеджера порожньо — беремо з клієнта (звичайний SQL, швидко на ~11k рядках).
    frappe.db.sql(
        """
        update `tabCustomer Manager` cm
        join `tabCustomer` c on c.name = cm.parent
        set cm.acquired_date = c.acquired_date
        where cm.parenttype = 'Customer'
          and cm.acquired_date is null
          and c.acquired_date is not null
        """
    )
    frappe.db.sql(
        """
        update `tabCustomer Manager` cm
        join `tabCustomer` c on c.name = cm.parent
        set cm.ad_channel = c.ad_channel
        where cm.parenttype = 'Customer'
          and cm.ad_channel is null
          and c.ad_channel is not null
        """
    )
    frappe.db.commit()
