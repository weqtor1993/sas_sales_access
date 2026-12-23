"""TZ-07 R-60 (рішення власника 2026-12-23): формули витрат Вторинки (напрямок) і постачальника Кьоніг (віконка). Ідемпотентно.

Вторинка (область «Напрямок») — така сама побудова, як у Первинки-1/2:
  «Закупівля позиції» (позиція): к_сть * ціна_входу * курс_входу + доставка + дод_витрати;
  «Комісії» (замовлення): NovaPay (накладний платіж) + закладений % постачальника від суми замовлення;
  «ПДВ» (замовлення): пдв_від(витрати_до_цього) за способом оплати й умовами постачальника.

Кьоніг (область «Постачальник», тобто формула не залежить від напрямку):
  (к_сть * ціна_входу_€ * коеф_євро_долар + комісія за переказ) * курс_менеджера_$ + дод_витрати + доставка + ПДВ.
  «Закупівля позиції»: к_сть * ціна_входу * коеф_євро_долар * курс_usd + доставка + дод_витрати;
  «Комісія за переказ» (позиція): 4 % від закупівлі в $ × курс $ — окремою складовою, щоб її видно в «З чого складаються
  витрати» і можна міняти з адмінки (дата «діє з»); 4 % за рішенням власника 2026-12-23 (зміни — новим правилом з датою «діє з»);
  «ПДВ» (замовлення): пдв_від(витрати_до_цього).
Закладений % (комісії) для Кьоніга не застосовується: комісія постачальника вже в комісії за переказ.
Постачальнику Кьоніг вмикається перемикач «Постачає партіями».
"""

import frappe

VALID_FROM = "2020-01-01"
POSITION, TRANSFER, COMMISSIONS, VAT = "Закупівля позиції", "Комісія за переказ", "Комісії", "ПДВ"

SECONDARY_POSITION = "к_сть * ціна_входу * курс_входу + доставка + дод_витрати"
SECONDARY_COMMISSIONS = (
	"(новапей_відсоток * сума_замовлення if спосіб_оплати == \"накладний платіж\" else 0)"
	" + закладений_відсоток * сума_замовлення"
)
VAT_FORMULA = "пдв_від(витрати_до_цього)"

KONIG_PURCHASE = "к_сть * ціна_входу * коеф_євро_долар * курс_usd"
KONIG_POSITION = KONIG_PURCHASE + " + доставка + дод_витрати"
KONIG_TRANSFER_PCT = 0.04
KONIG_TRANSFER = f"{KONIG_TRANSFER_PCT} * {KONIG_PURCHASE}"

NOTE_SECONDARY = "Вторинка (R-60): та сама побудова, що Первинка-1/2; закладений % і ПДВ беруться з умов постачальника."
NOTE_KONIG = (
	"Кьоніг (R-60), формула власника: (к_сть * ціна € * коеф. € → $ + комісія за переказ) * курс менеджера $ + дод. витрати + доставка + ПДВ. "
	"Правило постачальника, а не напрямку."
)


def _ensure(component, level, formula, priority, note, **scope):
	filters = {"component": component, "level": level, "valid_from": VALID_FROM, **scope}
	if frappe.db.exists("SAS Cost Rule", filters):
		return False
	frappe.get_doc({
		"doctype": "SAS Cost Rule", "component": component, "level": level, "enabled": 1, "valid_from": VALID_FROM,
		"priority": priority, "mode": "Формула", "formula": formula, "note": note, **scope,
	}).insert(ignore_permissions=True)
	return True


def find_konig():
	for name in frappe.get_all("Supplier", fields=["name", "supplier_name"]):
		low = f"{name.name} {name.supplier_name}".lower()
		if any(part in low for part in ("konig", "könig", "кьоніг", "кёниг")):
			return name.name
	return None


def execute():
	from sas_sales_access.install import ensure_price_base

	ensure_price_base()  # поле постачальника «Постачає партіями» (патчі йдуть до after_migrate)
	frappe.clear_cache(doctype="Supplier")

	for direction in frappe.get_all("Cost Center", filters={"cost_center_name": ["like", "%Вторинка%"]}, pluck="name"):
		scope = {"scope_type": "Напрямок", "direction": direction}
		_ensure(POSITION, "Позиція", SECONDARY_POSITION, 10, NOTE_SECONDARY, **scope)
		_ensure(COMMISSIONS, "Замовлення", SECONDARY_COMMISSIONS, 50, NOTE_SECONDARY, **scope)
		_ensure(VAT, "Замовлення", VAT_FORMULA, 60, NOTE_SECONDARY, **scope)

	konig = find_konig()
	if konig:
		scope = {"scope_type": "Постачальник", "supplier": konig}
		_ensure(POSITION, "Позиція", KONIG_POSITION, 10, NOTE_KONIG, **scope)
		_ensure(TRANSFER, "Позиція", KONIG_TRANSFER, 20, NOTE_KONIG, **scope)
		_ensure(VAT, "Замовлення", VAT_FORMULA, 60, NOTE_KONIG, **scope)
		frappe.db.set_value("Supplier", konig, "sas_uses_batches", 1, update_modified=False)
