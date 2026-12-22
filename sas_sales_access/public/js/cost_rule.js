// TZ-07 R-44: правило витрат — довідник змінних (клік вставляє у формулу), «Перевірити формулу»,
// «Які формули діють» (аналог рядка формул таблиці).
const SAS_CHEATSHEET = `
<h5>Як писати формулу</h5>
<table class="table table-sm table-bordered">
<thead><tr><th>Що</th><th>Як записати</th><th>Приклад</th></tr></thead><tbody>
<tr><td>Плюс, мінус</td><td><code>+</code> &nbsp; <code>-</code></td><td><code>ціна_входу + спайка</code></td></tr>
<tr><td>Помножити, поділити</td><td><code>*</code> &nbsp; <code>/</code></td><td><code>к_сть * ціна_входу * курс_входу</code></td></tr>
<tr><td>Дужки (порядок дій)</td><td><code>( )</code></td><td><code>(ціна_входу + спайка) * 1.02</code></td></tr>
<tr><td>Степінь</td><td><code>**</code></td><td><code>довжина ** 2</code></td></tr>
<tr><td>Відсотки і дроби</td><td>десяткова <b>крапка</b>, без знака %: 1,5 % = <code>0.015</code> (або режим «Відсоток від бази»)</td><td><code>0.015 * сума_клієнта</code></td></tr>
<tr><td>Більше / менше / дорівнює</td><td><code>&gt;</code> &nbsp; <code>&lt;</code> &nbsp; <code>&gt;=</code> &nbsp; <code>&lt;=</code> &nbsp; <code>==</code> (дорівнює) &nbsp; <code>!=</code> (не дорівнює)</td><td><code>к_сть &gt;= 10</code></td></tr>
<tr><td>«І», «або», «не»</td><td><code>and</code> &nbsp; <code>or</code> &nbsp; <code>not</code></td><td><code>к_сть &gt; 5 and довжина &gt; 2</code></td></tr>
<tr><td>Якщо… то… інакше…</td><td><code>значення_1 if умова else значення_2</code></td><td><code>0.2 * сума_клієнта if к_сть &gt;= 10 else 0</code></td></tr>
<tr><td>Менше / більше з двох</td><td><code>min(a, b)</code> &nbsp; <code>max(a, b)</code></td><td><code>max(сума_клієнта - витрати_до_цього, 0)</code></td></tr>
<tr><td>Модуль, округлення</td><td><code>abs(x)</code> &nbsp; <code>round(x, 2)</code></td><td><code>round(ціна_входу * курс_входу, 2)</code></td></tr>
<tr><td>Умова як множник (1 чи 0)</td><td><code>(умова) * значення</code></td><td><code>(накладний_платіж == 1) * 0.015 * сума_клієнта</code></td></tr>
</tbody></table>
<p class="text-muted">Назви змінних — лише з таблиці нижче, точно так, з нижнім підкресленням. Результат — гривні на один рядок замовлення. Ділення на нуль дає 0. Не підходить: текст у лапках для обчислень, а також дужки <code>[ ]</code> і <code>{ }</code>.</p>
<h5>Змінні (клік вставляє у формулу)</h5>`;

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
			const rows = Object.entries(vars)
				.map(([k, v]) => `<tr><td><a href="#" class="sas-var" data-var="${k}"><code>${k}</code></a></td><td>${v}</td></tr>`)
				.join("");
			frm.set_df_property(
				"help_html",
				"options",
				`${SAS_CHEATSHEET}<table class="table table-sm"><tbody>${rows}</tbody></table>`,
			);
			frm.refresh_field("help_html");
			frm.fields_dict.help_html.$wrapper.off("click.sas").on("click.sas", ".sas-var", (e) => {
				e.preventDefault();
				const name = $(e.currentTarget).data("var");
				const cur = frm.doc.formula || "";
				frm.set_value("mode", "Формула");
				frm.set_value("formula", cur + (cur && !/[\s(]$/.test(cur) ? " " : "") + name);
			});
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
