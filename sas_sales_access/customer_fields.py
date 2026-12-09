"""Заповнення полів Customer «Дата знайомства» і «Сфера діяльності» з CSV-експорту Brain.

Джерело: колонки «Дата створення» (дата знайомства, формат дд.мм.рррр) і «сфера».
Клієнт знаходиться за Brain ID (Customer.brain_ids). Якщо картка зведена з кількох рядків Brain,
беремо найранішу дату і сферу з рядка з найменшим ID.

Запуск (dry-run за замовчуванням: звіт, без запису):
    bench --site frontend execute sas_sales_access.customer_fields.run \
        --kwargs "{'path': '/home/frappe/frappe-bench/sites/brain_clients.csv', 'dry_run': True}"
"""

import csv
from collections import Counter
from datetime import datetime

import frappe

from .brain_import import existing_index


def _parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, "%d.%m.%Y").date()
    except ValueError:
        return None


def _read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def run(path, dry_run=True):
    if isinstance(dry_run, str):
        dry_run = dry_run.lower() != "false"

    rows = _read_rows(path)
    by_id, _ = existing_index()

    # Для кожного Customer: найраніший рядок Brain (за числовим ID), з датою і сферою.
    best = {}
    report = Counter()
    for row in rows:
        bid = (row.get("ID") or "").strip()
        customer = by_id.get(bid)
        if not customer:
            report["brain_id_not_in_erp"] += 1
            continue
        key = int(bid) if bid.isdigit() else float("inf")
        if customer not in best or key < best[customer][0]:
            best[customer] = (key, row)

    # Дата знайомства: мінімальна з усіх рядків картки (не лише з першого).
    dates = {}
    for row in rows:
        customer = by_id.get((row.get("ID") or "").strip())
        d = _parse_date(row.get("Дата створення"))
        if customer and d and (customer not in dates or d < dates[customer]):
            dates[customer] = d
        elif customer and not d and (row.get("Дата створення") or "").strip():
            report["bad_date"] += 1

    for customer, (_, row) in best.items():
        sphere = (row.get("сфера") or "").strip()
        values = {"acquired_date": dates.get(customer), "sphere": sphere or None}
        if values["acquired_date"] is None:
            report["no_date"] += 1
        if not sphere:
            report["no_sphere"] += 1
        if not dry_run:
            frappe.db.set_value("Customer", customer, values, update_modified=False)
        report["customers"] += 1

    print(dict(report))
    if dry_run:
        print("DRY RUN: нічого не записано.")
    else:
        frappe.db.commit()
    return {"dry_run": dry_run, **dict(report)}
