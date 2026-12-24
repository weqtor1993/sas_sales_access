"""Словники обдзвону. Джерело значень — docs/reference/dictionaries.md (Migration Oktools.md).

Значення пишуться точно так, як у таблиці (регістр і пробіли): формула кластера порівнює рядки точно.
Зміна будь-якого значення — рішення власника і запис у журналі.
"""

# ---- §1 Customer Journey (поле Customer Manager.customer_journey) ----
CJ_COLD_START = ["0.1", "0.2", "0.5", "0.9", "розсилка"]
CJ_BOUGHT = ["1", "2", "6", "12", "1 (розсилка)"]
CJ_LOST_BOUGHT = ["-1", "-6", "-12", "-1 недоступний", "-1 закрилися"]
CJ_NOT_BOUGHT_RELEASE = ["УВ", "0", "закрилися", "недоступний", "міський", "війна"]

CUSTOMER_JOURNEY_VALUES = CJ_COLD_START + CJ_BOUGHT + CJ_LOST_BOUGHT + CJ_NOT_BOUGHT_RELEASE

# Статуси, які не можна поставити напряму (тільки через форму зняття або погодження адміна) — TZ-01 §2.2.
CJ_DIRECT_FORBIDDEN = ["УВ", "0", "закрилися", "недоступний", "міський", "війна", "розсилка"]

# Виключаються з черги дзвінків — TZ-01 §4.1.
CJ_EXCLUDED_FROM_QUEUE = [
    "УВ", "0", "закрилися", "недоступний", "міський", "війна", "розсилка",
    "1 (розсилка)", "-1 закрилися", "-1 недоступний",
]

# Архівні для формули кластера (TZ-01 §5.1, пункт 5; «-1 недоступний» — Q-05 підтверджено).
CJ_ARCHIVE_FOR_CLUSTER = [
    "закрилися", "недоступний", "міський", "війна", "розсилка", "1 (розсилка)", "-1 закрилися", "-1 недоступний",
]

# Значення, які менеджер може поставити вручну, хоч і входять до «архівних» (-1 недоступний — TZ-01 §4.4).
CJ_MANUAL_ONLY = ["-1 недоступний"]

# Куди повертає адмін при погодженні «Повернути в продзвін» (група «Холодний старт», TZ-01 §4.5).
CJ_RETURN_TO_QUEUE = ["0.1", "0.2", "0.5", "0.9"]

# ---- §2 Воронка (поле Customer Manager.funnel_stage) ----
FUNNEL_AUTO_BY_CJ = {"1": "проба", "2": "клієнт", "6": "лояльний клієнт", "12": "лояльний клієнт"}
FUNNEL_MANUAL = [
    "визначення ЦА", "презентація", "конкурент", "офер", "підбір товару", "озвучення ціни", "заперечення",
]
FUNNEL_VALUES = FUNNEL_MANUAL + ["проба", "клієнт", "лояльний клієнт"]

# ---- §3 Конкурент (залежить від сфери) ----
# Ключі — логічні назви сфер. Відповідність значень Customer.sphere — SPHERE_TO_COMPETITOR_GROUP.
COMPETITORS_BY_GROUP = {
    "первинна обробка дерева": [
        "wood mizer", "fenes", "armoth", "koronet", "greatool", "forteh", "lenker", "freud",
    ],
    "вторинна обробка дерева": [
        "cmt", "камʼянець", "лойко", "лейц", "вальтер", "іберус", "глобус", "лізар",
    ],
    "електроінструмент": ["макіта", "бош"],
}
SPHERE_TO_COMPETITOR_GROUP = {
    "деревообробка: первинна": "первинна обробка дерева",
    "деревообробка: вторинна": "вторинна обробка дерева",
    "електроінструмент": "електроінструмент",
}
COMPETITOR_VALUES = sorted({c for group in COMPETITORS_BY_GROUP.values() for c in group})

# ---- §4 Причини зняття (поле Customer Manager.removal_reason) — плоский список, затверджено 2026-12-10 ----
REMOVAL_REASONS = [
    "ціна", "комфорт", "якість", "прив'язаний до постачальника", "тимчасово не працюють", "діллери",
    "беруть на пряму", "пдв", "невідомо", "війна", "не вийшли на лпр", "домашні потреби",
    "сайт - кредит", "сайт - терміни", "сайт - комфорт", "сайт - ціна", "сайт - наявність (наша)",
    "сайт - наявність (постачальник)", "сайт - наявність (клієнт)",
]

# ---- §5 Результат дзвінка (SAS Call Log Entry.result) ----
RESULT_TALK = "розмова"
RESULT_NO_ANSWER = "НБ"
RESULT_OUT_OF_ZONE = "поза зоною"
RESULT_HANG_UP = "збив"
RESULT_OTHER = "інше"
CALL_RESULTS = [RESULT_TALK, RESULT_NO_ANSWER, RESULT_OUT_OF_ZONE, RESULT_HANG_UP, RESULT_OTHER]
# Результати, які створюються швидкими кнопками без тексту (TZ-01 §6.4).
QUICK_RESULTS = [RESULT_NO_ANSWER, RESULT_OUT_OF_ZONE, RESULT_HANG_UP]

# ---- §6 Кластери (обчислюються) ----
CLUSTER_ACTIVE = "1-активний"
CLUSTER_RISK = "2-ризик"
CLUSTER_LOST = "3-втрачений"
CLUSTER_POTENTIAL = "4-потенційний"
CLUSTER_NEW = "5-в розробці"
CLUSTER_SLEEPING = "6-лежачий"
CLUSTER_ARCHIVE = "архівний"
CLUSTER_VALUES = [
    CLUSTER_ACTIVE, CLUSTER_RISK, CLUSTER_LOST, CLUSTER_POTENTIAL, CLUSTER_NEW, CLUSTER_SLEEPING, CLUSTER_ARCHIVE,
]

# ---- §7 Тип клієнта (поле Customer Manager.client_type) ----
CLIENT_TYPE_VALUES = ["B2B", "B2B+"]

# ---- §11 Замовлення: ФОПи, оплата, документи, чеки (TZ-07 R-43, T3.5–T3.6) ----
BUYER_TYPE_FO = "ФО"
BUYER_TYPE_FOP = "ФОП"
BUYER_TYPES = [BUYER_TYPE_FO, BUYER_TYPE_FOP]

# Код запису «💰» у довіднику SAS FOP (без емодзі в ключі; на екрані — назва «💰 Готівка»).
FOP_CASH_CODE = "ГОТІВКА"
FOP_REAL_CODES = ["КЮІ", "КОЕ", "РГБ"]

PAY_COD = "накладний платіж"
PAY_CARD_KEY = "картка-ключ"
PAY_CARD_CASH = "картка готівка"
PAY_PP = "ПП"
PAY_VAT = "ПДВ"
PAY_VAT_OMIKS = "ПДВ Омікс"
PAY_VAT_ALLTECH = "ПДВ Аллтех"
PAY_OFFICE = "офіс"
PAYMENT_METHODS = [
    PAY_COD, PAY_CARD_KEY, PAY_CARD_CASH, PAY_PP, PAY_VAT, PAY_VAT_OMIKS, PAY_VAT_ALLTECH, PAY_OFFICE,
]
PAYMENT_METHODS_VAT = [PAY_VAT, PAY_VAT_OMIKS, PAY_VAT_ALLTECH]
# Способи, що вимагають «💰» (готівка) і реального ФОПа.
PAYMENT_METHODS_CASH_FOP = [PAY_CARD_CASH, PAY_OFFICE]
PAYMENT_METHODS_REAL_FOP = [PAY_COD, PAY_CARD_KEY, PAY_PP]

PAY_STATUS_UNPAID = "не оплачено"
PAY_STATUS_ADVANCE = "передоплата"
PAY_STATUS_PAID = "оплачено"
PAY_STATUS_RESOLVE = "вирішити"
PAY_STATUS_WRITTEN_OFF = "роздірібанили"
PAY_STATUS_WARRANTY = "по гарантії"
PAYMENT_STATUSES = [
    PAY_STATUS_UNPAID, PAY_STATUS_ADVANCE, PAY_STATUS_PAID, PAY_STATUS_RESOLVE,
    PAY_STATUS_WRITTEN_OFF, PAY_STATUS_WARRANTY,
]

DELIVERY_STATUSES = [
    "в роботі", "склад", "очікує посилки", "в дорозі", "прибуло", "виконано",
    "повернуто", "здати", "скасовано", "відмова",
]

DOCS_NOT_NEEDED = "не потрібні"
DOCS_REQUEST = "запит"
DOCS_ISSUED = "виписано"
DOCS_SENT = "надіслано"
DOCS_SIGNED = "підписано"
DOCS_STATUSES = [DOCS_NOT_NEEDED, DOCS_REQUEST, DOCS_ISSUED, DOCS_SENT, DOCS_SIGNED]

RECEIPT_NOT_NEEDED = "не потрібен"
RECEIPT_REQUIRED = "потрібен"
RECEIPT_DEFERRED = "відкладено"
RECEIPT_DONE = "проведено"
RECEIPT_FAILED = "не проведено"
RECEIPT_STATUSES = [RECEIPT_NOT_NEEDED, RECEIPT_REQUIRED, RECEIPT_DEFERRED, RECEIPT_DONE, RECEIPT_FAILED]

# Перевізник (T4.1, блок B, рішення власника 2026-12-21): «Самовивіз» — для нього відділення і ТТН не потрібні.
CARRIER_NP = "Нова пошта"
CARRIER_UP = "Укрпошта"
CARRIER_PICKUP = "Самовивіз"
CARRIER_INTIME = "Інтайм"  # рішення власника 2026-12-24: окремий перевізник, як Нова пошта (адреси доставки, T5.3г)
CARRIERS = [CARRIER_NP, CARRIER_UP, CARRIER_INTIME, CARRIER_PICKUP]

# Спосіб доставки адреси (T5.3г, рішення власника 2026-12-24)
DELIVERY_BRANCH = "відділення-відділення"
DELIVERY_ADDRESS = "відділення-адреса"
DELIVERY_POSTOMAT = "відділення-поштомат"
DELIVERY_METHODS = [DELIVERY_BRANCH, DELIVERY_ADDRESS, DELIVERY_POSTOMAT]
