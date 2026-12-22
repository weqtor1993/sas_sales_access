// TZ-07 R-44: у списку правил — «Які формули діють» (подивитись набір формул напрямку, як рядок таблиці).
frappe.listview_settings["SAS Cost Rule"] = {
	onload(listview) {
		listview.page.add_inner_button(__("Які формули діють"), () => {
			frappe.require("/assets/sas_sales_access/js/cost_rule.js", () => window.sas_formula_viewer());
		});
	},
};
