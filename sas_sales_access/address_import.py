"""Імпорт адрес доставки з листа «адреса доставки» в ERP: Address + Contact (TZ-07, T5.3г).

Рішення власника (2026-12-24):
- Адреса — стандартний `Address` (тип Shipping, прив'язка до Customer) з власними полями `sas_carrier`, `sas_delivery_method`,
  `sas_branch_number`, `sas_recipient`, `sas_check_note`, `sas_source_key` (див. install.ADDRESS_CUSTOM_FIELDS).
- Одержувач — стандартний `Contact` клієнта. Головна цінність — номер телефону, тому ДУБЛІВ ПО ОДНОМУ НОМЕРУ НЕ СТВОРЮЄМО:
  збігся номер → беремо наявний контакт і лишаємо «адекватніше» ім'я (автоматично); збіглося ім'я, номер новий → додаємо номер
  до наявного контакта; нічого не збіглося → новий контакт.
- Основна адреса клієнта = перший рядок його ID у листі (так працює VLOOKUP у «Замовлення»).
- Юридичні дані (назва, ЄДРПОУ, адреса для документів) — окремий крок, тут не імпортуються.

Запуск (dry-run за замовчуванням, повторний запуск не створює дублів — ключ `sas_source_key`):
    bench --site frontend execute sas_sales_access.address_import.import_addresses \
        --kwargs "{'sheet_id': '<id таблиці>', 'limit': 10, 'dry_run': False, 'report_path': '/tmp/addr_report.json'}"
Інструкція — docs/reference/address-import.md.
"""

import hashlib
import json
import re
from collections import Counter, defaultdict

import frappe

from . import dictionaries as d
from .brain_import import phone_candidates, to_phones

ADDRESS_SHEET = "адреса доставки"
ORG_RE = re.compile(r"(?<!\w)(тов|пп|фоп|прат|ат|дп|тзов|лтд|кфг|сфг|завод|господарство|сервіс|сервис|агро|фірма|компанія|магазин|база|цех|склад)(?!\w)|_", re.I)
PATRONYMIC_RE = re.compile(r"(ович|евич|йович|ьович|івна|ївна|овна|евна|ична|інічна)$", re.I)
SHEET_CARRIERS = {"нова пошта": d.CARRIER_NP, "укрпошта": d.CARRIER_UP, "інтайм": d.CARRIER_INTIME, "самовивіз": d.CARRIER_PICKUP}


# --- імена і телефони (чиста логіка) ------------------------------------------------------------------------------------

def phones_of(cell):
    """Номери з комірки у форматі +380XXXXXXXXX (некоректні відкидаються)."""
    out = []
    for digits in phone_candidates(str(cell or "")):
        for p in to_phones(digits) or []:
            if p not in out:
                out.append(p)
    return out


def p9(phone):
    digits = re.sub(r"\D", "", str(phone or ""))
    return digits[-9:]


def name_words(text):
    """Слова імені без дужок і розділових знаків."""
    text = re.sub(r"\(.*?\)", " ", str(text or ""))
    return [w for w in re.split(r"[\s_,;]+", text.strip()) if w]


def name_score(text):
    """Наскільки текст схожий на адекватне ПІБ: прізвище + ім'я + по батькові, без сміття. Більше — краще."""
    text = str(text or "").strip()
    words = name_words(text)
    if not words:
        return -100
    score = min(len(words), 3) * 10
    if len(words) >= 3 and any(PATRONYMIC_RE.search(w) for w in words[1:]):  # порядок слів може бути будь-який («Тарас Іванович Коваль»)
        score += 5
    elif len(words) == 2 and PATRONYMIC_RE.search(words[1]):
        score += 2
    if len(words) > 3:
        score -= 5 * (len(words) - 3)
    if re.search(r"\d|\(|_", text):
        score -= 20
    if ORG_RE.search(text):
        score -= 30
    score += sum(1 for w in words if w[:1].isupper() and not w[1:].isupper()) - sum(1 for w in words if w[:1].islower())
    return score


def split_pib(text):
    """Ім'я з таблиці → first_name / middle_name / last_name (окремо прізвище, ім'я, по батькові — це потрібно API Нової пошти).

    Порядок у таблиці — «Прізвище Ім'я По батькові»; по батькові розпізнається за закінченням, тому «Юрій Вікторович»
    (без прізвища) дає ім'я + по батькові, а не прізвище + ім'я; «Тарас Іванович Коваль» теж розбирається правильно.
    """
    words = [w[:1].upper() + w[1:] if w.islower() else w for w in name_words(text)]
    empty = {"first_name": "", "middle_name": "", "last_name": ""}
    if not words:
        return empty
    pat = next((i for i, w in enumerate(words) if i >= 1 and PATRONYMIC_RE.search(w)), None)
    if len(words) >= 3 and (pat is None or pat == 2):
        return {"first_name": words[1], "middle_name": " ".join(words[2:]), "last_name": words[0]}
    if pat is not None:
        rest = [w for i, w in enumerate(words) if i != pat]
        if len(rest) == 1:  # прізвища в таблиці немає
            return {"first_name": rest[0], "middle_name": words[pat], "last_name": ""}
        if pat == 1:  # «Ім'я По батькові Прізвище»
            return {"first_name": rest[0], "middle_name": words[pat], "last_name": rest[1]}
        return {"first_name": rest[1], "middle_name": words[pat], "last_name": rest[0]}
    if len(words) == 1:
        return {**empty, "first_name": words[0]}
    return {**empty, "first_name": words[1], "last_name": words[0]}


PH_FIRST, PH_MIDDLE, PH_LAST = "Ім'я", "По батькові", "Прізвище"
PLACEHOLDERS = {PH_FIRST, PH_MIDDLE, PH_LAST}


def real(v):
    """Значення поля імені без заглушки (заглушка = «невідомо»)."""
    v = str(v or "").strip()
    return "" if v in PLACEHOLDERS else v


def with_placeholders(f):
    """Порожні прізвище/ім'я/по батькові → заглушки (рішення власника 2026-12-24: пошти не приймають порожні значення)."""
    return {"first_name": real(f.get("first_name")) or PH_FIRST, "middle_name": real(f.get("middle_name")) or PH_MIDDLE,
            "last_name": real(f.get("last_name")) or PH_LAST}


def contact_full(c):
    return " ".join(x for x in (real(c.get("first")), real(c.get("middle")), real(c.get("last"))) if x)


def same_person(words_a, words_b):
    a, b = {w.lower() for w in words_a}, {w.lower() for w in words_b}
    if not a or not b:
        return False
    common = len(a & b)
    return common >= 2 or (common >= 1 and common == min(len(a), len(b)) and min(len(a), len(b)) == 1)


def _rename_plan(cur, table_name):
    """Нові поля імені контакта або None. Рішення власника 2026-12-24: контакт має мати окремо прізвище, ім'я, по батькові
    (API Нової пошти); мітки в дужках і назви організацій у імені більше не потрібні. Лишається адекватніше ім'я; за рівності
    міняємо лише порядок/розподіл полів, якщо це ті самі слова."""
    tw = name_words(table_name)
    if not tw:
        return None
    cur_full = contact_full(cur)
    ts, cs = name_score(table_name), name_score(cur_full)
    target = split_pib(table_name)
    if ts > cs:
        return target
    # за рівності оцінок і тих самих слів нічого не міняємо: порядок слів у таблиці різний у різних рядках одного клієнта
    # («Філюк Петро» / «Петро Філюк»), перекладання полів туди-сюди нічого не виправляє; переплутані поля автоконтактів
    # ERPNext виправляє tidy_fields за назвою контакта
    return None


def decide_recipient(contacts, rec_name, rec_phones, customer_name=""):
    """Що робити з одержувачем. contacts: [{name, first, middle, last, phones:[…]}] контакти ЦЬОГО клієнта.

    Повертає {"action": reuse_phone | reuse_name | new | none, "contact": …, "add_phones": […], "rename": {…}|None, "new": {…}|None}.
    """
    words = name_words(rec_name)
    phones = list(rec_phones)
    have = lambda c: {p9(x) for x in c.get("phones", [])}  # noqa: E731
    by_phone = [c for c in contacts if phones and any(p9(p) in have(c) for p in phones)]
    pool, action = (by_phone, "reuse_phone") if by_phone else ([c for c in contacts if same_person(words, name_words(contact_full(c)))], "reuse_name")
    if pool:
        # серед кількох (ERPNext створює дублі контактів) — найадекватніше ім'я, за рівності — перший за порядком
        # за рівності — спершу «ID-n» (контакти імпорту клієнтів), а не автоконтакт ERPNext «ПІБ-ID»
        best = max(enumerate(pool), key=lambda t: (name_score(contact_full(t[1])), bool(re.fullmatch(r"\d+-\d+", t[1]["name"])), -t[0]))[1]
        add = [p for p in phones if p9(p) not in have(best)]
        rename = _rename_plan(best, rec_name)
        base = rename or {"first_name": real(best.get("first")), "middle_name": real(best.get("middle")), "last_name": real(best.get("last"))}
        final = with_placeholders(base)
        if final != {"first_name": best.get("first") or "", "middle_name": best.get("middle") or "", "last_name": best.get("last") or ""}:
            rename = final  # і заглушки для порожніх полів
        return {"action": action, "contact": best, "add_phones": add, "rename": rename, "new": None}
    if not words and not phones:
        return {"action": "none", "contact": None, "add_phones": [], "rename": None, "new": None}
    base = rec_name if words else customer_name
    return {"action": "new", "contact": None, "add_phones": [], "rename": None, "new": {**with_placeholders(split_pib(base)), "phones": phones}}


def pick_survivor(group):
    """Який контакт лишається: найадекватніше ім'я, потім «ID-n» (імпорт клієнтів), а не автоконтакт ERPNext «ПІБ-ID»."""
    return max(enumerate(group), key=lambda t: (name_score(contact_full(t[1])), bool(re.fullmatch(r"\d+-\d+", t[1]["name"])), -t[0]))[1]


def group_duplicates(contacts):
    """Групи дублів серед контактів ОДНОГО клієнта: спільний номер (останні 9 цифр) або однакові слова імені
    (для контактів без номера). Повертає [[contact, …], …] лише з групами > 1; контакти з `exclusive` False не зливаємо."""
    items = [c for c in contacts if c.get("exclusive", True)]
    parent = list(range(len(items)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    seen = {}
    for i, c in enumerate(items):
        for p in c.get("phones", []):
            k = p9(p)
            if k:
                union(i, seen.setdefault(k, i))
    names = {}
    for i, c in enumerate(items):
        key = frozenset(w.lower() for w in name_words(contact_full(c)))
        if key and not c.get("phones"):
            for j, o in enumerate(items):  # контакт без номера → до контакта з тими самими словами імені
                if j != i and frozenset(w.lower() for w in name_words(contact_full(o))) == key:
                    union(i, j)
                    break
    groups = defaultdict(list)
    for i, c in enumerate(items):
        groups[find(i)].append(c)
    return [g for g in groups.values() if len(g) > 1]


# --- адреса ------------------------------------------------------------------------------------------------------------

def address_values(row):
    """Поля Address з рядка листа. row — словник заголовок → значення. None, якщо немає місця (самовивіз без адреси)."""
    g = lambda k: str(row.get(k, "") or "").strip()  # noqa: E731
    city, state, county = g("населений пункт"), g("область"), g("район")
    if not city or not state:
        return None
    carrier = SHEET_CARRIERS.get(g("вибір пошти").lower(), d.CARRIER_NP)
    method, dept, street = g("спосіб доставки"), g("відділення"), g("адреса (вулиця)")
    branch = dept if re.fullmatch(r"\d+", dept) else ""
    if method == d.DELIVERY_ADDRESS:
        line1 = street or "Адресна доставка"
    elif method == d.DELIVERY_POSTOMAT:
        line1 = f"Поштомат №{branch}" if branch else "Поштомат"
    elif carrier == d.CARRIER_PICKUP:
        line1 = f"Самовивіз ({dept})" if dept else "Самовивіз"
    else:
        line1 = f"Відділення №{branch}" if branch else (f"Відділення ({dept})" if dept else "Відділення")
    key_src = "|".join(x.lower() for x in (g("ID клієнта"), city, county, state, carrier, method, branch or dept, street))
    note = "; ".join(x for x in (g("перевірка адреси") if g("перевірка адреси") not in ("", "ok") else "", g("коментар до адреси")) if x)
    return {
        "city": city, "county": county, "state": state, "carrier": carrier, "method": method, "branch": branch or "", "line1": line1,
        "title": f"{g('ID клієнта')} {city}" + (f" №{branch}" if branch else ""), "note": note,
        "key": hashlib.sha1(key_src.encode("utf-8")).hexdigest()[:16],
    }


# --- ERP ---------------------------------------------------------------------------------------------------------------

def _customer_contacts(cid):
    rows = frappe.db.sql(
        """select c.name, c.first_name, c.middle_name, c.last_name, c.note from `tabContact` c join `tabDynamic Link` dl on dl.parent = c.name
        where dl.parenttype = 'Contact' and dl.link_doctype = 'Customer' and dl.link_name = %s order by c.creation""", cid, as_dict=True)
    out = []
    for r in rows:
        phones = frappe.get_all("Contact Phone", filters={"parent": r.name}, pluck="phone")
        others = frappe.db.count("Dynamic Link", {"parenttype": "Contact", "parent": r.name, "link_name": ["!=", cid]})
        out.append({"name": r.name, "first": r.first_name, "middle": r.middle_name, "last": r.last_name, "phones": phones, "exclusive": not others, "note": r.note})
    return out


def _merge_group(group, backup, pending):
    """Дублі → у survivor: номери, пошти, день народження і примітки переносимо кодом (ядро дочірні таблиці не зливає),
    а перепризначення посилань і видалення дублів відкладаємо до `_flush_merges` (одним проходом на всіх — у ~10 разів швидше
    за rename_doc(merge=True) на кожну пару). Повертає назву survivor."""
    surv = pick_survivor(group)
    sdoc = frappe.get_doc("Contact", surv["name"])
    have_ph = {p9(x.phone) for x in sdoc.phone_nos}
    have_em = {(x.email_id or "").lower() for x in sdoc.email_ids}
    notes, changed = [], False
    for dup in group:
        if dup["name"] == surv["name"]:
            continue
        ddoc = frappe.get_doc("Contact", dup["name"])
        backup.append(ddoc.as_dict(convert_dates_to_str=True))
        for x in ddoc.phone_nos:
            if p9(x.phone) not in have_ph:
                sdoc.add_phone(x.phone, is_primary_phone=False, is_primary_mobile_no=False)
                have_ph.add(p9(x.phone))
                changed = True
        for x in ddoc.email_ids:
            if (x.email_id or "").lower() not in have_em:
                sdoc.add_email(x.email_id, is_primary=False)
                have_em.add((x.email_id or "").lower())
                changed = True
        if not sdoc.get("birthday") and ddoc.get("birthday"):
            sdoc.birthday = ddoc.birthday
            changed = True
        if ddoc.note and ddoc.note not in (sdoc.note or ""):
            notes.append(ddoc.note)
        pending.append((dup["name"], surv["name"]))
    if notes:
        sdoc.note = "\n".join(x for x in ([sdoc.note] if sdoc.note else []) + notes)
        changed = True
    if changed:
        sdoc.save(ignore_permissions=True)
    return surv["name"]


def _flush_merges(pending):
    """Перепризначає всі посилання на дублі (Link і Dynamic Link поля в усіх doctype) і видаляє дублі контактів."""
    from frappe.model.dynamic_links import get_dynamic_link_map
    from frappe.model.rename_doc import get_link_fields

    if not pending:
        return
    for i in range(0, len(pending), 400):
        chunk = pending[i:i + 400]
        olds = [o for o, _ in chunk]
        marks = ", ".join(["%s"] * len(olds))
        case = " ".join("when %s then %s" for _ in chunk)
        case_args = [x for pair in chunk for x in pair]
        targets = [(df["parent"], df["fieldname"], None) for df in get_link_fields("Contact") if not df.get("issingle")]
        targets += [(df.parent, df.fieldname, df.options) for df in get_dynamic_link_map().get("Contact", []) if not frappe.get_meta(df.parent).issingle]
        for parent, field, type_field in targets:
            if parent == "Contact" or not frappe.db.table_exists(parent):
                continue
            extra = f" and `{type_field}` = 'Contact'" if type_field else ""
            frappe.db.sql(f"update `tab{parent}` set `{field}` = case `{field}` {case} end where `{field}` in ({marks}){extra}", case_args + olds)
        for table, col, extra in (("Contact Phone", "parent", ""), ("Contact Email", "parent", ""), ("Dynamic Link", "parent", " and parenttype = 'Contact'"), ("Contact", "name", "")):
            frappe.db.sql(f"delete from `tab{table}` where `{col}` in ({marks}){extra}", olds)


def tidy_fields(cid, c):
    """Нові поля імені для контакта клієнта або None (ідемпотентно — рішення залежить від назви контакта, а не від поточних полів).

    Автоконтакти ERPNext («ПІБ-ID», без примітки імпорту): слова ПІБ у назві йдуть як «Прізвище Ім'я По батькові» —
    розкладаємо за правилами split_pib. Контакти імпорту (примітка T5.3г, назва «Ім'я По батькові Прізвище-ID»): лише
    виправляємо, якщо прізвище й ім'я помінялися місцями. Решті ставимо заглушки замість порожніх полів."""
    raw = {"first_name": c.get("first") or "", "middle_name": c.get("middle") or "", "last_name": c.get("last") or ""}
    base = {k: real(v) for k, v in raw.items()}
    if c["name"].endswith("-" + cid) and not re.fullmatch(r"\d+-\d+", c["name"]):
        text = c["name"][:-(len(cid) + 1)]
        if "T5.3г" in (c.get("note") or ""):
            f, m, l = raw["first_name"], raw["middle_name"], raw["last_name"]
            if " ".join(x for x in (f, m, l) if x) != text and " ".join(x for x in (l, m, f) if x) == text:
                base = {"first_name": l, "middle_name": m, "last_name": f}
        elif not re.search(r"\d", text):  # з цифрами — це мітка («ОЛХ 18.05»), а не ПІБ: поля лишаємо як є
            base = split_pib(" ".join(w for w in name_words(text) if w not in PLACEHOLDERS))
    final = with_placeholders(base)
    return final if final != raw else None


def _tidy_customer(cid, contacts, dry_run, backup):
    done = []
    for c in contacts:
        if not c.get("exclusive", True):
            continue
        new = tidy_fields(cid, c)
        if not new:
            continue
        done.append({"контакт": c["name"], "було": [c["first"], c["middle"], c["last"]], "стало": [new["first_name"], new["middle_name"], new["last_name"]]})
        if not dry_run:
            backup.append(frappe.get_doc("Contact", c["name"]).as_dict(convert_dates_to_str=True))
            full = " ".join(x for x in (new["first_name"], new["middle_name"], new["last_name"]) if x)
            frappe.db.set_value("Contact", c["name"], {**new, "full_name": full}, update_modified=False)
            c["first"], c["middle"], c["last"] = new["first_name"], new["middle_name"], new["last_name"]
    return done


def _dedupe_customer(cid, dry_run, backup, pending):
    """Чистить контакти клієнта: зливає дублі (спільний номер) і виправляє поля імені. Повертає (контакти, план злиття, виправлення імен)."""
    contacts = _customer_contacts(cid)
    plan = []
    for group in group_duplicates(contacts):
        surv = pick_survivor(group)
        plan.append({"лишається": surv["name"], "зливаються": [c["name"] for c in group if c["name"] != surv["name"]]})
        if not dry_run:
            _merge_group(group, backup, pending)
    if plan:
        by = {c["name"]: c for c in contacts}
        for p in plan:  # переносимо номери в пам'ять, щоб подальші рішення збігалися з тим, що буде в базі
            for n in p["зливаються"]:
                for ph in by[n]["phones"]:
                    if p9(ph) not in {p9(x) for x in by[p["лишається"]]["phones"]}:
                        by[p["лишається"]]["phones"].append(ph)
        gone = {n for p in plan for n in p["зливаються"]}
        contacts = [c for c in contacts if c["name"] not in gone]
    return contacts, plan, _tidy_customer(cid, contacts, dry_run, backup)


def _apply_recipient(cid, decision, note):
    """Виконує рішення; повертає назву контакта (або None)."""
    act = decision["action"]
    if act == "none":
        return None
    if act == "new":
        n = decision["new"]
        c = frappe.get_doc({"doctype": "Contact", "first_name": n["first_name"], "middle_name": n["middle_name"], "last_name": n["last_name"], "note": note})
        for i, p in enumerate(n["phones"]):
            c.add_phone(p, is_primary_phone=(i == 0), is_primary_mobile_no=(i == 0))
        c.append("links", {"link_doctype": "Customer", "link_name": cid})
        c.insert(ignore_permissions=True, ignore_links=True)
        return c.name
    c = frappe.get_doc("Contact", decision["contact"]["name"])
    if decision["rename"]:
        old = contact_full({"first": c.first_name, "middle": c.middle_name, "last": c.last_name})
        c.first_name, c.middle_name, c.last_name = (decision["rename"][k] for k in ("first_name", "middle_name", "last_name"))
        new_full = contact_full({"first": c.first_name, "middle": c.middle_name, "last": c.last_name})
        if old and ("(" in old or {w.lower() for w in name_words(old)} != {w.lower() for w in name_words(new_full)}) and old not in (c.note or ""):
            c.note = "\n".join(x for x in (c.note, f"Було ім'я: {old}") if x)  # старе ім'я (мітки, назва організації) не губимо
    for p in decision["add_phones"]:
        c.add_phone(p, is_primary_phone=False, is_primary_mobile_no=False)
    if decision["rename"] or decision["add_phones"]:
        c.save(ignore_permissions=True)
    return c.name


def import_addresses(sheet_id, address_sheet=ADDRESS_SHEET, limit=10, offset=0, dry_run=True, report_path=None, backup_path=None):
    """Адреси + контакти-одержувачі з листа в ERP. limit — кількість непорожніх рядків (0 — усі); dry_run за замовчуванням."""
    from .sheets_export import _get_client

    dry_run = dry_run if isinstance(dry_run, bool) else str(dry_run).lower() != "false"
    ws = _get_client().open_by_key(sheet_id).worksheet(address_sheet)
    values = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
    header = [str(h).strip() for h in values[0]]
    rows = [dict(zip(header, r)) for r in values[1:] if any(str(x).strip() for x in r)]
    first_of = {}
    for i, r in enumerate(rows):
        first_of.setdefault(str(r.get("ID клієнта", "")).strip(), i)
    sel = list(enumerate(rows))[int(offset):]
    sel = sel[:int(limit)] if int(limit) else sel
    stats, report, backup, pending = Counter(), [], [], []
    contacts_cache = {}
    for i, row in sel:
        cid = str(row.get("ID клієнта", "")).strip()
        item = {"рядок": i + 2, "ID": cid, "ПІБ отримувача": row.get("ПІБ отримувача"), "телефон": row.get("телефон")}
        if not cid or not frappe.db.exists("Customer", cid):
            item["результат"] = "пропущено: клієнта немає в ERP"
            stats["клієнта немає в ERP"] += 1
            report.append(item)
            continue
        addr = address_values(row)
        if not addr:
            item["результат"] = "пропущено: немає населеного пункту/області (адресу не створюємо)"
            stats["без місця"] += 1
            report.append(item)
            continue
        item["адреса"] = {k: addr[k] for k in ("line1", "city", "county", "state", "carrier", "method", "branch", "note")}
        exists = frappe.db.get_value("Address", {"sas_source_key": addr["key"]}, "name")
        primary = first_of.get(cid) == i and not frappe.db.exists("Address", {"is_primary_address": 1, "name": ["in", _linked_addresses(cid)]})
        item["основна"] = bool(primary)
        if cid not in contacts_cache:
            contacts_cache[cid], merged, tidied = _dedupe_customer(cid, dry_run, backup, pending)
            if tidied:
                item["імена контактів виправлено"] = tidied
                stats["імена контактів виправлено" if not dry_run else "імена контактів буде виправлено"] += len(tidied)
            if merged:
                item["злиття контактів"] = merged
                stats["груп дублів контактів злито" if not dry_run else "груп дублів контактів буде злито"] += len(merged)
                stats["контактів-дублів прибрано" if not dry_run else "контактів-дублів буде прибрано"] += sum(len(p["зливаються"]) for p in merged)
        customer_name = frappe.db.get_value("Customer", cid, "customer_name") or ""
        decision = decide_recipient(contacts_cache[cid], str(row.get("ПІБ отримувача", "")), phones_of(row.get("телефон")), customer_name)
        item["одержувач"] = {"дія": decision["action"], "контакт": decision["contact"]["name"] if decision["contact"] else None,
            "додати номери": decision["add_phones"], "нове ім'я": decision["rename"], "новий": decision["new"],
            "було": contact_full(decision["contact"]) if decision["contact"] else None}
        stats[f"одержувач: {decision['action']}"] += 1
        if decision["rename"]:
            stats["ім'я контакта оновлено"] += 1
        if exists:
            item["результат"] = f"адреса вже є: {exists}"
            stats["адреса вже є"] += 1
        else:
            stats["адрес створено" if not dry_run else "адрес буде створено"] += 1
            item["результат"] = "буде створено" if dry_run else "створено"
        if not dry_run:
            sp = "addr_" + re.sub(r"\W", "_", cid)[:30] + str(i)
            frappe.db.savepoint(sp)
            try:
                contact = _apply_recipient(cid, decision, "створено з листа «адреса доставки» (T5.3г)")
                if contact and decision["action"] == "new":
                    contacts_cache[cid].append({"name": contact, "first": decision["new"]["first_name"], "middle": decision["new"]["middle_name"],
                        "last": decision["new"]["last_name"], "phones": decision["new"]["phones"]})
                if not exists:
                    doc = frappe.get_doc({
                        "doctype": "Address", "address_title": addr["title"], "address_type": "Shipping", "address_line1": addr["line1"],
                        "city": addr["city"], "county": addr["county"], "state": addr["state"], "country": "Ukraine",
                        # ERPNext тримає «адресу доставки за замовчуванням» лише на одній адресі клієнта — це основна (перший рядок ID)
                        "is_shipping_address": 1 if primary else 0, "is_primary_address": 1 if primary else 0, "sas_carrier": addr["carrier"],
                        "sas_delivery_method": addr["method"], "sas_branch_number": addr["branch"], "sas_recipient": contact,
                        "sas_check_note": addr["note"], "sas_source_key": addr["key"],
                        "links": [{"link_doctype": "Customer", "link_name": cid}],
                    })
                    doc.insert(ignore_permissions=True)
                    item["адреса_у_ERP"] = doc.name
                    if primary and not frappe.db.get_value("Customer", cid, "customer_primary_address"):
                        frappe.db.set_value("Customer", cid, "customer_primary_address", doc.name, update_modified=False)
                elif contact and frappe.db.get_value("Address", exists, "sas_recipient") != contact:
                    frappe.db.set_value("Address", exists, "sas_recipient", contact, update_modified=False)  # повторний імпорт вирівнює одержувача
            except Exception:
                frappe.db.rollback(save_point=sp)
                item["результат"] = "ПОМИЛКА: " + frappe.get_traceback()[-400:]
                stats["помилок"] += 1
        report.append(item)
    if not dry_run:
        _flush_merges(pending)
        frappe.db.commit()
    if backup_path and backup:
        with open(backup_path, "w", encoding="utf-8") as f:
            json.dump(backup, f, ensure_ascii=False, indent=1, default=str)
    summary = {"dry_run": dry_run, "рядків оброблено": len(sel), **dict(stats)}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if report_path:
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "rows": report}, f, ensure_ascii=False, indent=1, default=str)
    return summary


def _linked_addresses(cid):
    return frappe.get_all("Dynamic Link", filters={"parenttype": "Address", "link_doctype": "Customer", "link_name": cid}, pluck="parent") or ["-"]
