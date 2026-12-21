"""TZ-07 етап 2: імпорт прайсу віконки (KONIG, ПВХ).

Лист «прайс». Колонки: A категорія · B артикул для замовлень · C артикул на сайті/каталозі
· D–F грн (розрахункові, не імпортуються) · G ціна каталог (€) · H знижка постачальника
· I «Ціна нам» (€ — вхід) · J «Ціна клієнту» (€ — вихід) · K актуальність (TRUE/FALSE) · L «Нова ціна» / примітка.

Правила (рішення власника 2026-12-21):
- Постачальник Konig, ціни в євро (вхід = I, вихід = J), одиниця «шт».
- C («на сайті») → поле товару «Артикул на сайті» (для майбутньої синхронізації).
- K = TRUE → ціна підтверджена (дата імпорту); FALSE — ціна імпортується, але без підтвердження.
- «уточнити» замість ціни → товар зі статусом «по запиту», ціни немає.
- «відсутня ціна в прайсі» → товар зі статусом «архівна», ціна не імпортується.
- Категорії (колонка A) — групи товарів під групою «Віконка».
- Описові підзаголовки (немає ні артикулу на сайті, ні цін) і порожні рядки пропускаються.
"""

import re

from .price_import import clean_name, item_key
from .price_import_secondary import money

SUPPLIER = "Konig"
PARENT_GROUP = "Віконка"
# Написання з кореня файлу, яке дублює інше (російське «сверла»).
CATEGORY_FIX = {"сверла для копірувально-фрезерного": "Свердла для копірувально-фрезерного"}
ABSENT_NOTE = "відсутня ціна в прайсі"
UNCLEAR = {"уточнити"}
SKIP_ARTICLES = {item_key("Документи")}  # послуга, створена з первинки


def parse_konig(rows, current_from):
	items, candidates, groups, skipped = {}, {}, {PARENT_GROUP: ("All Item Groups", True)}, []
	for r in rows[3:]:
		r = list(r) + [""] * (13 - len(r))
		cat, art, site, _d, _e, _f, g, _h, i, j, k, note = (clean_name(x) for x in r[:12])
		if not art:
			skipped.append(("рядок без артикулу", cat, ""))
			continue
		if item_key(art) in SKIP_ARTICLES:
			skipped.append(("уже є як послуга", cat, art))
			continue
		I, _ = money(i)
		J, _ = money(j)
		unclear = {g.lower(), i.lower()} & UNCLEAR
		if not site and not (g or i or j) and not unclear:
			skipped.append(("описовий підзаголовок", cat, art))
			continue
		category = CATEGORY_FIX.get(cat.lower(), cat)
		groups.setdefault(category, (PARENT_GROUP, False))
		absent = note.lower() == ABSENT_NOTE
		rec = {
			"supplier": SUPPLIER, "key": item_key(art), "item_code": art, "uom": "Nos",
			"in": None, "in_cur": "EUR", "rrp": None, "rrp_cur": "EUR",
			"weld_in": None, "weld_in_cur": None, "weld_out": None, "weld_out_cur": None,
			"valid_from": current_from, "valid_upto": None, "source": "прайс",
			"confirmed_on": current_from if k.upper() == "TRUE" else None,
			"_group": category, "_site": site, "_absent": absent, "_unclear": bool(unclear),
		}
		if not absent and I and I > 0:
			rec["in"] = I
			rec["rrp"] = J if J and J > 0 else None
		candidates.setdefault(rec["key"], []).append(rec)

	prices, duplicates, conflicts = [], [], []
	for key, cands in candidates.items():
		first = cands[0]
		if len(cands) > 1:
			duplicates.append((SUPPLIER, first["item_code"], len(cands)))
		priced = [c for c in cands if c["in"] is not None]
		if priced:
			availability = ""
		elif all(c["_absent"] for c in cands):
			availability = "архівна"
		elif any(c["_unclear"] for c in cands):
			availability = "по запиту"
		else:
			availability = ""
		site_sku = next((c["_site"] for c in cands if c["_site"]), "")
		items[key] = {
			"item_code": first["item_code"], "group": first["_group"], "uom": "Nos",
			"availability": availability, "site_sku": site_sku,
		}
		if priced:
			distinct = {(c["in"], c["rrp"]) for c in priced}
			if len(distinct) > 1:
				conflicts.append((SUPPLIER, first["item_code"], sorted(distinct, key=str)))
				continue
			p = priced[0]
			for kx in ("_group", "_site", "_absent", "_unclear"):
				p.pop(kx, None)
			prices.append(p)
	# Групи створюються лише ті, що справді використані.
	used = {it["group"] for it in items.values()}
	groups = {n: v for n, v in groups.items() if n == PARENT_GROUP or n in used}
	return {
		"items": items, "prices": prices, "skipped": skipped, "duplicates": duplicates,
		"conflicts": conflicts, "unknown_currency": [], "guesses": [], "groups": groups,
	}


def run(path, dry_run=1, current_from="2026-12-21", out_path=None):
	"""bench console: імпорт Кьоніга. Звіт — у JSON-файл out_path, зведення — у відповідь."""
	import json

	from .price_import import import_price_rows, read_csv

	rep = import_price_rows(read_csv(path), dry_run=bool(int(dry_run)), current_from=current_from, parser=parse_konig)
	if out_path:
		with open(out_path, "w", encoding="utf-8") as f:
			json.dump(rep, f, ensure_ascii=False, default=str, indent=1)
	return {k: (v if not isinstance(v, (list, dict)) else len(v)) for k, v in rep.items()}
