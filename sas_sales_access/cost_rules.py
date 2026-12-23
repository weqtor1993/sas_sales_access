"""TZ-07 T4.2/T4.3 (R-44), T4.2б (R-51): розрахунок витрат, прибутку і відсотка ЗП замовлення за правилами `SAS Cost Rule`.

Правило має **рівень**: «Позиція» рахується по кожному рядку замовлення, «Замовлення» — один раз на все замовлення
(фікси, мінімуми, ступінчасті відсотки, ПДВ). Замовлення = один напрямок і один постачальник (R-51).
Складова = правило (відсоток від бази або формула в гривнях). Правила з однаковою назвою складової змагаються:
постачальник → напрямок → усі, далі найпізніше «діє з» ≤ дата замовлення. Різні складові додаються. Результат
фіксується в таблиці `sas_cost_lines` замовлення («з чого складаються витрати»; рядок рівня «Замовлення» без позиції).

Історичні замовлення (`sas_cost_fixed` = 1) і замовлення після «оплачено» не перераховуються.
Маржа і прибуток — по замовленню, не по позиції.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

from . import dictionaries as d

BASE_SUM = "Сума клієнта (рядка)"
MODE_PCT = "Відсоток від бази"
MODE_FORMULA = "Формула"
LEVEL_ROW = "Позиція"
LEVEL_ORDER = "Замовлення"

VAT_OWN_MODES = {
	"знімає % від суми клієнта": 1,
	"зараховує % від суми клієнта як прибуток": 2,
	"зменшує чистий прибуток на %": 3,
}
# Спосіб оплати → постачальник, який допомагає оплатою з ПДВ за чужий товар (R-31).
VAT_HELPERS = {d.PAY_VAT_OMIKS: "Омікс", d.PAY_VAT_ALLTECH: "Аллтех"}

# Змінні рівня «Позиція»: назва → пояснення (показується на формі правила).
ROW_VARIABLES = {
	"сума_клієнта": "сума клієнта за рядок, грн (її вписує менеджер)",
	"к_сть": "кількість (для полотна — метри)",
	"ціна_входу": "ціна дилера (вхід) за одиницю чи метр, у валюті прайсу (€ або грн)",
	"ціна_клієнта": "ціна клієнта за одиницю чи метр (підказка з прайсу)",
	"курс_входу": "курс менеджера для ціни входу цієї позиції: 1, якщо ціна в гривнях, інакше курс менеджера (EUR чи USD) за валютою позиції",
	"курс_клієнта": "курс клієнта рядка",
	"курс_usd": "курс менеджера USD (потрібен у віконці)",
	"коеф_євро_долар": "коефіцієнт € → $ із запасом (лише віконка, інакше 0)",
	"доставка": "доставка з рядка, грн",
	"дод_витрати": "додаткові витрати з рядка, грн",
	"спосіб_оплати": "спосіб оплати (текст)",
	"накладний_платіж": "1, якщо накладний платіж, інакше 0",
	"комісія_новапей": "комісія NovaPay рядка, грн: % з довідника «Умови NovaPay» на дату замовлення від суми клієнта; 0, якщо спосіб оплати не «накладний платіж»",
	"комісія_постачальника": "закладена комісія постачальника рядка, грн: закладений % з його умов від суми клієнта",
	"комісія_переказу": "комісія за переказ коштів постачальнику, грн: % з довідника «Умови комісії за переказ» (на постачальника і дату замовлення) від закупівлі позиції; 0, якщо для постачальника комісії не задано. Закупівля — к_сть * ціна_входу * курс_входу, а в позиції з коефіцієнтом € → $ (Кьоніг) — к_сть * ціна_входу * коеф_євро_долар * курс_usd",
	"витрати_на_пдв": "витрати на ПДВ рядка, грн: за способом оплати й умовами постачальника (допомога з чужим товаром; власний ПДВ — знімає %, зараховує % як прибуток, зменшує чистий прибуток). Враховує закупівлю, доставку, дод. витрати і обидві комісії. 0, якщо ПДВ не застосовується",
}
# Змінні рівня «Замовлення» (одне обчислення на все замовлення).
ORDER_VARIABLES = {
	"сума_замовлення": "сума клієнта за все замовлення, грн (сума рядків)",
	"к_сть_позицій": "кількість рядків у замовленні",
	"витрати_позицій": "сума витрат усіх рядків (правила рівня «Позиція»), грн",
	"новапей_відсоток": "% NovaPay з довідника «Умови NovaPay» на дату замовлення (частка: 0,015 = 1,5 %). Береться лише при накладному платежі — умовою на спосіб оплати",
	"закладений_відсоток": "закладений % постачальника замовлення з його умов (частка: 0,005 = 0,5 %)",
	"спосіб_оплати": "спосіб оплати (текст)",
	"накладний_платіж": "1, якщо накладний платіж, інакше 0",
	"витрати_до_цього": "витрати позицій плюс складові рівня «Замовлення» з меншим порядком",
	"пдв_від(база)": "функція: ПДВ, грн — за способом оплати і умовами постачальника (допомога з чужим товаром; власний ПДВ — знімає %, зараховує % як прибуток, зменшує чистий прибуток). База — витрати без ПДВ, зазвичай `витрати_до_цього`. 0, якщо ПДВ не застосовується",
}
FUNCTION_NAMES = ("пдв_від",)  # лише рівень «Замовлення»

SAFE_FUNCS = {"min": min, "max": max, "abs": abs, "round": round}


def variables_for(level):
	return ORDER_VARIABLES if level == LEVEL_ORDER else ROW_VARIABLES


def _var_names(level):
	return [k for k in variables_for(level) if "(" not in k] + (list(FUNCTION_NAMES) if level == LEVEL_ORDER else [])


def sample_vars(level=LEVEL_ROW):
	"""Умовні значення всіх змінних: для перевірки формули при збереженні правила і кнопки «Перевірити»."""
	values = {name: 1.0 for name in variables_for(level) if "(" not in name}
	values.update(спосіб_оплати="", накладний_платіж=0)
	if level == LEVEL_ORDER:
		values["пдв_від"] = lambda base=0: flt(base)
	return values


def evaluate(formula, values):
	try:
		return flt(frappe.safe_eval(formula, None, {**SAFE_FUNCS, **values}))
	except ZeroDivisionError:
		return 0.0


def explain(formula, values):
	"""Формула і значення змінних, що в ній використані: «як пораховано» для таблиці витрат замовлення."""
	used = [
		name for name in values
		if name in formula and name not in ("спосіб_оплати",) and not callable(values[name])
	]
	if not used:
		return formula
	return formula + "   |   " + ", ".join(f"{name} = {flt(values.get(name)):g}" for name in used)


def check_formula(formula, level=LEVEL_ROW):
	"""Кидає помилку, якщо формула не обчислюється на умовних значеннях (синтаксис, невідомі змінні)."""
	if not (formula or "").strip():
		frappe.throw(_("Введіть формулу"))
	try:
		evaluate(formula, sample_vars(level))
	except Exception as exc:
		frappe.throw(_("Формула не працює: {0}. Доступні змінні рівня «{2}»: {1}").format(exc, ", ".join(_var_names(level)), level))


@frappe.whitelist()
def variables_help(level=None):
	return variables_for(level or LEVEL_ROW)


@frappe.whitelist()
def test_formula(formula, values=None, level=None):
	"""Кнопка «Перевірити» на правилі: рахує формулу на заданих менеджером числах (інші змінні = 1)."""
	frappe.only_for("System Manager")
	level = level or LEVEL_ROW
	vals = sample_vars(level)
	for key, value in (frappe.parse_json(values) if values else {}).items():
		if key in vals and key not in ("спосіб_оплати",) and not callable(vals[key]):
			vals[key] = flt(value)
	try:
		return {"result": evaluate(formula, vals)}
	except Exception as exc:
		return {"error": str(exc)}


@frappe.whitelist()
def describe_formulas(cost_center=None, supplier=None, payment_method=None, on_date=None):
	"""Які правила діють для напрямку / постачальника / способу оплати на дату — у порядку розрахунку
	(аналог «рядка формул» таблиці): рівень, складова, область, діє з, формула."""
	frappe.only_for("System Manager")
	rows = []
	for level in (LEVEL_ROW, LEVEL_ORDER):
		for rule in find_rules(supplier or None, cost_center or None, payment_method or None, on_date or nowdate(), level):
			formula = rule.formula if rule.mode == MODE_FORMULA else (
				f"{flt(rule.pct):g} % від суми клієнта"
			)
			scope = {"Усі": "усі", "Напрямок": rule.direction, "Постачальник": rule.supplier}[rule.scope_type]
			rows.append({
				"level": level, "priority": rule.priority, "component": rule.component, "scope": f"{rule.scope_type}: {scope}",
				"valid_from": str(rule.valid_from), "formula": formula, "rule": rule.name,
				"payment_method": rule.payment_method or "",
			})
	return rows


# --- вибір правил ---------------------------------------------------------------------------

def find_rules(supplier, direction, payment_method, on_date, level=LEVEL_ROW):
	"""Чинні правила рівня `level`, відсортовані за порядком розрахунку: по одному на складову."""
	on_date = getdate(on_date)
	rows = frappe.get_all(
		"SAS Cost Rule",
		filters={"enabled": 1, "valid_from": ["<=", on_date], "level": level},
		fields=["name", "component", "scope_type", "direction", "supplier", "payment_method",
			"valid_from", "priority", "mode", "pct", "base", "formula", "creation"],
	)
	rank = {"Постачальник": 3, "Напрямок": 2, "Усі": 1}
	best = {}
	for r in rows:
		if r.scope_type == "Постачальник" and r.supplier != supplier:
			continue
		if r.scope_type == "Напрямок" and r.direction != direction:
			continue
		if r.payment_method and r.payment_method != payment_method:
			continue
		key = (rank[r.scope_type], 1 if r.payment_method else 0, getdate(r.valid_from), str(r.creation))
		if r.component not in best or key > best[r.component][0]:
			best[r.component] = (key, r)
	return sorted((r for _, r in best.values()), key=lambda r: (r.priority, r.component))


# --- змінні рядка ---------------------------------------------------------------------------

def _terms(supplier, on_date):
	from sas_sales_access.sas_sales_access.doctype.sas_supplier_terms.sas_supplier_terms import get_supplier_terms

	return get_supplier_terms(supplier, on_date) if supplier else None


def novapay_pct(on_date=None):
	"""% NovaPay на дату з довідника «Умови NovaPay» (діє з); немає запису — 0."""
	from sas_sales_access.sas_sales_access.doctype.sas_novapay_terms.sas_novapay_terms import get_novapay_pct

	return get_novapay_pct(on_date)


def transfer_pct(supplier, on_date=None):
	"""% комісії за переказ коштів постачальнику на дату (довідник «Умови комісії за переказ»); немає запису — 0."""
	from sas_sales_access.sas_sales_access.doctype.sas_transfer_terms.sas_transfer_terms import get_transfer_pct

	return get_transfer_pct(supplier, on_date)


def _helper_pct(method, on_date):
	name = VAT_HELPERS.get(method)
	if not name:
		return 0.0
	supplier = frappe.db.get_value("Supplier", {"supplier_name": name}, "name") or (
		name if frappe.db.exists("Supplier", name) else None
	)
	terms = _terms(supplier, on_date)
	return flt(terms.vat_foreign_pct) / 100 if terms else 0.0


def _vat_params(doc, on_date):
	"""Параметри ПДВ замовлення: (режим власного ПДВ, його %, % допомоги з чужим товаром) за умовами постачальника замовлення."""
	method = doc.get("sas_payment_method") or ""
	terms = _terms(order_supplier(doc), on_date)
	helper = _helper_pct(method, on_date)
	own_mode = VAT_OWN_MODES.get((terms or {}).get("vat_own_mode") or "", 0) if method == d.PAY_VAT else 0
	own_pct = flt((terms or {}).get("vat_own_pct")) / 100 if own_mode else 0.0
	return own_mode, own_pct, helper


def _vat_functions(vat, revenue):
	return {"пдв_від": lambda base=0: round(_vat_amount(vat, revenue, flt(base)), 2)}


def _reserve_pct(doc, on_date):
	terms = _terms(order_supplier(doc), on_date)
	return flt((terms or {}).get("reserve_pct")) / 100


def row_variables(doc, row, on_date):
	"""Змінні для формул рівня «Позиція»."""
	from . import rates

	method = doc.get("sas_payment_method") or ""
	qty = flt(row.get("qty"))
	currency = row.get("sas_price_currency") or row.get("sas_rate_currency") or "EUR"
	rate_manager = flt(row.get("sas_rate_manager"))
	fx = 1.0 if currency == "UAH" else rate_manager
	eur_usd = flt(doc.get("sas_eur_usd"))
	rate_usd = 0.0
	if eur_usd:
		direction = doc.get("cost_center") or row.get("cost_center")
		rate_usd = flt((rates.resolve("USD", row.get("supplier"), direction, on_date) or {}).get("manager"))
	amount = flt(row.get("amount"))
	price, delivery, extra = flt(row.get("sas_price_supplier")), flt(row.get("sas_delivery_amount")), flt(row.get("sas_extra_cost"))
	cod = method == d.PAY_COD
	# готові суми в гривнях: логіка (умови, відсотки, режими ПДВ) — тут, у формулі лишається просте додавання
	novapay = round(novapay_pct(on_date) / 100 * amount, 2) if cod else 0.0
	reserve = round(_reserve_pct(doc, on_date) * amount, 2)
	# закупівля: у позиції з коефіцієнтом € → $ платимо в доларах (євро × коеф × курс долара), інакше ціна × курс входу
	purchase = qty * price * (eur_usd * rate_usd if eur_usd and rate_usd else fx)
	transfer = round(transfer_pct(row.get("supplier") or order_supplier(doc), on_date) / 100 * purchase, 2)
	base = purchase + delivery + extra + novapay + reserve + transfer  # витрати рядка без ПДВ
	vat = round(_vat_amount(_vat_params(doc, on_date), amount, base), 2)
	return {
		"сума_клієнта": amount,
		"к_сть": qty,
		"ціна_входу": price,
		"ціна_клієнта": flt(row.get("sas_price_client")),
		"курс_входу": fx,
		"курс_клієнта": flt(row.get("sas_rate_client")),
		"курс_usd": rate_usd,
		"коеф_євро_долар": eur_usd,
		"доставка": delivery,
		"дод_витрати": extra,
		"спосіб_оплати": method,
		"накладний_платіж": 1 if cod else 0,
		"комісія_новапей": novapay,
		"комісія_постачальника": reserve,
		"комісія_переказу": transfer,
		"витрати_на_пдв": vat,
	}


def order_supplier(doc):
	"""Постачальник замовлення (R-51: один на замовлення): перший заповнений у рядках."""
	return next((r.get("supplier") for r in doc.get("items") or [] if r.get("supplier")), None)


def order_variables(doc, on_date, revenue, rows_cost):
	"""Змінні для формул рівня «Замовлення» (і параметри ПДВ)."""
	method = doc.get("sas_payment_method") or ""
	reserve = _reserve_pct(doc, on_date)
	vat = _vat_params(doc, on_date)
	return {
		"сума_замовлення": revenue,
		"к_сть_позицій": len(doc.get("items") or []),
		"витрати_позицій": rows_cost,
		"новапей_відсоток": novapay_pct(on_date) / 100,
		"закладений_відсоток": reserve,
		"спосіб_оплати": method,
		"накладний_платіж": 1 if method == d.PAY_COD else 0,
		"витрати_до_цього": rows_cost,
		**_vat_functions(vat, revenue),
	}


def _vat_amount(vat, total, base_cost):
	"""Сума ПДВ замовлення. `base_cost` — витрати без ПДВ (потрібні режимам 2 і 3)."""
	own_mode, own_pct, helper = vat
	amount = helper * total
	if own_mode == 1:  # постачальник знімає % від суми клієнта
		amount += own_pct * total
	elif own_mode == 2:  # зараховує % від суми як прибуток: витрати = (1 − %) × сума
		amount += (1 - own_pct) * total - base_cost
	elif own_mode == 3:  # зменшує чистий прибуток на %
		amount += own_pct * max(total - base_cost, 0)
	return amount


def _run_rules(rules, values, sum_key):
	lines = []
	for rule in rules:
		if rule.mode == MODE_PCT:
			base = values[sum_key]
			amount = flt(rule.pct) / 100 * base
			text = f"{flt(rule.pct):g} % від суми клієнта ({base:,.2f})"
		else:
			amount = evaluate(rule.formula, values)
			text = explain(rule.formula, values)
		amount = round(amount, 2)
		if "витрати_до_цього" in values:  # лише рівень «Замовлення»
			values["витрати_до_цього"] = round(values["витрати_до_цього"] + amount, 2)
		lines.append((rule.name, rule.component, amount, text))
	return lines


def row_costs(doc, row, on_date):
	"""[(правило, складова, сума, пояснення)] для рядка: правила рівня «Позиція»."""
	values = row_variables(doc, row, on_date)
	direction = doc.get("cost_center") or row.get("cost_center")  # напрямок замовлення важливіший за рядок
	rules = find_rules(row.get("supplier"), direction, doc.get("sas_payment_method"), on_date, LEVEL_ROW)
	return _run_rules(rules, values, "сума_клієнта")


def order_costs(doc, on_date, revenue, rows_cost):
	"""[(правило, складова, сума, пояснення)] для замовлення: правила рівня «Замовлення», один раз."""
	values = order_variables(doc, on_date, revenue, rows_cost)
	rules = find_rules(order_supplier(doc), doc.get("cost_center"), doc.get("sas_payment_method"), on_date, LEVEL_ORDER)
	return _run_rules(rules, values, "сума_замовлення")


# --- замовлення -----------------------------------------------------------------------------

def _price_for(item_code, supplier, on_date):
	rows = frappe.get_all(
		"Item Price",
		filters={"item_code": item_code, "supplier": supplier, "buying": 1},
		fields=["price_list_rate", "currency", "valid_from", "valid_upto", "sas_rrp", "sas_rrp_currency", "sas_is_stale"],
		order_by="valid_from desc, creation desc",
	)
	on_date = getdate(on_date)
	for r in rows:
		if r.valid_from and getdate(r.valid_from) > on_date:
			continue
		if r.valid_upto and getdate(r.valid_upto) < on_date:
			continue
		return r
	return None


CLIENT_FX_CURRENCIES = ("EUR", "USD")


def fill_client_prices(doc, method=None):
	"""before_validate: ціна клієнта (РРЦ) і її валюта з прайсу, ціна для клієнта в гривнях = РРЦ × курс клієнта (R-53).

	Ручну ціну (відмінну від останньої автоматичної) не чіпаємо. Рахується до розрахунку сум ERPNext, тож вартість рядка
	і підсумки замовлення одразу правильні."""
	on_date = doc.get("transaction_date") or nowdate()
	for row in doc.get("items") or []:
		if row.get("item_code") and row.get("supplier"):
			price = _price_for(row.item_code, row.supplier, on_date)
			if price:
				if not row.get("sas_price_client") and price.sas_rrp:
					row.sas_price_client = price.sas_rrp
				if not row.get("sas_price_client_currency"):
					row.sas_price_client_currency = price.sas_rrp_currency or price.currency
		if not flt(row.get("sas_price_client")):
			continue
		currency = row.get("sas_price_client_currency")
		factor = flt(row.get("sas_rate_client")) if currency in CLIENT_FX_CURRENCIES else 1
		if not factor:
			continue
		auto = round(flt(row.sas_price_client) * factor, 2)
		if not flt(row.get("rate")) or flt(row.get("rate")) == flt(row.get("sas_rate_auto")):
			row.rate = auto
			row.sas_rate_auto = auto


def fill_row_defaults(doc, row, on_date):
	"""Порожні поля рядка: ціна дилера (знімок з прайсу), підказка ціни клієнта.

	Ручні значення не перезаписуються. Без знижок (їх додасть калькулятор, етап 8)."""
	if not (row.get("item_code") and row.get("supplier")):
		return
	price = _price_for(row.item_code, row.supplier, on_date)
	if not price:
		return
	if price.sas_is_stale:
		frappe.msgprint(
			_("Ціна позиції «{0}» у постачальника {1} застаріла — перевірте її").format(row.item_code, row.supplier),
			indicator="orange", alert=True,
		)
	if not row.get("sas_price_supplier"):
		row.sas_price_supplier = price.price_list_rate
		row.sas_price_currency = price.currency
	if not row.get("sas_price_client") and price.sas_rrp:
		row.sas_price_client = price.sas_rrp


def apply_costs(doc, method=None):
	"""validate замовлення: заповнює порожні поля рядків, рахує витрати (позиції, потім замовлення), прибуток, маржу, % ЗП."""
	before = doc.get_doc_before_save()
	if doc.get("sas_cost_fixed") or (before and before.get("sas_payment_status") == d.PAY_STATUS_PAID):
		return
	on_date = doc.get("transaction_date") or nowdate()
	doc.set("sas_cost_lines", [])
	rows_cost = revenue = 0.0
	suppliers = set()
	for row in doc.get("items") or []:
		fill_row_defaults(doc, row, on_date)
		revenue += flt(row.get("amount"))
		if row.get("supplier"):
			suppliers.add(row.get("supplier"))
		row_sum = 0.0
		for rule, component, amount, text in row_costs(doc, row, on_date):
			rows_cost += amount
			row_sum += amount
			doc.append("sas_cost_lines", {
				"item_code": row.get("item_code"), "component": component, "amount": amount,
				"rule": rule, "formula_text": text,
			})
		# підсумок по позиції для таблиці (лише позиційні витрати; комісії і ПДВ — на рівні замовлення)
		row.sas_row_cost = round(row_sum, 2)
		row.sas_row_profit = round(flt(row.get("amount")) - row_sum, 2)
		row.sas_row_margin = round(row.sas_row_profit / flt(row.get("amount")) * 100, 2) if flt(row.get("amount")) else 0
	if len(suppliers) > 1:
		frappe.msgprint(
			_("У замовленні різні постачальники ({0}): замовлення має бути на одного постачальника, умови беруться з {1}").format(
				", ".join(sorted(suppliers)), order_supplier(doc)
			),
			indicator="orange", alert=True,
		)
	total_cost = rows_cost
	for rule, component, amount, text in order_costs(doc, on_date, revenue, rows_cost):
		total_cost += amount
		doc.append("sas_cost_lines", {"item_code": None, "component": component, "amount": amount, "rule": rule, "formula_text": text})
	if revenue and total_cost > revenue:
		frappe.msgprint(
			_("Витрати замовлення {0} більші за суму клієнта {1} — збиток").format(round(total_cost, 2), round(revenue, 2)),
			indicator="orange", alert=True,
		)
	doc.sas_cost_total = round(total_cost, 2)
	doc.sas_profit = round(revenue - total_cost, 2)
	doc.sas_margin = round(doc.sas_profit / revenue * 100, 2) if revenue else 0
	_fill_salary_percent(doc, on_date)


def _fill_salary_percent(doc, on_date):
	from .salary import salary_percent

	if doc.get("sas_manager"):
		doc.sas_salary_percent = salary_percent(
			doc.sas_manager, doc.get("cost_center"), doc.get("sas_sales_source"), on_date
		)
