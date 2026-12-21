"""TZ-06 T01: параметри персональної синхронізації в `SAS Personal Sync Settings`.

Перевіряється: сид менеджера 1 (після migrate), читання налаштувань за email,
відсутність конфігурації для невідомого менеджера, заборона дубля email.
Жодого запису в бойові дані тести не роблять (commit вимкнено, урок 2026-12-11).
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sas_sales_access.install import PERSONAL_SYNC_SEED, ensure_personal_sync_settings
from sas_sales_access.personal_sync import get_personal_sync_config

MANAGER_1 = "okt1ua.manager@gmail.com"


class TestPersonalSyncSettings(IntegrationTestCase):
    def setUp(self):
        # ensure_personal_sync_settings робить save — commit вимикаємо (урок 2026-12-11).
        patcher = patch.object(frappe.db, "commit")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_manager1_seeded_after_migrate(self):
        config = get_personal_sync_config(MANAGER_1)
        self.assertIsNotNone(config)
        seed = next(s for s in PERSONAL_SYNC_SEED if s["manager_email"] == MANAGER_1)
        self.assertEqual(config.spreadsheet_id, seed["spreadsheet_id"])
        self.assertEqual(config.sheet_name, seed["sheet_name"])

    def test_unknown_manager_returns_none(self):
        self.assertIsNone(get_personal_sync_config("no-such-manager@example.com"))
        self.assertIsNone(get_personal_sync_config(None))

    def test_email_normalized_on_lookup(self):
        config = get_personal_sync_config(MANAGER_1.upper())
        self.assertIsNotNone(config)

    def test_duplicate_manager_rejected(self):
        settings = frappe.get_single("SAS Personal Sync Settings")
        existing = settings.managers[0] if settings.managers else None
        self.assertTrue(existing, "Сід менеджера 1 має існувати після migrate")
        # Дубль того ж менеджера (інший регістр) — має бути відкинутий.
        settings.append(
            "managers",
            {
                "manager_email": existing.manager_email.upper(),
                "spreadsheet_id": "x",
                "sheet_name": "y",
            },
        )
        with self.assertRaises(frappe.ValidationError):
            settings.validate()

    def test_ensure_is_idempotent(self):
        ensure_personal_sync_settings()
        count = frappe.db.count("SAS Personal Sync Manager")
        seeded = len(PERSONAL_SYNC_SEED)
        # Не більше за сід + те, що власник міг додати вручну; дублів немає.
        self.assertGreaterEqual(count, seeded)
        emails = [r.manager_email for r in frappe.get_all("SAS Personal Sync Manager", fields=["manager_email"])]
        self.assertEqual(len(emails), len(set(emails)))