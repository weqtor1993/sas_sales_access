// TZ-07 T3.1a: кнопка «Оновити зараз» (бачить лише System Manager).
frappe.listview_settings["SAS Daily Rate"] = {
	onload(listview) {
		if (!frappe.user.has_role("System Manager")) return;
		listview.page.add_inner_button(__("Оновити зараз"), () => {
			frappe.call({
				method: "sas_sales_access.rates.update_now",
				freeze: true,
				freeze_message: __("Отримую курси..."),
				callback(r) {
					const report = r.message || {};
					const lines = Object.entries(report).map(([k, v]) => `${k}: ${v}`);
					frappe.msgprint(lines.join("<br>") || __("Немає даних"));
					listview.refresh();
				},
			});
		});
	},
};
