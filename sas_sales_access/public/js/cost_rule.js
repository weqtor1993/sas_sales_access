// TZ-07 R-44: правило витрат — довідник змінних (клік вставляє у формулу), «Перевірити формулу»,
// «Які формули діють» (аналог рядка формул таблиці).
// Дії, умови й функції для конструктора формули: [назва у списку, що вставити, позиція курсора від кінця вставки]
const SAS_ACTIONS = [
	["+  плюс", " + "], ["−  мінус", " - "], ["×  помножити", " * "], ["÷  поділити", " / "],
	["(  дужка відкрити", "("], [")  дужка закрити", ")"], ["**  степінь", " ** "], [".  десяткова крапка (1,5 % = 0.015)", "."],
];
const SAS_CONDITIONS = [
	["якщо … інакше …   (A if умова else B)", " if  else ", 6], ["> більше", " > "], ["< менше", " < "], [">= не менше", " >= "],
	["<= не більше", " <= "], ["== дорівнює", " == "], ["!= не дорівнює", " != "], ["and  і", " and "], ["or  або", " or "], ["not  не", "not "],
];
const SAS_FUNCTIONS = [
	["min(a, b)  менше з двох", "min(, )", 5], ["max(a, b)  більше з двох", "max(, )", 5],
	["abs(x)  без знака", "abs()", 1], ["round(x, 2)  округлити", "round(, 2)", 4],
];

function sas_insert(frm, text, back) {
	const $el = frm.fields_dict.formula.$input;
	const el = $el && $el[0];
	const cur = frm.doc.formula || "";
	let pos = el && typeof el.selectionStart === "number" ? el.selectionStart : cur.length;
	const end = el && typeof el.selectionEnd === "number" ? el.selectionEnd : pos;
	const next = cur.slice(0, pos) + text + cur.slice(end);
	frm.set_value("mode", "Формула");
	frm.set_value("formula", next).then(() => {
		const caret = pos + text.length - (back || 0);
		const e = frm.fields_dict.formula.$input && frm.fields_dict.formula.$input[0];
		if (e) { e.focus(); e.setSelectionRange(caret, caret); }
	});
}

function sas_select(id, title, items) {
	const opts = items.map((it, i) => `<option value="${i}">${frappe.utils.escape_html(typeof it === "string" ? it : it[0])}</option>`).join("");
	return `<select class="form-control input-sm sas-pick" data-pick="${id}" style="display:inline-block;width:auto;max-width:260px;margin:0 6px 6px 0"><option value="">${title} ▾</option>${opts}</select>`;
}

// ключі з «(» — функції рівня «Замовлення» (пдв_від(база)), не змінні
function sas_split_vars(vars) {
	const names = Object.keys(vars).filter((k) => !k.includes("("));
	const funcs = Object.keys(vars).filter((k) => k.includes("("));
	return { names, funcs };
}

function sas_render_toolbar(frm, vars) {
	const { names, funcs } = sas_split_vars(vars);
	const varItems = names.map((k) => [`${k} — ${vars[k]}`]);
	const fnList = [...SAS_FUNCTIONS, ...funcs.map((k) => [`${k}  ${vars[k]}`, k.replace("база", "") , 1])];
	const html = `<div class="sas-toolbar">
		${sas_select("var", "Змінна", varItems)}
		${sas_select("act", "Дія", SAS_ACTIONS)}
		${sas_select("cond", "Умова", SAS_CONDITIONS)}
		${sas_select("fn", "Функція", fnList)}
		<div class="text-muted small">Оберіть зі списку — воно додасться у формулу туди, де стоїть курсор. ${frm.doc.level === "Замовлення" ? "Рівень «Замовлення»: результат — гривні на все замовлення, один раз." : "Рівень «Позиція»: результат — гривні на один рядок замовлення."}</div>
	</div>`;
	const $w = frm.fields_dict.toolbar_html.$wrapper;
	$w.html(html);
	$w.off("change.sas").on("change.sas", ".sas-pick", (e) => {
		const $s = $(e.currentTarget);
		const idx = $s.val();
		if (idx === "") return;
		const kind = $s.data("pick");
		if (kind === "var") sas_insert(frm, names[idx], 0);
		else {
			const list = { act: SAS_ACTIONS, cond: SAS_CONDITIONS, fn: fnList }[kind];
			sas_insert(frm, list[idx][1], list[idx][2] || 0);
		}
		$s.val("");
	});
}

function sas_formula_viewer() {
	const dialog = new frappe.ui.Dialog({
		title: __("Які формули діють"),
		fields: [
			{ fieldname: "cost_center", fieldtype: "Link", options: "Cost Center", label: __("Напрямок") },
			{ fieldname: "supplier", fieldtype: "Link", options: "Supplier", label: __("Постачальник") },
			{ fieldname: "payment_method", fieldtype: "Link", options: "Mode of Payment", label: __("Спосіб оплати") },
			{ fieldname: "on_date", fieldtype: "Date", label: __("На дату"), default: frappe.datetime.get_today() },
			{ fieldname: "result", fieldtype: "HTML" },
		],
		primary_action_label: __("Показати"),
		primary_action(v) {
			frappe.call("sas_sales_access.cost_rules.describe_formulas", v).then((r) => {
				const rows = (r.message || [])
					.map((x) => `<tr><td>${x.priority}</td><td>${x.level}</td><td><b>${x.component}</b></td><td>${x.scope}${x.payment_method ? "<br>" + x.payment_method : ""}</td><td>${x.valid_from}</td><td><code>${frappe.utils.escape_html(x.formula)}</code></td><td><a href="/app/sas-cost-rule/${x.rule}">${x.rule}</a></td></tr>`)
					.join("");
				dialog.fields_dict.result.$wrapper.html(
					`<table class="table table-bordered table-sm"><thead><tr><th>№</th><th>Рівень</th><th>Складова</th><th>Область</th><th>Діє з</th><th>Формула</th><th></th></tr></thead><tbody>${rows || "<tr><td colspan=7>Правил немає</td></tr>"}</tbody></table>`,
				);
			});
		},
	});
	dialog.show();
}
window.sas_formula_viewer = sas_formula_viewer;

function sas_load_help(frm) {
	frappe.call("sas_sales_access.cost_rules.variables_help", { level: frm.doc.level || "Позиція" }).then((r) => {
		const vars = r.message || {};
		frm.__sas_vars = vars;
		sas_render_toolbar(frm, vars);
		const rows = Object.entries(vars).map(([k, v]) => `<tr><td><code>${k}</code></td><td>${v}</td></tr>`).join("");
		const examples = frm.doc.level === "Замовлення"
			? "<code>max(5, 0.015 * сума_замовлення)</code> · <code>0.02 * витрати_позицій</code> · <code>пдв_від(витрати_до_цього)</code> · <code>0.015 * сума_замовлення if спосіб_оплати == \"накладний платіж\" else 0</code>"
			: "<code>к_сть * ціна_входу * курс_входу</code> · <code>0.2 * сума_клієнта if к_сть &gt;= 10 else 0</code> · <code>к_сть * ціна_входу * курс_входу + доставка + дод_витрати + комісія_новапей + комісія_постачальника + витрати_на_пдв</code>";
		frm.fields_dict.help_html.$wrapper.html(
			`<details><summary>Пояснення змінних і приклади</summary><table class="table table-sm"><tbody>${rows}</tbody></table>
			<p class="text-muted">Приклади: ${examples}. Ділення на нуль дає 0.</p></details>`,
		);
	});
}

frappe.ui.form.on("SAS Cost Rule", {
	level(frm) {
		sas_load_help(frm);
	},
	refresh(frm) {
		sas_load_help(frm);
		frm.add_custom_button(__("Перевірити формулу"), () => {
			const vars = frm.__sas_vars || {};
			const fields = Object.entries(vars)
				.filter(([k]) => k !== "спосіб_оплати" && !k.includes("("))
				.map(([k, v]) => ({ fieldname: k, fieldtype: "Float", label: k, description: v, default: 1 }));
			frappe.prompt(
				fields,
				(values) => {
					const formula = frm.doc.mode === "Формула" ? frm.doc.formula : `${(frm.doc.pct || 0) / 100} * ${"сума_клієнта"}`;
					frappe.call("sas_sales_access.cost_rules.test_formula", { formula, values: JSON.stringify(values), level: frm.doc.level }).then((r) => {
						const m = r.message || {};
						frappe.msgprint(m.error ? `Помилка: ${m.error}` : `Формула: <code>${formula}</code><br>Результат: <b>${m.result}</b> грн`);
					});
				},
				__("Підставте числа"),
				__("Порахувати"),
			);
		}, __("Допомога"));
		frm.add_custom_button(__("Які формули діють"), sas_formula_viewer, __("Допомога"));
	},
});
