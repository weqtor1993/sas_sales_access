"""TZ-07 T4.2/T4.3 (R-44): розрахунок витрат, прибутку і відсотка ЗП замовлення за правилами `SAS Cost Rule`.

Витрати рядка = сума складових. Складова = правило (відсоток від бази або формула в гривнях).
Правила з однаковою назвою складової змагаються: постачальник → напрямок → усі, далі найпізніше
«діє з» ≤ дата замовлення. Різні складові додаються. Результат фіксується в таблиці
`sas_cost_lines` замовлення («з чого складаються витрати»).

Історичні замовлення (`sas_cost_fixed` = 1) і замовлення після «оплачено» не перераховуються.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

from . import dictionaries as d

BASE_SUM = "Сума клієнта (рядка)"
MODE_PCT = "Відсоток від бази"
MODE_FORMULA = "Формула"

VAT_OWN_MODES = {
	"знімає % від суми клієнта": 1,
	"зараховує % від суми клієнта як прибуток": 2,
	"зменшує чистий прибуток на %": 3,
}
# Спосіб оплати → постачальник, який допомагає оплатою з ПДВ за чужий товар (R-31).
VAT_HELPERS = {d.PAY_VAT_OMIKS: "Омікс", d.PAY_VAT_ALLTECH: "Аллтех"}

# Змінні для формул: назва → пояснення (показується на формі правила).
VARIABLES = {
	"сума_клієнта": "сума клієнта за рядок, грн (її вписує менеджер)",
	"к_сть": "кількість",
	"довжина": "довжина пили, м (0 у напрямках без пил)",
	"метраж": "довжина × к-сть для пил (0 в інших напрямках)",
	"ціна_входу": "ціна дилера (вхід) за одиницю чи метр, у валюті прайсу (€ або грн)",
	"ціна_клієнта": "ціна клієнта за одиницю чи метр (підказка з прайсу)",
	"курс_входу": "курс менеджера для ціни входу: 1, якщо ціна в гривнях, інакше курс менеджера рядка",
	"курс_менеджера": "курс менеджера рядка (EUR чи USD за правилами курсів)",
	"курс_клієнта": "курс клієнта рядка",
	"курс_usd": "курс менеджера USD (потрібен у віконці)",
	"коеф_євро_долар": "коефіцієнт € → $ із запасом (лише віконка, інакше 0)",
	"спайка": "сума спайки з прайсу, грн (0, якщо зварку не обрано)",
	"доставка": "доставка з рядка, грн",
	"дод_витрати": "додаткові витрати з рядка, грн",
	"новапей_відсоток": "% NovaPay з «Налаштувань курсів» (частка: 0,015 = 1,5 %). Береться лише при накладному платежі — множте на накладний_платіж",
	"закладений_відсоток": "закладений % постачальника з його умов (частка: 0,005 = 0,5 %)",
	"пдв": "ПДВ, грн: за способом оплати і умовами постачальника (допомога з чужим товаром; власний ПДВ — знімає %, зараховує % як прибуток, зменшує чистий прибуток). 0, якщо не застосовується",
	"спосіб_оплати": "спосіб оплати (текст)",
	"накладний_платіж": "1, якщо накладний платіж, інакше 0",
	"витрати_до_цього": "витрати рядка, пораховані складовими з меншим порядком",
}

SAFE_FUNCS = {"min": min, "max": max, "abs": abs, "round": round}


def sample_vars():
	"""Умовні значення всіх змінних: для перевірки формули при збереженні правила і кнопки «Перевірити»."""
	values = {name: 1.0 for name in VARIABLES}
	values.update(спосіб_оплати="", пдв_свій_режим=1, накладний_платіж=0)
	return values


def evaluate(formula, values):
	try:
		return flt(frappe.safe_eval(formula, None, {**SAFE_FUNCS, **values}))
	except ZeroDivisionError:
		return 0.0


def explain(formula, values):
	"""Формула і значення змінних, що в ній використані: «як пораховано» для таблиці витрат замовлення."""
	used = [name for name in VARIABLES if name in formula and name not in ("спосіб_оплати",)]
	if not used:
		return formula
	return formula + "   |   " + ", ".join(f"{name} = {flt(values.get(name)):g}" for name in used)


def check_formula(formula):
	"""Кидає помилку, якщо формула не обчислюється на умовних значеннях (синтаксис, невідомі змінні)."""
	if not (formula or "").strip():
		frappe.throw(_("Введіть формулу"))
	try:
		evaluate(formula, sample_vars())
	except Exception as exc:
		frappe.throw(_("Формула не працює: {0}. Доступні змінні: {1}").format(exc, ", ".join(VARIABLES)))


@frappe.whitelist()
def variables_help():
	return VARIABLES


@frappe.whitelist()
def test_formula(formula, values=None):
	"""Кнопка «Перевірити» на правилі: рахує формулу на заданих менеджером числах (інші змінні = 1)."""
	frappe.only_for("System Manager")
	vals = sample_vars()
	for key, value in (frappe.parse_json(values) if values else {}).items():
		if key in VARIABLES and key not in ("спосіб_оплати",):
			vals[key] = flt(value)
	try:
		return {"result": evaluate(formula, vals)}
	except Exception as exc:
		return {"error": str(exc)}


@frappe.whitelist()
def describe_formulas(cost_center=None, supplier=None, payment_method=None, on_date=None):
	"""Які правила діють для напрямку / постачальника / способу оплати на дату — у порядку розрахунку
	(аналог «рядка формул» таблиці): складова, область, діє з, формула."""
	frappe.only_for("System Manager")
	rows = []
	for rule in find_rules(supplier or None, cost_center or None, payment_method or None, on_date or nowdate()):
		formula = rule.formula if rule.mode == MODE_FORMULA else (
			f"{flt(rule.pct):g} % від суми клієнта"
		)
		scope = {"Усі": "усі", "Напрямок": rule.direction, "Постачальник": rule.supplier}[rule.scope_type]
		rows.append({
			"priority": rule.priority, "component": rule.component, "scope": f"{rule.scope_type}: {scope}",
			"valid_from": str(rule.valid_from), "formula": formula, "rule": rule.name,
			"payment_method": rule.payment_method or "",
		})
	return rows


# --- вибір правил ---------------------------------------------------------------------------

def find_rules(supplier, direction, payment_method, on_date):
	"""Чинні правила для рядка, відсортовані за порядком розрахунку: по одному на складову."""
	on_date = getdate(on_date)
	rows = frappe.get_all(
		"SAS Cost Rule",
		filters={"enabled": 1, "valid_from": ["<=", on_date]},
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


def novapay_pct():
	"""% NovaPay з «Налаштувань курсів»; поки налаштування не збережені — 1,5."""
	if frappe.db.exists("Singles", {"doctype": "SAS Rate Settings", "field": "novapay_pct"}):
		return flt(frappe.db.get_single_value("SAS Rate Settings", "novapay_pct"))
	return 1.5


def _helper_pct(method, on_date):
	name = VAT_HELPERS.get(method)
	if not name:
		return 0.0
	supplier = frappe.db.get_value("Supplier", {"supplier_name": name}, "name") or (
		name if frappe.db.exists("Supplier", name) else None
	)
	terms = _terms(supplier, on_date)
	return flt(terms.vat_foreign_pct) / 100 if terms else 0.0


def row_variables(doc, row, on_date):
	"""(змінні для формул, параметри ПДВ: режим, частка власного ПДВ, частка допомоги)."""
	from . import rates

	method = doc.get("sas_payment_method") or ""
	terms = _terms(row.get("supplier"), on_date)
	length = flt(row.get("sas_length_m"))
	qty = flt(row.get("qty"))
	basis = flt(row.get("sas_total_m")) if length else qty
	currency = row.get("sas_price_currency") or row.get("sas_rate_currency") or "EUR"
	rate_manager = flt(row.get("sas_rate_manager"))
	fx = 1.0 if currency == "UAH" else rate_manager
	eur_usd = flt(doc.get("sas_eur_usd"))
	rate_usd = 0.0
	if eur_usd:
		direction = row.get("cost_center") or doc.get("cost_center")
		rate_usd = flt((rates.resolve("USD", row.get("supplier"), direction, on_date) or {}).get("manager"))
	price = flt(row.get("sas_price_supplier"))
	reserve = flt((terms or {}).get("reserve_pct")) / 100
	helper = _helper_pct(method, on_date)
	own_mode = VAT_OWN_MODES.get((terms or {}).get("vat_own_mode") or "", 0) if method == d.PAY_VAT else 0
	own_pct = flt((terms or {}).get("vat_own_pct")) / 100 if own_mode else 0.0
	values = {
		"новапей_відсоток": novapay_pct() / 100,
		"сума_клієнта": flt(row.get("amount")),
		"к_сть": qty,
		"довжина": length,
		"метраж": flt(row.get("sas_total_m")) if length else 0.0,
		"ціна_входу": price,
		"ціна_клієнта": flt(row.get("sas_price_client")),
		"курс_входу": fx,
		"курс_менеджера": rate_manager,
		"курс_клієнта": flt(row.get("sas_rate_client")),
		"курс_usd": rate_usd,
		"коеф_євро_долар": eur_usd,
		"спайка": flt(row.get("sas_weld_amount")) if row.get("sas_weld") else 0.0,
		"доставка": flt(row.get("sas_delivery_amount")),
		"дод_витрати": flt(row.get("sas_extra_cost")),
		"закладений_відсоток": reserve,
		"пдв": 0.0,
		"спосіб_оплати": method,
		"накладний_платіж": 1 if method == d.PAY_COD else 0,
		"витрати_до_цього": 0.0,
	}
	return values, (own_mode, own_pct, helper)


def _vat_amount(vat, total, base_cost):
	"""Сума ПДВ рядка. `base_cost` — витрати без ПДВ (потрібні режимам 2 і 3)."""
	own_mode, own_pct, helper = vat
	amount = helper * total
	if own_mode == 1:  # постачальник знімає % від суми клієнта
		amount += own_pct * total
	elif own_mode == 2:  # зараховує % від суми як прибуток: витрати = (1 − %) × сума
		amount += (1 - own_pct) * total - base_cost
	elif own_mode == 3:  # зменшує чистий прибуток на %
		amount += own_pct * max(total - base_cost, 0)
	return amount


def _run_rules(rules, values):
	lines = []
	values["витрати_до_цього"] = 0.0
	for rule in rules:
		if rule.mode == MODE_PCT:
			base = values["сума_клієнта"]
			amount = flt(rule.pct) / 100 * base
			text = f"{flt(rule.pct):g} % від суми клієнта ({base:,.2f})"
		else:
			amount = evaluate(rule.formula, values)
			text = explain(rule.formula, values)
		amount = round(amount, 2)
		values["витрати_до_цього"] = round(values["витрати_до_цього"] + amount, 2)
		lines.append((rule.name, rule.component, amount, text))
	return lines


def row_costs(doc, row, on_date):
	"""[(правило, складова, сума, пояснення)] для рядка.

	Два проходи: спершу формули з `пдв` = 0, потім `пдв` рахується від одержаних витрат і формули рахуються знову."""
	values, vat = row_variables(doc, row, on_date)
	direction = row.get("cost_center") or doc.get("cost_center")
	rules = find_rules(row.get("supplier"), direction, doc.get("sas_payment_method"), on_date)
	lines = _run_rules(rules, values)
	if (vat[0] or vat[2]) and any(r.mode == MODE_FORMULA and "пдв" in (r.formula or "") for r in rules):
		values["пдв"] = round(_vat_amount(vat, values["сума_клієнта"], sum(line[2] for line in lines)), 2)
		lines = _run_rules(rules, values)
	return lines


# --- замовлення -----------------------------------------------------------------------------

def _price_for(item_code, supplier, on_date):
	rows = frappe.get_all(
		"Item Price",
		filters={"item_code": item_code, "supplier": supplier, "buying": 1},
		fields=["price_list_rate", "currency", "valid_from", "valid_upto", "sas_rrp", "sas_weld_in", "sas_weld_in_currency", "sas_is_stale"],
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


def fill_row_defaults(doc, row, on_date):
	"""Порожні поля рядка: метраж, ціна дилера (знімок з прайсу), підказка ціни клієнта, спайка.

	Ручні значення не перезаписуються. Без знижок (їх додасть калькулятор, етап 8)."""
	if row.get("sas_length_m"):
		row.sas_total_m = flt(row.sas_length_m) * flt(row.qty)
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
	if row.get("sas_weld") and not row.get("sas_weld_amount") and price.sas_weld_in:
		fx = 1.0 if price.sas_weld_in_currency == "UAH" else flt(row.get("sas_rate_manager"))
		row.sas_weld_amount = round(flt(price.sas_weld_in) * flt(row.qty) * fx, 2)


def apply_costs(doc, method=None):
	"""validate замовлення: заповнює порожні поля рядків, рахує витрати, прибуток, маржу, % ЗП."""
	before = doc.get_doc_before_save()
	if doc.get("sas_cost_fixed") or (before and before.get("sas_payment_status") == d.PAY_STATUS_PAID):
		return
	on_date = doc.get("transaction_date") or nowdate()
	doc.set("sas_cost_lines", [])
	total_cost = revenue = 0.0
	for row in doc.get("items") or []:
		fill_row_defaults(doc, row, on_date)
		revenue += flt(row.get("amount"))
		row_cost = 0.0
		for rule, component, amount, text in row_costs(doc, row, on_date):
			total_cost += amount
			row_cost += amount
			doc.append("sas_cost_lines", {
				"item_code": row.get("item_code"), "component": component, "amount": amount,
				"rule": rule, "formula_text": text,
			})
		if row.get("amount") and row_cost > flt(row.get("amount")):
			frappe.msgprint(
				_("Позиція «{0}»: витрати {1} більші за суму клієнта {2} — збиток").format(
					row.get("item_code"), round(row_cost, 2), flt(row.get("amount"))
				),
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
