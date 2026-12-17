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
        # Додаткова функція: експорт лише ID клієнтів (одна колонка «ID»).
        self.assertIn("Експорт ID клієнтів в Google-таблиці", js)
        self.assertIn('open_sheets_dialog(listview, "export_ids")', js)
        self.assertIn('frappe.user.has_role("System Manager")', js)
        # Методи, які викликає меню, — ті самі, що перевіряють роль на сервері.
        # TZ-05: UI викликає фонові методи (старт задачі + опитування статусу).
        self.assertIn("sas_sales_access.api.start_sheets_job", js)
        self.assertIn("sas_sales_access.api.get_sheets_job_status", js)

    def test_write_button_only_after_dry_run(self):
        # T09 (§4.2): кнопка «Записати» недоступна без dry-run.
        path = os.path.join(
            os.path.dirname(hooks.__file__), "public", "js", "customer_list.js"
        )
        with open(path, encoding="utf-8") as f:
            js = f.read()
        # Перший запуск — завжди dry-run.
        self.assertIn("start_job(d, mode, sheet_id, true)", js)
        # «Записати» активується тільки в callback успішного dry-run.
        self.assertIn("dry_run_done = true", js)
        # Увага: frappe v16 Dialog НЕ має set_html/disable_secondary_action —
        # стан вторинної кнопки через DOM (регресія 2026-12-11).
        self.assertIn("set_secondary_enabled(dialog, true)", js)
        self.assertNotIn("dialog.set_html(", js)
        self.assertNotIn(".disable_secondary_action()", js)
        self.assertNotIn(".enable_secondary_action()", js)
        # Захист: confirm_write не пропускає без dry-run.
        self.assertIn("if (!dry_run_done) return", js)
        # Запис — той самий метод з dry_run: false.
        self.assertIn("start_job(d, mode, sheet_id, false)", js)
        # Друге підтвердження обов'язкове (§4.2).
        self.assertIn("frappe.confirm(", js)
        # wipe з кнопки недоступний (§4.3).
        self.assertNotIn("wipe", js)

    def test_url_remember_and_polling(self):
        # TZ-05 §3.4: галочка «Запам'ятати URL» + localStorage, опитування статусу.
        path = os.path.join(
            os.path.dirname(hooks.__file__), "public", "js", "customer_list.js"
        )
        with open(path, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("sas_sheets_last_url", js)
        self.assertIn("localStorage.setItem", js)
        self.assertIn("localStorage.removeItem", js)
        self.assertIn("Запам'ятати URL таблиці", js)
        # Опитування статусу через setTimeout (не setInterval), крок 3 с.
        self.assertIn("setTimeout(tick", js)
        self.assertNotIn("setInterval", js)
        self.assertIn("POLL_INTERVAL_MS = 3000", js)
        # Помилки показуються в діалозі, не msgprint.
        self.assertIn("show_error(dialog", js)

    def test_meta_contains_list_js(self):
        # Файл реально підхоплюється в метадані Customer (__list_js).
        from frappe.desk.form.meta import get_meta

        meta = get_meta("Customer")
        self.assertIn("customer_list.js", meta.get("__list_js") or "")