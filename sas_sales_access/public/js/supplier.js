// TZ-07 R-28: кнопка переходу до умов постачальника (бачить лише System Manager).
frappe.ui.form.on("Supplier", {
	refresh(frm) {
		if (frm.is_new() || !frappe.user.has_role("System Manager")) return;
		frm.add_custom_button(__("Умови постачальника"), () => {
			frappe.set_route("List", "SAS Supplier Terms", { supplier: frm.doc.name });
		});
	},
});
