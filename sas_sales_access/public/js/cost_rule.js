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

function sas_render_toolbar(frm, vars) {
	const names = Object.keys(vars);
	const varItems = names.map((k) => [`${k} — ${vars[k]}`]);
	const html = `<div class="sas-toolbar">
		${sas_select("var", "Змінна", varItems)}
		${sas_select("act", "Дія", SAS_ACTIONS)}
		${sas_select("cond", "Умова", SAS_CONDITIONS)}
		${sas_select("fn", "Функція", SAS_FUNCTIONS)}
		<div class="text-muted small">Оберіть зі списку — воно додасться у формулу туди, де стоїть курсор. Результат — гривні на один рядок замовлення.</div>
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
			const list = { act: SAS_ACTIONS, cond: SAS_CONDITIONS, fn: SAS_FUNCTIONS }[kind];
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
					.map((x) => `<tr><td>${x.priority}</td><td><b>${x.component}</b></td><td>${x.scope}${x.payment_method ? "<br>" + x.payment_method : ""}</td><td>${x.valid_from}</td><td><code>${frappe.utils.escape_html(x.formula)}</code></td><td><a href="/app/sas-cost-rule/${x.rule}">${x.rule}</a></td></tr>`)
					.join("");
				dialog.fields_dict.result.$wrapper.html(
					`<table class="table table-bordered table-sm"><thead><tr><th>№</th><th>Складова</th><th>Область</th><th>Діє з</th><th>Формула</th><th></th></tr></thead><tbody>${rows || "<tr><td colspan=6>Правил немає</td></tr>"}</tbody></table>`,
				);
			});
		},
	});
	dialog.show();
}
window.sas_formula_viewer = sas_formula_viewer;

frappe.ui.form.on("SAS Cost Rule", {
	refresh(frm) {
		frappe.call("sas_sales_access.cost_rules.variables_help").then((r) => {
			const vars = r.message || {};
			sas_render_toolbar(frm, vars);
			const rows = Object.entries(vars).map(([k, v]) => `<tr><td><code>${k}</code></td><td>${v}</td></tr>`).join("");
			frm.fields_dict.help_html.$wrapper.html(
				`<details><summary>Пояснення змінних і приклади</summary><table class="table table-sm"><tbody>${rows}</tbody></table>
				<p class="text-muted">Приклади: <code>(метраж if метраж else к_сть) * ціна_входу * курс_входу</code> · <code>0.2 * сума_клієнта if к_сть &gt;= 10 else 0</code> · <code>max(сума_клієнта - витрати_до_цього, 0)</code> · <code>(накладний_платіж == 1) * 0.015 * сума_клієнта</code>. Ділення на нуль дає 0.</p></details>`,
			);
			frm.__sas_vars = vars;
		});
		frm.add_custom_button(__("Перевірити формулу"), () => {
			const vars = frm.__sas_vars || {};
			const fields = Object.entries(vars)
				.filter(([k]) => k !== "спосіб_оплати")
				.map(([k, v]) => ({ fieldname: k, fieldtype: "Float", label: k, description: v, default: 1 }));
			frappe.prompt(
				fields,
				(values) => {
					const formula = frm.doc.mode === "Формула" ? frm.doc.formula : `${(frm.doc.pct || 0) / 100} * ${frm.doc.base === "Закупівля, грн" ? "закупівля" : "сума_клієнта"}`;
					frappe.call("sas_sales_access.cost_rules.test_formula", { formula, values: JSON.stringify(values) }).then((r) => {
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
