# sas_sales_access

Застосунок для ERPNext v16: база клієнтів, призначення менеджерам і воркфлов обдзвону.
Клієнт один на всіх (Customer). Персональні дані обдзвону — на рядку «клієнт–менеджер»
(Customer.managers → DocType `Customer Manager`), тому менеджер бачить тільки свої.

**Статус:** версія 0.1.0. CRM Frappe не використовується (видалено). Тести:
`bench --site frontend run-tests --app sas_sales_access`.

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
| Додати менеджера | Users → створити користувача → роль `SAS Sales Manager` (+ `Sales User`) |
| Призначити клієнта | Картка Customer → «Менеджери клієнта» (тільки System Manager) |

## Оновлення коду

Код змінюється через образ, а не в контейнері:

1. Внести зміни в `sas_sales_access`, закомітити, запушити в `master`.
2. Перезібрати образ (див. «Збірка образу» нижче).
3. Змінити `image:` у `pwd.yml` на новий тег (зараз `sas-erp:0.1.15`) і виконати `up -d`.
4. Виконати `bench --site frontend migrate` (запускає `after_migrate` і patches).
5. Перевірити тестами: `bench --site frontend run-tests --app sas_sales_access`.

Для швидкої перевірки без збірки образу: `docker cp` пакета в `apps/sas_sales_access/sas_sales_access/`,
потім `migrate`, `build --app sas_sales_access` і `clear-cache`. Це не замінює збірку образу.

## Збірка образу

Потрібен `apps.json` з усіма застосунками. Шаблон: `..\build\apps.json.template`
(у ньому є поле для токена). Файл з токеном не комітити.

Приватний репозиторій потребує токена (fine-grained, read-only на `sas_sales_access`).
Альтернатива: тимчасово зробити репозиторій публічним на час збірки.

```powershell
cd "D:\Розробка SAS\crm\frappe_docker"
# Рекомендується: CACHE_BUST інвалідує лише шар встановлення застосунків (~4–5 хв)
docker build --build-arg CACHE_BUST=$(Get-Date -UFormat %s) --build-arg=FRAPPE_PATH=https://github.com/frappe/frappe --build-arg=FRAPPE_BRANCH=version-16 --secret=id=apps_json,src="D:\Розробка SAS\crm\build\apps.json" --tag=sas-erp:0.1.15 --file=images/custom/Containerfile .
```

**Важливо:** не використовуйте `--no-cache-filter=builder` — він перевиконує `bench init`,
але не інвалідує `COPY --from=builder` у етапі `backend`: образ виходив зі старим кодом застосунків
(перевірено 2026-12-11). Повний `--no-cache` теж працює, але займає значно більше часу.
Після збірки завжди перевіряйте: `docker run --rm --entrypoint bash sas-erp:<tag> -c "md5sum /home/frappe/frappe-bench/apps/sas_sales_access/sas_sales_access/api.py"` і порівнюйте з `git hash-object`/md5 локального файлу.

Збірка займає ~3–4 хвилини з кешем, більше без нього. Потрібна пам'ять: у `%USERPROFILE%\.wslconfig`
задано `memory=12GB`, `processors=8` (без цього збірка падала з `EOF`).

## Перенос на VPS

Той самий образ запускається на VPS: встановити Docker, скопіювати `pwd.yml` (без секретів)
і виконати `up -d`. Дані сайту лежать у томах `sites` і `db-data`. Бекап:
`bench --site frontend backup --with-files`. Сайт треба відновлювати з бекапу, а не створювати заново.

## Модель і видимість

- **Клієнт** (`Customer`) — спільний. Менеджер бачить клієнта, якщо його email є в «Менеджери клієнта»
  (`customer_assignment.py`). Призначати може тільки System Manager.
- **Персональні дані** — рядок `Customer Manager` (одна строка на пару клієнт–менеджер): Customer Journey,
  воронка, конкурент, дата наступного дзвінка (завдання), останній контакт, причина зняття, кластер тощо.
  Поля описано в `install.py` (`CUSTOMER_MANAGER_CUSTOM_FIELDS`).
- **Історія дзвінків** — `SAS Call Log Entry`. Менеджер бачить тільки свої записи, адмін — усі
  (`call_workflow.py`, `hooks.py`).
- **Воркфлов** (`call_workflow.py`): `record_call` (дзвінок), `release_from_calls` (зняття з продзвону
  А/Б/В), `review_uv` (погодження УВ адміном). Прямі правки статусів зняття менеджером відсікає
  `CustomerManager.validate`.
- **Звіти:** «Продзвін» (черга, менеджер бачить свої рядки), «УВ-черга» (тільки адмін).
- Адміністратор і `System Manager` обмежень не мають.

## Усунення несправностей

| Симптом | Причина | Що зробити |
|---|---|---|
| Менеджер бачить чужого клієнта | Не застосовано хуки або нема рядка | Перевірити `sites/apps.txt` (має містити `sas_sales_access`), `clear-cache` |
| `bench` падає з `No module named 'X'` | У `sites/apps.txt` є застосунок, якого немає в `apps/` | Прибрати рядок з `sites/apps.txt` (бекап перед змінами) |
| Тести падають з «unexpectedly found» | Залишки даних з попередніх прогонів | Видалити тестові записи `sas-test-*` і `SAS Test *` |
| Збірка падає з `EOF` на кроці `bench init` | Docker VM без пам'яті | Перевірити `.wslconfig`, перезапустити Docker Desktop |

## Тести

```
bench --site frontend set-config allow_tests true
bench --site frontend run-tests --app sas_sales_access
```

- `tests/test_customer_assignment.py` — призначення менеджерів і видимість клієнта.
- `tests/test_call_workflow.py` — дзвінок, зняття, УВ, валідація рядка, кластер, черга, видимість історії, звіти.
- `tests/test_contact_birthday.py` — день народження на контакті.
- `tests/test_sheets_job.py` — фонова синхронізація Google-таблиць (TZ-05): старт задачі, конкурентність, статуси, помилки.

## Карта файлів

Пакет `sas_sales_access/` (у репозиторії — `sas_sales_access/sas_sales_access/`):

| Файл | Призначення |
|---|---|
| `hooks.py` | Реєстрація, хуки дозволів, `doctype_js` для картки клієнта |
| `install.py` | Поля Customer, Customer Manager, Contact; ролі, групи, сфери (після install і migrate) |
| `dictionaries.py` | Словники обдзвону (значення з `docs/reference/dictionaries.md`) |
| `customer_assignment.py` | Призначення менеджерів, фільтр списку і доступ до картки |
| `call_workflow.py` | Воркфлов обдзвону, кластер, черга, права на історію, довідники для форм |
| `brain_sheets_import.py`, `sheets_export.py`, `name_parser.py` | Обмін з Google-таблицями BRAIN (див. TZ-02) |
| `api.py` | Whitelisted-методи: синхронні `import_sheets`/`export_sheets`/`export_ids` (CLI/тести) і фонові `start_sheets_job`/`get_sheets_job_status`/`run_sheets_job` (TZ-05, черга `long`; режими `import`/`export`/`export_ids`) |
| `patches.txt`, `patches/v0_1/` | Одноразові міграції даних |
| `sas_sales_access/doctype/` | `Customer Manager` (рядок менеджера), `Customer Sphere`, `Sphere Of Activity`, `SAS Call Log Entry`, `SAS Column Settings` + `SAS Column Setting`, `SAS Sheets Sync Job` (стан фонової задачі імпорту/експорту, TZ-05) |
| `sas_sales_access/report/` | Звіти «Продзвін» і «УВ-черга» |
| `public/js/customer.js` | Кнопки обдзвону в картці клієнта |
| `deploy/apps.json.example` | Приклад списку застосунків для збірки |

## Обмеження

- Міграція персональних даних з таблиць менеджерів (M1–M8, TZ-01 §7) ще не реалізована.
- Інлайн-редагування «завдання» і «конкурент» у звіті «Продзвін» ще не зроблено (TZ-01 T15).
- Вкладка «По менеджерах» у картці клієнта ще не зроблена (TZ-01 T18).
- Зони колонок (`SAS Column Settings`, TZ-01 T04): Single з таблицею `SAS Column Setting`. Зона визначає `target` (Спільна → Customer, Персональна → Customer Manager). Зміна зони заповненої колонки блокується (`column_settings.py`). Доступ — тільки System Manager. Тести: `tests/test_column_settings.py`.
- Імпорт з Google Sheets створює рядки `Customer Manager` лише з призначенням (персональні поля порожні). Перенос персональних значень з таблиць — окрема міграція (див. вище).
