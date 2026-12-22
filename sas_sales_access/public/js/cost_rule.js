// TZ-07 R-44: правило витрат — довідник змінних (клік вставляє у формулу), «Перевірити формулу»,
// «Які формули діють» (аналог рядка формул таблиці).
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
				`<p class="text-muted">Клікніть на назву, щоб вставити її у формулу. Формула пишеться як у таблиці: <code>(метраж if метраж else к_сть) * ціна_входу * курс_входу + спайка</code></p><table class="table table-sm"><tbody>${rows}</tbody></table>`,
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
