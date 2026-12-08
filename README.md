# sas_sales_access

Застосунок для ERPNext v16 + Frappe CRM. Менеджери бачать тільки свої угоди, ліди
та історію комунікацій по них. Клієнт один на всіх, а угоди розділені по менеджерах.

**Статус:** версія 0.1.0. Працює в образі `sas-erp:0.1.0`, 8/8 тестів проходять,
перевірено після `--force-recreate`. Ліцензія не вибрана (`pyproject.toml`).

Репозиторій: https://github.com/weqtor1993/sas_sales_access (зараз приватний).

## Принципи

1. **Усе в git.** Код, ролі, дозволи, міграції. Жодних ручних правок у БД чи в контейнері.
2. **Код живе в образі.** Контейнер із `docker cp` зникає при перестворенні, образ — ні.
3. **Ідемпотентна настройка.** `install.py` виконується при `install-app` і при кожному `migrate`.
4. **Зміни даних — тільки через patches** (`patches.txt`), щоб `migrate` застосовував їх один раз.
5. **Без хардкоду середовища.** Домени, паролі, токени — не в коді.

## Щоденна робота

| Що зробити | Як |
|---|---|
| Запустити стек | `cd "D:\Розробка SAS\crm\frappe_docker"` → `docker compose -f pwd.yml up -d` |
| Зупинити (дані зберігаються) | `docker compose -f pwd.yml down` |
| Перевірити застосунок | `docker exec frappe_docker-backend-1 bash -c "cd /home/frappe/frappe-bench && bench --site frontend list-apps"` |
| Відкрити CRM | http://localhost:8081 |
| Додати менеджера | Users → створити користувача → роль `SAS Sales Manager` (+ `Sales User`) |

## Оновлення коду

Код змінюється через образ, а не в контейнері:

1. Внести зміни в `sas_sales_access`, закомітити, запушити в `master`.
2. Перезібрати образ (див. «Збірка образу» нижче).
3. Змінити `image:` у `pwd.yml` на новий тег (зараз `sas-erp:0.1.0`) і виконати `up -d`.
4. Виконати `bench --site frontend migrate` (запускає `after_migrate` і patches).
5. Перевірити тестами: `bench --site frontend run-tests --app sas_sales_access`.

## Збірка образу

Потрібен `apps.json` з усіма застосунками. Шаблон: `..\build\apps.json.template`
(у ньому є поле для токена). Файл з токеном не комітити.

Приватний репозиторій потребує токена (fine-grained, read-only на `sas_sales_access`).
Альтернатива: тимчасово зробити репозиторій публічним на час збірки.

```powershell
cd "D:\Розробка SAS\crm\frappe_docker"
docker build --no-cache --build-arg=FRAPPE_PATH=https://github.com/frappe/frappe --build-arg=FRAPPE_BRANCH=version-16 --secret=id=apps_json,src="D:\Розробка SAS\crm\build\apps.json" --tag=sas-erp:0.1.0 --file=images/custom/Containerfile .
```

Збірка займає ~3–4 хвилини з кешем, більше без нього. Потрібна пам'ять: у `%USERPROFILE%\.wslconfig`
задано `memory=12GB`, `processors=8` (без цього збірка падала з `EOF`).

## Перенос на VPS

Той самий образ запускається на VPS: встановити Docker, скопіювати `pwd.yml` (без секретів)
і виконати `up -d`. Дані сайту лежать у томах `sites` і `db-data`. Бекап:
`bench --site frontend backup --with-files`. Сайт треба відновлювати з бекапу, а не створювати заново.

## Ролі та видимість

- Роль `SAS Sales Manager` створюється автоматично. Призначайте її менеджерам, які мають бачити
  тільки свої угоди. Адмінам і `System Manager` обмеження не діють.
- Угода (`CRM Deal`) і Lead видимі, якщо `deal_owner` (`lead_owner`) = користувач або на нього є
  відкрите призначення ToDo.
- Дзвінки, нотатки, задачі і листи видимі, лише якщо прив'язані до видимої угоди або видимого Lead.
  Усе, прив'язане до Organization / Contact, для обмежених менеджерів закрите.
- **Передача угоди колезі** = призначення йому угоди в CRM. Це змінює власника, тому старий
  власник втрачає доступ. Спільної співвласності в списках немає.
- CRM створює DocShare власнику угоди. Frappe додає такі документи в запит через OR, тому
  застарілі DocShare обходили б правила. `handlers.py` тримає DocShare у відповідності з
  власником і відкритими призначеннями.

## Усунення несправностей

| Симптом | Причина | Що зробити |
|---|---|---|
| Менеджер бачить чужі угоди або DocShare не прибирається | Хуки застосунку не підхоплені | Перевірити `sites/apps.txt` (має містити `sas_sales_access`), потім `bench --site frontend clear-cache` |
| `apps.txt` без `sas_sales_access` | Том `sites` має старий список застосунків | Додати рядок у `sites/apps.txt` і очистити кеш; у майбутньому це вирішує образ |
| Тести падають з «unexpectedly found» | Залишки даних або DocShare з попередніх прогонів | Перевірити БД, видалити тестові записи `sas-test-*` |
| Збірка падає з `EOF` на кроці `bench init` | Docker VM без пам'яті | Перевірити `.wslconfig`, перезапустити Docker Desktop |
| `CRM Deal` не має поля `deal_owner` після оновлення CRM | Змінилася схема CRM | Оновити `OWNER_FIELD` і `ACTIVITY_REF_FIELDS` у `permissions.py` |

## Перевірка назв полів (CRM v16)

- `CRM Deal` / `CRM Lead`: `deal_owner` / `lead_owner`
- `FCRM Note`, `CRM Call Log`, `CRM Task`: `reference_doctype`, `reference_docname`
- `Communication`: `reference_doctype`, `reference_name`

## Тести

```
bench --site frontend set-config allow_tests true
bench --site frontend run-tests --app sas_sales_access
```

Файл: `sas_sales_access/tests/test_permissions.py`, 8 тестів. Покривають: видимість угод, лідів
і нотаток; прямий доступ; таймлайн CRM для чужої угоди (`get_activities`) відхиляється;
передача угоди через призначення; адміністратор бачить усе.

## Карта файлів

| Файл | Призначення |
|---|---|
| `sas_sales_access/hooks.py` | Реєстрація застосунку, залежності, хуки дозволів і подій |
| `sas_sales_access/permissions.py` | Правила видимості для менеджерів |
| `sas_sales_access/handlers.py` | Синхронізація DocShare з власником і призначеннями |
| `sas_sales_access/install.py` | Створення ролі при install і migrate |
| `sas_sales_access/patches.txt` | Міграції даних (один раз) |
| `sas_sales_access/tests/test_permissions.py` | Інтеграційні тести |
| `deploy/apps.json.example` | Приклад списку застосунків для збірки |

## Обмеження

- Листи (`Communication`) додатково фільтрує Frappe за email-акаунтами користувача. Менеджер без
  прив'язаного email-акаунту може не бачити листів узагалі. Це не перевірено на живих даних.
- Імпорт клієнтської бази з Google Sheets з автоматичним призначенням угод менеджерам не реалізований.
- Роль призначається вручну.
