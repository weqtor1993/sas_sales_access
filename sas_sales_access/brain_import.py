"""Імпорт бази клієнтів з CSV-експорту Brain у ERPNext Customer.

Правила (див. Migration Oktools.md, журнал рішень):
- Картка клієнта унікальна за телефоном. Рядки зі спільним номером зводяться в одну картку.
- Усі Brain ID клієнта зберігаються в Customer.brain_ids. ID — ідентифікатор картки.
- Сфера рядка стає тегом Customer (тег = напрямок). «деревообробка: 1+2» дає теги
  обох напрямків плюс власний тег.
- Рядки «Пропущений лід» і рядки без жодного коректного телефону не імпортуються,
  а потрапляють у звіт.
- Ідемпотентно: якщо Brain ID або телефон уже є в системі, існуюча картка оновлюється,
  нова не створюється.

Запуск (за замовчуванням dry-run: все виконується і відкочується, звіт пишеться):
    bench --site frontend execute sas_sales_access.brain_import.run \
        --kwargs '{"path": "/home/frappe/frappe-bench/sites/brain/clients.csv", "dry_run": true}'
Справжній імпорт: dry_run=false.
"""

import csv
import json
import re
from collections import Counter, defaultdict

import frappe
from frappe.desk.doctype.tag.tag import add_tag

TERRITORY = "Ukraine"
MAX_NAME_LEN = 120
GROUP_COMPANY = "Commercial"
GROUP_PERSON = "Individual"

# Сфера → додаткові теги. «1+2» означає клієнтів обох напрямків деревообробки.
EXTRA_TAGS = {
    "деревообробка: 1+2": ["деревообробка: первинна", "деревообробка: вторинна"],
}

COMPANY_WORDS = {
    "ТОВ", "ПРАТ", "ТДВ", "ПАТ", "АТ", "ПП", "ДП", "КП", "ТОВАРИСТВО",
    "ФІРМА", "КОМПАНІЯ", "ЗАВОД", "LTD",
}

# Латиниця, що виглядає як кирилиця. Застосовується лише до слів, де є і та, і та мова.
LAT2CYR = str.maketrans({
    "A": "А", "a": "а", "B": "В", "C": "С", "c": "с", "E": "Е", "e": "е",
    "H": "Н", "I": "І", "i": "і", "K": "К", "M": "М", "O": "О", "o": "о",
    "P": "Р", "p": "р", "T": "Т", "X": "Х", "x": "х", "Y": "У", "y": "у",
})
HAS_CYR = re.compile("[а-яА-ЯіїєґІЇЄҐ]")
HAS_LAT = re.compile("[A-Za-z]")

PHONE_CHUNK = re.compile(r"\d[\d\s\-()+]*\d")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PLACEHOLDER_PREFIX = "пропущений"


def clean_name(raw):
    s = re.sub(r"\s+", " ", raw or "").strip()
    s = re.sub(r'"\s+', '"', s)  # `" ГОСЦЕНТР"` → `"ГОСЦЕНТР"`
    out = []
    for tok in s.split(" "):
        if HAS_CYR.search(tok) and HAS_LAT.search(tok):
            tok = tok.translate(LAT2CYR)
        out.append(tok)
    return " ".join(out)


def is_company(name):
    words = re.findall(r"[^\W\d_]+", name)
    return any(w.upper() in COMPANY_WORDS or w.upper().endswith("КОМБІНАТ") for w in words)


def phone_candidates(cell):
    """Усі фрагменти з цифрами в комірці. Розділювачі: перенос, крапка з комою, кома, слеш."""
    out = []
    for piece in re.split(r"[\n;,/]+", cell or ""):
        for chunk in PHONE_CHUNK.findall(piece):
            out.append(re.sub(r"\D", "", chunk))
    return out


def to_phones(digits):
    """Повертає список коректних номерів у форматі +380XXXXXXXXX або None, якщо не розпізнано."""
    if re.fullmatch(r"380\d{9}", digits):
        return ["+" + digits]
    if re.fullmatch(r"0\d{9}", digits):  # локальний запис 0XXXXXXXXX
        return ["+380" + digits[1:]]
    if re.fullmatch(r"380\d{9}380\d{9}", digits):  # два номери склеєні без роздільника
        return ["+" + digits[:12], "+" + digits[12:]]
    return None


def parse_row(row):
    phones, bad = [], []
    for d in phone_candidates(row["Телефон"]):
        conv = to_phones(d)
        if conv:
            phones.extend(conv)
        else:
            bad.append(d)
    phones = list(dict.fromkeys(phones))

    email = None
    for src in (row["email"], row["Телефон"]):
        m = EMAIL_RE.search(src or "")
        if m:
            email = m.group(0).lower()
            break

    sphere = (row["сфера"] or "").strip()
    tags = []
    if sphere:
        tags = [sphere] + EXTRA_TAGS.get(sphere, [])
    return {
        "id": row["ID"].strip(),
        "name": clean_name(row["ПІБ"]),
        "phones": phones,
        "bad_phones": bad,
        "raw_phone": (row["Телефон"] or "").strip(),
        "email": email,
        "tags": list(dict.fromkeys(tags)),
        "sphere": sphere,
        "placeholder": (row["ПІБ"] or "").strip().lower().startswith(PLACEHOLDER_PREFIX),
    }


def load_rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def build_clusters(parsed):
    """Групує рядки з спільним телефоном (union-find по телефонах)."""
    parent = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i, r in enumerate(parsed):
        node = ("row", i)
        parent.setdefault(node, node)
        for p in r["phones"]:
            pn = ("ph", p)
            parent.setdefault(pn, pn)
            union(node, pn)

    groups = defaultdict(list)
    for i in range(len(parsed)):
        groups[find(("row", i))].append(i)
    return list(groups.values())


def existing_index():
    """Індекси існуючих Customer: по Brain ID і по телефону (mobile_no + extra_phones)."""
    by_id, by_phone = {}, {}
    for c in frappe.get_all("Customer", fields=["name", "mobile_no", "extra_phones", "brain_ids"]):
        for bid in (c.brain_ids or "").split(";"):
            if bid.strip():
                by_id.setdefault(bid.strip(), c.name)
        for p in [c.mobile_no] + (c.extra_phones or "").replace(",", ";").split(";"):
            digits = re.sub(r"\D", "", p or "")
            if digits:
                by_phone.setdefault(digits, c.name)
    return by_id, by_phone


def _digits(phone):
    return re.sub(r"\D", "", phone)


def run(path, dry_run=True, report_path=None):
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"
    report_path = report_path or "/home/frappe/frappe-bench/sites/brain_import_report.json"

    rows = load_rows(path)
    parsed = [parse_row(r) for r in rows]

    report = {
        "dry_run": dry_run,
        "source_rows": len(parsed),
        "skipped_placeholder": 0,
        "skipped_no_phone": [],
        "bad_phone_values": [],
        "clusters": 0,
        "clusters_multi_row": 0,
        "clusters_multi_id": 0,
        "largest_clusters": [],
        "name_conflicts": [],
        "created": 0,
        "updated": 0,
        "tags_applied": Counter(),
        "errors": [],
    }

    usable = []
    for r in parsed:
        if r["placeholder"]:
            report["skipped_placeholder"] += 1
            continue
        if r["bad_phones"]:
            report["bad_phone_values"].append({"id": r["id"], "bad": r["bad_phones"]})
        if not r["phones"]:
            # Без коректного телефону картка не зводиться з іншими (ключ — телефон),
            # імпортуємо окремо за ID, сирий телефон — у «Додаткові телефони» для ручного виправлення.
            report["skipped_no_phone"].append({"id": r["id"], "name": r["name"], "raw": r["raw_phone"]})
        usable.append(r)

    clusters = build_clusters(usable)
    report["clusters"] = len(clusters)
    by_size = sorted(clusters, key=len, reverse=True)
    report["clusters_multi_row"] = sum(1 for c in clusters if len(c) > 1)
    report["largest_clusters"] = [
        {"rows": len(c), "ids": [usable[i]["id"] for i in c][:20], "names": [usable[i]["name"] for i in c][:5]}
        for c in by_size[:5]
    ]

    by_id, by_phone = existing_index()
    # frappe.flags.in_import НЕ ставимо: ERPNext через нього вимикає суфікс «- 2» для
    # однакових імен, і вставки падають на першому ключі (name = customer_name).
    report["truncated_names"] = []

    for n, idxs in enumerate(clusters, 1):
        members = [usable[i] for i in idxs]
        ids = list(dict.fromkeys(m["id"] for m in members))
        phones = list(dict.fromkeys(p for m in members for p in m["phones"]))
        raw_phones = list(dict.fromkeys(m["raw_phone"] for m in members if m["raw_phone"]))
        tags = list(dict.fromkeys(t for m in members for t in m["tags"]))
        names = list(dict.fromkeys(m["name"] for m in members if m["name"]))
        if len(ids) > 1:
            report["clusters_multi_id"] += 1
        if len(names) > 1:
            report["name_conflicts"].append({"ids": ids, "names": names})
        email = next((m["email"] for m in members if m["email"]), None)
        name = names[0] if names else members[0]["id"]
        # name (ключ документа) обмежений 140 символами; з запасом на суфікс «- N».
        if len(name) > MAX_NAME_LEN:
            report["truncated_names"].append({"ids": ids, "name": name})
            name = name[:MAX_NAME_LEN].rstrip()

        match = None
        for bid in ids:
            if bid in by_id:
                match = by_id[bid]
                break
        if not match:
            for p in phones:
                if _digits(p) in by_phone:
                    match = by_phone[_digits(p)]
                    break

        savepoint = f"brain_{n}"
        try:
            frappe.db.savepoint(savepoint)
            if match:
                doc = frappe.get_doc("Customer", match)
                old_ids = [x.strip() for x in (doc.brain_ids or "").split(";") if x.strip()]
                merged = list(dict.fromkeys(old_ids + ids))
                doc.db_set("brain_ids", "; ".join(merged), update_modified=False)
                report["updated"] += 1
            else:
                ctype = "Company" if is_company(name) else "Individual"
                doc = frappe.get_doc({
                    "doctype": "Customer",
                    "customer_name": name,
                    "customer_type": ctype,
                    "customer_group": GROUP_COMPANY if ctype == "Company" else GROUP_PERSON,
                    "territory": TERRITORY,
                    "extra_phones": (
                        "; ".join(phones[1:]) if phones else " | ".join(raw_phones)
                    ) or None,
                    "brain_ids": "; ".join(ids),
                })
                doc.insert(ignore_permissions=True)
                # mobile_no/email_id пишемо після insert: якщо задати їх при insert, ERPNext
                # створює Contact з іменем «ПІБ-назва», яке перевищує 140 символів.
                doc.db_set("mobile_no", phones[0] if phones else None, update_modified=False)
                doc.db_set("email_id", email, update_modified=False)
                report["created"] += 1
                for bid in ids:
                    by_id[bid] = doc.name
                for p in phones:
                    by_phone[_digits(p)] = doc.name

            for tag in tags:
                add_tag(tag, "Customer", doc.name)
                report["tags_applied"][tag] += 1
        except Exception as e:
            frappe.db.rollback(save_point=savepoint)
            report["errors"].append({"ids": ids, "error": str(e)[:300]})
            continue

        if not dry_run and n % 500 == 0:
            frappe.db.commit()

    report["tags_applied"] = dict(report["tags_applied"])

    if dry_run:
        frappe.db.rollback()
    else:
        frappe.db.commit()

    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    summary = {k: v for k, v in report.items() if not isinstance(v, (list, dict))}
    summary["bad_phone_rows"] = len(report["bad_phone_values"])
    summary["skipped_no_phone"] = len(report["skipped_no_phone"])
    summary["name_conflicts"] = len(report["name_conflicts"])
    summary["errors"] = len(report["errors"])
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print("report:", report_path)
    return summary
