// TZ-07 R-44: правило витрат — список змінних і кнопка «Перевірити формулу».
frappe.ui.form.on("SAS Cost Rule", {
	refresh(frm) {
		frappe.call("sas_sales_access.cost_rules.variables_help").then((r) => {
			const rows = Object.entries(r.message || {})
				.map(([k, v]) => `<tr><td><code>${k}</code></td><td>${v}</td></tr>`)
				.join("");
			frm.set_df_property("help_html", "options", `<table class="table table-sm"><tbody>${rows}</tbody></table>`);
			frm.refresh_field("help_html");
		});
		frm.add_custom_button(__("Перевірити формулу"), () => {
			frappe.prompt(
				[{ fieldname: "values", fieldtype: "Small Text", label: "Значення змінних (необов'язково)",
					description: 'JSON, напр. {"purchase": 1000, "row_total": 1500}. Решта змінних = 1.' }],
				(v) => {
					const formula = frm.doc.mode === "Формула" ? frm.doc.formula : `purchase * ${(frm.doc.pct || 0) / 100}`;
					frappe.call("sas_sales_access.cost_rules.test_formula", { formula, values: v.values || "{}" }).then((r) => {
						const m = r.message || {};
						frappe.msgprint(m.error ? `Помилка: ${m.error}` : `Результат: ${m.result}`);
					});
				},
				__("Перевірити формулу"),
			);
		});
	},
});
