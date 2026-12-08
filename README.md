# sas_sales_access

Застосунок для Frappe/ERPNext + Frappe CRM. Дає менеджерам бачити тільки свої угоди
та історію комунікацій по них. Клієнт один на всіх, а угоди розділені по менеджерах.

## Принципи (щоб застосунок переживав reinstall і перенос на VPS)

1. **Усе в git.** Код, ролі, дозволи, міграції. Жодних ручних правок у БД чи в контейнері.
2. **Нічого не зберігається в контейнері.** Код потрапляє в образ через `apps.json` і збірку.
3. **Ідемпотентна настройка.** `install.py` викликається при `install-app` і при кожному `migrate`.
4. **Зміни даних — тільки через patches** (`patches.txt`), щоб `migrate` застосовував їх один раз.
5. **Без хардкоду середовища.** Домени, паролі, ключі — у `site_config` або змінних, не в коді.

## Установка (локально, зі збіркою образу)

1. Залити репозиторій на GitHub (приватний), вписати URL у `deploy/apps.json`
   (з `apps.json.example`).
2. Зібрати образ з `frappe_docker` (див. `frappe_docker/docs`, розділ про custom image),
   передавши `apps.json`. Тег образу, наприклад `sas-erp:0.1.0`.
3. У `pwd.yml` замінити `image` на `sas-erp:0.1.0` і виконати `docker compose -f pwd.yml up -d`.
4. Встановити застосунок на сайт (один раз):
   ```
   docker exec <backend> bash -c "cd /home/frappe/frappe-bench && bench --site frontend install-app sas_sales_access"
   ```
5. Для наступних оновлень: змінили код → push → перезбирати образ → `bench --site frontend migrate`.

## Перенос на VPS

Той самий образ запускається на VPS: встановити Docker, скопіювати `pwd.yml` і
`site_config` (секрети — окремо, не в git), підняти compose. Дані сайту переносяться
з volume `sites` і `db-data` (бекап: `bench --site frontend backup --with-files`).

## Ролі та видимість

- Роль `SAS Sales Manager` створюється автоматично. Призначайте її менеджерам,
  які мають бачити тільки свої угоди. Адмінам і `System Manager` обмеження не діють.
- Угода (`CRM Deal`) і Lead видимі, якщо `deal_owner` (`lead_owner`) = користувач або на нього є
  активне призначення ToDo.
- Дзвінки, нотатки, задачі і листи видимі, лише якщо прив'язані до видимої угоди або видимого Lead.
  Усе, прив'язане до Organization / Contact, для обмежених менеджерів закрите.
- **Передача угоди колезі** = призначення йому угоди в CRM. Це змінює власника, тому старий
  власник втрачає доступ. Спільної співвласності в списках немає.
- CRM створює DocShare власнику угоди. Frappe додає такі документи в запит через OR, тому
  застарілі DocShare обходили б правила. `handlers.py` тримає DocShare у відповідності з
  власником і відкритими призначеннями.

## Перевірка (після першої установки)

Назви полів перевірені на frappe/crm у контейнері (v16):

- `CRM Deal` / `CRM Lead`: `deal_owner` / `lead_owner`
- `FCRM Note` (нотатка), `CRM Call Log`, `CRM Task`: `reference_doctype`, `reference_docname`
- `Communication`: `reference_doctype`, `reference_name`

Якщо в іншій версії CRM назви зміняться, оновіть `OWNER_FIELD` і `ACTIVITY_REF_FIELDS` у `permissions.py`.

Автотести (8 штук, `sas_sales_access/tests/test_permissions.py`):

```
bench --site <site> set-config allow_tests true
bench --site <site> run-tests --app sas_sales_access
```

Покривають: видимість угод, лідів і нотаток; прямий доступ; таймлайн CRM для чужої угоди
(`get_activities`) відхиляється; передача угоди через призначення; адміністратор бачить усе.

## Статус

Версія 0.1.0. Протестовано на живому сайті (ERPNext v16 + Frappe CRM, Docker): 8/8 тестів.
Ліцензія не вибрана (`pyproject.toml`), перед продажем треба вирішити.
