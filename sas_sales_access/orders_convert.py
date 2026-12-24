"""Конвертер листа «Замовлення» → «замовлення_erp» (TZ-07, T5.3б; R-66, рішення власника 2026-12-23).

Навіщо. У вихідних таблицях зварка, коробка і доставка були колонками в рядку замовлення, а в ERP зварка — окрема
позиція (R-48/R-49). Конвертер читає лист «Замовлення» напряму (сервіс-акаунт, тільки читання) і готує лист обміну
`замовлення_erp` у форматі, який розуміє імпорт (T5.4–T5.5). Запускається **разом із міграцією в день переходу**
(усі напрямки), а на тестах — з `limit`/`offset` (перші N рядків).

Коли використовувати: лише для історичних замовлень (одноразово). Нові замовлення потім обмінюються через
`замовлення_erp` без конвертера.

Правила (рішення власника):
- **Гроші переносяться так, як є в таблиці, без формул і без цін за одиницю.** Ціни клієнта і дилера не пишемо
  («знято», `#REF!` стають неважливими); пишемо суму клієнта, витрати, і прибуток зберігаємо точно.
- Рядок джерела = позиція пили (+ окремий рядок «Спайка звичайна», якщо зварка була: вибір TRUE або ціна > 0).
  Для періодів без даних про зварку (до 08.11.2018) зварку не вигадуємо — рядка немає.
  Сума рядка зварки = «ціна: зварка», рядок пили = вартість − зварка (сума по замовленню = вартість точно).
  Коробка і доставка лишаються всередині рядка пили (доставка ще й у колонці «Доставка»).
- Витрати в ERP = вартість − дохід (прибуток збігається гривня в гривню, навіть якщо доставка рахувалась окремо);
  якщо доходу немає — «витрати» з таблиці. Розбіжності потрапляють у звіт і в «Результат обміну».
- Рядки без грошей переносяться як є (нулі), без вигадування; у звіт.
- ID клієнта «невідомо» або порожній → клієнт-заглушка «Невідомо» (є в ERP); такі рядки — **кожен окреме замовлення**.
- ID замовлення (R-66): `префікс-РРРРММДД-NNN`; одне замовлення = клієнт + день (+ напрямок = таблиця); NNN — за
  порядком появи в таблиці в межах дня. Конфлікти всередині замовлення (різні менеджер, оплата, постачальник, ТТН…)
  не вирішуються, а показуються у звіті.
- Запис — лише в порожній лист обміну (лише заголовки); `wipe` недоступний.

Запуск (dry-run за замовчуванням):
    bench --site frontend execute sas_sales_access.orders_convert.convert_orders_sheet \
        --kwargs "{'sheet_id': '<id>', 'prefix': 'P1', 'limit': 50, 'offset': 0, 'dry_run': True}"
"""

import re
from collections import OrderedDict, defaultdict
from datetime import date, datetime, timedelta

import frappe

from . import orders_sync as o

SOURCE_SHEET = "Замовлення"
WELD_ITEM = "Спайка звичайна"
# Значення колонки «склад» → постачальник ERP (рішення власника 2026-12-24, вторинка). Ключ — без регістру.
# «заточка СМТ» — не постачальник, а послуга заточки в CMT; «-» і «інше» — постачальника немає.
SUPPLIER_ALIASES = {"заточка смт": "CMT", "анатолій баліцький": "А. Баліцький", "-": "", "інше": ""}
UNSPECIFIED_ITEM = "Інше"  # рядок без назви товару (рішення власника 2026-12-24); в ERP — товар `інше`
UNKNOWN_CUSTOMER_NAME = "Невідомо"
WELD_DATA_FROM = date(2018, 11, 8)  # з цієї дати в таблиці є ціна зварки

# Колонки джерела (первинка-1): ключ → можливі назви заголовка (після нормалізації). Курси — за позицією після «ціна дилер».
SOURCE_COLUMNS = {
	"date": ["дата"], "channel": ["рк"], "customer_id": ["id клієнта", "id"], "customer_name": ["контрагент"], "item": ["товар", "артикул"],
	"batch": ["поставка"], "price_usd": ["ціна вх $"],
	"length": ["довжина пили"], "qty": ["к-сть", "кількість"], "price_dealer": ["ціна дилер", "ціна: дилер", "ціна вх"],
	"price_client": ["ціна клієнт", "ціна: ррц", "ціна вих"],
	"weld_choice": ["вибір: зварка"], "weld_price": ["ціна: зварка"],
	"sharpen_choice": ["вибір: заточка"], "sharpen_price": ["ціна: затока", "ціна: заточка"], "delivery": ["доставка"], "advance": ["аванс", "передоплата"],
	"amount": ["вартість замовлення", "вартість", "виручка"], "cost": ["витрати"], "profit": ["дохід", "прибуток"], "salary": ["оплата з-п"],
	"manager": ["менеджер"], "payment_status": ["статус оплати"], "delivery_status": ["статус доставки"],
	"docs": ["документи", "статус док-ти"], "receipt": ["чек"], "supplier": ["склад"], "carrier": ["вибір пошти", "вибрі пошти"],
	"ttn": ["номер ттн", "ттн", "накладна доставки"],
}
REQUIRED = ("date", "item", "qty", "amount", "cost", "profit")  # + «id клієнта» або «контрагент» (клієнт за назвою)  # «склад» (постачальник) є не в усіх таблицях (немає в П2)
SHARPEN_ITEMS = {"заточка": "Заточка", "перепрофілювання": "Перепрофілювання"}

# Поля замовлення, значення яких мають збігатися на всіх його рядках (інакше — конфлікт у звіті).
ORDER_LEVEL = ("channel", "manager", "batch", "payment_status", "delivery_status", "docs", "receipt", "supplier", "carrier", "ttn", "salary")


def _norm(text):
	return re.sub(r"\s+", " ", str(text or "").replace("\xa0", " ")).strip().lower()


def map_header(header):
	"""Індекси колонок джерела за назвами (строго для обов'язкових); курси — дві колонки після «ціна дилер»."""
	names = [_norm(h) for h in header]
	index = {}
	for key, aliases in SOURCE_COLUMNS.items():
		for alias in aliases:
			if alias in names:
				index[key] = names.index(alias)
				break
	# Безіменні колонки профілю (за позицією): П2 — «вибір: зварка» після «вибір: заточка», «вибір пошти» після «чек»,
	# «оплата з-п» перед «менеджер».
	def blank(i):
		return 0 <= i < len(names) and names[i] in ("", "none")
	if "weld_choice" not in index and "sharpen_choice" in index and blank(index["sharpen_choice"] + 1):
		index["weld_choice"] = index["sharpen_choice"] + 1
	if "carrier" not in index and "receipt" in index and blank(index["receipt"] + 1):
		index["carrier"] = index["receipt"] + 1
	if "carrier" not in index and "supplier" in index and blank(index["supplier"] + 1):
		index["carrier"] = index["supplier"] + 1  # вторинка: «вибір пошти» — безіменна колонка після «склад»
	if "salary" not in index and "manager" in index and blank(index["manager"] - 1):
		index["salary"] = index["manager"] - 1
	missing = [k for k in REQUIRED if k not in index]
	if "customer_id" not in index and "customer_name" not in index:
		missing.append("customer_id")
	if missing:
		raise frappe.ValidationError(f"У листі «{SOURCE_SHEET}» не знайдено колонки: {missing}. Заголовок: {header}")
	if "price_usd" in index and index["price_usd"] + 2 < len(header):  # віконка: курси — дві колонки після «ціна вх $»
		index["rate_client"], index["rate_manager"] = index["price_usd"] + 1, index["price_usd"] + 2
	elif "price_dealer" in index:  # курси — дві колонки після останньої з цін (П1: «ціна дилер»; П2: «ррц» стоїть після дилера)
		last = max(index["price_dealer"], index.get("price_client", 0))
		if last + 2 < len(header):
			index["rate_client"], index["rate_manager"] = last + 1, last + 2
	return index


def to_number(value):
	"""Число з комірки: число, '1 037 грн.', '5,15 м', '2 шт', '11,76%'; помилки (#REF!, знято, порожньо) → None."""
	if isinstance(value, bool) or value is None:
		return None
	if isinstance(value, (int, float)):
		return float(value)
	text = str(value).replace("\xa0", "").replace(" ", "")
	text = re.sub(r"(грн\.?|€|\$|шт|м|%)", "", text, flags=re.I).replace(",", ".")
	try:
		return float(text)
	except ValueError:
		return None


def to_date(value):
	"""Дата з комірки: серійне число Google, 'дд.мм.рррр' або 'дд.мм.рр'; інакше None."""
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		return (datetime(1899, 12, 30) + timedelta(days=float(value))).date() if 20000 < value < 80000 else None
	m = re.match(r"^\s*(\d{1,2})\.(\d{1,2})\.(\d{2,4})\s*$", str(value or ""))
	if not m:
		return None
	d, mth, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
	y = y + 2000 if y < 100 else y
	try:
		return date(y, mth, d)
	except ValueError:
		return None


def _text(value):
	if isinstance(value, float) and value.is_integer():
		value = int(value)  # ID клієнта, ТТН: 243.0 → "243"
	text = "" if value is None else str(value).strip()
	return "" if text.upper().startswith(("#N/A", "#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#ERROR!")) else text


def normalize_supplier(value):
	text = _text(value)
	return SUPPLIER_ALIASES.get(_norm(text), text)


def _money(value):
	return None if value is None else round(value, 2)


def parse_source_row(row, index):
	"""Рядок джерела → словник значень (числа розібрані, помилки → None)."""
	def cell(key):
		i = index.get(key)
		return row[i] if i is not None and i < len(row) else ""

	return {
		"date_raw": cell("date"), "date": to_date(cell("date")),
		"channel": _text(cell("channel")), "customer_id": _text(cell("customer_id")), "customer_name": _text(cell("customer_name")), "item": _text(cell("item")),
		"batch": _text(cell("batch")), "price_usd": to_number(cell("price_usd")),
		"length": to_number(cell("length")), "qty": to_number(cell("qty")),
		"price_client": _price(cell("price_client")), "price_dealer": _price(cell("price_dealer")),
		"rate_client": to_number(cell("rate_client")), "rate_manager": to_number(cell("rate_manager")),
		"weld_choice": str(cell("weld_choice")).strip().upper() == "TRUE", "weld_price": to_number(cell("weld_price")),
		"sharpen_choice": _text(cell("sharpen_choice")), "sharpen_price": to_number(cell("sharpen_price")),
		"delivery": to_number(cell("delivery")), "advance": to_number(cell("advance")),
		"amount": to_number(cell("amount")), "cost": to_number(cell("cost")), "profit": to_number(cell("profit")),
		"salary": _text(cell("salary")), "manager": _text(cell("manager")), "payment_status": _text(cell("payment_status")),
		"delivery_status": _text(cell("delivery_status")), "docs": _text(cell("docs")), "receipt": _text(cell("receipt")),
		"supplier": normalize_supplier(cell("supplier")), "carrier": _text(cell("carrier")), "ttn": _text(cell("ttn")),
	}


def _price(value):
	"""Ціна за одиницю (євро з прайсу): число > 0; «знято», «зміна прайсу», «внести вручну», #REF!, 0 → None (не вигадуємо)."""
	number = to_number(value)
	return number if number and number > 0 else None


def _eur_usd(src):
	"""Коефіцієнт € → $ віконки: ціна вх $ / (ціна вх € × к-сть), як у формулі таблиці (k партії 1,12 / 1,17 / 1,18 / 1,2)."""
	eur, usd, qty = src.get("price_dealer"), src.get("price_usd"), src.get("qty")
	if eur and usd and qty:
		return round(usd / (eur * qty), 2)
	return None


def has_money(src):
	return any(src.get(k) for k in ("amount", "cost", "profit"))


def split_money(src):
	"""Гроші рядка джерела → (сума клієнта, витрати ERP, сума зварки, примітки).

	Витрати = вартість − дохід (прибуток точний); немає доходу → «витрати»; нічого немає → 0."""
	notes = []
	amount, cost, profit = src["amount"], src["cost"], src["profit"]
	if amount is None:
		amount = 0.0
		if cost is not None or profit is not None:
			notes.append("вартості немає в таблиці (0)")
	if profit is not None:
		erp_cost = amount - profit
		delivery = src.get("delivery") or 0.0  # доставка в старих рядках віднімалась окремо від «витрат»
		if cost is not None and abs(amount - cost - profit) > 2 and abs(amount - cost - delivery - profit) > 2:
			notes.append(f"вартість−витрати≠дохід (витрати в таблиці {cost:g}, дохід {profit:g}); витрати = вартість−дохід")
	elif cost is not None:
		erp_cost = cost
		notes.append("доходу немає в таблиці; витрати як у таблиці")
	else:
		erp_cost = 0.0
		if amount:
			notes.append("витрат і доходу немає в таблиці (0)")
	weld = 0.0
	if _has_weld(src):
		weld = src["weld_price"] or 0.0
		if weld > max(amount, 0):
			notes.append("зварку обмежено сумою замовлення")
			weld = max(amount, 0.0)
	return _money(amount), _money(erp_cost), _money(weld), notes


def sharpen_line(src, room):
	"""Заточка/перепрофілювання (П2) → (товар, сума) або None; сума обмежена `room` (що лишилось від вартості після зварки)."""
	choice, price = src.get("sharpen_choice") or "", src.get("sharpen_price") or 0.0
	if not choice and not price:
		return None
	item = next((v for k, v in SHARPEN_ITEMS.items() if k in choice.lower()), "Заточка")
	return item, _money(min(price, max(room, 0.0)))


def _has_weld(src):
	return bool(src["weld_choice"]) or bool(src["weld_price"])


SPLIT_FIELDS = ("ttn", "receipt", "supplier", "batch")  # різні партії (віконка) — різні замовлення


def _split_value(src, key):
	"""Значення поля для порівняння рядків замовлення; чек — лише посилання чи номер (не «-», «IBAN», «чек відкладено»)."""
	value = src[key]
	if key == "receipt" and not (value.lower().startswith("http") or value.isdigit()):
		return ""
	return value


def split_group(group):
	"""Рядки клієнта за день → списки рядків окремих замовлень.

	Рядок приєднується до першого замовлення, з яким його ТТН, чек і постачальник сумісні (порожнє значення сумісне з будь-яким);
	інакше починається нове замовлення. Порядок рядків зберігається."""
	orders = []  # [{"known": {поле: значення}, "items": [...]}]
	for src, n in group:
		for order in orders:
			if all(not _split_value(src, f) or not order["known"].get(f) or order["known"][f] == _split_value(src, f) for f in SPLIT_FIELDS):
				break
		else:
			order = {"known": {}, "items": []}
			orders.append(order)
		for f in SPLIT_FIELDS:
			if _split_value(src, f) and not order["known"].get(f):
				order["known"][f] = _split_value(src, f)
		order["items"].append((src, n))
	return [o_["items"] for o_ in orders]


CHANNEL_PLACEHOLDERS = ("", "заповнити")  # у таблицях канал не заповнений — беремо канал клієнта з ERP


def resolve_channel(src, erp_channels, report, default_channel=None):
	"""Рекламний канал замовлення: значення таблиці; «заповнити»/порожньо → єдиний канал клієнта в ERP (Customer Manager).

	Кілька різних каналів у клієнта або жодного — не вгадуємо: лишається як у таблиці, у звіт."""
	if _norm(src["channel"]) not in CHANNEL_PLACEHOLDERS:
		return
	found = (erp_channels or {}).get(src["customer_id"], [])
	if len(found) == 1:
		src["channel"] = found[0]
		report["channel_from_erp"] += 1
	elif default_channel:  # напр. первинка-2 (рішення власника 2026-12-24): без каналу — «База»
		src["channel"] = default_channel
		report["channel_default"] += 1
		if found:
			report["channel_default_ambiguous"] += 1  # у клієнта кілька каналів — взято default_channel
	elif found:
		report["channel_ambiguous"] += 1
	else:
		report["channel_unresolved"] += 1


def convert_rows(source_rows, prefix, unknown_customer, calc_type="пили", erp_channels=None, default_channel=None, default_supplier=None):
	"""Рядки джерела (словники з `parse_source_row`) → (рядки листа обміну, звіт). Чиста функція, без запису."""
	titles = o.titles_for(calc_type)
	report = defaultdict(int)
	report["conflicts"], report["samples"] = [], []
	groups = OrderedDict()  # ключ замовлення → список (src, номер рядка у джерелі)
	for n, src in source_rows:
		if src["date"] is None:
			report["rows_without_date"] += 1
			if has_money(src):
				report["rows_without_date_with_money"] += 1
			continue
		if default_supplier and not src["supplier"]:
			src["supplier"] = default_supplier
		resolve_channel(src, erp_channels, report, default_channel)
		customer = src["customer_id"]
		unknown = (not customer) or _norm(customer) == "невідомо"
		if unknown:
			report["unknown_customer_rows"] += 1
		key = (src["date"], f"#{n}" if unknown else customer)
		groups.setdefault(key, []).append((src, n))

	# Один клієнт за день = одне замовлення, але різні ТТН, чек чи постачальник = окремі замовлення (рішення власника).
	orders = []
	for (day, _), group in groups.items():
		parts = split_group(group)
		if len(parts) > 1:
			report["split_groups"] += 1
		orders.extend((day, items, len(parts) > 1) for items in parts)

	counters = defaultdict(int)
	out = []
	for day, items, was_split in orders:
		counters[day] += 1
		order_id = f"{prefix}-{day.strftime('%Y%m%d')}-{counters[day]:03d}"
		report["orders"] += 1
		for key in ORDER_LEVEL:
			values = {_split_value(s, key) for s, _ in items if _split_value(s, key)}  # порожнє значення не конфліктує
			if len(values) > 1:
				report["conflicts"].append((order_id, key, sorted(values)[:4]))
		for src, n in items:
			amount, cost, weld, notes = split_money(src)
			sharpen = sharpen_line(src, amount - weld)
			sharpen_sum = sharpen[1] if sharpen else 0.0
			if sharpen and sharpen[1] < (src.get("sharpen_price") or 0.0):
				notes.append("заточку обмежено сумою замовлення")
			if day.year < 2000 or day.year > date.today().year + 1:
				notes.append("перевірити дату (рік)")
			if src["customer_id"] == "" or _norm(src["customer_id"]) == "невідомо":
				notes.append("клієнт невідомий → заглушка")
			if not src["item"]:
				src["item"] = UNSPECIFIED_ITEM
				notes.append("товар не вказано → Інше")
				report["rows_item_unspecified"] += 1
			qty = src["qty"]
			if not qty:
				qty = 1.0
				notes.append("к-сть не вказана → 1")
			if not has_money(src):
				report["rows_without_money"] += 1
			if was_split:
				notes.append("замовлення розділено за ТТН/чеком/постачальником")
			if _has_weld(src):
				report["weld_lines"] += 1
			elif calc_type in o.SAW and day < WELD_DATA_FROM:
				notes.append("даних про зварку немає")
			common = {
				"name": order_id, "date": day.strftime("%d.%m.%Y"), "channel": src["channel"],
				"customer_id": unknown_customer if (not src["customer_id"] or _norm(src["customer_id"]) == "невідомо") else src["customer_id"],
				"rate_client": src["rate_client"], "rate_manager": src["rate_manager"],
					"batch_no": src["batch"], "eur_usd": _eur_usd(src),
				"salary_paid": src["salary"], "manager": src["manager"], "payment_status": src["payment_status"],
				"delivery_status": src["delivery_status"], "docs": src["docs"], "receipt": src["receipt"],
				"supplier": src["supplier"], "carrier": src["carrier"], "ttn": src["ttn"],
			}
			saw = dict(common, item=src["item"], saw_length=src["length"], qty=qty, delivery_amount=src["delivery"],
					price_client=src["price_client"], price_supplier=src["price_dealer"], advance=src["advance"],  # аванс лише в рядку пили, зварка його не дублює
				amount=_money(amount - weld - sharpen_sum), cost=cost, profit=_money(amount - weld - sharpen_sum - cost), result="конвертація: " + "; ".join(notes) if notes else "")
			out.append(saw)
			if _has_weld(src):
				out.append(dict(common, item=WELD_ITEM, qty=qty, amount=weld, cost=0.0, profit=weld, result=""))
			if sharpen:
				report["sharpen_lines"] += 1
				out.append(dict(common, item=sharpen[0], qty=qty, amount=sharpen[1], cost=0.0, profit=sharpen[1], result=""))
			report["source_rows"] += 1
			report["sum_amount"] += amount
			report["sum_cost"] += cost
			report["sum_advance"] += src["advance"] or 0.0
			report["rows_with_price_client"] += 1 if src["price_client"] else 0
			report["rows_with_price_dealer"] += 1 if src["price_dealer"] else 0
			report["advance_orders_rows"] += 1 if src["advance"] else 0
			report["sum_profit"] += amount - cost
			report["sum_profit_source"] += src["profit"] if src["profit"] is not None else (amount - (src["cost"] or 0))
			if notes:
				report["rows_with_notes"] += 1
	report["lines"] = len(out)
	col_keys = [c[0] for c in o.columns_for(calc_type)]
	sheet_rows = [[("" if r.get(k) is None else r.get(k, "")) for k in col_keys] for r in out]
	return sheet_rows, dict(report), titles


def get_erp_channels(parsed):
	"""ID клієнта → відсортований список різних рекламних каналів у `Customer Manager` (персональні рядки менеджерів)."""
	ids = list({r["customer_id"] for _, r in parsed if r["customer_id"]})
	result = defaultdict(set)
	for i in range(0, len(ids), 1000):
		for row in frappe.get_all("Customer Manager", filters={"parent": ["in", ids[i:i + 1000]], "ad_channel": ["is", "set"]}, fields=["parent", "ad_channel"]):
			result[row.parent].add(row.ad_channel)
	return {k: sorted(v) for k, v in result.items()}


def resolve_customers_by_name(spreadsheet, parsed):
	"""Клієнт за назвою («контрагент») → ID: «адреса доставки» (ПІБ клієнта точно, один ID) → ERP (назва точно, один клієнт);
	інакше ID порожній (конвертер поставить заглушку «Невідомо»). Повертає звіт."""
	from collections import Counter

	from .orders_clients import ADDRESS_SHEET, cell_id, erp_indexes, norm

	values = spreadsheet.worksheet(ADDRESS_SHEET).get_all_values(value_render_option="UNFORMATTED_VALUE")
	header = [str(h).strip().lower() for h in values[0]]
	i_id, i_name = header.index("id клієнта"), header.index("піб клієнта")
	by_address = defaultdict(set)
	for row in values[1:]:
		if len(row) > i_name and str(row[i_name]).strip() and cell_id(row[i_id]):
			by_address[norm(row[i_name])].add(cell_id(row[i_id]))
	customers, by_name, _ = erp_indexes()
	result, stat, unmatched = {}, Counter(), Counter()
	for _, src in parsed:
		name = src["customer_name"]
		if not name:
			continue
		key = norm(name)
		if key not in result:
			ids = by_address.get(key, set())
			if len(ids) == 1 and next(iter(ids)) in customers:
				result[key] = next(iter(ids))
			elif len(by_name.get(key, ())) == 1:
				result[key] = next(iter(by_name[key]))
				stat["by_erp_name"] += 1
			else:
				result[key] = ""
		src["customer_id"] = result[key]
		if not result[key]:
			unmatched[name] += 1
	return {"customers_by_name_unmatched_rows": sum(unmatched.values()), "customers_by_name_unmatched": dict(unmatched.most_common(15)), **stat}


def get_unknown_customer():
	"""ID клієнта-заглушки «Невідомо» в ERP."""
	name = frappe.db.get_value("Customer", {"customer_name": UNKNOWN_CUSTOMER_NAME}, "name")
	if not name:
		raise frappe.ValidationError(f"У ERP немає клієнта-заглушки «{UNKNOWN_CUSTOMER_NAME}»: створіть його (один) перед конвертацією.")
	return name


def convert_orders_sheet(sheet_id, prefix="P1", limit=None, offset=0, calc_type="пили", dry_run=True,
		source_sheet=SOURCE_SHEET, target_sheet=o.ORDERS_SHEET, default_channel=None, default_supplier=None):
	"""Читає лист «Замовлення» (тільки читання) і готує рядки для `замовлення_erp` (T5.3б).

	`limit`/`offset` — скільки рядків джерела взяти і з якого пропустити (тест на перших N). Запис — лише у порожній лист обміну."""
	if isinstance(dry_run, str):
		dry_run = dry_run.lower() != "false"
	limit = int(limit) if limit not in (None, "", "None") else None
	offset = int(offset or 0)

	spreadsheet = o._get_client().open_by_key(sheet_id)
	values = spreadsheet.worksheet(source_sheet).get_all_values(value_render_option="UNFORMATTED_VALUE")
	if not values:
		raise frappe.ValidationError(f"Лист «{source_sheet}» порожній.")
	index = map_header(values[0])
	data = [(n, r) for n, r in enumerate(values[1:], start=2) if any(str(c).strip() for c in r)]
	data = data[offset: offset + limit if limit else None]
	parsed = [(n, parse_source_row(r, index)) for n, r in data]
	if "customer_id" not in index:  # віконка: у «Замовлення» лише назва клієнта («контрагент») — ID з «адреса доставки»
		report_names = resolve_customers_by_name(spreadsheet, parsed)
	rows, report, titles = convert_rows(parsed, prefix, get_unknown_customer(), calc_type, erp_channels=get_erp_channels(parsed), default_channel=default_channel, default_supplier=default_supplier)
	ids = {r["customer_id"] for _, r in parsed if r["customer_id"] and _norm(r["customer_id"]) != "невідомо"}
	existing = set(frappe.get_all("Customer", filters={"name": ["in", list(ids)]}, pluck="name")) if ids else set()
	report["customers_missing_in_erp"] = sorted(ids - existing)[:30]
	report["customers_missing_count"] = len(ids - existing)
	report["no_supplier_column"] = "supplier" not in index
	report.update(report_names if "customer_id" not in index else {})
	report.update({"sheet": spreadsheet.title, "source_rows_read": len(data), "offset": offset, "limit": limit, "dry_run": dry_run})

	if not dry_run:
		_write_target(spreadsheet, target_sheet, titles, rows)
		report["written_rows"] = len(rows)
	_print_report(report, titles, rows)
	return {k: v for k, v in report.items() if k != "samples"}


def _write_target(spreadsheet, target_sheet, titles, rows):
	import gspread as gs

	try:
		ws = spreadsheet.worksheet(target_sheet)
	except gs.exceptions.WorksheetNotFound:
		raise frappe.ValidationError(f"Немає листа «{target_sheet}»: спершу створіть його (orders_sync.create_orders_sheet).")
	header, body = o._read_header_and_body(ws)
	if [str(h).strip() for h in header][: len(titles)] != titles:
		raise frappe.ValidationError(f"Заголовки листа «{target_sheet}» не збігаються зі структурою: {header}")
	if body:
		raise frappe.ValidationError(
			f"Лист «{target_sheet}» уже містить {len(body)} рядків даних. Запис лише в порожній лист: очистіть рядки під заголовком вручну."
		)
	if ws.row_count < len(rows) + 1:
		ws.resize(rows=len(rows) + 10)
	for start in range(0, len(rows), 2000):
		chunk = rows[start: start + 2000]
		ws.update(values=chunk, range_name=f"A{start + 2}", value_input_option="RAW")


def _print_report(report, titles, rows):
	skip = {"samples", "conflicts"}
	print({k: (round(v, 2) if isinstance(v, float) else v) for k, v in report.items() if k not in skip})
	print(f"Конфліктів усередині замовлень: {len(report.get('conflicts', []))}", report.get("conflicts", [])[:8])
	print("Заголовки:", titles)
	for r in rows[:12]:
		print(r)
	if report.get("dry_run"):
		print("DRY RUN: лист не змінювався.")
