"""Очищення бази клієнтів: злиття дублів за телефоном і назва картки = Brain ID.

Запускається окремо, не під час імпорту, коли потрібно (наприклад, після нового імпорту).

1. merge_duplicates: картки, що мають спільний телефон (mobile_no або extra_phones),
   зводяться в одну. Залишається перша картка за датою створення (тобто перша по списку
   імпорту). Її ім'я лишається, Brain ID і телефони з усіх карток об'єднуються.
   Посилання з інших документів переносяться через frappe.rename_doc(merge=True).

2. rename_to_brain_id: назва (ID) картки = перший Brain ID зі списку картки,
   наприклад bk2024-13128. Якщо такий ID уже зайнятий (у вихідній таблиці
   трапляється одна й та сама ID для різних людей), додається суфікс « (2)».

Запуск з dry-run (нічого не змінює):
    bench --site frontend execute sas_sales_access.customer_cleanup.run \
        --kwargs "{'dry_run': True}"
Справжнє виконання: dry_run=False.
"""

import re
from collections import defaultdict

import frappe


def _digits(phone):
    return re.sub(r"\D", "", phone or "")


def _split_list(value, seps=";|,"):
    return [x.strip() for x in re.split(f"[{re.escape(seps)}]", value or "") if x.strip()]


def _card_phones(c):
    """Усі коректні номери картки (основний + додаткові) у вигляді цифр."""
    out = []
    for p in [c.mobile_no] + _split_list(c.extra_phones):
        d = _digits(p)
        if len(d) == 12 and d.startswith("380"):
            out.append(d)
    return list(dict.fromkeys(out))


def _union_find_groups(cards):
    parent = {c.name: c.name for c in cards}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    phone_owner = {}
    for c in cards:
        for d in _card_phones(c):
            if d in phone_owner:
                ra, rb = find(c.name), find(phone_owner[d])
                if ra != rb:
                    parent[rb] = ra
            else:
                phone_owner[d] = c.name

    groups = defaultdict(list)
    for c in cards:
        groups[find(c.name)].append(c)
    return [g for g in groups.values() if len(g) > 1]


def merge_duplicates(dry_run=True):
    cards = frappe.get_all(
        "Customer",
        fields=["name", "creation", "mobile_no", "extra_phones", "brain_ids", "email_id"],
        order_by="creation asc, name asc",
    )
    groups = _union_find_groups(cards)
    report = {"groups": len(groups), "cards_removed": 0, "examples": []}

    for g in groups:
        g.sort(key=lambda c: (c.creation, c.name))  # перша по списку імпорту — лишається
        keep, others = g[0], g[1:]
        report["cards_removed"] += len(others)
        if len(report["examples"]) < 10:
            report["examples"].append({
                "keep": keep.name,
                "removed": [o.name for o in others],
                "phones": _card_phones(keep) + [d for o in others for d in _card_phones(o)],
            })
        if dry_run:
            continue

        brain = list(dict.fromkeys(
            _split_list(keep.brain_ids, ";")
            + [b for o in others for b in _split_list(o.brain_ids, ";")]
        ))
        mobile = keep.mobile_no
        all_phones = list(dict.fromkeys(_card_phones(keep) + [d for o in others for d in _card_phones(o)]))
        extra = [
            f"+{d}" for d in all_phones
            if mobile is None or _digits(mobile) != d
        ]
        email = keep.email_id or next((o.email_id for o in others if o.email_id), None)

        frappe.db.set_value(
            "Customer", keep.name,
            {"brain_ids": "; ".join(brain), "extra_phones": "; ".join(extra) or None, "email_id": email},
            update_modified=False,
        )
        for o in others:
            frappe.rename_doc(
                "Customer", o.name, keep.name, merge=True, force=True,
                rebuild_search=False, show_alert=False,
            )
        frappe.db.commit()

    return report


def rename_to_brain_id(dry_run=True, limit=None):
    cards = frappe.get_all("Customer", fields=["name", "brain_ids"], order_by="creation asc, name asc")
    taken = {c.name for c in cards}
    renames, skipped = [], 0

    for c in cards:
        ids = _split_list(c.brain_ids, ";")
        if not ids:
            skipped += 1
            continue
        target = ids[0]
        if c.name == target:
            continue
        new_name = target
        if new_name in taken and new_name != c.name:
            n = 2
            while f"{target} ({n})" in taken:
                n += 1
            new_name = f"{target} ({n})"
        taken.add(new_name)
        renames.append((c.name, new_name))

    report = {"renamed": len(renames), "skipped_no_brain_id": skipped,
              "examples": renames[:10], "collisions": [r for r in renames if "(" in r[1]][:10]}
    if dry_run:
        return report

    # rebuild_search=False: інакше кожне перейменування ставить у чергу перебудову пошуку
    # по всіх клієнтах (тисячі задач, навантаження на CPU). Перебудова — один раз в кінці.
    # ERPNext після перейменування (Customer.after_rename) записує назву = ключ, тобто ПІБ
    # втрачається. Тому після кожного перейменування повертаємо оригінальну назву.
    # Кожна картка в savepoint: помилка однієї не відкочує решту.
    errors = []
    if limit:
        renames = renames[:limit]
    for i, (old, new) in enumerate(renames, 1):
        original = frappe.db.get_value("Customer", old, "customer_name")
        sp = "rename_" + str(i)
        frappe.db.savepoint(sp)
        try:
            frappe.rename_doc("Customer", old, new, force=True, rebuild_search=False, show_alert=False)
            frappe.db.set_value("Customer", new, "customer_name", original, update_modified=False)
        except Exception as e:
            frappe.db.rollback(save_point=sp)
            errors.append({"old": old, "new": new, "error": str(e)[:200]})
            continue
        if i % 200 == 0:
            frappe.db.commit()
            print(f"renamed {i}/{len(renames)}", flush=True)
    frappe.db.commit()
    report["apply_errors"] = errors
    print(f"apply errors: {len(errors)}", flush=True)
    from frappe.utils.global_search import rebuild_for_doctype

    rebuild_for_doctype("Customer")
    return report


def run(dry_run=True):
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"
    merge = merge_duplicates(dry_run=dry_run)
    rename = rename_to_brain_id(dry_run=dry_run)
    summary = {"dry_run": dry_run, "merge_groups": merge["groups"],
               "merge_cards_removed": merge["cards_removed"], "rename": rename["renamed"],
               "rename_skipped": rename["skipped_no_brain_id"]}
    print(summary)
    print("merge examples:", merge["examples"][:3])
    print("rename examples:", rename["examples"][:3], "collisions:", rename["collisions"][:3])
    return summary
