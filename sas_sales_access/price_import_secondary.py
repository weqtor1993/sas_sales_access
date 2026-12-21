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
- «* відсутні в новому прайсі» — товар знятий постачальником: НЕ імпортується (історичні артикули
  створюються при перенесенні замовлень, T5.1).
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
	return num(re.sub(r"грн\.?|₴", "", s, flags=re.I)), hint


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


def parse_secondary(rows, current_from):
	rate = num(rows[1][3] if len(rows[1]) > 3 else None) or num(rows[1][4] if len(rows[1]) > 4 else None) or 0
	items, candidates = {}, {}
	skipped, unknown_currency = [], []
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
			"_marker": marker, "_group": group,
		}
		if not marker and F and F > 0:
			cur = detect_currency(D, G, {h for h in (fh, gh) if h}, rate)
			if cur is None:
				unknown_currency.append((sup_raw, art, d, f, g))
			else:
				rec["in"], rec["in_cur"], rec["rrp_cur"] = F, cur, cur
				rec["rrp"] = G if G and G > 0 else None
		elif not marker and not words and not (F or G):
			pass  # товар без ціни — лише довідник
		candidates.setdefault(((supplier or "").lower(), key), []).append(rec)
		items.setdefault(key, {"item_code": art, "group": group, "uom": "Nos", "_marker": marker})

	prices, duplicates, conflicts = [], [], []
	for cands in candidates.values():
		live = [c for c in cands if not c["_marker"]]
		if not live:
			skipped.append(("відсутній в новому прайсі", cands[0]["supplier"] or "", cands[0]["item_code"]))
			continue
		priced = [c for c in live if c["in"] is not None]
		if len(live) > 1:
			duplicates.append((cands[0]["supplier"] or "", cands[0]["item_code"], len(live)))
		if not priced:
			continue
		distinct = {(c["in"], c["in_cur"], c["rrp"]) for c in priced}
		if len(distinct) > 1:
			conflicts.append((priced[0]["supplier"] or "", priced[0]["item_code"], sorted(distinct, key=str)))
			continue
		prices.append(priced[0])
	# Товари, що існують лише як «відсутні» (усі рядки з маркером), в довідник не потрапляють.
	live_keys = {c["key"] for cands in candidates.values() for c in cands if not c["_marker"]}
	items = {k: {kk: vv for kk, vv in v.items() if kk != "_marker"} for k, v in items.items() if k in live_keys}
	for p in prices:
		p.pop("_marker", None)
		p.pop("_group", None)
	return {
		"items": items, "prices": prices, "skipped": skipped, "duplicates": duplicates,
		"conflicts": conflicts, "unknown_currency": unknown_currency, "guesses": [],
	}


def run(path, dry_run=1, create_suppliers=0, current_from="2026-12-21", out_path=None):
	"""bench console / execute: імпорт вторинки. Звіт — у JSON-файл out_path, коротке зведення — у відповідь."""
	import json

	from .price_import import import_price_rows, read_csv

	rep = import_price_rows(
		read_csv(path), dry_run=bool(int(dry_run)), current_from=current_from,
		parser=parse_secondary, create_suppliers=bool(int(create_suppliers)),
	)
	if out_path:
		with open(out_path, "w", encoding="utf-8") as f:
			json.dump(rep, f, ensure_ascii=False, default=str, indent=1)
	return {k: (v if not isinstance(v, (list, dict)) else len(v)) for k, v in rep.items()}
