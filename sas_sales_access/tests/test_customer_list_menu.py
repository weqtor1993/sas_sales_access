# T08 (TZ-02 §2): підключення customer_list.js через doctype_list_js
# та вміст пунктів меню «Імпорт».

import os

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access import hooks


class TestCustomerListMenu(IntegrationTestCase):
    def test_hooks_wiring(self):
        self.assertEqual(
            hooks.doctype_list_js.get("Customer"),
            "public/js/customer_list.js",
        )

    def test_file_exists(self):
        path = os.path.join(
            os.path.dirname(hooks.__file__), "public", "js", "customer_list.js"
        )
        self.assertTrue(os.path.exists(path), f"Немає файлу {path}")

    def test_menu_items_and_role_check(self):
        path = os.path.join(
            os.path.dirname(hooks.__file__), "public", "js", "customer_list.js"
        )
        with open(path, encoding="utf-8") as f:
            js = f.read()
        # Два підпункти (§2) і клієнтська перевірка ролі (серверна — api.py, T07).
        self.assertIn("Імпорт з Google-таблиць в ERP", js)
        self.assertIn("Експорт з ERP в Google-таблиці", js)
        self.assertIn('frappe.user.has_role("System Manager")', js)
        # Методи, які викликає меню, — ті самі, що перевіряють роль на сервері.
        self.assertIn("sas_sales_access.api.import_sheets", js)
        self.assertIn("sas_sales_access.api.export_sheets", js)

    def test_write_button_only_after_dry_run(self):
        # T09 (§4.2): кнопка «Записати» недоступна без dry-run.
        path = os.path.join(
            os.path.dirname(hooks.__file__), "public", "js", "customer_list.js"
        )
        with open(path, encoding="utf-8") as f:
            js = f.read()
        # Перший запуск — завжди dry-run.
        self.assertIn("dry_run: true", js)
        # «Записати» встановлюється тільки в callback успішного dry-run.
        self.assertIn("dry_run_done = true", js)
        self.assertIn('dialog.set_primary_action(__("Записати")', js)
        # Захист: confirm_write не пропускає без dry-run.
        self.assertIn("if (!dry_run_done) return", js)
        # Запис — той самий метод з dry_run: false.
        self.assertIn("dry_run: false", js)
        # Друге підтвердження обов'язкове (§4.2).
        self.assertIn("frappe.confirm(", js)
        # wipe з кнопки недоступний (§4.3).
        self.assertNotIn("wipe", js)

    def test_meta_contains_list_js(self):
        # Файл реально підхоплюється в метадані Customer (__list_js).
        from frappe.desk.form.meta import get_meta

        meta = get_meta("Customer")
        self.assertIn("customer_list.js", meta.get("__list_js") or "")