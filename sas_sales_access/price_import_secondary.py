"""TZ-07 етап 2: імпорт прайсу вторинки (оснащення + обладнання; переважно CMT).

Лист «прайс» вторинки. Колонки:
  A тип товару (оснащення / обладнання) · B постачальник · C артикул
  · D вихідна в грн (= G × курс, якщо ціна в €) · E заробіток у грн · F вхід · G вихід.
Рядок 2: D / E — курси € (вих / вх). Валюта F/G у файлі не вказана; визначається з даних:
  - у G (або F) є «грн» → гривня;
  - D ≈ G × курс → євро;
  - D == G → гривня (власні послуги, напр. «заточка СМТ»).
Не вгадується за постачальником. Якщо визначити не вдалося — рядок у звіті `unknown_currency`.

Правила (TZ-07 R-32…R-36):
- «* відсутні в новому прайсі» — товар знятий постачальником: створюється як товар зі статусом «архівна»,
  БЕЗ ціни (рішення власника 2026-12-21). «по запиту» — товар зі статусом «по запиту», без ціни.
- Валюта, яку не вдалося визначити з даних (D порожня), — гривня (рішення власника).
- Ціна без постачальника (послуги «заточка СМТ», разові позиції) — запис Item Price без постачальника.
- Дублі артикулу одного постачальника зливаються; різні ціни — у `conflicts`, не імпортуються.
- Рядки-заголовки (без постачальника і без ціни) пропускаються.
"""

import re

from .price_import import clean_name, item_key, num

SUPPLIER_ALIASES = {"анатолій баліцький": "А. Баліцький"}
# Власні послуги: без постачальника, група «Послуги».
OWN_SERVICES = {"заточка смт"}
GROUP_BY_TYPE = {"оснащення": "Оснащення", "обладнання": "Обладнання"}
NO_PRICE_TEXT = {"по запиту", "по запросу"}


def money(value):
	"""(число | None, 'UAH' | None) — підказка валюти з суфікса «грн» / «₴»."""
	s = clean_name(value)
	if not s or s.startswith("*") or s.startswith("#"):
		return None, None
	hint = "UAH" if re.search(r"грн|₴", s, re.I) else None
	return num(re.sub(r"грн\.?|₴|€", "", s, flags=re.I)), hint


def detect_currency(D, G, hints, rate):
	if "UAH" in hints:
		return "UAH"
	if G is None:
		return None
	if D is not None:
		if abs(D - G * rate) <= max(1.0, 0.01 * D):
			return "EUR"
		if abs(D - G) < 0.01:
			return "UAH"
	return None


def parse_secondary(rows, current_from, resolve_conflicts=()):
	"""resolve_conflicts — постачальники (нижній регістр), у яких при різних цінах одного артикулу береться остання (рішення власника R-38)."""
	rate = num(rows[1][3] if len(rows[1]) > 3 else None) or num(rows[1][4] if len(rows[1]) > 4 else None) or 0
	candidates = {}
	skipped = []
	for r in rows[3:]:
		r = list(r) + [""] * (7 - len(r))
		typ, sup_raw, art, d, _e, f, g = (clean_name(x) for x in r[:7])
		if not art:
			continue
		marker = f.startswith("*")
		D, _ = money(d)
		F, fh = money(f)
		G, gh = money(g)
		words = {d.lower(), f.lower(), g.lower()} & NO_PRICE_TEXT
		sup_low = sup_raw.lower()
		own = sup_low in OWN_SERVICES
		supplier = None if (own or not sup_raw) else SUPPLIER_ALIASES.get(sup_low, sup_raw)
		if not sup_raw and not own and not (F or G or D):
			skipped.append(("рядок-заголовок", sup_raw, art))
			continue
		group = "Послуги" if own else GROUP_BY_TYPE.get(typ.lower())
		if group is None:
			skipped.append(("немає типу товару", sup_raw, art))
			continue
		key = item_key(art)
		rec = {
			"supplier": supplier, "key": key, "item_code": art, "uom": "Nos",
			"in": None, "in_cur": "EUR", "rrp": None, "rrp_cur": "EUR",
			"weld_in": None, "weld_in_cur": None, "weld_out": None, "weld_out_cur": None,
			"valid_from": current_from, "valid_upto": None, "source": "прайс",
			"_marker": marker, "_group": group, "_words": bool(words),
		}
		if not marker and not words and F and F > 0:
			# Валюта з даних; якщо визначити не можна — гривня (рішення власника 2026-12-21).
			cur = detect_currency(D, G, {h for h in (fh, gh) if h}, rate) or "UAH"
			rec["in"], rec["in_cur"], rec["rrp_cur"] = F, cur, cur
			rec["rrp"] = G if G and G > 0 else None
		candidates.setdefault(((supplier or "").lower(), key), []).append(rec)

	items, prices, duplicates, conflicts = {}, [], [], []
	archival = 0
	for cands in candidates.values():
		first = cands[0]
		live = [c for c in cands if not c["_marker"]]
		priced = [c for c in live if c["in"] is not None]
		if len(live) > 1:
			duplicates.append((first["supplier"] or "", first["item_code"], len(live)))
		if not live:
			availability = "архівна"  # знята з прайсу: товар є, ціни немає
			archival += 1
		elif priced:
			availability = ""
		elif any(c["_words"] for c in live):
			availability = "по запиту"
		else:
			availability = ""
		prev = items.get(first["key"])
		if prev is None or (prev["availability"] and not availability):
			items[first["key"]] = {
				"item_code": first["item_code"], "group": first["_group"], "uom": "Nos", "availability": availability,
			}
		if priced:
			distinct = {(c["in"], c["in_cur"], c["rrp"]) for c in priced}
			if len(distinct) > 1 and (priced[0]["supplier"] or "").lower() in resolve_conflicts:
				priced = priced[-1:]
			elif len(distinct) > 1:
				conflicts.append((priced[0]["supplier"] or "", priced[0]["item_code"], sorted(distinct, key=str)))
				continue
			p = priced[0]
			for k in ("_marker", "_group", "_words"):
				p.pop(k, None)
			prices.append(p)
	return {
		"items": items, "prices": prices, "skipped": skipped, "duplicates": duplicates,
		"conflicts": conflicts, "unknown_currency": [], "guesses": [], "archival": archival,
	}


def run(path, dry_run=1, create_suppliers=0, current_from="2026-12-21", out_path=None, exclude_suppliers=(), resolve_conflicts=()):
	"""bench console / execute: імпорт вторинки. Звіт — у JSON-файл out_path, коротке зведення — у відповідь."""
	import json

	from .price_import import import_price_rows, read_csv

	rep = import_price_rows(
		read_csv(path), dry_run=bool(int(dry_run)), current_from=current_from,
		parser=lambda r, d: parse_secondary(r, d, tuple(x.lower() for x in resolve_conflicts)),
		create_suppliers=bool(int(create_suppliers)), exclude_suppliers=exclude_suppliers,
	)
	if out_path:
		with open(out_path, "w", encoding="utf-8") as f:
			json.dump(rep, f, ensure_ascii=False, default=str, indent=1)
	return {k: (v if not isinstance(v, (list, dict)) else len(v)) for k, v in rep.items()}
