"""TZ-02 T02: структура колонок обміну Google-таблиць (заголовки листів BRAIN-клієнти / BRAIN-контакти).

Заголовки перевіряються строго (_read_sheet), тому порядок і назви зафіксовані тут як контракт.
Рішення власника 2026-12-10:
- клієнти: без «Дня народження» і «Рекламного каналу», «Дата знайомства» залишається;
- «Менеджер» мапиться на Customer.managers (рядки Customer Manager), не account_manager;
- контакти: «День народження» — остання колонка (Contact.birthday).
"""

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.sheets_export import CLIENT_COLUMNS, CONTACT_COLUMNS


class TestSheetColumns(IntegrationTestCase):
    def test_client_columns_contract(self):
        self.assertEqual(
            [t for _, t in CLIENT_COLUMNS],
            [
                "ID",
                "ПІБ / назва",
                "ЄДРПОУ / ІПН",
                "Група",
                "Територія",
                "Менеджер",
                "Дата знайомства",
                "Сфера діяльності",
                "Синхронізовано з ERP",
            ],
        )

    def test_client_columns_have_no_birthday_or_ad_channel(self):
        fields = [f for f, _ in CLIENT_COLUMNS]
        self.assertNotIn("birthday", fields)
        self.assertNotIn("ad_channel", fields)

    def test_manager_column_maps_to_managers(self):
        # dict тут «заголовок -> поле» (зворотньо до CLIENT_COLUMNS).
        by_title = {t: f for f, t in CLIENT_COLUMNS}
        self.assertEqual(by_title["Менеджер"], "managers")
        self.assertNotIn("account_manager", by_title.values())

    def test_contact_columns_contract(self):
        self.assertEqual(
            [t for _, t in CONTACT_COLUMNS],
            [
                "ID клієнта",
                "ID контакту",
                "Ім'я",
                "Прізвище",
                "По батькові",
                "Примітка",
                "Телефон",
                "Email",
                "Основний номер",
                "День народження",
            ],
        )

    def test_contact_birthday_is_last_and_maps_to_birthday(self):
        by_title = {t: f for f, t in CONTACT_COLUMNS}
        self.assertEqual(by_title["День народження"], "birthday")
        self.assertEqual([f for f, _ in CONTACT_COLUMNS][-1], "birthday")

    def test_fields_exist_in_erp(self):
        # Колонки обміну мають відповідати реальним полям ERP.
        for field, _ in CLIENT_COLUMNS:
            if field in ("synced", "name"):
                continue  # службові колонки листа (name — ключ, не поле)
            self.assertTrue(
                frappe.get_meta("Customer").has_field(field),
                f"Customer не має поля {field}",
            )
        for field, _ in CONTACT_COLUMNS:
            if field in ("customer", "contact", "is_primary"):
                continue  # службові колонки листа (is_primary — «Основний номер», не поле Contact)
            self.assertTrue(
                frappe.get_meta("Contact").has_field(field),
                f"Contact не має поля {field}",
            )